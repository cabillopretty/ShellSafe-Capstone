from datetime import timedelta

from flask import render_template, redirect, url_for, flash, request, current_app, session
from flask_login import login_user, logout_user, current_user, login_required

from app.auth import bp
from app.auth.forms import LoginForm, ForgotPasswordForm, ResetPasswordForm, ChangePasswordForm
from app.models import User
from app.firestore_service import get_firestore_service
from app.email_service import send_verification_email, send_password_reset_email
from werkzeug.security import check_password_hash
from app.security_service import (
    secure_token, token_digest, generate_temporary_password, validate_password,
    utcnow, parse_timestamp, log_activity, get_security_metadata,
    temporary_password_expired,
)


def _send_link_email(user, kind: str, token: str) -> None:
    if kind == 'verify':
        link = url_for('auth.verify_email', token=token, _external=True)
        send_verification_email(user.email, link, int(current_app.config.get('EMAIL_VERIFICATION_HOURS', 24)))
    else:
        link = url_for('auth.reset_password', token=token, _external=True)
        send_password_reset_email(user.email, link, int(current_app.config.get('PASSWORD_RESET_HOURS', 1)))


def _create_security_token(user, kind: str, hours: int):
    token = secure_token()
    db = get_firestore_service()
    db.db.collection('security_tokens').document(token_digest(token)).set({
        'user_id': user.id,
        'kind': kind,
        'expires_at': utcnow() + timedelta(hours=hours),
        'used': False,
        'created_at': utcnow(),
    })
    return token


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        if current_user.role == 'admin':
            return redirect(url_for('main.admin_dashboard'))
        return redirect(url_for('main.authority_dashboard'))

    form = LoginForm()
    if form.validate_on_submit():
        try:
            user = User.get_by_email(form.email.data.strip().lower())
        except Exception as e:
            current_app.logger.warning('Login lookup failed: %s', e)
            log_activity('Failed login', 'Login lookup failed due to service error', 'Authentication', 'Failed', record_id=form.email.data)
            flash('Sign-in is temporarily unavailable. Please try again later.', 'error')
            return redirect(url_for('auth.login'))

        if user is None or not user.check_password(form.password.data):
            log_activity('Failed login', 'Invalid email or password', 'Authentication', 'Failed', record_id=form.email.data)
            flash('That email and password do not match an account. Check both and try again.', 'error')
            return redirect(url_for('auth.login'))

        metadata = get_security_metadata(user)
        if not metadata.get('is_active', True):
            log_activity('Failed login', 'Inactive account attempted sign-in', 'Authentication', 'Failed', user=user)
            flash('This account has been deactivated. Contact an administrator.', 'error')
            return redirect(url_for('auth.login'))

        if not metadata.get('email_verified', False):
            flash('Verify your email address before accessing ShellSafe.', 'warning')
            log_activity('Failed login', 'Unverified account attempted sign-in', 'Authentication', 'Failed', user=user)
            return redirect(url_for('auth.login'))

        if temporary_password_expired(metadata):
            # Keep the temporary flag set so the expired password stays
            # unusable; only a password reset clears it.
            log_activity('Failed login', 'Expired temporary password attempted', 'Authentication', 'Failed', user=user)
            flash('Your temporary password has expired. Use Forgot Password to reset it.', 'error')
            return redirect(url_for('auth.login'))

        login_user(user, remember=form.remember_me.data)
        session['_user_cache'] = {'id': user.id, 'email': user.email, 'role': user.role,
                                   'email_verified': True,
                                   'temporary_password': bool(metadata.get('temporary_password', False)),
                                   'is_active': True}
        log_activity('Successful login', 'User signed in successfully', 'Authentication', 'Success', user=user)

        if metadata.get('temporary_password', False):
            return redirect(url_for('auth.change_password'))
        return redirect(url_for('main.admin_dashboard' if user.role == 'admin' else 'main.authority_dashboard'))

    return render_template('auth/login.html', title='Sign In', form=form)


@bp.route('/logout', methods=['GET', 'POST'])
@login_required
def logout():
    log_activity('Logout', 'User signed out', 'Authentication', 'Success', user=current_user)
    logout_user()
    session.pop('_user_cache', None)
    return redirect(url_for('main.index'))


@bp.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    form = ForgotPasswordForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        try:
            user = User.get_by_email(email)
            if user:
                metadata = get_security_metadata(user)
                if metadata.get('is_active', True):
                    token = _create_security_token(user, 'reset', int(current_app.config.get('PASSWORD_RESET_HOURS', 1)))
                    _send_link_email(user, 'reset', token)
                    log_activity('Password reset requested', 'Password reset link requested', 'Authentication', 'Success', user=user)
        except Exception as e:
            # The page stays generic so it never reveals which emails are
            # registered; the failure goes to the log and the audit trail.
            current_app.logger.warning('Password reset email failed: %s', e)
            log_activity('Password reset requested', f'Reset email could not be sent: {e}', 'Authentication', 'Failed', record_id=email)
        flash('If that email address is registered, a password reset link has been sent.', 'success')
        return redirect(url_for('auth.login'))
    return render_template('auth/forgot_password.html', title='Forgot password', form=form)


@bp.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    db = get_firestore_service()
    doc_ref = db.db.collection('security_tokens').document(token_digest(token))
    doc = doc_ref.get()
    form = ResetPasswordForm()

    if not doc.exists:
        return render_template('auth/token_error.html', title='Invalid link', message='This password reset link is invalid.'), 400
    token_data = doc.to_dict()
    if token_data.get('kind') != 'reset' or token_data.get('used'):
        return render_template('auth/token_error.html', title='Link unavailable', message='This password reset link has already been used.'), 400
    expires = parse_timestamp(token_data.get('expires_at'))
    if expires is None or expires <= utcnow():
        return render_template('auth/token_error.html', title='Link expired', message='This password reset link has expired.'), 400

    user = User.get_by_id(token_data.get('user_id'))
    if not user:
        return render_template('auth/token_error.html', title='Invalid link', message='This password reset link is invalid.'), 400

    if form.validate_on_submit():
        error = validate_password(form.password.data)
        if error:
            flash(error, 'error')
            return render_template('auth/reset_password.html', title='Reset password', form=form)
        metadata = get_security_metadata(user)
        password_history = list(metadata.get('password_history', []))
        if user.check_password(form.password.data) or any(check_password_hash(value, form.password.data) for value in password_history):
            flash('Use a password you have not used before.', 'error')
            return render_template('auth/reset_password.html', title='Reset password', form=form)
        previous_hash = user.password_hash
        password_history = ([previous_hash] + password_history)[:5]
        user.set_password(form.password.data)
        user.temporary_password = False
        user.save()
        db.db.collection('users').document(user.id).update({
            'password_history': password_history,
            'temporary_password': False,
            'temporary_password_expires_at': None,
            'password_changed_at': utcnow(),
        })
        doc_ref.update({'used': True, 'used_at': utcnow()})
        log_activity('Password reset completed', 'Password reset successfully completed', 'Authentication', 'Success', user=user)
        logout_user()
        session.pop('_user_cache', None)
        flash('Your password has been reset. Sign in with your new password.', 'success')
        return redirect(url_for('auth.login'))

    return render_template('auth/reset_password.html', title='Reset password', form=form)


@bp.route('/verify-email/<token>', methods=['GET'])
def verify_email(token):
    db = get_firestore_service()
    doc_ref = db.db.collection('security_tokens').document(token_digest(token))
    doc = doc_ref.get()
    if not doc.exists:
        return render_template('auth/token_error.html', title='Invalid link', message='This verification link is invalid.'), 400
    data = doc.to_dict()
    if data.get('kind') != 'verify' or data.get('used'):
        return render_template('auth/token_error.html', title='Link unavailable', message='This verification link has already been used.'), 400
    expires = parse_timestamp(data.get('expires_at'))
    if expires is None or expires <= utcnow():
        return render_template('auth/token_error.html', title='Link expired', message='This verification link has expired.'), 400

    user = User.get_by_id(data.get('user_id'))
    if not user:
        return render_template('auth/token_error.html', title='Invalid link', message='This verification link is invalid.'), 400
    db.db.collection('users').document(user.id).update({'email_verified': True, 'email_verified_at': utcnow()})
    doc_ref.update({'used': True, 'used_at': utcnow()})
    log_activity('Email verified', 'Registered email address verified', 'Account', 'Success', user=user)
    flash('Your email address has been verified. You can now sign in.', 'success')
    return redirect(url_for('auth.login'))


@bp.route('/change-password', methods=['GET', 'POST'])
@login_required
def change_password():
    metadata = get_security_metadata(current_user)
    if temporary_password_expired(metadata):
        logout_user()
        session.pop('_user_cache', None)
        flash('Your temporary password has expired. Use Forgot Password to reset it.', 'error')
        return redirect(url_for('auth.login'))
    form = ChangePasswordForm()
    if form.validate_on_submit():
        # current_user may come from the session cache, which holds no password
        # hash, so every check failed. Load the stored account instead.
        user = User.get_by_id(current_user.id) or current_user
        if not user.check_password(form.current_password.data):
            log_activity('Password change', 'Incorrect current password', 'Account', 'Failed', user=current_user)
            flash('The current password is incorrect.', 'error')
            return render_template('auth/change_password.html', title='Change password', form=form)
        error = validate_password(form.password.data)
        if error:
            flash(error, 'error')
            return render_template('auth/change_password.html', title='Change password', form=form)
        password_history = list(metadata.get('password_history', []))
        if user.check_password(form.password.data) or any(check_password_hash(value, form.password.data) for value in password_history):
            flash('Use a password you have not used before.', 'error')
            return render_template('auth/change_password.html', title='Change password', form=form)
        previous_hash = user.password_hash
        password_history = ([previous_hash] + password_history)[:5]
        user.set_password(form.password.data)
        user.temporary_password = False
        user.save()
        db = get_firestore_service()
        db.db.collection('users').document(current_user.id).update({
            'password_history': password_history,
            'temporary_password': False,
            'temporary_password_expires_at': None,
            'password_changed_at': utcnow(),
        })
        session['_user_cache'] = {'id': current_user.id, 'email': current_user.email,
                                   'role': current_user.role, 'email_verified': True,
                                   'temporary_password': False, 'is_active': True}
        log_activity('Password changed', 'Permanent password established', 'Account', 'Success', user=current_user)
        flash('Password changed successfully.', 'success')
        return redirect(url_for('main.admin_dashboard' if current_user.role == 'admin' else 'main.authority_dashboard'))

    return render_template('auth/change_password.html', title='Change password', form=form,
                           temporary_password=bool(metadata.get('temporary_password', False)))


@bp.route('/resend-verification', methods=['POST'])
@login_required
def resend_verification():
    metadata = get_security_metadata(current_user)
    if metadata.get('email_verified', False):
        flash('Your email is already verified.', 'info')
        return redirect(url_for('auth.profile'))
    token = _create_security_token(current_user, 'verify', int(current_app.config.get('EMAIL_VERIFICATION_HOURS', 24)))
    try:
        _send_link_email(current_user, 'verify', token)
        log_activity('Email verification requested', 'Verification email resent', 'Account', 'Success', user=current_user)
        flash('A new verification email has been sent.', 'success')
    except Exception as e:
        current_app.logger.warning('Verification email failed: %s', e)
        flash('Verification email could not be sent. Check mail configuration.', 'error')
    return redirect(url_for('auth.profile'))


@bp.route('/profile')
@login_required
def profile():
    metadata = get_security_metadata(current_user)
    return render_template('auth/profile.html', title='Account profile', metadata=metadata)

