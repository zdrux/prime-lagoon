import hashlib
import json
import logging
import secrets
import ssl
import time
from threading import Lock
from typing import Any, Dict, List, Optional

from ldap3 import BASE, DSA, NONE, NTLM, SUBTREE, Connection, Server, Tls
from ldap3.utils.conv import escape_filter_chars
from sqlmodel import Session

from app.models import AppConfig
from app.services.auth import get_ldap_config

logger = logging.getLogger(__name__)

DEFAULT_LDAP_TOOLS_TIMEOUT_HOURS = 8
MIN_LDAP_TOOLS_TIMEOUT_HOURS = 1
MAX_LDAP_TOOLS_TIMEOUT_HOURS = 72
LDAP_TOOLS_SESSION_TTL_SECONDS = DEFAULT_LDAP_TOOLS_TIMEOUT_HOURS * 60 * 60  # 8 hours (sliding)
EXTRA_DOMAINS_CONFIG_KEY = "LDAP_TOOLS_DOMAINS"
DEFAULT_LDAP_SEARCH_TIMEOUT = 30


def get_ldap_tools_timeout_hours(session: Session) -> int:
    cfg = get_ldap_config(session)
    try:
        hours = int(cfg.get("LDAP_TOOLS_SESSION_TIMEOUT_HOURS") or DEFAULT_LDAP_TOOLS_TIMEOUT_HOURS)
    except (ValueError, TypeError):
        hours = DEFAULT_LDAP_TOOLS_TIMEOUT_HOURS
    return max(MIN_LDAP_TOOLS_TIMEOUT_HOURS, min(MAX_LDAP_TOOLS_TIMEOUT_HOURS, hours))


def get_ldap_tools_timeout_seconds(session: Session) -> int:
    return get_ldap_tools_timeout_hours(session) * 3600

# Ephemeral process-local key — vanishes on server restart, never written to disk/DB
_EPHEMERAL_KEY = secrets.token_bytes(32)
_sessions_lock = Lock()
# Key: (app_username.lower(), domain_id) -> {bind_user, secret_blob, nonce, search_base, expires_at}
_ldap_sessions: Dict[tuple[str, str], Dict[str, Any]] = {}


def _xor_crypt(data: bytes, nonce: bytes) -> bytes:
    out = bytearray(len(data))
    counter = 0
    pos = 0
    while pos < len(data):
        block = hashlib.sha256(_EPHEMERAL_KEY + nonce + counter.to_bytes(4, "big")).digest()
        chunk = data[pos : pos + len(block)]
        for i, b in enumerate(chunk):
            out[pos + i] = b ^ block[i]
        pos += len(chunk)
        counter += 1
    return bytes(out)


def _seal(text: str) -> tuple[bytes, bytes]:
    nonce = secrets.token_bytes(16)
    return _xor_crypt(text.encode("utf-8"), nonce), nonce


def _unseal(blob: bytes, nonce: bytes) -> str:
    return _xor_crypt(blob, nonce).decode("utf-8")


def _prune_expired_locked(now: float) -> None:
    expired = [k for k, v in _ldap_sessions.items() if v["expires_at"] <= now]
    for k in expired:
        del _ldap_sessions[k]


def list_ldap_domains(session: Session) -> List[Dict[str, Any]]:
    """Return Primary LDAP (if configured) plus any additional Tools search domains."""
    cfg = get_ldap_config(session)
    try:
        search_timeout = max(5, min(120, int(cfg.get("LDAP_SEARCH_TIMEOUT") or DEFAULT_LDAP_SEARCH_TIMEOUT)))
    except ValueError:
        search_timeout = DEFAULT_LDAP_SEARCH_TIMEOUT
    domains: List[Dict[str, Any]] = []

    primary_host = (cfg.get("LDAP_HOST") or "").strip()
    if primary_host:
        domains.append({
            "id": "primary",
            "name": f"Primary ({cfg.get('LDAP_USER_DOMAIN') or primary_host})",
            "host": primary_host,
            "port": int(cfg.get("LDAP_PORT") or 389),
            "use_ssl": cfg.get("LDAP_USE_SSL") == "True",
            "auth_type": cfg.get("LDAP_AUTH_TYPE") or "SIMPLE",
            "domain_prefix": (cfg.get("LDAP_USER_DOMAIN") or "").strip(),
            "search_base": (cfg.get("LDAP_USER_SEARCH_BASE") or "").strip(),
            "search_timeout": search_timeout,
            "is_primary": True,
        })

    raw_extra = cfg.get(EXTRA_DOMAINS_CONFIG_KEY)
    if raw_extra:
        try:
            parsed = json.loads(raw_extra)
            if isinstance(parsed, list):
                for item in parsed:
                    if not isinstance(item, dict) or not (item.get("host") or "").strip():
                        continue
                    domains.append({
                        "id": str(item.get("id") or secrets.token_hex(4)),
                        "name": str(item.get("name") or item.get("host")).strip(),
                        "host": str(item.get("host")).strip(),
                        "port": int(item.get("port") or 389),
                        "use_ssl": bool(item.get("use_ssl", False)),
                        "auth_type": str(item.get("auth_type") or "SIMPLE").upper(),
                        "domain_prefix": str(item.get("domain_prefix") or "").strip(),
                        "search_base": str(item.get("search_base") or "").strip(),
                        "search_timeout": search_timeout,
                        "is_primary": False,
                    })
        except Exception as exc:
            logger.warning("Failed to parse %s: %s", EXTRA_DOMAINS_CONFIG_KEY, exc)

    return domains


def get_ldap_domain_by_id(session: Session, domain_id: str) -> Optional[Dict[str, Any]]:
    for d in list_ldap_domains(session):
        if d["id"] == domain_id:
            return d
    return None


def save_extra_ldap_domains(session: Session, domains: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    cleaned: List[Dict[str, Any]] = []
    seen_ids = {"primary"}
    for item in domains:
        host = str(item.get("host") or "").strip()
        if not host:
            continue
        dom_id = str(item.get("id") or "").strip()
        if not dom_id or dom_id in seen_ids:
            dom_id = f"dom-{secrets.token_hex(4)}"
        seen_ids.add(dom_id)
        cleaned.append({
            "id": dom_id,
            "name": str(item.get("name") or host).strip(),
            "host": host,
            "port": int(item.get("port") or 389),
            "use_ssl": bool(item.get("use_ssl", False)),
            "auth_type": "NTLM" if str(item.get("auth_type") or "").upper() == "NTLM" else "SIMPLE",
            "domain_prefix": str(item.get("domain_prefix") or "").strip(),
            "search_base": str(item.get("search_base") or "").strip(),
        })

    row = session.get(AppConfig, EXTRA_DOMAINS_CONFIG_KEY)
    payload = json.dumps(cleaned)
    if row:
        row.value = payload
    else:
        row = AppConfig(key=EXTRA_DOMAINS_CONFIG_KEY, value=payload)
    session.add(row)
    session.commit()
    return cleaned


def _open_connection(
    domain: Dict[str, Any],
    bind_user: str,
    bind_password: str,
    *,
    need_dsa_info: bool = False,
) -> tuple[Server, Connection]:
    use_ssl = bool(domain.get("use_ssl"))
    timeout_s = max(5, min(120, int(domain.get("search_timeout") or DEFAULT_LDAP_SEARCH_TIMEOUT)))
    tls = Tls(validate=ssl.CERT_NONE) if use_ssl else None
    server = Server(
        domain["host"],
        port=int(domain.get("port") or (636 if use_ssl else 389)),
        use_ssl=use_ssl,
        tls=tls,
        get_info=DSA if need_dsa_info else NONE,
        connect_timeout=min(15, timeout_s),
    )
    user_str = bind_user.strip()
    prefix = (domain.get("domain_prefix") or "").strip()
    if prefix and "\\" not in user_str and "@" not in user_str and "=" not in user_str:
        user_str = f"{prefix}\\{user_str}"

    auth_type = (domain.get("auth_type") or "SIMPLE").upper()
    conn_kwargs: Dict[str, Any] = {
        "user": user_str,
        "password": bind_password,
        "receive_timeout": timeout_s,
        "auto_referrals": False,
    }
    if auth_type == "NTLM":
        conn_kwargs["authentication"] = NTLM
    conn = Connection(server, **conn_kwargs)

    if not conn.bind():
        desc = (conn.result or {}).get("description") or "Invalid credentials or bind failed"
        raise PermissionError(f"LDAP bind failed: {desc}")
    return server, conn


def _resolve_search_base(server: Server, domain: Dict[str, Any]) -> str:
    configured = (domain.get("search_base") or "").strip()
    if configured:
        return configured
    info = getattr(server, "info", None)
    other = getattr(info, "other", None) or {}
    for key in ("defaultNamingContext", "namingContexts"):
        vals = other.get(key) or []
        for v in vals:
            if v and not str(v).upper().startswith(("CN=CONFIGURATION", "CN=SCHEMA", "DC=FORESTDNSZONES", "DC=DOMAINDNSZONES")):
                return str(v)
    return ""


def connect_ldap_session(
    app_username: str,
    domain: Dict[str, Any],
    bind_user: str,
    bind_password: str,
    ttl_seconds: Optional[int] = None,
) -> Dict[str, Any]:
    need_dsa = not bool((domain.get("search_base") or "").strip())
    server, conn = _open_connection(domain, bind_user, bind_password, need_dsa_info=need_dsa)
    try:
        search_base = _resolve_search_base(server, domain)
    finally:
        try:
            conn.unbind()
        except Exception:
            pass

    ttl = max(60, int(ttl_seconds or LDAP_TOOLS_SESSION_TTL_SECONDS))
    blob, nonce = _seal(bind_password)
    now = time.time()
    expires_at = now + ttl
    with _sessions_lock:
        _prune_expired_locked(now)
        _ldap_sessions[(app_username.lower(), domain["id"])] = {
            "bind_user": bind_user.strip(),
            "secret_blob": blob,
            "nonce": nonce,
            "search_base": search_base,
            "ttl_seconds": ttl,
            "expires_at": expires_at,
        }
    return {
        "connected": True,
        "domain_id": domain["id"],
        "bind_user": bind_user.strip(),
        "search_base": search_base,
        "expires_in_seconds": ttl,
    }


def seed_primary_ldap_session(
    app_username: str,
    bind_user: str,
    bind_password: str,
    session: Session,
) -> bool:
    """
    Auto-seed the ephemeral RAM-only 'primary' LDAP Tools session right after
    a successful /login LDAP bind so the user does not have to re-enter credentials
    on /tools. Never written to cookies, disk, or SQLite.
    """
    if not app_username or not bind_user or not bind_password:
        return False
    cfg = get_ldap_config(session)
    if not (cfg.get("LDAP_HOST") or "").strip():
        return False
    ttl = get_ldap_tools_timeout_seconds(session)
    search_base = (cfg.get("LDAP_USER_SEARCH_BASE") or "").strip()
    blob, nonce = _seal(bind_password)
    now = time.time()
    with _sessions_lock:
        _prune_expired_locked(now)
        _ldap_sessions[(app_username.lower(), "primary")] = {
            "bind_user": bind_user.strip(),
            "secret_blob": blob,
            "nonce": nonce,
            "search_base": search_base,
            "ttl_seconds": ttl,
            "expires_at": now + ttl,
        }
    return True


def get_session_status(app_username: str, domain_id: str) -> Dict[str, Any]:
    now = time.time()
    with _sessions_lock:
        _prune_expired_locked(now)
        rec = _ldap_sessions.get((app_username.lower(), domain_id))
        if not rec:
            return {"connected": False, "domain_id": domain_id, "bind_user": None, "expires_in_seconds": 0}
        return {
            "connected": True,
            "domain_id": domain_id,
            "bind_user": rec["bind_user"],
            "search_base": rec.get("search_base") or "",
            "expires_in_seconds": max(0, int(rec["expires_at"] - now)),
        }


def disconnect_ldap_session(app_username: str, domain_id: Optional[str] = None) -> None:
    uname = app_username.lower()
    with _sessions_lock:
        if domain_id:
            _ldap_sessions.pop((uname, domain_id), None)
        else:
            keys = [k for k in _ldap_sessions if k[0] == uname]
            for k in keys:
                del _ldap_sessions[k]


def _get_active_creds(app_username: str, domain_id: str) -> tuple[str, str, str]:
    now = time.time()
    with _sessions_lock:
        _prune_expired_locked(now)
        rec = _ldap_sessions.get((app_username.lower(), domain_id))
        if not rec:
            raise PermissionError("LDAP session expired or not connected. Please connect first.")
        # Sliding TTL: keep active sessions alive through the workday
        ttl = int(rec.get("ttl_seconds") or LDAP_TOOLS_SESSION_TTL_SECONDS)
        rec["expires_at"] = now + ttl
        return rec["bind_user"], _unseal(rec["secret_blob"], rec["nonce"]), rec.get("search_base") or ""


def _attr_str(entry: Any, name: str) -> str:
    if name not in entry:
        return ""
    val = entry[name].value
    if val is None:
        return ""
    if isinstance(val, list):
        return ", ".join(str(v) for v in val if v is not None)
    return str(val).strip()


def _attr_list(entry: Any, name: str) -> List[str]:
    if name not in entry:
        return []
    val = entry[name].value
    if val is None:
        return []
    if isinstance(val, list):
        return [str(v).strip() for v in val if v is not None and str(v).strip()]
    s = str(val).strip()
    return [s] if s else []


def _cn_from_dn(dn: str) -> str:
    first = dn.split(",", 1)[0]
    if "=" in first:
        return first.split("=", 1)[1].strip()
    return dn


def search_ldap(
    app_username: str,
    domain: Dict[str, Any],
    query: str,
    mode: str = "all",
    limit: int = 50,
) -> Dict[str, Any]:
    q = (query or "").strip()
    if len(q) < 2:
        raise ValueError("Enter at least 2 characters to search.")

    bind_user, bind_password, cached_base = _get_active_creds(app_username, domain["id"])
    timeout_s = max(5, min(120, int(domain.get("search_timeout") or DEFAULT_LDAP_SEARCH_TIMEOUT)))
    need_dsa = not bool((domain.get("search_base") or "").strip() or cached_base)
    server, conn = _open_connection(domain, bind_user, bind_password, need_dsa_info=need_dsa)
    try:
        base = (domain.get("search_base") or "").strip() or cached_base or _resolve_search_base(server, domain)
        if not base:
            raise ValueError("Unable to determine LDAP Search Base DN for this domain. Configure it in App Settings → LDAP.")

        safe_q = escape_filter_chars(q)
        users: List[Dict[str, Any]] = []
        groups: List[Dict[str, Any]] = []

        if mode in ("all", "users"):
            user_filter = (
                f"(&(|(objectCategory=person)(objectClass=inetOrgPerson))(!(objectClass=computer))"
                f"(|(anr={safe_q})(sAMAccountName={safe_q}*)(uid={safe_q}*)(mail={safe_q}*)))"
            )
            conn.search(
                search_base=base,
                search_filter=user_filter,
                search_scope=SUBTREE,
                attributes=["sAMAccountName", "uid", "displayName", "cn", "mail", "title", "department", "userPrincipalName"],
                size_limit=limit,
                time_limit=timeout_s,
            )
            for entry in conn.entries:
                users.append({
                    "dn": str(entry.entry_dn),
                    "username": _attr_str(entry, "sAMAccountName") or _attr_str(entry, "uid") or _attr_str(entry, "cn"),
                    "display_name": _attr_str(entry, "displayName") or _attr_str(entry, "cn"),
                    "mail": _attr_str(entry, "mail") or _attr_str(entry, "userPrincipalName"),
                    "title": _attr_str(entry, "title"),
                    "department": _attr_str(entry, "department"),
                })

        if mode in ("all", "groups"):
            group_filter = (
                f"(&(|(objectCategory=group)(objectClass=groupOfNames)(objectClass=groupOfUniqueNames)(objectClass=posixGroup))"
                f"(|(anr={safe_q})(cn=*{safe_q}*)(sAMAccountName=*{safe_q}*)))"
            )
            conn.search(
                search_base=base,
                search_filter=group_filter,
                search_scope=SUBTREE,
                attributes=["cn", "sAMAccountName", "description", "mail", "member", "uniqueMember", "memberUid"],
                size_limit=limit,
                time_limit=timeout_s,
            )
            for entry in conn.entries:
                members = _attr_list(entry, "member") or _attr_list(entry, "uniqueMember") or _attr_list(entry, "memberUid")
                groups.append({
                    "dn": str(entry.entry_dn),
                    "name": _attr_str(entry, "cn") or _attr_str(entry, "sAMAccountName"),
                    "description": _attr_str(entry, "description"),
                    "mail": _attr_str(entry, "mail"),
                    "member_count": len(members),
                })

        users.sort(key=lambda u: (u["display_name"] or u["username"]).lower())
        groups.sort(key=lambda g: g["name"].lower())
        return {"users": users, "groups": groups, "search_base": base}
    finally:
        try:
            conn.unbind()
        except Exception:
            pass


def get_group_members(app_username: str, domain: Dict[str, Any], group_dn: str) -> Dict[str, Any]:
    bind_user, bind_password, _ = _get_active_creds(app_username, domain["id"])
    _, conn = _open_connection(domain, bind_user, bind_password)
    try:
        conn.search(
            search_base=group_dn,
            search_filter="(objectClass=*)",
            search_scope=BASE,
            attributes=["cn", "description", "mail", "member", "uniqueMember", "memberUid"],
        )
        if not conn.entries:
            raise ValueError("Group not found in directory.")
        g_entry = conn.entries[0]
        raw_members = _attr_list(g_entry, "member") or _attr_list(g_entry, "uniqueMember")
        raw_uids = _attr_list(g_entry, "memberUid")

        resolved: List[Dict[str, Any]] = []
        for m_dn in raw_members[:250]:
            try:
                conn.search(
                    search_base=m_dn,
                    search_filter="(objectClass=*)",
                    search_scope=BASE,
                    attributes=["objectClass", "sAMAccountName", "uid", "displayName", "cn", "mail", "title", "department"],
                )
                if conn.entries:
                    me = conn.entries[0]
                    classes = [c.lower() for c in _attr_list(me, "objectClass")]
                    is_group = any(c in ("group", "groupofnames", "groupofuniquenames", "posixgroup") for c in classes)
                    resolved.append({
                        "dn": str(me.entry_dn),
                        "type": "group" if is_group else "user",
                        "username": _attr_str(me, "sAMAccountName") or _attr_str(me, "uid") or _attr_str(me, "cn") or _cn_from_dn(m_dn),
                        "display_name": _attr_str(me, "displayName") or _attr_str(me, "cn") or _cn_from_dn(m_dn),
                        "mail": _attr_str(me, "mail"),
                        "title": _attr_str(me, "title"),
                        "department": _attr_str(me, "department"),
                    })
                    continue
            except Exception:
                pass
            resolved.append({
                "dn": m_dn,
                "type": "unknown",
                "username": _cn_from_dn(m_dn),
                "display_name": _cn_from_dn(m_dn),
                "mail": "",
                "title": "",
                "department": "",
            })

        if not resolved and raw_uids:
            for uid in raw_uids[:250]:
                resolved.append({
                    "dn": "",
                    "type": "user",
                    "username": uid,
                    "display_name": uid,
                    "mail": "",
                    "title": "",
                    "department": "",
                })

        resolved.sort(key=lambda m: (0 if m["type"] == "group" else 1, (m["display_name"] or m["username"]).lower()))
        return {
            "dn": str(g_entry.entry_dn),
            "name": _attr_str(g_entry, "cn") or _cn_from_dn(group_dn),
            "description": _attr_str(g_entry, "description"),
            "mail": _attr_str(g_entry, "mail"),
            "total_members": len(raw_members) or len(raw_uids),
            "truncated": (len(raw_members) or len(raw_uids)) > 250,
            "members": resolved,
        }
    finally:
        try:
            conn.unbind()
        except Exception:
            pass


def get_user_details(app_username: str, domain: Dict[str, Any], user_dn: str) -> Dict[str, Any]:
    bind_user, bind_password, _ = _get_active_creds(app_username, domain["id"])
    _, conn = _open_connection(domain, bind_user, bind_password)
    try:
        conn.search(
            search_base=user_dn,
            search_filter="(objectClass=*)",
            search_scope=BASE,
            attributes=[
                "sAMAccountName", "uid", "displayName", "cn", "mail", "userPrincipalName",
                "title", "department", "company", "manager", "memberOf",
            ],
        )
        if not conn.entries:
            raise ValueError("User not found in directory.")
        ue = conn.entries[0]
        member_of_dns = _attr_list(ue, "memberOf")
        groups = sorted(
            [{"dn": gdn, "name": _cn_from_dn(gdn)} for gdn in member_of_dns],
            key=lambda g: g["name"].lower(),
        )
        manager_dn = _attr_str(ue, "manager")
        return {
            "dn": str(ue.entry_dn),
            "username": _attr_str(ue, "sAMAccountName") or _attr_str(ue, "uid") or _attr_str(ue, "cn"),
            "display_name": _attr_str(ue, "displayName") or _attr_str(ue, "cn"),
            "mail": _attr_str(ue, "mail") or _attr_str(ue, "userPrincipalName"),
            "title": _attr_str(ue, "title"),
            "department": _attr_str(ue, "department"),
            "company": _attr_str(ue, "company"),
            "manager": _cn_from_dn(manager_dn) if manager_dn else "",
            "groups": groups,
        }
    finally:
        try:
            conn.unbind()
        except Exception:
            pass
