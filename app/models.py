"""
Firestore Models Module
Defines data models for Firestore collections.
"""

import logging

from flask import session
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from app import login_manager
from app.firestore_service import get_firestore_service
from typing import Optional, Dict, Any
from datetime import datetime


class User(UserMixin):
    """
    User model for Firestore authentication.
    Implements Flask-Login UserMixin for session management.
    """
    
    def __init__(self, email: str, role: str = 'authority', user_id: str = None,
                 password_hash: str = None, email_verified: bool = False,
                 temporary_password: bool = False, is_active: bool = True):
        self.id = user_id
        self.email = email
        self.role = role
        self.password_hash = password_hash
        self.email_verified = email_verified
        self.temporary_password = temporary_password
        self.is_active = is_active

    # Flask-Login's UserMixin makes is_active a read-only property, so assigning
    # it above raised AttributeError and broke every sign-in. Back it with a
    # field so it can be both set and read by Flask-Login.
    @property
    def is_active(self) -> bool:
        return self._is_active

    @is_active.setter
    def is_active(self, value: bool) -> None:
        self._is_active = bool(value)

    def set_password(self, password: str) -> None:
        """Hash and set the password."""
        self.password_hash = generate_password_hash(password)
    
    def check_password(self, password: str) -> bool:
        """Verify the password against the hash."""
        if not self.password_hash:
            return False
        return check_password_hash(self.password_hash, password)
    
    def save(self) -> str:
        """
        Save user to Firestore.
        
        Returns:
            User document ID
        """
        db = get_firestore_service()
        if self.id:
            # Update existing user
            db.db.collection('users').document(self.id).update({
                'email_id': self.email,
                'password': self.password_hash,
                'role': self.role,
                'email_verified': self.email_verified,
                'temporary_password': self.temporary_password,
                'is_active': self.is_active,
                'updated_at': datetime.utcnow()
            })
            return self.id
        else:
            # Create new user
            doc_ref = db.db.collection('users').add({
                'email_id': self.email,
                'password': self.password_hash,
                'role': self.role,
                'email_verified': self.email_verified,
                'temporary_password': self.temporary_password,
                'is_active': self.is_active,
                'created_at': datetime.utcnow(),
                'updated_at': datetime.utcnow()
            })
            self.id = doc_ref[1].id
            return self.id
    
    def delete(self) -> None:
        """Delete user from Firestore."""
        if self.id:
            db = get_firestore_service()
            db.db.collection('users').document(self.id).delete()
    
    @staticmethod
    def get_by_email(email: str) -> Optional['User']:
        """
        Retrieve a user by email from Firestore.
        
        Args:
            email: User email address
            
        Returns:
            User instance or None if not found
        """
        db = get_firestore_service()
        user_data = db.get_user_by_email(email)
        
        if user_data:
            return User(
                email=user_data['email_id'],
                role=user_data.get('role', 'authority'),
                user_id=user_data['id'],
                password_hash=user_data.get('password'),
                email_verified=bool(user_data.get('email_verified', False)),
                temporary_password=bool(user_data.get('temporary_password', False)),
                is_active=bool(user_data.get('is_active', True))
            )
        return None
    
    @staticmethod
    def get_by_id(user_id: str) -> Optional['User']:
        """
        Retrieve a user by ID from Firestore.
        
        Args:
            user_id: User document ID
            
        Returns:
            User instance or None if not found
        """
        db = get_firestore_service()
        user_doc = db.db.collection('users').document(user_id).get()
        
        if user_doc.exists:
            user_data = user_doc.to_dict()
            return User(
                email=user_data['email_id'],
                role=user_data.get('role', 'authority'),
                user_id=user_id,
                password_hash=user_data.get('password'),
                email_verified=bool(user_data.get('email_verified', False)),
                temporary_password=bool(user_data.get('temporary_password', False)),
                is_active=bool(user_data.get('is_active', True))
            )
        return None


@login_manager.user_loader
def load_user(user_id: str) -> Optional[User]:
    """Load user by ID for Flask-Login session management.

    Runs on every request that carries a session cookie, so a Firestore outage
    or quota error must not 500 the whole site. The visitor is treated as
    anonymous for this request; the session is kept and recovers on its own.
    """
    # The live view polls every 5 s, so a Firestore read here would cost
    # ~17K reads a day per open tab. The signed session cookie keeps the
    # user's email and role after the first lookup instead.
    cached = session.get('_user_cache')
    if isinstance(cached, dict) and cached.get('id') == user_id:
        return User(
            email=cached.get('email'),
            role=cached.get('role', 'authority'),
            user_id=user_id,
            email_verified=bool(cached.get('email_verified', False)),
            temporary_password=bool(cached.get('temporary_password', False)),
            is_active=bool(cached.get('is_active', True))
        )
    try:
        user = User.get_by_id(user_id)
        if user is not None:
            session['_user_cache'] = {
                'id': user.id,
                'email': user.email,
                'role': user.role,
                'email_verified': user.email_verified,
                'temporary_password': user.temporary_password,
                'is_active': user.is_active
            }
        return user
    except Exception as e:
        logging.getLogger(__name__).warning('Could not load user from Firestore: %s', e)
        return None


class SensorData:
    """Sensor reading data model for Firestore (aligned with shellsafev2.ino)."""
    
    def __init__(self, temperature: float = None, ph: float = None, turbidity: float = None,
                 orp: float = None, ec: float = None, salinity: float = None,
                 dissolved_oxygen: float = None, ammonia: float = None,
                 reading_id: str = None, timestamp: datetime = None):
        self.id = reading_id
        self.temperature = temperature
        self.ph = ph
        self.turbidity = turbidity
        self.orp = orp
        self.ec = ec
        self.salinity = salinity
        self.dissolved_oxygen = dissolved_oxygen
        self.ammonia = ammonia
        self.timestamp = timestamp or datetime.utcnow()
    
    def save(self) -> str:
        """Save sensor reading to Firestore."""
        db = get_firestore_service()
        payload = {
            'temperature': self.temperature,
            'ph': self.ph,
            'turbidity': self.turbidity,
            'orp': self.orp,
            'ec': self.ec,
            'salinity': self.salinity,
            'dissolved_oxygen': self.dissolved_oxygen,
            'ammonia': self.ammonia,
            'timestamp': self.timestamp,
        }
        if self.id:
            db.db.collection('sensor_readings').document(self.id).update(payload)
            return self.id
        else:
            doc_ref = db.db.collection('sensor_readings').add(payload)
            self.id = doc_ref[1].id
            return self.id


class Alert:
    """Alert model for Firestore."""
    
    def __init__(self, alert_type: str, risk_level: str, message: str, 
                 alert_id: str = None, is_acknowledged: bool = False, 
                 is_deleted: bool = False, timestamp: datetime = None):
        self.alert_id = alert_id
        self.alert_type = alert_type
        self.risk_level = risk_level
        self.alert_message = message
        self.is_acknowledged = is_acknowledged
        self.is_deleted = is_deleted
        self.alert_timestamp = timestamp or datetime.utcnow()
    
    def save(self) -> str:
        """Save alert to Firestore."""
        db = get_firestore_service()
        if self.alert_id:
            db.db.collection('alerts').document(self.alert_id).update({
                'alert_type': self.alert_type,
                'risk_level': self.risk_level,
                'alert_message': self.alert_message,
                'is_acknowledged': self.is_acknowledged,
                'is_deleted': self.is_deleted,
                'alert_timestamp': self.alert_timestamp
            })
            return self.alert_id
        else:
            doc_ref = db.db.collection('alerts').add({
                'alert_type': self.alert_type,
                'risk_level': self.risk_level,
                'alert_message': self.alert_message,
                'is_acknowledged': self.is_acknowledged,
                'is_deleted': self.is_deleted,
                'alert_timestamp': self.alert_timestamp
            })
            self.alert_id = doc_ref[1].id
            return self.alert_id
    
    def delete(self, permanent: bool = False) -> None:
        """Soft delete (move to deleted_alerts) or permanently delete an alert."""
        db = get_firestore_service()
        if not self.alert_id:
            return
        
        if permanent:
            db.db.collection('alerts').document(self.alert_id).delete()
        else:
            db.db.collection('alerts').document(self.alert_id).update({
                'is_deleted': True,
                'deleted_at': datetime.utcnow()
            })
    
    def restore(self) -> None:
        """Restore a soft-deleted alert."""
        db = get_firestore_service()
        if self.alert_id:
            db.db.collection('alerts').document(self.alert_id).update({
                'is_deleted': False,
                'deleted_at': None
            })


class Report:
    """Report model for Firestore."""
    
    def __init__(self, report_name: str, report_type: str, report_id: str = None,
                 file_path: str = None, file_size: str = '2.4 MB', 
                 generated_by: str = 'System Auto', status: str = 'active', 
                 generated_date: datetime = None):
        self.report_id = report_id
        self.report_name = report_name
        self.report_type = report_type
        self.generated_date = generated_date or datetime.utcnow()
        self.file_size = file_size
        self.file_path = file_path
        self.generated_by = generated_by
        self.status = status
    
    def save(self) -> str:
        """Save report to Firestore."""
        db = get_firestore_service()
        if self.report_id:
            db.db.collection('reports').document(self.report_id).update({
                'report_name': self.report_name,
                'report_type': self.report_type,
                'generated_date': self.generated_date,
                'file_size': self.file_size,
                'file_path': self.file_path,
                'generated_by': self.generated_by,
                'status': self.status
            })
            return self.report_id
        else:
            doc_ref = db.db.collection('reports').add({
                'report_name': self.report_name,
                'report_type': self.report_type,
                'generated_date': self.generated_date,
                'file_size': self.file_size,
                'file_path': self.file_path,
                'generated_by': self.generated_by,
                'status': self.status
            })
            self.report_id = doc_ref[1].id
            return self.report_id
    
    def delete(self, permanent: bool = False, deleted_by: str = None) -> None:
        """Soft delete or permanently delete a report."""
        db = get_firestore_service()
        if not self.report_id:
            return
        
        if permanent:
            db.db.collection('reports').document(self.report_id).delete()
        else:
            db.db.collection('reports').document(self.report_id).update({
                'status': 'deleted',
                'deleted_date': datetime.utcnow(),
                'deleted_by': deleted_by or 'System Admin'
            })
    
    def restore(self) -> None:
        """Restore a deleted report."""
        db = get_firestore_service()
        if self.report_id:
            db.db.collection('reports').document(self.report_id).update({
                'status': 'active'
            })


class Device:
    """Device model for Firestore."""
    
    def __init__(self, device_name: str, imei_number: str, device_id: str = None,
                 battery_level: int = 100, last_heartbeat: datetime = None,
                 is_connected: bool = True, location_description: str = ''):
        self.device_id = device_id
        self.device_name = device_name
        self.imei_number = imei_number
        self.battery_level = battery_level
        self.last_heartbeat = last_heartbeat or datetime.utcnow()
        self.is_connected = is_connected
        self.location_description = location_description
    
    def save(self) -> str:
        """Save device to Firestore."""
        db = get_firestore_service()
        if self.device_id:
            db.db.collection('devices').document(self.device_id).update({
                'device_name': self.device_name,
                'imei_number': self.imei_number,
                'battery_level': self.battery_level,
                'last_heartbeat': self.last_heartbeat,
                'is_connected': self.is_connected,
                'location_description': self.location_description
            })
            return self.device_id
        else:
            doc_ref = db.db.collection('devices').add({
                'device_name': self.device_name,
                'imei_number': self.imei_number,
                'battery_level': self.battery_level,
                'last_heartbeat': self.last_heartbeat,
                'is_connected': self.is_connected,
                'location_description': self.location_description
            })
            self.device_id = doc_ref[1].id
            return self.device_id

