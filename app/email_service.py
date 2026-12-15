"""Outgoing email: SMTP transport plus the branded ShellSafe templates.

SMTP settings come from the environment (see .env.example). The logo is
embedded in the message (Content-ID), so it shows without the recipient's
mail client fetching anything from the web.
"""
import os
import smtplib
from email.message import EmailMessage
from typing import Optional

LOGO_CID = 'shellsafe-logo'
_LOGO_PATH = os.path.join(os.path.dirname(__file__), 'static', 'img', 'NAVLOGO.png')


class EmailNotConfigured(RuntimeError):
    """SMTP settings are missing, so nothing can be sent."""


def email_configured() -> bool:
    return bool(os.environ.get('SMTP_HOST') and (os.environ.get('SMTP_FROM') or os.environ.get('SMTP_USERNAME')))


def send_email(to_email: str, subject: str, text_body: str, html_body: Optional[str] = None) -> None:
    """Send one message. Raises on any failure so callers can report it."""
    host = os.environ.get('SMTP_HOST')
    port = int(os.environ.get('SMTP_PORT', '587'))
    username = os.environ.get('SMTP_USERNAME')
    password = os.environ.get('SMTP_PASSWORD')
    sender = os.environ.get('SMTP_FROM') or username

    if not host or not sender:
        raise EmailNotConfigured('Email is not configured. Set SMTP_HOST and SMTP_FROM/SMTP_USERNAME.')

    message = EmailMessage()
    message['Subject'] = subject
    message['From'] = sender
    message['To'] = to_email
    message.set_content(text_body)
    if html_body:
        message.add_alternative(html_body, subtype='html')
        if f'cid:{LOGO_CID}' in html_body and os.path.exists(_LOGO_PATH):
            html_part = message.get_payload()[-1]
            with open(_LOGO_PATH, 'rb') as fh:
                html_part.add_related(fh.read(), 'image', 'png', cid=f'<{LOGO_CID}>',
                                      filename='shellsafe-logo.png')

    if os.environ.get('SMTP_USE_SSL', '0') == '1':
        server = smtplib.SMTP_SSL(host, port, timeout=20)
    else:
        server = smtplib.SMTP(host, port, timeout=20)
        if os.environ.get('SMTP_USE_TLS', '1') == '1':
            server.starttls()

    try:
        if username:
            server.login(username, password or '')
        server.send_message(message)
    finally:
        try:
            server.quit()
        except Exception:
            pass


# ---------- Branded messages ----------

def _render(template: str, subject: str, heading: str, preheader: str, **ctx) -> str:
    from flask import render_template
    return render_template(f'email/{template}.html', subject=subject, heading=heading,
                           preheader=preheader, **ctx)


def send_verification_email(to_email: str, link: str, hours: int) -> None:
    subject = 'Verify your ShellSafe email address'
    html = _render('verify_email', subject, 'Verify your email address',
                   'Confirm your email to finish setting up ShellSafe.', link=link, hours=hours)
    text = (
        'Verify your email address\n\n'
        'Confirm that this is your email address to finish setting up your ShellSafe account.\n\n'
        f'Verify: {link}\n\n'
        f'This link expires in {hours} hours and works only once.\n'
    )
    send_email(to_email, subject, text, html)


def send_password_reset_email(to_email: str, link: str, hours: int) -> None:
    subject = 'Reset your ShellSafe password'
    html = _render('reset_password', subject, 'Reset your password',
                   'Use this link to choose a new ShellSafe password.', link=link, hours=hours)
    text = (
        'Reset your password\n\n'
        'We received a request to reset the password for your ShellSafe account.\n\n'
        f'Reset: {link}\n\n'
        f'This link expires in {hours} hour(s) and works only once. If you did not ask '
        'for this, ignore this email; your password stays the same.\n'
    )
    send_email(to_email, subject, text, html)


def send_account_created_email(to_email: str, role: str, temporary_password: str,
                               verify_link: str, login_url: str,
                               temp_hours: int, verify_hours: int) -> None:
    subject = 'Your ShellSafe account is ready'
    html = _render('account_created', subject, 'Welcome to ShellSafe',
                   'Your ShellSafe account was created. Verify your email to activate it.',
                   role=role, temporary_password=temporary_password, verify_link=verify_link,
                   login_url=login_url, temp_hours=temp_hours, verify_hours=verify_hours)
    text = (
        'Welcome to ShellSafe\n\n'
        f'An administrator created a ShellSafe {role} account for you.\n\n'
        f'1. Verify your email: {verify_link}\n'
        f'2. Sign in at {login_url} with this temporary password: {temporary_password}\n'
        '3. Choose your own password when ShellSafe asks.\n\n'
        f'The temporary password expires in {temp_hours} hours. '
        f'The verification link expires in {verify_hours} hours.\n'
    )
    send_email(to_email, subject, text, html)


def send_temporary_password_email(to_email: str, temporary_password: str, login_url: str,
                                  temp_hours: int, verify_link: Optional[str] = None) -> None:
    subject = 'Your new ShellSafe temporary password'
    html = _render('temporary_password', subject, 'New temporary password',
                   'An administrator reset your ShellSafe password.',
                   temporary_password=temporary_password, login_url=login_url,
                   temp_hours=temp_hours, verify_link=verify_link)
    text = (
        'New temporary password\n\n'
        'An administrator issued a new temporary password for your ShellSafe account.\n\n'
        f'Temporary password: {temporary_password}\n'
        + (f'Verify your email first: {verify_link}\n' if verify_link else '')
        + f'Sign in: {login_url}\n\n'
        f'It expires in {temp_hours} hours and stops working once you set your own password.\n'
    )
    send_email(to_email, subject, text, html)
