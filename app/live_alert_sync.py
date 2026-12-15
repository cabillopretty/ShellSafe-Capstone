"""
Create in-app Firestore alerts from live sensor risk state.
Only high-risk parameter alerts — not disconnection spam (shown on Devices).

Callers
  * the local background sampler (app/__init__.py), every few seconds
  * /api/sensor-data polls on Vercel, where there is no background worker
  * /api/cron/check-alerts, the scheduled check for when nobody is watching

Cooldowns live in Firestore (meta/alert_cooldowns) and are claimed in a
transaction, so separate processes or serverless instances never raise the
same alert twice within the cooldown.
"""

import logging
import time
from typing import Dict, Optional

from app.firestore_service import get_firestore_service

_log = logging.getLogger(__name__)

_ALERT_COOLDOWN_SECONDS = 600
_BATTERY_COOLDOWN_SECONDS = 6 * 3600
BATTERY_LOW_PCT = 20
_COOLDOWN_DOC = ('meta', 'alert_cooldowns')
_last_sent: Dict[str, float] = {}   # per-process fast path; Firestore is authoritative
_last_sync_attempt = 0.0
_MIN_SYNC_GAP = 15.0  # never hit Firestore more often than this


def _claim_firestore(key: str, cooldown: float, now: float) -> bool:
    """Atomically record `key` as sent unless another process did so recently."""
    from google.cloud import firestore as gcf

    db = get_firestore_service().db
    ref = db.collection(_COOLDOWN_DOC[0]).document(_COOLDOWN_DOC[1])

    @gcf.transactional
    def claim(transaction):
        snap = ref.get(transaction=transaction)
        last = float((snap.to_dict() or {}).get(key, 0)) if snap.exists else 0.0
        if now - last < cooldown:
            return False
        transaction.set(ref, {key: now}, merge=True)
        return True

    return claim(db.transaction())


def _should_send(key: str, cooldown: float = _ALERT_COOLDOWN_SECONDS) -> bool:
    now = time.time()
    if now - _last_sent.get(key, 0) < cooldown:
        return False
    try:
        if not _claim_firestore(key, cooldown, now):
            _last_sent[key] = now  # someone else sent it; skip locally too
            return False
    except Exception as exc:
        # Firestore unreachable: fall back to this process's own memory.
        _log.warning('Alert cooldown check failed (%s); using local cooldown', exc)
    _last_sent[key] = now
    return True


def _release(key: str) -> None:
    """Undo a claim when the alert could not actually be written."""
    _last_sent.pop(key, None)
    try:
        from google.cloud import firestore as gcf
        db = get_firestore_service().db
        db.collection(_COOLDOWN_DOC[0]).document(_COOLDOWN_DOC[1]).update({key: gcf.DELETE_FIELD})
    except Exception:
        pass


def sync_device_alerts(sensor_data: Optional[Dict]) -> int:
    """Raise a Battery alert when the node runs low (at most every 6 h)."""
    if not sensor_data or not sensor_data.get('is_online'):
        return 0
    pct = sensor_data.get('battery_pct')
    if pct is None or pct >= BATTERY_LOW_PCT:
        return 0
    if not _should_send('battery_low', _BATTERY_COOLDOWN_SECONDS):
        return 0
    try:
        volts = sensor_data.get('battery_v')
        get_firestore_service().create_alert(
            'BATTERY',
            'Warning',
            f"Battery low: {pct:.0f}%" + (f" ({volts:.2f} V)" if volts else '')
            + '. Recharge or replace the battery to keep the node online.',
        )
        return 1
    except Exception:
        # Allow a retry on the next sample if Firestore was unreachable.
        _release('battery_low')
        return 0


def sync_live_alerts(sensor_data: Optional[Dict], risk_assessment: Optional[Dict],
                     force: bool = False) -> int:
    global _last_sync_attempt

    if not sensor_data or not risk_assessment:
        return 0

    now = time.time()
    if not force and now - _last_sync_attempt < _MIN_SYNC_GAP:
        return 0
    _last_sync_attempt = now

    # Only create alerts for high-risk connected sensors.
    high = [
        p for p in (risk_assessment.get('triggered') or [])
        if p.get('level') == 'high'
    ]
    if not high:
        return 0

    try:
        db = get_firestore_service()
    except Exception:
        return 0

    created = 0
    for param in high:
        key = f"risk_{param.get('key')}"
        if not _should_send(key):
            continue
        display = param.get('display') or param.get('value')
        try:
            db.create_alert(
                'RISK',
                'Critical',
                f"{param.get('name')} alert: {display}. Exceeded configured alert threshold.",
            )
            created += 1
        except Exception:
            _release(key)
    return created


def run_alert_check(sensor_data: Optional[Dict], force: bool = False) -> int:
    """Assess one reading and raise any due alerts. Returns alerts created."""
    if not sensor_data or not sensor_data.get('is_online'):
        return 0
    from app.risk_service import assess_bloom_risk
    created = sync_live_alerts(sensor_data, assess_bloom_risk(sensor_data), force=force)
    created += sync_device_alerts(sensor_data)
    return created
