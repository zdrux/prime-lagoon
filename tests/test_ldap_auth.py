from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from ldap3 import DSA, NONE

from app.services import auth


def _make_cfg(**overrides):
    base = {
        "LDAP_HOST": "ad.example.com",
        "LDAP_PORT": "636",
        "LDAP_USE_SSL": "True",
        "LDAP_AUTH_TYPE": "SIMPLE",
        "LDAP_USER_DOMAIN": "ad",
        "LDAP_USER_SEARCH_BASE": "",
        "LDAP_SEARCH_TIMEOUT": "30",
    }
    base.update(overrides)
    return base


def test_login_disables_referrals_sets_timeouts_and_skips_system_contexts():
    captured_server = {}
    captured_conn = {}
    search_calls = []

    class FakeServer:
        def __init__(self, host, **kwargs):
            captured_server["host"] = host
            captured_server.update(kwargs)
            self.info = SimpleNamespace(
                other={
                    "defaultNamingContext": ["DC=ad,DC=example,DC=com"],
                    "namingContexts": [
                        "DC=ad,DC=example,DC=com",
                        "CN=Configuration,DC=ad,DC=example,DC=com",
                        "CN=Schema,CN=Configuration,DC=ad,DC=example,DC=com",
                        "DC=ForestDnsZones,DC=ad,DC=example,DC=com",
                        "DC=DomainDnsZones,DC=ad,DC=example,DC=com",
                    ],
                }
            )

    class FakeEntry:
        def __init__(self):
            self.displayName = SimpleNamespace(value="Jane Doe")
            self.cn = SimpleNamespace(value="jdoe")
            self.givenName = SimpleNamespace(value="Jane")
            self.sn = SimpleNamespace(value="Doe")

        def __contains__(self, item):
            return item in ("displayName", "cn", "givenName", "sn")

    class FakeConnection:
        def __init__(self, server, **kwargs):
            captured_conn.update(kwargs)
            self.result = {"description": "success"}
            self.entries = []
            self.unbound = False

        def bind(self):
            return True

        def search(self, base, search_filter, **kwargs):
            search_calls.append((base, search_filter, kwargs))
            self.entries = [FakeEntry()]
            return True

        def unbind(self):
            self.unbound = True

    with (
        patch.object(auth, "get_ldap_config", return_value=_make_cfg()),
        patch.object(auth, "Server", FakeServer),
        patch.object(auth, "Connection", FakeConnection),
    ):
        ok, display_name = auth.authenticate_ldap_with_profile("jdoe", "secret", MagicMock())

    assert ok is True
    assert display_name == "Jane Doe"
    assert captured_server["get_info"] == DSA
    assert captured_server["connect_timeout"] == auth.LOGIN_CONNECT_TIMEOUT_MAX
    assert captured_conn["user"] == "ad\\jdoe"
    assert captured_conn["auto_referrals"] is False
    assert captured_conn["receive_timeout"] == auth.LOGIN_RECEIVE_TIMEOUT_MAX
    assert len(search_calls) == 1
    assert search_calls[0][0] == "DC=ad,DC=example,DC=com"
    assert search_calls[0][2]["size_limit"] == 1
    assert search_calls[0][2]["time_limit"] == auth.LOGIN_PROFILE_SEARCH_TIMEOUT_MAX


def test_login_uses_none_get_info_when_search_base_configured_and_avoids_double_prefix():
    captured_server = {}
    captured_conn = {}

    class FakeServer:
        def __init__(self, host, **kwargs):
            captured_server.update(kwargs)
            self.info = None

    class FakeConnection:
        def __init__(self, server, **kwargs):
            captured_conn.update(kwargs)
            self.result = {"description": "success"}
            self.entries = []

        def bind(self):
            return True

        def search(self, base, search_filter, **kwargs):
            return False

        def unbind(self):
            pass

    with (
        patch.object(
            auth,
            "get_ldap_config",
            return_value=_make_cfg(LDAP_USER_SEARCH_BASE="OU=Users,DC=ad,DC=example,DC=com"),
        ),
        patch.object(auth, "Server", FakeServer),
        patch.object(auth, "Connection", FakeConnection),
    ):
        ok, display_name = auth.authenticate_ldap_with_profile("ad\\jdoe", "secret", MagicMock())

    assert ok is True
    assert display_name is None
    assert captured_server["get_info"] == NONE
    assert captured_conn["user"] == "ad\\jdoe"


def test_login_succeeds_even_if_profile_search_times_out(caplog):
    class FakeServer:
        def __init__(self, host, **kwargs):
            self.info = SimpleNamespace(other={"defaultNamingContext": ["DC=ad,DC=example,DC=com"]})

    class FakeConnection:
        def __init__(self, server, **kwargs):
            self.result = {"description": "success"}
            self.entries = []

        def bind(self):
            return True

        def search(self, base, search_filter, **kwargs):
            raise TimeoutError("socket timed out")

        def unbind(self):
            pass

    with (
        patch.object(auth, "get_ldap_config", return_value=_make_cfg()),
        patch.object(auth, "Server", FakeServer),
        patch.object(auth, "Connection", FakeConnection),
        caplog.at_level("WARNING"),
    ):
        ok, display_name = auth.authenticate_ldap_with_profile("jdoe", "secret", MagicMock())

    assert ok is True
    assert display_name is None
    assert "LDAP display name lookup skipped for jdoe" in caplog.text


def test_failed_bind_logs_warning(caplog):
    class FakeServer:
        def __init__(self, host, **kwargs):
            self.info = None

    class FakeConnection:
        def __init__(self, server, **kwargs):
            self.result = {"description": "invalidCredentials"}

        def bind(self):
            return False

        def unbind(self):
            pass

    with (
        patch.object(auth, "get_ldap_config", return_value=_make_cfg()),
        patch.object(auth, "Server", FakeServer),
        patch.object(auth, "Connection", FakeConnection),
        caplog.at_level("WARNING"),
    ):
        ok, display_name = auth.authenticate_ldap_with_profile("jdoe", "badpw", MagicMock())

    assert ok is False
    assert display_name is None
    assert "LDAP bind failed for jdoe" in caplog.text
