"""Runtime settings, read from environment variables (see .env.example)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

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
    # Public URL of this service. Used for the SMART redirect URI and the JWT audience check.
    public_base_url: str = "http://localhost:8000"
    smart_client_id: str = "smart-cds-demo"
    smart_client_secret: str | None = None  # set only for confidential clients
    smart_scopes: str = DEFAULT_SCOPES
    # FHIR servers this app may call. Empty means any (fine for local demos, not for production).
    allowed_fhir_servers: tuple[str, ...] = ()
    # CDS Hooks: require a signed JWT from the calling EHR, and which issuers to trust.
    cds_require_jwt: bool = False
    cds_trusted_issuers: dict[str, str] = field(default_factory=dict)  # issuer -> JWKS URL
    cors_origins: tuple[str, ...] = ("*",)
    http_timeout_seconds: float = 15.0
    session_ttl_seconds: int = 3600

    def __post_init__(self) -> None:
        if self.cds_require_jwt and not self.cds_trusted_issuers:
            raise ValueError("CDS_REQUIRE_JWT=true needs CDS_TRUSTED_ISSUERS")

    @property
    def redirect_uri(self) -> str:
        return f"{self.public_base_url.rstrip('/')}/app/callback"

    @property
    def secure_cookies(self) -> bool:
        return self.public_base_url.startswith("https://")

    def fhir_server_allowed(self, url: str) -> bool:
        if not url.startswith(("http://", "https://")):
            return False
        if not self.allowed_fhir_servers:
            return True
        url = url.rstrip("/")
        return any(url == allowed or url.startswith(allowed + "/") for allowed in self.allowed_fhir_servers)

    @classmethod
    def from_env(cls) -> Settings:
        issuers = _env("CDS_TRUSTED_ISSUERS")
        return cls(
            public_base_url=_env("PUBLIC_BASE_URL", cls.public_base_url).rstrip("/"),
            smart_client_id=_env("SMART_CLIENT_ID", cls.smart_client_id),
            smart_client_secret=_env("SMART_CLIENT_SECRET") or None,
            smart_scopes=_env("SMART_SCOPES", DEFAULT_SCOPES),
            allowed_fhir_servers=_list("ALLOWED_FHIR_SERVERS"),
            cds_require_jwt=_env("CDS_REQUIRE_JWT", "false").lower() in ("1", "true", "yes"),
            cds_trusted_issuers=json.loads(issuers) if issuers else {},
            cors_origins=_list("CORS_ORIGINS", "*") or ("*",),
            http_timeout_seconds=float(_env("HTTP_TIMEOUT_SECONDS", "15")),
            session_ttl_seconds=int(_env("SESSION_TTL_SECONDS", "3600")),
        )
