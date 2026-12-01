from ldap3 import Server, Connection, ALL
from typing import Optional
from sqlmodel import Session, select
from app.models import AppConfig

from ldap3 import Server, Connection, ALL, Tls
import ssl

def get_ldap_config(session: Session):
    config = session.exec(select(AppConfig)).all()
    cfg_dict = {c.key: c.value for c in config}
    return cfg_dict

def authenticate_ldap_with_profile(username, password, session: Session) -> tuple[bool, Optional[str]]:
    """Authenticates via LDAP and attempts to fetch the user's full display name."""
    cfg = get_ldap_config(session)
    ldap_host = cfg.get("LDAP_HOST")
    ldap_port = cfg.get("LDAP_PORT") or 389
    use_ssl = cfg.get("LDAP_USE_SSL") == "True"
    search_base = cfg.get("LDAP_USER_SEARCH_BASE")
    user_filter_tpl = cfg.get("LDAP_USER_FILTER")

    if not ldap_host:
        return False, None

    try:
        tls = None
        if use_ssl:
            tls = Tls(validate=ssl.CERT_NONE)

        server = Server(ldap_host, port=int(ldap_port), use_ssl=use_ssl, tls=tls, get_info=ALL)

        user_str = username
        ldap_domain = cfg.get("LDAP_USER_DOMAIN")
        if ldap_domain:
            user_str = f"{ldap_domain}\\{username}"

        auth_type = cfg.get("LDAP_AUTH_TYPE", "SIMPLE")

        from ldap3 import NTLM
        from ldap3.utils.conv import escape_filter_chars

        if auth_type == "NTLM":
            conn = Connection(server, user=user_str, password=password, authentication=NTLM)
        else:
            conn = Connection(server, user=user_str, password=password)

        if not conn.bind():
            return False, None

        # Best-effort lookup of real display name from LDAP/AD
        display_name: Optional[str] = None
        try:
            bases = []
            if search_base:
                bases.append(search_base)
            info = getattr(server, "info", None)
            if info and getattr(info, "other", None):
                for key in ("defaultNamingContext", "namingContexts"):
                    vals = info.other.get(key) or []
                    for v in vals:
                        if v and v not in bases:
                            bases.append(v)

            safe_u = escape_filter_chars(username)
            search_filter = (
                user_filter_tpl.replace("{username}", safe_u)
                if user_filter_tpl
                else f"(|(sAMAccountName={safe_u})(uid={safe_u})(userPrincipalName={safe_u}*))"
            )
            for base in bases:
                if conn.search(base, search_filter, attributes=["displayName", "cn", "givenName", "sn"]):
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
            print(f"LDAP display name lookup skipped for {username}: {lookup_err}")
        finally:
            try:
                conn.unbind()
            except Exception:
                pass

        return True, display_name

    except Exception as e:
        print(f"LDAP Auth Error for {username}: {e}")
        return False, None


def authenticate_ldap(username, password, session: Session) -> bool:
    ok, _ = authenticate_ldap_with_profile(username, password, session)
    return ok
