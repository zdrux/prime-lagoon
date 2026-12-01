import asyncio
import httpx
from sqlmodel import Session, SQLModel, create_engine

from app.database import get_session
from app.dependencies import get_current_user, get_current_user_optional
from app.main import app
from app.models import AppConfig, User
from app.services import ldap_tools


def test_ldap_tools_domains_and_ephemeral_sessions(tmp_path, monkeypatch):
    db_path = tmp_path / "ldap_tools.db"
    engine = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)

    with Session(engine) as session:
        session.add(AppConfig(key="LDAP_HOST", value="ldap1.example.corp"))
        session.add(AppConfig(key="LDAP_PORT", value="636"))
        session.add(AppConfig(key="LDAP_USE_SSL", value="True"))
        session.add(AppConfig(key="LDAP_USER_DOMAIN", value="CORP"))
        session.commit()

    def override_session():
        with Session(engine) as session:
            yield session

    admin_user = User(username="tools-admin", role="admin", is_admin=True)
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_current_user_optional] = lambda: admin_user

    try:
        async def request(method, path, **kwargs):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                return await client.request(method, path, **kwargs)

        # Tools page renders
        page = asyncio.run(request("GET", "/tools"))
        assert page.status_code == 200
        assert "LDAP Lookup" in page.text

        # Primary domain auto-listed
        res = asyncio.run(request("GET", "/api/tools/ldap/domains"))
        assert res.status_code == 200
        domains = res.json()
        assert len(domains) == 1
        assert domains[0]["id"] == "primary"
        assert domains[0]["session"]["connected"] is False

        # Admin saves an additional domain
        put_res = asyncio.run(request("PUT", "/api/tools/ldap/domains", json={
            "domains": [{
                "name": "Admin Forest",
                "host": "ldap2.example.corp",
                "port": 636,
                "use_ssl": True,
                "auth_type": "SIMPLE",
                "domain_prefix": "ADM",
                "search_base": "DC=adm,DC=example,DC=corp",
            }]
        }))
        assert put_res.status_code == 200
        saved = put_res.json()["domains"]
        assert len(saved) == 1
        extra_id = saved[0]["id"]

        # Both domains now listed
        res2 = asyncio.run(request("GET", "/api/tools/ldap/domains"))
        assert len(res2.json()) == 2

        # Mock LDAP bind to test 30-min in-memory session & disconnect
        class _DummyConn:
            def unbind(self):
                pass

        monkeypatch.setattr(ldap_tools, "_open_connection", lambda domain, u, p, **kw: (object(), _DummyConn()))
        conn_res = asyncio.run(request("POST", "/api/tools/ldap/connect", json={
            "domain_id": extra_id,
            "username": "jdoe",
            "password": "secret-password",
        }))
        assert conn_res.status_code == 200
        assert conn_res.json()["connected"] is True
        assert conn_res.json()["expires_in_seconds"] == ldap_tools.LDAP_TOOLS_SESSION_TTL_SECONDS

        # Credentials retrievable in memory, then cleared on disconnect
        u, p, base = ldap_tools._get_active_creds("tools-admin", extra_id)
        assert u == "jdoe"
        assert p == "secret-password"
        assert base == "DC=adm,DC=example,DC=corp"

        disc_res = asyncio.run(request("POST", "/api/tools/ldap/disconnect", json={"domain_id": extra_id}))
        assert disc_res.status_code == 200
        assert ldap_tools.get_session_status("tools-admin", extra_id)["connected"] is False
    finally:
        ldap_tools.disconnect_ldap_session("tools-admin")
        app.dependency_overrides.clear()
        engine.dispose()
