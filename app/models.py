from datetime import datetime, timezone, timedelta
from typing import Optional
from hashlib import md5
import secrets
import jwt

import sqlalchemy as sa
import sqlalchemy.orm as so
from flask import current_app
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

from app import db, login
from app.search import add_to_index, remove_from_index, query_index


# ── Search mixin (ch15) ──────────────────────────────────────────────────────
class SearchableMixin:
    @classmethod
    def search(cls, expression, page, per_page):
        ids, total = query_index(cls.__tablename__, expression, page, per_page)
        if total == 0:
            return [], 0
        when = [(id_, i) for i, id_ in enumerate(ids)]
        query = (
            sa.select(cls)
            .where(cls.id.in_(ids))
            .order_by(db.case(*when, value=cls.id))
        )
        return db.session.scalars(query).all(), total

    @classmethod
    def before_commit(cls, session):
        session._changes = {
            'add':    list(session.new),
            'update': list(session.dirty),
            'delete': list(session.deleted)
        }

    @classmethod
    def after_commit(cls, session):
        for obj in session._changes['add']:
            if isinstance(obj, SearchableMixin):
                add_to_index(obj.__tablename__, obj)
        for obj in session._changes['update']:
            if isinstance(obj, SearchableMixin):
                add_to_index(obj.__tablename__, obj)
        for obj in session._changes['delete']:
            if isinstance(obj, SearchableMixin):
                remove_from_index(obj.__tablename__, obj)
        session._changes = None

    @classmethod
    def reindex(cls):
        for obj in db.session.scalars(sa.select(cls)):
            add_to_index(cls.__tablename__, obj)


db.event.listen(db.session, 'before_commit', SearchableMixin.before_commit)
db.event.listen(db.session, 'after_commit',  SearchableMixin.after_commit)


# ── followers association table ──────────────────────────────────────────────
followers = sa.Table(
    'followers', db.metadata,
    sa.Column('follower_id', sa.Integer, sa.ForeignKey('user.id'), primary_key=True),
    sa.Column('followed_id', sa.Integer, sa.ForeignKey('user.id'), primary_key=True),
)


# ── User ─────────────────────────────────────────────────────────────────────
class User(UserMixin, db.Model):
    id:            so.Mapped[int]           = so.mapped_column(primary_key=True)
    username:      so.Mapped[str]           = so.mapped_column(sa.String(64),  unique=True, index=True)
    email:         so.Mapped[str]           = so.mapped_column(sa.String(120), unique=True, index=True)
    password_hash: so.Mapped[Optional[str]] = so.mapped_column(sa.String(256))
    about_me:      so.Mapped[Optional[str]] = so.mapped_column(sa.String(140))
    last_seen:     so.Mapped[Optional[datetime]] = so.mapped_column(
        default=lambda: datetime.now(timezone.utc)
    )
    # ch16 — API token
    token:            so.Mapped[Optional[str]]      = so.mapped_column(sa.String(32), index=True, unique=True)
    token_expiration: so.Mapped[Optional[datetime]] = so.mapped_column()

    posts: so.WriteOnlyMapped["Post"] = so.relationship(back_populates="author")

    following: so.WriteOnlyMapped["User"] = so.relationship(
        secondary=followers,
        primaryjoin=(followers.c.follower_id == id),
        secondaryjoin=(followers.c.followed_id == id),
        back_populates="followers"
    )
    followers: so.WriteOnlyMapped["User"] = so.relationship(
        secondary=followers,
        primaryjoin=(followers.c.followed_id == id),
        secondaryjoin=(followers.c.follower_id == id),
        back_populates="following"
    )

    # password
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    # avatar
    def avatar(self, size):
        digest = md5(self.email.lower().encode('utf-8')).hexdigest()
        return f'https://www.gravatar.com/avatar/{digest}?d=retro&s={size}'

    # follow system
    def follow(self, user):
        if not self.is_following(user):
            self.following.add(user)

    def unfollow(self, user):
        if self.is_following(user):
            self.following.remove(user)

    def is_following(self, user):
        return db.session.scalar(
            sa.select(followers).where(
                followers.c.follower_id == self.id,
                followers.c.followed_id == user.id
            )
        ) is not None

    def followed_posts(self):
        return (
            sa.select(Post)
            .join(followers, followers.c.followed_id == Post.user_id)
            .where(
                (followers.c.follower_id == self.id) |
                (Post.user_id == self.id)
            )
            .order_by(Post.timestamp.desc())
        )

    def followers_count(self):
        return db.session.scalar(
            sa.select(sa.func.count()).select_from(self.followers.select().subquery())
        )

    def following_count(self):
        return db.session.scalar(
            sa.select(sa.func.count()).select_from(self.following.select().subquery())
        )

    # ch10 — password reset JWT
    def get_reset_password_token(self, expires_in=600):
        return jwt.encode(
            {'reset_password': self.id, 'exp': datetime.now(timezone.utc).timestamp() + expires_in},
            current_app.config['SECRET_KEY'],
            algorithm='HS256'
        )

    @staticmethod
    def verify_reset_password_token(token):
        try:
            id_ = jwt.decode(token, current_app.config['SECRET_KEY'], algorithms=['HS256'])['reset_password']
        except Exception:
            return None
        return db.session.get(User, id_)

    # ch16 — API token helpers
    def get_token(self, expires_in=3600):
        now = datetime.now(timezone.utc)
        if self.token and self.token_expiration.replace(tzinfo=timezone.utc) > now + timedelta(seconds=60):
            return self.token
        self.token = secrets.token_hex(16)
        self.token_expiration = now + timedelta(seconds=expires_in)
        db.session.add(self)
        return self.token

    def revoke_token(self):
        self.token_expiration = datetime.now(timezone.utc) - timedelta(seconds=1)

    @staticmethod
    def check_token(token):
        user = db.session.scalar(sa.select(User).where(User.token == token))
        if user is None or user.token_expiration.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc):
            return None
        return user

    # ch16 — to_dict / from_dict for API
    def to_dict(self, include_email=False):
        data = {
            'id':             self.id,
            'username':       self.username,
            'last_seen':      self.last_seen.isoformat() + 'Z' if self.last_seen else None,
            'about_me':       self.about_me,
            'post_count':     db.session.scalar(sa.select(sa.func.count()).select_from(self.posts.select().subquery())),
            'follower_count': self.followers_count(),
            'following_count':self.following_count(),
            '_links': {
                'self':      f'/api/users/{self.id}',
                'followers': f'/api/users/{self.id}/followers',
                'following': f'/api/users/{self.id}/following',
                'avatar':    self.avatar(128),
            }
        }
        if include_email:
            data['email'] = self.email
        return data

    def from_dict(self, data, new_user=False):
        for field in ['username', 'email', 'about_me']:
            if field in data:
                setattr(self, field, data[field])
        if new_user and 'password' in data:
            self.set_password(data['password'])

    def __repr__(self):
        return f'<User {self.username}>'


# ── Post ─────────────────────────────────────────────────────────────────────
class Post(SearchableMixin, db.Model):
    __searchable__ = ['body']   # ch15 — fields indexed by Elasticsearch

    id:        so.Mapped[int]      = so.mapped_column(primary_key=True)
    body:      so.Mapped[str]      = so.mapped_column(sa.String(140))
    timestamp: so.Mapped[datetime] = so.mapped_column(index=True, default=lambda: datetime.now(timezone.utc))
    user_id:   so.Mapped[int]      = so.mapped_column(sa.ForeignKey(User.id), index=True)
    language:  so.Mapped[Optional[str]] = so.mapped_column(sa.String(5))  # ch13

    author: so.Mapped[User] = so.relationship(back_populates="posts")

    def __repr__(self):
        return f'<Post {self.body}>'


@login.user_loader
def load_user(id):
    return db.session.get(User, int(id))