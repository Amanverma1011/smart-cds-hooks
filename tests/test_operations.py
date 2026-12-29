"""Settings, shared storage, feedback database, limits, logs. With TEST_REDIS_URL and
TEST_DATABASE_URL set, the storage tests also run on real Redis and PostgreSQL.

Created On 29 December 2026
"""

import asyncio
import os
import subprocess
import sys
import uuid

import pytest
from conftest import FHIR_BASE
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_jwt import AUDIENCE, BODY, EC_KEY, ISSUER, RSA_KEY, jwk, make_token
from test_smart import launch, sign_in

from smartcds import feedback
from smartcds.app import create_app
from smartcds.config import Settings
from smartcds.storage import MemoryStore, RedisStore, StorageError, Vault

REDIS, DATABASE = os.environ.get("TEST_REDIS_URL"), os.environ.get("TEST_DATABASE_URL")
KEY = Fernet.generate_key().decode()
needs_redis = pytest.mark.skipif(not REDIS, reason="needs TEST_REDIS_URL")

SAFE = {
    "environment": "production", "public_base_url": "https://cds.test", "allowed_fhir_servers": (FHIR_BASE,),
    "cds_require_jwt": True, "cds_trusted_issuers": {ISSUER: "https://ehr.test/jwks.json"}, "cors_origins": (),
    "smart_client_id": "app-1",
    "session_keys": (KEY,), "redis_url": "redis://localhost:1/0",
    "database_url": "postgresql+psycopg://u:p@localhost:1/x",
}


# ------------------------------------------------------------------ production settings

def test_safe_production_settings_are_accepted():
    assert Settings(**SAFE).production


@pytest.mark.parametrize(("change", "complaint"), [
    ({"public_base_url": "http://cds.test"}, "PUBLIC_BASE_URL"),
    ({"allowed_fhir_servers": ()}, "ALLOWED_FHIR_SERVERS"),
    ({"allowed_fhir_servers": ("http://fhir.test",)}, "ALLOWED_FHIR_SERVERS"),
    ({"cds_require_jwt": False}, "CDS_REQUIRE_JWT"),
    ({"cds_trusted_issuers": {ISSUER: "http://ehr.test/jwks.json"}}, "CDS_TRUSTED_ISSUERS"),
    ({"cors_origins": ("*",)}, "CORS_ORIGINS"),
    ({"session_keys": ()}, "SESSION_KEYS"),
    ({"smart_client_id": Settings().smart_client_id}, "SMART_CLIENT_ID"),
    ({"redis_url": None}, "REDIS_URL"),
    ({"database_url": "sqlite:///x.db"}, "DATABASE_URL"),
])
def test_production_refuses_unsafe_settings(change, complaint):
    with pytest.raises(ValueError, match=complaint):
        Settings(**{**SAFE, **change})


def test_production_with_nothing_set_does_not_start(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    with pytest.raises(ValueError, match="not safe for production"):
        Settings.from_env()
    monkeypatch.setenv("ENVIRONMENT", "prod")
    with pytest.raises(ValueError, match="ENVIRONMENT"):
        Settings.from_env()


def test_secrets_are_not_in_the_text_of_the_settings():
    shown = repr(Settings(**SAFE, smart_client_secret="hush"))
    assert KEY not in shown and "hush" not in shown and "u:p@" not in shown


def test_api_docs_are_off_in_production(servers):
    with TestClient(create_app(Settings(**SAFE), servers.transport)) as client:
        assert client.get("/docs").status_code == client.get("/openapi.json").status_code == 404
        assert "/docs" not in client.get("/").text


# ------------------------------------------------------------------ storage

@pytest.fixture(params=["memory", pytest.param("redis", marks=needs_redis)])
def on_store(request):
    """Run an async function with a store, in one event loop."""
    def run(work):
        async def main():
            store = RedisStore(REDIS) if request.param == "redis" else MemoryStore()
            try:
                return await work(store)
            finally:
                await store.close()
        return asyncio.run(main())
    return run


def test_store_accepts_a_key_once(on_store):
    key = uuid.uuid4().hex

    async def work(store):
        return await asyncio.gather(*(store.add(key, b"1", 60) for _ in range(50)))
    assert sum(on_store(work)) == 1


def test_entries_expire(on_store):
    key = uuid.uuid4().hex

    async def work(store):
        await store.add(key, b"1", 1)
        before = await store.get(key)
        await asyncio.sleep(1.2)
        return before, await store.get(key), await store.add(key, b"2", 5)
    assert on_store(work) == (b"1", None, True)


def test_vault_hides_tokens_and_allows_a_key_change(on_store):
    secret, old, new = uuid.uuid4().hex, Fernet.generate_key().decode(), Fernet.generate_key().decode()

    async def work(store):
        await Vault(store, (old,)).put("session", secret, {"access_token": "very-secret"}, 60)
        raw = await store.get(Vault._key("session", secret))
        both = await Vault(store, (new, old)).get("session", secret)
        only_new = await Vault(store, (new,)).get("session", secret)
        return raw, both, only_new, *[await Vault(store, (old,)).pop("session", secret) for _ in range(2)]
    raw, rotated, wrong_key, first, second = on_store(work)
    assert b"very-secret" not in raw and secret not in Vault._key("session", secret)
    assert rotated == first == {"access_token": "very-secret"}
    assert wrong_key is None and second is None


def test_full_memory_store_refuses_instead_of_forgetting():
    async def work():
        store = MemoryStore(max_items=2)
        await store.add("a", b"", 60)
        await store.add("b", b"", 60)
        await store.add("c", b"", 60)
    with pytest.raises(StorageError):
        asyncio.run(work())


@needs_redis
def test_two_instances_share_replay_protection_and_sessions(servers):
    servers.jwks = {"keys": [jwk(RSA_KEY, "rsa-1", "RS384"), jwk(EC_KEY, "ec-1", "ES384")]}
    settings = Settings(public_base_url="http://testserver", cds_require_jwt=True, redis_url=REDIS, session_keys=(KEY,),
                        cds_trusted_issuers={ISSUER: "https://ehr.test/jwks.json"})
    with TestClient(create_app(settings, servers.transport), follow_redirects=False) as one, \
            TestClient(create_app(settings, servers.transport), follow_redirects=False) as two:
        token = {"Authorization": f"Bearer {make_token()}"}
        assert one.post(AUDIENCE, json=BODY, headers=token).status_code == 200
        assert two.post(AUDIENCE, json=BODY, headers=token).status_code == 401
        params, _ = launch(one)
        two.cookies = one.cookies
        assert sign_in(two, params)


def test_without_storage_signed_requests_are_refused(servers):
    servers.jwks = {"keys": [jwk(RSA_KEY, "rsa-1", "RS384")]}
    settings = Settings(public_base_url="http://testserver", cds_require_jwt=True, redis_url="redis://127.0.0.1:1/0",
                        cds_trusted_issuers={ISSUER: "https://ehr.test/jwks.json"})
    with TestClient(create_app(settings, servers.transport)) as client:
        response = client.post(AUDIENCE, json=BODY, headers={"Authorization": f"Bearer {make_token()}"})
        assert response.status_code == 503 and response.headers["retry-after"] == "5"
        assert client.get("/readyz").status_code == 503
        assert client.get("/livez").status_code == 200


# ------------------------------------------------------------------ feedback database

@pytest.fixture(params=["sqlite", pytest.param("postgresql", marks=pytest.mark.skipif(
    not DATABASE, reason="needs TEST_DATABASE_URL"))])
def database(request, tmp_path):
    engine = feedback.make_engine(DATABASE if request.param == "postgresql" else f"sqlite:///{tmp_path}/t.db")
    with engine.begin() as connection:
        for table in ("feedback", "alembic_version"):
            connection.execute(text(f"DROP TABLE IF EXISTS {table}"))
    yield engine
    engine.dispose()


def answer(card, outcome="overridden"):
    return feedback.FeedbackItem(card=card, outcome=outcome, outcomeTimestamp="2026-12-01T10:00:00Z")


def test_migration_creates_the_tables_and_can_run_again(database):
    feedback.migrate(database)
    feedback.migrate(database)
    assert feedback.record(database, "s", [answer("a"), answer("b", "accepted")]) == 2
    assert feedback.record(database, "s", [answer("a"), answer("c")]) == 1  # "a" was sent before
    assert feedback.report(database) == [{"service": "s", "total": 3, "overridden": 2}]


def test_migrations_match_the_code(database):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    feedback.migrate(database)
    with database.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), feedback.metadata) == []


def test_several_instances_can_migrate_at_once(database):
    if database.dialect.name != "postgresql":
        pytest.skip("only PostgreSQL has several writers")
    command = [sys.executable, "-m", "smartcds", "migrate"]
    started = [subprocess.Popen(command, env={**os.environ, "DATABASE_URL": str(DATABASE)}) for _ in range(4)]
    assert [p.wait(timeout=60) for p in started] == [0, 0, 0, 0]
    assert feedback.report(database) == []


def test_feedback_database_down_does_not_stop_the_checks(servers):
    settings = Settings(public_base_url="http://testserver", database_url="postgresql+psycopg://u:p@127.0.0.1:1/x")
    with TestClient(create_app(settings, servers.transport)) as client:
        body = {"feedback": [{"card": "a", "outcome": "accepted", "outcomeTimestamp": "2026-12-01T10:00:00Z"}]}
        assert client.post("/cds-services/care-gaps/feedback", json=body).status_code == 503
        assert client.post("/cds-services/cha2ds2-vasc", json=BODY).status_code == 200
        ready = client.get("/readyz")
        assert ready.status_code == 200 and ready.json()["database"] == "down"
