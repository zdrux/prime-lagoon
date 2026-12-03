from fastapi import Request, HTTPException, Depends
from itsdangerous import BadSignature, SignatureExpired, URLSafeSerializer, URLSafeTimedSerializer
from app.database import get_session
from sqlmodel import Session, select
from app.models import User, AppConfig
from typing import Optional

SECRET_KEY = "antigravity-secret-key" # In production, this should be an env var
serializer = URLSafeSerializer(SECRET_KEY, salt="auth-session")
timed_serializer = URLSafeTimedSerializer(SECRET_KEY, salt="auth-session")

DEFAULT_LOGIN_SESSION_TIMEOUT_HOURS = 720  # 30 days
MIN_LOGIN_SESSION_TIMEOUT_HOURS = 1
MAX_LOGIN_SESSION_TIMEOUT_HOURS = 720  # 30 days


def get_login_session_timeout_hours(session: Session) -> int:
    cfg = session.exec(select(AppConfig).where(AppConfig.key == "LOGIN_SESSION_TIMEOUT_HOURS")).first()
    try:
        hours = int(cfg.value) if cfg and cfg.value else DEFAULT_LOGIN_SESSION_TIMEOUT_HOURS
    except (ValueError, TypeError):
        hours = DEFAULT_LOGIN_SESSION_TIMEOUT_HOURS
    return max(MIN_LOGIN_SESSION_TIMEOUT_HOURS, min(MAX_LOGIN_SESSION_TIMEOUT_HOURS, hours))


def get_login_session_timeout_seconds(session: Session) -> int:
    return get_login_session_timeout_hours(session) * 3600


def is_ldap_enabled(session: Session) -> bool:
    enabled = session.exec(select(AppConfig).where(AppConfig.key == "LDAP_ENABLED")).first()
    return bool(enabled and enabled.value == "True")

def get_current_user_optional(request: Request, session: Session = Depends(get_session)) -> Optional[User]:
    # If LDAP is not configured, everyone is an admin
    if not is_ldap_enabled(session):
        return User(username="anonymous", role="admin")
        
    session_id = request.cookies.get("session_id")
    if not session_id:
        return None

    max_age = get_login_session_timeout_seconds(session)
    username = None
    try:
        username = timed_serializer.loads(session_id, max_age=max_age)
    except SignatureExpired:
        return None
    except BadSignature:
        # Backward compatibility for pre-existing untimed session cookies
        try:
            username = serializer.loads(session_id)
        except Exception:
            return None
    except Exception:
        return None

    if not username:
        return None
    user = session.exec(select(User).where(User.username == str(username).lower().strip())).first()
    return user

def get_current_user(request: Request, user: Optional[User] = Depends(get_current_user_optional)) -> User:
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user

def admin_required(user: User = Depends(get_current_user)):
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin permissions required")
    return user
    
def operator_allowed(user: User = Depends(get_current_user)):
    if not user.is_operator:
        raise HTTPException(status_code=403, detail="Operator or Admin permissions required")
    return user
