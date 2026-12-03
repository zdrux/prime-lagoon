from fastapi import APIRouter, Depends, Request, Form, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlmodel import Session, select
from app.database import get_session
from app.models import User, AppConfig
from app.services.auth import authenticate_ldap, authenticate_ldap_with_profile
from app.dependencies import (
    get_login_session_timeout_seconds,
    is_ldap_enabled,
    serializer,
    timed_serializer,
)
import os

router = APIRouter(tags=["auth"])
templates = Jinja2Templates(directory="app/templates")
SESSION_COOKIE_MAX_AGE_SECONDS = 30 * 24 * 60 * 60

@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, session: Session = Depends(get_session)):
    if not is_ldap_enabled(session):
        return RedirectResponse(url="/")
    return templates.TemplateResponse(request, "login.html")

@router.post("/login")
def login(
    response: Response,
    username: str = Form(...),
    password: str = Form(...),
    session: Session = Depends(get_session)
):
    username = username.lower().strip()
    if not is_ldap_enabled(session):
        return RedirectResponse(url="/", status_code=303)
        
    authenticated, display_name = authenticate_ldap_with_profile(username, password, session)
    if authenticated:
        # Successful login
        db_user = session.exec(select(User).where(User.username == username)).first()
        if not db_user:
            # First user to login should be made admin
            has_admins = session.exec(select(User).where(User.is_admin == True)).first()
            db_user = User(username=username, display_name=display_name, is_admin=not bool(has_admins))
            session.add(db_user)
            session.commit()
            session.refresh(db_user)
        elif display_name and db_user.display_name != display_name:
            db_user.display_name = display_name
            session.add(db_user)
            session.commit()
            
        # Auto-seed ephemeral RAM-only LDAP Tools session for Primary domain (never stored in cookie/DB)
        try:
            from app.services.ldap_tools import seed_primary_ldap_session
            seed_primary_ldap_session(username, username, password, session)
        except Exception:
            pass

        max_age = get_login_session_timeout_seconds(session)
        token = timed_serializer.dumps(username)
        response = RedirectResponse(url="/", status_code=303)
        response.set_cookie(
            key="session_id",
            value=token,
            max_age=max_age,
            httponly=True,
        )
        return response
    else:
        return RedirectResponse(url="/login?error=invalid", status_code=303)

@router.get("/logout")
def logout(request: Request):
    token = request.cookies.get("session_id")
    if token:
        username = None
        try:
            username = timed_serializer.loads(token)
        except Exception:
            try:
                username = serializer.loads(token)
            except Exception:
                username = None
        if username:
            try:
                from app.services.ldap_tools import disconnect_ldap_session
                disconnect_ldap_session(str(username))
            except Exception:
                pass
    response = RedirectResponse(url="/login")
    response.delete_cookie("session_id")
    return response
