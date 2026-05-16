from threading import Thread
from flask import current_app
from flask_mail import Message
from app import mail


def send_async_email(app, msg):
    with app.app_context():
        mail.send(msg)


def send_email(subject, sender, recipients, text_body, html_body):
    msg = Message(subject, sender=sender, recipients=recipients)
    msg.body = text_body
    msg.html = html_body
    Thread(target=send_async_email, args=(current_app._get_current_object(), msg)).start()


def send_password_reset_email(user):
    token = user.get_reset_password_token()
    send_email(
        subject='[Microblog] Reset Your Password',
        sender=current_app.config['ADMINS'][0],
        recipients=[user.email],
        text_body=f'''To reset your password visit:
{current_app.config.get("BASE_URL","http://localhost:5000")}/auth/reset_password/{token}

If you did not request this, ignore this email.
''',
        html_body=f'''<p>To reset your password
<a href="{current_app.config.get("BASE_URL","http://localhost:5000")}/auth/reset_password/{token}">click here</a>.</p>
<p>If you did not request a password reset ignore this email.</p>'''
    )