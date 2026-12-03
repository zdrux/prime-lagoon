from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlmodel import Session

from app.database import get_session
from app.dependencies import get_current_user
from app.models import User
from app.services.page_access import require_page_access
from app.services.ldap_tools import (
    connect_ldap_session,
    disconnect_ldap_session,
    get_group_members,
    get_ldap_domain_by_id,
    get_ldap_tools_timeout_seconds,
    get_session_status,
    get_user_details,
    list_ldap_domains,
    save_extra_ldap_domains,
    search_ldap,
)

router = APIRouter(prefix="/api/tools/ldap", tags=["tools"])


class LdapDomainItem(BaseModel):
    id: Optional[str] = None
    name: str
    host: str
    port: int = 389
    use_ssl: bool = False
    auth_type: str = "SIMPLE"
    domain_prefix: str = ""
    search_base: str = ""


class LdapDomainsPayload(BaseModel):
    domains: List[LdapDomainItem]


class LdapConnectPayload(BaseModel):
    domain_id: str
    username: str
    password: str


class LdapDisconnectPayload(BaseModel):
    domain_id: Optional[str] = None


@router.get("/domains")
def api_list_ldap_domains(
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    require_page_access("tools", user, session)
    domains = list_ldap_domains(session)
    result = []
    for d in domains:
        st = get_session_status(user.username, d["id"])
        result.append({**d, "session": st})
    return result


@router.put("/domains")
def api_save_extra_ldap_domains(
    payload: LdapDomainsPayload,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Only administrators can manage LDAP search domains.")
    saved = save_extra_ldap_domains(session, [d.model_dump() for d in payload.domains])
    return {"ok": True, "domains": saved}


@router.post("/connect")
def api_connect_ldap(
    payload: LdapConnectPayload,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    require_page_access("tools", user, session)
    domain = get_ldap_domain_by_id(session, payload.domain_id)
    if not domain:
        raise HTTPException(status_code=404, detail="LDAP domain not found.")
    if not payload.username.strip() or not payload.password:
        raise HTTPException(status_code=422, detail="Username and password are required.")
    try:
        ttl_s = get_ldap_tools_timeout_seconds(session)
        return connect_ldap_session(user.username, domain, payload.username, payload.password, ttl_seconds=ttl_s)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Unable to connect to LDAP server: {exc}") from exc


@router.post("/disconnect")
def api_disconnect_ldap(
    payload: LdapDisconnectPayload,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    require_page_access("tools", user, session)
    disconnect_ldap_session(user.username, payload.domain_id)
    return {"ok": True}


@router.get("/search")
def api_search_ldap(
    domain_id: str = Query(...),
    q: str = Query(..., min_length=2),
    mode: str = Query(default="all", pattern="^(all|users|groups)$"),
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    require_page_access("tools", user, session)
    domain = get_ldap_domain_by_id(session, domain_id)
    if not domain:
        raise HTTPException(status_code=404, detail="LDAP domain not found.")
    try:
        return search_ldap(user.username, domain, q, mode=mode, limit=limit)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"LDAP search failed: {exc}") from exc


@router.get("/group-members")
def api_group_members(
    domain_id: str = Query(...),
    dn: str = Query(..., min_length=1),
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    require_page_access("tools", user, session)
    domain = get_ldap_domain_by_id(session, domain_id)
    if not domain:
        raise HTTPException(status_code=404, detail="LDAP domain not found.")
    try:
        return get_group_members(user.username, domain, dn)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to load group members: {exc}") from exc


@router.get("/user-details")
def api_user_details(
    domain_id: str = Query(...),
    dn: str = Query(..., min_length=1),
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    require_page_access("tools", user, session)
    domain = get_ldap_domain_by_id(session, domain_id)
    if not domain:
        raise HTTPException(status_code=404, detail="LDAP domain not found.")
    try:
        return get_user_details(user.username, domain, dn)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to load user details: {exc}") from exc
