from fastapi import APIRouter, Depends, Request, Form
from datetime import datetime
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlmodel import Session, select
from app.database import get_session
from app.models import User, AppConfig
from app.dependencies import admin_required, get_current_user_optional
from typing import Optional, List, Any
from pydantic import BaseModel
from typing import Optional, List, Any
import json
from app.models import Cluster, AppConfig, LicenseRule
from app.services.ocp import fetch_resources
from app.services.license import calculate_licenses
from app.services.page_access import (
    PAGE_DEFINITIONS,
    ROLE_LABELS,
    get_page_access_config,
    get_page_edit_access_config,
    set_page_access_config,
    set_page_edit_access_config,
    template_page_access,
)

router = APIRouter(prefix="/settings", tags=["settings"])
templates = Jinja2Templates(directory="app/templates")

class UserUpdate(BaseModel):
    is_admin: bool
    
class UserRoleUpdate(BaseModel):
    role: str # admin, operator, user

class PageAccessUpdate(BaseModel):
    access: dict[str, str]
    edit_access: Optional[dict[str, str]] = None

class LDAPConfig(BaseModel):
    host: str
    port: int
    use_ssl: bool
    auth_type: str = "SIMPLE" # SIMPLE or NTLM
    domain_prefix: Optional[str] = None
    search_base: Optional[str] = None
    search_timeout: Optional[int] = 30
    login_session_timeout_hours: Optional[int] = 720
    ldap_tools_timeout_hours: Optional[int] = 8

class LDAPTestRequest(LDAPConfig):
    test_username: str
    test_password: str

@router.get("", response_class=HTMLResponse)
def settings_redirect():
    return RedirectResponse(url="/settings/users")

@router.get("/users", response_class=HTMLResponse)
def user_management_page(
    request: Request, 
    tab: str = "users",
    session: Session = Depends(get_session),
    user: User = Depends(admin_required)
):
    users = session.exec(select(User)).all()
    clusters = session.exec(select(Cluster)).all()
    
    # Group clusters by Datacenter for the sidebar
    clusters_by_dc = {}
    for c in clusters:
        dc = c.datacenter or "Uncategorized"
        if dc not in clusters_by_dc:
            clusters_by_dc[dc] = []
        clusters_by_dc[dc].append(c)
        
    return templates.TemplateResponse(request, "settings_users.html", {
        "request": request,
        "users": users,
        "user": user,
        "page": "settings_users",
        "active_tab": tab,
        "page_definitions": PAGE_DEFINITIONS,
        "page_access_config": get_page_access_config(session),
        "page_edit_access_config": get_page_edit_access_config(session),
        "role_labels": ROLE_LABELS,
        "page_access": template_page_access(user, session),
        "clusters_by_dc": clusters_by_dc
    })

@router.get("/ldap", response_class=HTMLResponse)
def ldap_settings_page(
    request: Request, 
    session: Session = Depends(get_session),
    user: User = Depends(admin_required)
):
    config = session.exec(select(AppConfig)).all()
    cfg_dict = {c.key: c.value for c in config}
    
    clusters = session.exec(select(Cluster)).all()
    # Group clusters by Datacenter for the sidebar
    clusters_by_dc = {}
    for c in clusters:
        dc = c.datacenter or "Uncategorized"
        if dc not in clusters_by_dc:
            clusters_by_dc[dc] = []
        clusters_by_dc[dc].append(c)
    
    return templates.TemplateResponse(request, "settings_ldap.html", {
        "request": request,
        "ldap_host": cfg_dict.get("LDAP_HOST", ""),
        "ldap_port": cfg_dict.get("LDAP_PORT", "389"),
        "ldap_ssl": cfg_dict.get("LDAP_USE_SSL") == "True",
        "ldap_enabled": cfg_dict.get("LDAP_ENABLED") == "True",
        "ldap_auth_type": cfg_dict.get("LDAP_AUTH_TYPE", "SIMPLE"),
        "ldap_domain": cfg_dict.get("LDAP_USER_DOMAIN", ""),
        "ldap_search_base": cfg_dict.get("LDAP_USER_SEARCH_BASE", ""),
        "ldap_search_timeout": cfg_dict.get("LDAP_SEARCH_TIMEOUT", "30"),
        "login_session_timeout_hours": cfg_dict.get("LOGIN_SESSION_TIMEOUT_HOURS", "720"),
        "ldap_tools_timeout_hours": cfg_dict.get("LDAP_TOOLS_SESSION_TIMEOUT_HOURS", "8"),
        "user": user,
        "page": "settings_ldap",
        "page_access": template_page_access(user, session),
        "clusters_by_dc": clusters_by_dc
    })

@router.get("/db-stats", response_class=HTMLResponse)
def db_stats_page(
    request: Request, 
    session: Session = Depends(get_session),
    user: User = Depends(admin_required)
):
    clusters = session.exec(select(Cluster)).all()
    # Group clusters by Datacenter for the sidebar
    clusters_by_dc = {}
    for c in clusters:
        dc = c.datacenter or "Uncategorized"
        if dc not in clusters_by_dc:
            clusters_by_dc[dc] = []
        clusters_by_dc[dc].append(c)
        
    return templates.TemplateResponse(request, "settings_db_stats.html", {
        "request": request,
        "user": user,
        "page": "settings_db_stats",
        "page_access": template_page_access(user, session),
        "clusters_by_dc": clusters_by_dc
    })

@router.get("/api/users", response_model=List[User])
def get_users(session: Session = Depends(get_session), user: User = Depends(admin_required)):
    return session.exec(select(User)).all()

@router.post("/api/users/{user_id}/toggle_admin")
def toggle_admin(user_id: int, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    target_user = session.get(User, user_id)
    if not target_user:
        return {"error": "User not found"}
    
    # Don't let users remove their own admin rights if they are the last admin
    if target_user.id == user.id:
        other_admins = session.exec(select(User).where(User.is_admin == True, User.id != user.id)).first()
        if not other_admins:
            return {"error": "Cannot remove your own admin rights as you are the last admin."}

    target_user.is_admin = not target_user.is_admin
    session.add(target_user)
    session.commit()
    return {"ok": True, "is_admin": target_user.is_admin}

@router.post("/api/users/{user_id}/role")
def update_user_role(user_id: int, req: UserRoleUpdate, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    target_user = session.get(User, user_id)
    if not target_user:
        return {"error": "User not found"}
        
    new_role = req.role.lower()
    if new_role not in ["admin", "operator", "user"]:
        return {"error": "Invalid role"}

    # Safety check: Last Admin 
    # If demoting an admin (current role is admin AND new role is NOT admin)
    if target_user.role == "admin" and new_role != "admin":
        other_admins = session.exec(select(User).where(User.role == "admin", User.id != target_user.id)).all()
        if not other_admins:
             return {"error": "Cannot demote the last administrator."}

    target_user.role = new_role
    # Sync is_admin for backward compatibility
    target_user.is_admin = (new_role == "admin")
    
    session.add(target_user)
    session.commit()
    session.refresh(target_user)
    
    return {"ok": True, "user": target_user.model_dump()}

@router.post("/api/page-access")
def update_page_access(req: PageAccessUpdate, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    saved_view = set_page_access_config(session, req.access)
    saved_edit = (
        set_page_edit_access_config(session, req.edit_access, view_access=saved_view)
        if req.edit_access is not None
        else get_page_edit_access_config(session)
    )
    return {"ok": True, "access": saved_view, "edit_access": saved_edit}

@router.post("/api/ldap")
def update_ldap(config: LDAPConfig, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    settings_map = {
        "LDAP_HOST": config.host,
        "LDAP_PORT": str(config.port),
        "LDAP_USE_SSL": str(config.use_ssl),
        "LDAP_AUTH_TYPE": config.auth_type,
        "LDAP_USER_DOMAIN": config.domain_prefix,
        "LDAP_USER_SEARCH_BASE": (config.search_base or "").strip(),
        "LDAP_SEARCH_TIMEOUT": str(max(5, min(120, int(config.search_timeout or 30)))),
        "LOGIN_SESSION_TIMEOUT_HOURS": str(max(1, min(720, int(config.login_session_timeout_hours or 720)))),
        "LDAP_TOOLS_SESSION_TIMEOUT_HOURS": str(max(1, min(72, int(config.ldap_tools_timeout_hours or 8))))
    }
    
    for key, value in settings_map.items():
        if value is not None:
            db_cfg = session.get(AppConfig, key)
            if not db_cfg:
                db_cfg = AppConfig(key=key, value=value)
            else:
                db_cfg.value = value
            session.add(db_cfg)
    
    session.commit()
    return {"ok": True}

@router.post("/api/ldap/toggle")
def toggle_ldap(enabled: bool, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    db_cfg = session.get(AppConfig, "LDAP_ENABLED")
    if not db_cfg:
        db_cfg = AppConfig(key="LDAP_ENABLED", value=str(enabled))
    else:
        db_cfg.value = str(enabled)
    session.add(db_cfg)
    session.commit()
    return {"ok": True, "ldap_enabled": enabled}

@router.post("/api/ldap/test")
def test_ldap(req: LDAPTestRequest, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    # We temporarily inject these settings for the auth service to use
    # Or just perform the logic directly here. Better to reuse auth service but it expects settings in DB.
    # Let's mock a context or just pass config to a lower level auth function.
    
    from app.services.auth import authenticate_ldap
    
    # Save temporarily to session? No, that's risky. 
    # Let's refactor authenticate_ldap to accept optional override config.
    # For now, I'll just write the test logic here to keep it simple.
    
    from ldap3 import Server, Connection, NONE, Tls, NTLM
    import ssl

    conn = None
    try:
        tls = Tls(validate=ssl.CERT_NONE) if req.use_ssl else None
        server = Server(req.host, port=req.port, use_ssl=req.use_ssl, tls=tls, get_info=NONE, connect_timeout=10)

        user_str = req.test_username.strip()
        prefix = (req.domain_prefix or "").strip()
        if prefix and "\\" not in user_str and "@" not in user_str and "=" not in user_str:
            user_str = f"{prefix}\\{user_str}"

        auth_type = (req.auth_type or "SIMPLE").upper()
        conn_kwargs = {
            "user": user_str,
            "password": req.test_password,
            "receive_timeout": 15,
            "auto_referrals": False,
        }
        if auth_type == "NTLM":
            conn_kwargs["authentication"] = NTLM
        conn = Connection(server, **conn_kwargs)

        if conn.bind():
            return {"ok": True}
        else:
            return {"ok": False, "error": "Invalid test credentials (direct bind)."}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        if conn is not None:
            try:
                conn.unbind()
            except Exception:
                pass

# --- License Settings ---

class LicensePreviewRequest(BaseModel):
    cluster_id: int
    rules_json: str

class LicenseReorderRequest(BaseModel):
    rule_ids: List[int]

@router.get("/license", response_class=HTMLResponse)
def license_settings_page(
    request: Request, 
    session: Session = Depends(get_session),
    user: User = Depends(admin_required)
):
    today = datetime.now().strftime("%Y-%m-%d")
    clusters = session.exec(select(Cluster)).all()
    rules = session.exec(select(LicenseRule).order_by(LicenseRule.order, LicenseRule.id)).all()
    
    # Group clusters by Datacenter for the sidebar
    clusters_by_dc = {}
    for c in clusters:
        dc = c.datacenter or "Uncategorized"
        if dc not in clusters_by_dc:
            clusters_by_dc[dc] = []
        clusters_by_dc[dc].append(c)
    
    return templates.TemplateResponse(request, "settings_license.html", {
        "request": request,
        "user": user,
        "page": "settings_license",
        "rules": rules,
        "clusters": clusters,
        "clusters_by_dc": clusters_by_dc,
        "page_access": template_page_access(user, session),
        "default_include": (session.get(AppConfig, "LICENSE_DEFAULT_INCLUDE") or AppConfig(value="False")).value.lower() == "true"
    })

class LicenseRuleCreate(BaseModel):
    name: str
    rule_type: str
    match_value: str
    action: str

@router.post("/api/license/rules")
def create_license_rule(rule: LicenseRuleCreate, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    # Get max order
    from sqlmodel import func
    max_order = session.exec(select(func.max(LicenseRule.order))).one() or 0
    
    db_rule = LicenseRule(
        name=rule.name,
        rule_type=rule.rule_type,
        match_value=rule.match_value,
        action=rule.action,
        order=max_order + 1
    )
    session.add(db_rule)
    session.commit()
    session.refresh(db_rule)
    return {"ok": True, "rule": db_rule}

@router.post("/api/license/rules/reorder")
def reorder_license_rules(req: LicenseReorderRequest, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    for index, rule_id in enumerate(req.rule_ids):
        rule = session.get(LicenseRule, rule_id)
        if rule:
            rule.order = index
            session.add(rule)
    session.commit()
    return {"ok": True}

@router.put("/api/license/rules/{rule_id}")
def update_license_rule(rule_id: int, updated_rule: LicenseRuleCreate, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    db_rule = session.get(LicenseRule, rule_id)
    if not db_rule:
        return {"ok": False, "error": "Rule not found"}
    
    db_rule.name = updated_rule.name
    db_rule.rule_type = updated_rule.rule_type
    db_rule.match_value = updated_rule.match_value
    db_rule.action = updated_rule.action
    
    session.add(db_rule)
    session.commit()
    session.refresh(db_rule)
    return {"ok": True, "rule": db_rule}

@router.delete("/api/license/rules/{rule_id}")
def delete_license_rule(rule_id: int, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    rule = session.get(LicenseRule, rule_id)
    if not rule:
        return {"ok": False, "error": "Rule not found"}
    session.delete(rule)
    session.commit()
    return {"ok": True}

class ConfigUpdate(BaseModel):
    value: str

@router.post("/api/license/config/default")
def update_license_default_config(req: ConfigUpdate, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    key = "LICENSE_DEFAULT_INCLUDE"
    db_cfg = session.get(AppConfig, key)
    if not db_cfg:
        db_cfg = AppConfig(key=key, value=req.value)
    else:
        db_cfg.value = req.value
    session.add(db_cfg)
    session.commit()
    return {"ok": True}

class LicensePreviewRequest(BaseModel):
    cluster_id: int
    # Optional temporary rules for preview
    temp_rules: Optional[List[LicenseRuleCreate]] = None
    default_include: Optional[bool] = None

@router.post("/api/license/preview")
def preview_license_config(req: LicensePreviewRequest, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    cluster = session.get(Cluster, req.cluster_id)
    if not cluster:
        return {"ok": False, "error": "Cluster not found"}
        
    try:
        nodes = fetch_resources(cluster, "v1", "Node")
        
        # Decide which rules to use
        if req.temp_rules is not None:
             # Convert Pydantic to Model
             rules = [
                 LicenseRule(name=r.name, rule_type=r.rule_type, match_value=r.match_value, action=r.action) 
                 for r in req.temp_rules
             ]
        else:
             # Use DB rules - IMPORTANT: Must be ordered
             rules = session.exec(select(LicenseRule).where(LicenseRule.is_active == True).order_by(LicenseRule.order, LicenseRule.id)).all()
             
        if req.default_include is not None:
            default_include = req.default_include
        else:
            default_include = (session.get(AppConfig, "LICENSE_DEFAULT_INCLUDE") or AppConfig(value="False")).value.lower() == "true"

        result = calculate_licenses(nodes, rules, default_include=default_include)
        return {"ok": True, "result": result}
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"ok": False, "error": str(e)}

# --- Namespace Exclusion Rules ---
from app.models import NamespaceExclusionRule

@router.get("/namespaces", response_class=HTMLResponse)
def namespace_settings_page(
    request: Request, 
    session: Session = Depends(get_session),
    user: User = Depends(admin_required)
):
    clusters = session.exec(select(Cluster)).all()
    # Group clusters by Datacenter for the sidebar
    clusters_by_dc = {}
    for c in clusters:
        dc = c.datacenter or "Uncategorized"
        if dc not in clusters_by_dc:
            clusters_by_dc[dc] = []
        clusters_by_dc[dc].append(c)
        
    rules = session.exec(select(NamespaceExclusionRule)).all()
    
    return templates.TemplateResponse(request, "settings_namespace_rules.html", {
        "request": request,
        "user": user,
        "page": "settings_namespaces",
        "rules": rules,
        "page_access": template_page_access(user, session),
        "clusters_by_dc": clusters_by_dc
    })

class NamespaceRuleCreate(BaseModel):
    name: str
    match_pattern: str

@router.post("/api/namespaces/rules")
def create_namespace_rule(rule: NamespaceRuleCreate, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    db_rule = NamespaceExclusionRule(
        name=rule.name,
        match_pattern=rule.match_pattern,
        is_active=True
    )
    session.add(db_rule)
    session.commit()
    session.refresh(db_rule)
    return {"ok": True, "rule": db_rule}

@router.put("/api/namespaces/rules/{rule_id}")
def update_namespace_rule(rule_id: int, updated_rule: NamespaceRuleCreate, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    db_rule = session.get(NamespaceExclusionRule, rule_id)
    if not db_rule:
        return {"ok": False, "error": "Rule not found"}
    
    db_rule.name = updated_rule.name
    db_rule.match_pattern = updated_rule.match_pattern
    
    session.add(db_rule)
    session.commit()
    session.refresh(db_rule)
    return {"ok": True, "rule": db_rule}

@router.delete("/api/namespaces/rules/{rule_id}")
def delete_namespace_rule(rule_id: int, session: Session = Depends(get_session), user: User = Depends(admin_required)):
    rule = session.get(NamespaceExclusionRule, rule_id)
    if not rule:
        return {"ok": False, "error": "Rule not found"}
    session.delete(rule)
    session.commit()
    return {"ok": True}

