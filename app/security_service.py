import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.firestore_service import get_firestore_service


def utcnow():
    return datetime.utcnow()


def secure_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def generate_temporary_password(length: int = 16) -> str:
    """Random password that always satisfies validate_password().

    A plain random draw occasionally lacks a digit or an uppercase letter,
    which made account creation fail at random.
    """
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%'
    while True:
        password = ''.join(secrets.choice(alphabet) for _ in range(length))
        if (re.search(r'[a-z]', password) and re.search(r'[A-Z]', password)
                and re.search(r'[0-9]', password)):
            return password


def validate_password(password: str) -> Optional[str]:
    if len(password) < 12:
        return 'Password must be at least 12 characters long.'
    if not re.search(r'[a-z]', password):
        return 'Password must include a lowercase letter.'
    if not re.search(r'[A-Z]', password):
        return 'Password must include an uppercase letter.'
    if not re.search(r'[0-9]', password):
        return 'Password must include a number.'
    return None


def _naive_utc(dt: datetime) -> datetime:
    """UTC without tzinfo, matching utcnow(). Firestore returns aware
    datetimes; comparing those with naive ones raises TypeError."""
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def parse_timestamp(value):
    """Any stored timestamp -> naive UTC datetime (or None)."""
    if isinstance(value, datetime):
        return _naive_utc(value)
    if isinstance(value, str):
        try:
            return _naive_utc(datetime.fromisoformat(value.replace('Z', '+00:00')))
        except (TypeError, ValueError):
            return None
    if hasattr(value, 'timestamp'):
        try:
            dt = value.timestamp()
            return _naive_utc(dt) if isinstance(dt, datetime) else datetime.utcfromtimestamp(dt)
        except Exception:
            return None
    return None


def log_activity(action: str, description: str, module: str = 'Account',
                 status: str = 'Success', user=None, record_id: str = None) -> str:
    db = get_firestore_service()
    data = {
        'user_id': getattr(user, 'id', None) or 'system',
        'user_name': getattr(user, 'email', None) or 'System',
        'user_role': getattr(user, 'role', None) or 'system',
        'action': action,
        'description': description,
        'module': module,
        'record_id': record_id,
        'status': status,
        'timestamp': utcnow(),
    }
    ref = db.db.collection('activity_logs').document()
    ref.set(data)
    try:
        # Audit events that someone should know about also raise an in-app
        # notification (admins and/or the affected user).
        from app.notification_service import notify_activity
        notify_activity(action, description, status, user, record_id, ref.id)
    except Exception:
        pass
    return ref.id


def temporary_password_expired(metadata) -> bool:
    """True when the account still holds an administrator-issued temporary
    password whose validity window has passed.

    The flag is deliberately left set: clearing it would turn the expired
    temporary password into a normal, permanent one. Only a completed
    Forgot Password reset (or a new temporary password) clears it.
    """
    if not metadata.get('temporary_password', False):
        return False
    expires = parse_timestamp(metadata.get('temporary_password_expires_at'))
    return expires is None or expires <= utcnow()


def is_active(user) -> bool:
    if not getattr(user, 'id', None):
        return True
    db = get_firestore_service()
    doc = db.db.collection('users').document(user.id).get()
    if not doc.exists:
        return False
    return bool(doc.to_dict().get('is_active', True))


def get_security_metadata(user):
    if not getattr(user, 'id', None):
        return {}
    db = get_firestore_service()
    doc = db.db.collection('users').document(user.id).get()
    return doc.to_dict() if doc.exists else {}
