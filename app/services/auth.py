import logging
import ssl
from typing import Optional

from ldap3 import Connection, DSA, NONE, NTLM, Server, Tls
from ldap3.utils.conv import escape_filter_chars
from sqlmodel import Session, select

from app.models import AppConfig

logger = logging.getLogger(__name__)

# Cap login timeouts well below OpenShift Route's default 30s HAProxy timeout
LOGIN_CONNECT_TIMEOUT_MAX = 10
LOGIN_RECEIVE_TIMEOUT_MAX = 15
LOGIN_PROFILE_SEARCH_TIMEOUT_MAX = 8
SKIPPED_NAMING_CONTEXT_PREFIXES = (
    "CN=CONFIGURATION",
    "CN=SCHEMA",
    "DC=FORESTDNSZONES",
    "DC=DOMAINDNSZONES",
)


def get_ldap_config(session: Session):
    config = session.exec(select(AppConfig)).all()
    cfg_dict = {c.key: c.value for c in config}
    return cfg_dict


def _parse_search_timeout(cfg: dict) -> int:
    try:
        return max(5, min(120, int(cfg.get("LDAP_SEARCH_TIMEOUT") or 30)))
    except Exception:
        return 30


def _resolve_login_search_bases(server: Server, configured_base: Optional[str]) -> list[str]:
    bases: list[str] = []
    if configured_base and configured_base.strip():
        bases.append(configured_base.strip())
        return bases
    info = getattr(server, "info", None)
    other = getattr(info, "other", None) or {}
    for key in ("defaultNamingContext", "namingContexts"):
        vals = other.get(key) or []
        for v in vals:
            s = str(v).strip() if v else ""
            if s and not s.upper().startswith(SKIPPED_NAMING_CONTEXT_PREFIXES) and s not in bases:
                bases.append(s)
    return bases


def authenticate_ldap_with_profile(username, password, session: Session) -> tuple[bool, Optional[str]]:
    """Authenticates via LDAP and attempts to fetch the user's full display name."""
    cfg = get_ldap_config(session)
    ldap_host = (cfg.get("LDAP_HOST") or "").strip()
    ldap_port = cfg.get("LDAP_PORT") or 389
    use_ssl = cfg.get("LDAP_USE_SSL") == "True"
    search_base = (cfg.get("LDAP_USER_SEARCH_BASE") or "").strip()
    user_filter_tpl = cfg.get("LDAP_USER_FILTER")
    configured_timeout = _parse_search_timeout(cfg)
    connect_timeout = min(LOGIN_CONNECT_TIMEOUT_MAX, configured_timeout)
    receive_timeout = min(LOGIN_RECEIVE_TIMEOUT_MAX, configured_timeout)
    profile_time_limit = min(LOGIN_PROFILE_SEARCH_TIMEOUT_MAX, configured_timeout)

    if not ldap_host:
        return False, None

    conn = None
    try:
        tls = Tls(validate=ssl.CERT_NONE) if use_ssl else None
        server = Server(
            ldap_host,
            port=int(ldap_port),
            use_ssl=use_ssl,
            tls=tls,
            get_info=NONE if search_base else DSA,
            connect_timeout=connect_timeout,
        )

        user_str = username.strip()
        ldap_domain = (cfg.get("LDAP_USER_DOMAIN") or "").strip()
        if ldap_domain and "\\" not in user_str and "@" not in user_str and "=" not in user_str:
            user_str = f"{ldap_domain}\\{user_str}"

        auth_type = (cfg.get("LDAP_AUTH_TYPE") or "SIMPLE").upper()
        conn_kwargs = {
            "user": user_str,
            "password": password,
            "receive_timeout": receive_timeout,
            "auto_referrals": False,
        }
        if auth_type == "NTLM":
            conn_kwargs["authentication"] = NTLM

        conn = Connection(server, **conn_kwargs)

        if not conn.bind():
            desc = (conn.result or {}).get("description") or "bind failed"
            logger.warning("LDAP bind failed for %s on %s:%s (%s)", username, ldap_host, ldap_port, desc)
            return False, None

        # Best-effort lookup of real display name from LDAP/AD
        display_name: Optional[str] = None
        try:
            bases = _resolve_login_search_bases(server, search_base)
            short_user = username.strip().split("\\", 1)[-1]
            safe_u = escape_filter_chars(short_user)
            search_filter = (
                user_filter_tpl.replace("{username}", safe_u)
                if user_filter_tpl
                else f"(|(sAMAccountName={safe_u})(uid={safe_u})(userPrincipalName={safe_u}*))"
            )
            for base in bases:
                if conn.search(
                    base,
                    search_filter,
                    attributes=["displayName", "cn", "givenName", "sn"],
                    size_limit=1,
                    time_limit=profile_time_limit,
                ):
                    if conn.entries:
                        entry = conn.entries[0]
                        dn_val = str(entry.displayName.value).strip() if "displayName" in entry and entry.displayName.value else ""
                        cn_val = str(entry.cn.value).strip() if "cn" in entry and entry.cn.value else ""
                        gn_val = str(entry.givenName.value).strip() if "givenName" in entry and entry.givenName.value else ""
                        sn_val = str(entry.sn.value).strip() if "sn" in entry and entry.sn.value else ""
                        full_gn = f"{gn_val} {sn_val}".strip()
                        display_name = dn_val or full_gn or cn_val or None
                        if display_name:
                            break
        except Exception as lookup_err:
            logger.warning("LDAP display name lookup skipped for %s: %s", username, lookup_err)

        return True, display_name

    except Exception as e:
        logger.error("LDAP auth error for %s on %s:%s: %s", username, ldap_host, ldap_port, e)
        return False, None
    finally:
        if conn is not None:
            try:
                conn.unbind()
            except Exception:
                pass


def authenticate_ldap(username, password, session: Session) -> bool:
    ok, _ = authenticate_ldap_with_profile(username, password, session)
    return ok
