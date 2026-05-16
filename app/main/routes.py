from datetime import datetime, timezone
from flask import render_template, flash, redirect, url_for, request, g, jsonify, current_app
from flask_login import current_user, login_required
import sqlalchemy as sa

from app import db
from app.main import bp
from app.main.forms import EditProfileForm, PostForm, SearchForm
from app.models import User, Post


@bp.before_app_request
def before_request():
    if current_user.is_authenticated:
        current_user.last_seen = datetime.now(timezone.utc)
        db.session.commit()
        g.search_form = SearchForm()  # ch13 — always available in templates


@bp.route('/', methods=['GET', 'POST'])
@bp.route('/index', methods=['GET', 'POST'])
@login_required
def index():
    form = PostForm()
    if form.validate_on_submit():
        post = Post(body=form.post.data, author=current_user)
        db.session.add(post)
        db.session.commit()
        flash('Your post is now live!')
        return redirect(url_for('main.index'))
    page  = request.args.get('page', 1, type=int)
    posts = db.paginate(current_user.followed_posts(), page=page,
                        per_page=current_app.config['POSTS_PER_PAGE'], error_out=False)
    return render_template('main/index.html', title='Home', form=form,
                           posts=posts.items,
                           next_url=url_for('main.index', page=posts.next_num) if posts.has_next else None,
                           prev_url=url_for('main.index', page=posts.prev_num) if posts.has_prev else None)


@bp.route('/explore')
@login_required
def explore():
    page  = request.args.get('page', 1, type=int)
    query = sa.select(Post).order_by(Post.timestamp.desc())
    posts = db.paginate(query, page=page,
                        per_page=current_app.config['POSTS_PER_PAGE'], error_out=False)
    return render_template('main/explore.html', title='Explore', posts=posts.items,
                           next_url=url_for('main.explore', page=posts.next_num) if posts.has_next else None,
                           prev_url=url_for('main.explore', page=posts.prev_num) if posts.has_prev else None)


@bp.route('/user/<username>')
@login_required
def user(username):
    user = db.first_or_404(sa.select(User).where(User.username == username))
    page  = request.args.get('page', 1, type=int)
    posts = db.paginate(
        sa.select(Post).where(Post.user_id == user.id).order_by(Post.timestamp.desc()),
        page=page, per_page=current_app.config['POSTS_PER_PAGE'], error_out=False
    )
    return render_template('main/user.html', user=user, posts=posts.items,
                           next_url=url_for('main.user', username=username, page=posts.next_num) if posts.has_next else None,
                           prev_url=url_for('main.user', username=username, page=posts.prev_num) if posts.has_prev else None)


@bp.route('/edit_profile', methods=['GET', 'POST'])
@login_required
def edit_profile():
    form = EditProfileForm(current_user.username)
    if form.validate_on_submit():
        current_user.username = form.username.data
        current_user.about_me = form.about_me.data
        db.session.commit()
        flash('Profile updated!')
        return redirect(url_for('main.user', username=current_user.username))
    elif request.method == 'GET':
        form.username.data = current_user.username
        form.about_me.data = current_user.about_me
    return render_template('main/edit_profile.html', form=form)


@bp.route('/follow/<username>', methods=['POST'])
@login_required
def follow(username):
    user = db.session.scalar(sa.select(User).where(User.username == username))
    if user is None or user == current_user:
        return redirect(url_for('main.index'))
    current_user.follow(user)
    db.session.commit()
    flash(f'You are now following {username}!')
    return redirect(url_for('main.user', username=username))


@bp.route('/unfollow/<username>', methods=['POST'])
@login_required
def unfollow(username):
    user = db.session.scalar(sa.select(User).where(User.username == username))
    if user is None or user == current_user:
        return redirect(url_for('main.index'))
    current_user.unfollow(user)
    db.session.commit()
    flash(f'You unfollowed {username}.')
    return redirect(url_for('main.user', username=username))


# ch13 — Ajax user popup
@bp.route('/user/<username>/popup')
@login_required
def user_popup(username):
    user = db.first_or_404(sa.select(User).where(User.username == username))
    return render_template('main/_user_popup.html', user=user)


# ch15 — full text search
@bp.route('/search')
@login_required
def search():
    if not g.search_form.validate():
        return redirect(url_for('main.explore'))
    page = request.args.get('page', 1, type=int)
    posts, total = Post.search(
        g.search_form.q.data, page, current_app.config['POSTS_PER_PAGE']
    )
    next_url = url_for('main.search', q=g.search_form.q.data, page=page + 1) if total > page * current_app.config['POSTS_PER_PAGE'] else None
    prev_url = url_for('main.search', q=g.search_form.q.data, page=page - 1) if page > 1 else None
    return render_template('main/search.html', title='Search', posts=posts,
                           next_url=next_url, prev_url=prev_url)