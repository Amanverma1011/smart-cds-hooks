"""Runtime settings, read from environment variables (see .env.example).

With ENVIRONMENT=production the service refuses to start on an unsafe setting. The Docker image
sets it, so a forgotten variable stops a deployment instead of opening it.

Created On 6 November 2026
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from cryptography.fernet import Fernet

from .fhir import is_plain_url

DEMO_CLIENT_ID = "smart-cds-demo"
DEFAULT_SCOPES = (
    "launch launch/patient patient/Patient.read patient/Condition.read patient/Observation.read "
    "patient/MedicationRequest.read patient/AllergyIntolerance.read"
)


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _list(name: str, default: str = "") -> tuple[str, ...]:
    return tuple(item.strip().rstrip("/") for item in _env(name, default).split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    environment: str = "development"
    # public url of this service. used for the smart redirect uri and the jwt audience check.
    public_base_url: str = "http://localhost:8000"
    smart_client_id: str = DEMO_CLIENT_ID
    smart_client_secret: str | None = field(default=None, repr=False)  # only for confidential clients
    smart_scopes: str = DEFAULT_SCOPES
    # sites that may show the smart app in a frame. empty means none: the app opens in its own tab.
    frame_ancestors: tuple[str, ...] = ()
    # fhir servers this app may call. empty means any, which production refuses.
    allowed_fhir_servers: tuple[str, ...] = ()
    # cds hooks: require a signed jwt from the calling ehr, and which issuers to trust.
    cds_require_jwt: bool = False
    cds_trusted_issuers: dict[str, str] = field(default_factory=dict)  # issuer -> jwks url
    cors_origins: tuple[str, ...] = ("*",)
    http_timeout_seconds: float = 5.0
    # a clinician is waiting. after this the check is reported as not completed.
    cds_deadline_seconds: float = 8.0
    max_body_bytes: int = 5 * 1024 * 1024
    session_ttl_seconds: int = 3600
    # fernet keys for the sessions, newest first. more than one allows changing the key.
    session_keys: tuple[str, ...] = field(default=(), repr=False)
    redis_url: str | None = field(default=None, repr=False)  # none: memory of this process
    database_url: str | None = field(default=None, repr=False)  # none: sqlite in memory

    def __post_init__(self) -> None:
        if self.cds_require_jwt and not self.cds_trusted_issuers:
            raise ValueError("CDS_REQUIRE_JWT=true needs CDS_TRUSTED_ISSUERS")
        if self.environment not in ("development", "production"):
            raise ValueError("ENVIRONMENT must be development or production")
        if bad := [u for u in self.allowed_fhir_servers if not is_plain_url(u)]:
            raise ValueError(f"ALLOWED_FHIR_SERVERS has an invalid URL: {bad[0]}")
        for key in self.session_keys:
            try:
                Fernet(key)
            except ValueError:
                raise ValueError("SESSION_KEYS must be Fernet keys; create one with `smartcds new-key`") from None
        if self.production and (problems := self._unsafe()):
            raise ValueError("not safe for production:\n- " + "\n- ".join(problems))

    def _unsafe(self) -> list[str]:
        checks = {
            "PUBLIC_BASE_URL must start with https://": self.secure_cookies,
            "ALLOWED_FHIR_SERVERS must list the FHIR servers, all https": bool(self.allowed_fhir_servers)
            and all(u.startswith("https://") for u in self.allowed_fhir_servers),
            "CDS_REQUIRE_JWT must be true": self.cds_require_jwt,
            "CDS_TRUSTED_ISSUERS must use https JWKS addresses": bool(self.cds_trusted_issuers)
            and all(u.startswith("https://") for u in self.cds_trusted_issuers.values()),
            "CORS_ORIGINS must not be *": "*" not in self.cors_origins,
            "FRAME_ANCESTORS must be https origins": all(o.startswith("https://") for o in self.frame_ancestors),
            "SMART_CLIENT_ID is missing": self.smart_client_id != DEMO_CLIENT_ID,
            "SESSION_KEYS is missing": bool(self.session_keys),
            "REDIS_URL is missing": bool(self.redis_url),
            "DATABASE_URL must point to PostgreSQL": (self.database_url or "").startswith("postgresql"),
        }
        return [problem for problem, ok in checks.items() if not ok]

    @property
    def production(self) -> bool:
        return self.environment == "production"

    @property
    def redirect_uri(self) -> str:
        return f"{self.public_base_url.rstrip('/')}/app/callback"

    @property
    def secure_cookies(self) -> bool:
        return self.public_base_url.startswith("https://")

    def fhir_server_allowed(self, url: str) -> bool:
        if not is_plain_url(url):
            return False
        if not self.allowed_fhir_servers:
            return True
        url = url.rstrip("/")
        return any(url == allowed or url.startswith(allowed + "/") for allowed in self.allowed_fhir_servers)

    @classmethod
    def from_env(cls) -> Settings:
        environment = _env("ENVIRONMENT", cls.environment)
        issuers = _env("CDS_TRUSTED_ISSUERS")
        try:
            trusted = json.loads(issuers) if issuers else {}
        except ValueError:
            raise ValueError('CDS_TRUSTED_ISSUERS must be JSON like {"issuer": "jwks-url"}') from None
        return cls(
            environment=environment,
            public_base_url=_env("PUBLIC_BASE_URL", cls.public_base_url).rstrip("/"),
            smart_client_id=_env("SMART_CLIENT_ID", cls.smart_client_id),
            smart_client_secret=_env("SMART_CLIENT_SECRET") or None,
            smart_scopes=_env("SMART_SCOPES", DEFAULT_SCOPES),
            frame_ancestors=_list("FRAME_ANCESTORS"),
            allowed_fhir_servers=_list("ALLOWED_FHIR_SERVERS"),
            cds_require_jwt=_env("CDS_REQUIRE_JWT", "false").lower() in ("1", "true", "yes"),
            cds_trusted_issuers=trusted,
            cors_origins=_list("CORS_ORIGINS", "" if environment == "production" else "*"),
            http_timeout_seconds=float(_env("HTTP_TIMEOUT_SECONDS", str(cls.http_timeout_seconds))),
            cds_deadline_seconds=float(_env("CDS_DEADLINE_SECONDS", str(cls.cds_deadline_seconds))),
            max_body_bytes=int(_env("MAX_BODY_BYTES", str(cls.max_body_bytes))),
            session_ttl_seconds=int(_env("SESSION_TTL_SECONDS", str(cls.session_ttl_seconds))),
            session_keys=tuple(k.strip() for k in _env("SESSION_KEYS").split(",") if k.strip()),
            redis_url=_env("REDIS_URL") or None,
            database_url=_env("DATABASE_URL") or None,
        )
