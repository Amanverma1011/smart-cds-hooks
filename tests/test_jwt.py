"""Tests of JWT verification.

Created On 6 November 2026
"""

import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from factories import bundle, condition, patient
from fastapi.testclient import TestClient

from smartcds.app import create_app
from smartcds.config import Settings

ISSUER = "https://ehr.test"
AUDIENCE = "http://testserver/cds-services/cha2ds2-vasc"
RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
EC_KEY = ec.generate_private_key(ec.SECP384R1())
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwk(private_key, kid, alg):
    algorithm = jwt.algorithms.RSAAlgorithm if alg.startswith("RS") else jwt.algorithms.ECAlgorithm
    data = algorithm.to_jwk(private_key.public_key(), as_dict=True)
    return {**data, "kid": kid, "alg": alg, "use": "sig"}


def make_token(key=RSA_KEY, kid="rsa-1", alg="RS384", **overrides):
    now = int(time.time())
    claims = {"iss": ISSUER, "sub": "client-1", "aud": AUDIENCE, "exp": now + 300, "iat": now,
              "jti": str(uuid.uuid4()), **overrides}
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm=alg, headers={"kid": kid})


@pytest.fixture
def secured(servers):
    servers.jwks = {"keys": [jwk(RSA_KEY, "rsa-1", "RS384"), jwk(EC_KEY, "ec-1", "ES384")]}
    settings = Settings(public_base_url="http://testserver", cds_require_jwt=True,
                        cds_trusted_issuers={ISSUER: "https://ehr.test/jwks.json"})
    with TestClient(create_app(settings, servers.transport)) as client:
        yield client


BODY = {"hook": "patient-view", "hookInstance": "h1", "context": {"patientId": "p1"},
        "prefetch": {"patient": patient(), "conditions": bundle(condition("I48.0")), "medications": bundle()}}


def call(client, token=None, path="/cds-services/cha2ds2-vasc"):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post(path, json=BODY, headers=headers)


def test_valid_rs384_and_es384_tokens(secured):
    assert call(secured, make_token()).status_code == 200
    assert call(secured, make_token(EC_KEY, "ec-1", "ES384")).status_code == 200


def test_missing_token(secured):
    response = call(secured)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("token_factory", [
    lambda: make_token(aud="http://testserver/cds-services/care-gaps"),
    lambda: make_token(iss="https://attacker.test"),
    lambda: make_token(exp=int(time.time()) - 120),
    lambda: make_token(jti=None),
    lambda: make_token(exp=int(time.time()) + 90_000),   # valid for more than a day
    lambda: make_token(OTHER_KEY),                       # signed by a key the issuer doesn't publish
    lambda: make_token(kid="unknown-kid"),
    lambda: jwt.encode({"iss": ISSUER, "aud": AUDIENCE, "exp": int(time.time()) + 60, "iat": int(time.time()),
                        "jti": "x"}, "a-shared-secret-that-is-32-bytes-long!", algorithm="HS256"),
    lambda: "not-a-jwt",
])
def test_rejected_tokens(secured, token_factory):
    assert call(secured, token_factory()).status_code == 401


def test_replayed_jti_is_rejected(secured):
    token = make_token()
    assert call(secured, token).status_code == 200
    assert call(secured, token).status_code == 401


def test_jwks_is_cached(secured, servers):
    call(secured, make_token())
    call(secured, make_token())
    jwks_calls = [r for r in servers.requests if str(r.url).endswith("jwks.json")]
    assert len(jwks_calls) == 1


def test_unknown_keys_do_not_flood_the_issuer(secured, servers):
    for n in range(20):
        assert call(secured, make_token(kid=f"made-up-{n}")).status_code == 401
    assert len([r for r in servers.requests if str(r.url).endswith("jwks.json")]) == 1


def test_known_keys_survive_a_short_outage_of_the_issuer(secured, servers, monkeypatch):
    assert call(secured, make_token()).status_code == 200
    servers.jwks = {"not": "keys"}
    later = time.monotonic() + 900
    monkeypatch.setattr("smartcds.security.time.monotonic", lambda: later)
    assert call(secured, make_token()).status_code == 200
    much_later = later + 7200
    monkeypatch.setattr("smartcds.security.time.monotonic", lambda: much_later)
    assert call(secured, make_token()).status_code == 401


def test_discovery_stays_public(secured):
    assert secured.get("/cds-services").status_code == 200


def test_require_jwt_needs_issuers():
    with pytest.raises(ValueError):
        Settings(cds_require_jwt=True)
