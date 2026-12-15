"""In-app notifications: per-role and per-user, read/unread per user.

Sources
  * sensor alerts (firestore_service.create_alert)
  * activity-log events (security_service.log_activity -> notify_activity)

Delivery
  * /api/sensor-stream pushes an `event: notifications` frame when the feed
    changes (local / always-on hosting).
  * /api/notifications is polled by notifications.js where SSE is unavailable
    (Vercel).

Quota
  Firestore's Spark plan allows 50K reads a day. Every write bumps one
  counter document (meta/notifications). Readers check that counter (one
  read, cached briefly per process) and re-read the newest notifications
  only when it has changed, so idle polling costs ~1 read per process per
  few seconds rather than a full list per client.
"""
import logging
import threading
import time
from datetime import datetime
from typing import Dict, Iterable, List, Optional

from google.cloud import firestore as gcf

from app.firestore_service import get_firestore_service

_log = logging.getLogger(__name__)

COLLECTION = 'notifications'
META_DOC = ('meta', 'notifications')
FEED_LIMIT = 60          # newest notifications considered for any user
ITEMS_PER_USER = 20      # shown in the bell panel
_VERSION_TTL = 3.0       # seconds a process trusts its cached counter

_lock = threading.Lock()
_version_cache: Dict = {'value': None, 'expires': 0.0}
_docs_cache: Dict = {'version': None, 'docs': []}


# ---------- version counter ----------

def _meta_ref():
    db = get_firestore_service().db
    return db.collection(META_DOC[0]).document(META_DOC[1])


def _bump_version() -> None:
    try:
        _meta_ref().set({'version': gcf.Increment(1), 'updated_at': datetime.utcnow()}, merge=True)
    except Exception as exc:
        _log.warning('Bumping notification version failed: %s', exc)
    with _lock:
        _version_cache['expires'] = 0.0


def current_version() -> int:
    now = time.time()
    with _lock:
        if _version_cache['value'] is not None and now < _version_cache['expires']:
            return int(_version_cache['value'])
    try:
        snap = _meta_ref().get()
        value = int((snap.to_dict() or {}).get('version', 0)) if snap.exists else 0
    except Exception as exc:
        _log.warning('Reading notification version failed: %s', exc)
        value = int(_version_cache['value'] or 0)
    with _lock:
        changed = _version_cache['value'] is not None and value != _version_cache['value']
        _version_cache['value'] = value
        _version_cache['expires'] = now + _VERSION_TTL
    if changed:
        # Another process (or the Vercel cron) wrote something: let the alert
        # badge recount too instead of waiting out its own cache.
        try:
            from app.firestore_service import _invalidate_alert_caches
            _invalidate_alert_caches()
        except Exception:
            pass
    return value


def _latest_docs(version: int) -> List[Dict]:
    with _lock:
        if _docs_cache['version'] == version:
            return [dict(d) for d in _docs_cache['docs']]
    try:
        db = get_firestore_service().db
        query = (db.collection(COLLECTION)
                 .order_by('created_at', direction=gcf.Query.DESCENDING)
                 .limit(FEED_LIMIT))
        docs = [{'id': d.id, **(d.to_dict() or {})} for d in query.stream()]
    except Exception as exc:
        _log.warning('Reading notifications failed: %s', exc)
        with _lock:
            return [dict(d) for d in _docs_cache['docs']]
    with _lock:
        _docs_cache['version'] = version
        _docs_cache['docs'] = docs
    return [dict(d) for d in docs]


# ---------- writing ----------

def create_notification(audiences: Iterable[str], title: str, message: str,
                        category: str = 'system', level: str = 'info',
                        link: Optional[str] = None, source: str = 'system',
                        ref_id: Optional[str] = None) -> Optional[str]:
    """Store one notification for every audience given.

    audiences: 'admin', 'authority', 'all' or 'user:<user_id>'.
    link: an endpoint key understood by _resolve_link ('alerts', 'activity_logs',
    'profile', 'accounts') or None.
    """
    audiences = sorted({a for a in audiences if a})
    if not audiences:
        return None
    data = {
        'audiences': audiences,
        'title': title,
        'message': message,
        'category': category,
        'level': level,
        'link': link,
        'source': source,
        'ref_id': ref_id,
        'read_by': [],
        'created_at': datetime.utcnow(),
    }
    try:
        _, ref = get_firestore_service().db.collection(COLLECTION).add(data)
    except Exception as exc:
        _log.warning('Creating notification failed: %s', exc)
        return None
    _bump_version()
    return ref.id


def set_read(notification_id: str, user_id: str, read: bool) -> bool:
    try:
        ref = get_firestore_service().db.collection(COLLECTION).document(notification_id)
        ref.update({'read_by': gcf.ArrayUnion([user_id]) if read else gcf.ArrayRemove([user_id])})
    except Exception as exc:
        _log.warning('Updating notification %s failed: %s', notification_id, exc)
        return False
    _bump_version()
    return True


def mark_all_read(user_id: str, role: str) -> int:
    unread = [d for d in _visible(_latest_docs(current_version()), user_id, role)
              if user_id not in (d.get('read_by') or [])]
    if not unread:
        return 0
    db = get_firestore_service().db
    batch = db.batch()
    for d in unread:
        batch.update(db.collection(COLLECTION).document(d['id']), {'read_by': gcf.ArrayUnion([user_id])})
    try:
        batch.commit()
    except Exception as exc:
        _log.warning('Marking notifications read failed: %s', exc)
        return 0
    _bump_version()
    return len(unread)


# ---------- reading ----------

def _audiences_for(user_id: str, role: str) -> set:
    return {'all', role, f'user:{user_id}'}


def _visible(docs: List[Dict], user_id: str, role: str) -> List[Dict]:
    mine = _audiences_for(user_id, role)
    return [d for d in docs if mine.intersection(d.get('audiences') or [])]


def _iso(value) -> Optional[str]:
    if value is None:
        return None
    if hasattr(value, 'isoformat'):
        text = value.isoformat()
        # Firestore returns aware UTC datetimes; naive ones are UTC too.
        return text if ('+' in text[10:] or text.endswith('Z')) else text + 'Z'
    return str(value)


def _resolve_link(key: Optional[str], role: str) -> Optional[str]:
    from flask import url_for
    if not key:
        return None
    try:
        if key == 'alerts':
            return url_for('main.alerts' if role == 'admin' else 'main.authority_alerts')
        if key == 'activity_logs' and role == 'admin':
            return url_for('main.activity_logs')
        if key == 'accounts' and role == 'admin':
            return url_for('main.admin_accounts')
        if key == 'profile':
            return url_for('auth.profile')
    except Exception:
        return None
    return None


def get_feed(user_id: str, role: str) -> Dict:
    """Everything the bell, badges and toasts need for one user."""
    version = current_version()
    docs = _visible(_latest_docs(version), user_id, role)
    items = []
    for d in docs[:ITEMS_PER_USER]:
        items.append({
            'id': d['id'],
            'title': d.get('title') or 'Notification',
            'message': d.get('message') or '',
            'category': d.get('category') or 'system',
            'level': d.get('level') or 'info',
            'link': _resolve_link(d.get('link'), role),
            'created_at': _iso(d.get('created_at')),
            'read': user_id in (d.get('read_by') or []),
        })
    unread = sum(1 for d in docs if user_id not in (d.get('read_by') or []))
    try:
        alert_unread = get_firestore_service().get_unread_alert_count()
    except Exception:
        alert_unread = 0
    return {'version': version, 'unread': unread, 'alert_unread': alert_unread, 'items': items}


# ---------- sources ----------

_ALERT_AUDIENCE = {'RISK': ['all']}   # authority staff see bloom-risk alerts only
_ALERT_LEVEL = {'Critical': 'high', 'High': 'high', 'Warning': 'warning', 'Moderate': 'warning'}
_ALERT_TITLE = {'RISK': 'Bloom-risk alert', 'BATTERY': 'Battery low',
                'DEVICE_OFFLINE': 'Device offline', 'DISCONNECTION': 'Probe disconnected'}


def notify_alert(alert_id: str, alert_type: str, risk_level: str, message: str) -> None:
    create_notification(
        _ALERT_AUDIENCE.get(alert_type, ['admin']),
        _ALERT_TITLE.get(alert_type, 'System alert'),
        message,
        category='alert',
        level=_ALERT_LEVEL.get(risk_level, 'info'),
        link='alerts',
        source='alert',
        ref_id=alert_id,
    )


def notify_activity(action: str, description: str, status: str, user, record_id: Optional[str],
                    log_id: Optional[str]) -> None:
    """Turn audit-log events that someone should know about into notifications."""
    actor = getattr(user, 'email', None) or 'System'
    actor_id = getattr(user, 'id', None)
    target = f'user:{record_id}' if record_id and not str(record_id).count('@') else None
    notes = []  # (audiences, title, message, category, level, link)

    if action == 'Account created':
        notes.append((['admin'], 'New account created', f'{description} by {actor}.', 'account', 'info', 'accounts'))
    elif action in ('Account deactivated', 'Account reactivated'):
        notes.append((['admin'], action, f'{description} by {actor}.', 'account', 'warning', 'accounts'))
        if target and action == 'Account reactivated':
            notes.append(([target], 'Your account was reactivated', 'An administrator reactivated your ShellSafe account.', 'account', 'ok', 'profile'))
    elif action == 'Password reset by administrator':
        notes.append((['admin'], 'Temporary password issued', f'{description} by {actor}.', 'security', 'info', 'accounts'))
    elif action == 'Account email failed':
        notes.append((['admin'], 'Email could not be sent', description, 'system', 'warning', 'activity_logs'))
    elif action in ('Password changed', 'Password reset completed') and actor_id:
        notes.append(([f'user:{actor_id}'], 'Your password was changed',
                       'Your ShellSafe password was just changed. If this was not you, contact an administrator.',
                       'security', 'info', 'profile'))
    elif action == 'Email verified':
        notes.append((['admin'], 'Email verified', f'{actor} verified their email address.', 'account', 'ok', 'accounts'))
    elif action == 'Failed login' and actor_id and status == 'Failed':
        notes.append((['admin'], 'Blocked sign-in', f'{actor}: {description}.', 'security', 'warning', 'activity_logs'))
        notes.append(([f'user:{actor_id}'], 'Sign-in attempt blocked', f'{description}.', 'security', 'warning', 'profile'))
    elif action == 'Activity logs exported':
        notes.append((['admin'], 'Audit log exported', f'{actor} exported the activity logs.', 'security', 'info', 'activity_logs'))

    for audiences, title, message, category, level, link in notes:
        create_notification(audiences, title, message, category=category, level=level,
                            link=link, source='activity', ref_id=log_id)
