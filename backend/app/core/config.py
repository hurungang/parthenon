"""Application configuration via Pydantic BaseSettings."""
import os
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import AliasChoices, BaseModel, Field, ValidationInfo, field_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

_REPO_ROOT = Path(__file__).parent.parent.parent.parent


def _app_yaml_path() -> str:
    """Return path to config/app.yaml (static defaults checked into git)."""
    return os.environ.get(
        "APP_YAML_PATH", str(_REPO_ROOT / "config" / "app.yaml")
    )


# Lower bounds (seconds, except the byte cap) for the conversational turn
# resume settings — operator-supplied values below these are clamped up.
_CONVERSATION_TURN_SETTING_MINIMUMS: dict[str, int] = {
    "conversation_turn_resume_ttl_seconds": 30,
    "conversation_turn_checkpoint_max_bytes": 1024,
    "conversation_turn_claim_ttl_seconds": 1,
    "conversation_turn_checkpoint_purge_after_seconds": 60,
}
 

# ---------------------------------------------------------------------------
# Telemetry — exporter type enum and per-exporter option models
# ---------------------------------------------------------------------------


class TelemetryExporterType(str, Enum):
    """Identifies which export target is active."""

    console = "console"
    file = "file"
    otlp = "otlp"
    logfire = "logfire"
    custom = "custom"


class OtlpExporterOptions(BaseModel):
    """Options for the OTLP (OpenTelemetry Protocol) exporter."""

    endpoint: str = "http://localhost:4317"
    protocol: Literal["grpc", "http"] = "grpc"
    insecure: bool = True


class FileExporterOptions(BaseModel):
    """Options for the rotating-file exporter."""

    path: str = "logs/otel.log"
    max_bytes: int = 10 * 1024 * 1024  # 10 MB
    backup_count: int = 5


class LogfireExporterOptions(BaseModel):
    """Options for the Logfire exporter."""

    token: str | None = None


class CustomExporterOptions(BaseModel):
    """Options for a custom OTLP-HTTP endpoint."""

    endpoint: str = "http://localhost:4318"


# ---------------------------------------------------------------------------
# TelemetrySettings — central config model embedded in Settings
# ---------------------------------------------------------------------------


class TelemetrySettings(BaseModel):
    """All telemetry configuration options.

    Fields are intentionally a ``BaseModel`` (not ``BaseSettings``) so the
    whole block nests cleanly as a single ``telemetry`` field on ``Settings``.
    """

    # Active export targets — can list multiple simultaneously
    exporters: list[TelemetryExporterType] = Field(
        default_factory=lambda: [TelemetryExporterType.otlp]
    )

    # Signal enable flags
    traces_enabled: bool = True
    metrics_enabled: bool = True
    logs_enabled: bool = True

    # Service name forwarded to OTEL SDK resource
    service_name: str = "parthenon-api"

    # Per-exporter options
    otlp: OtlpExporterOptions = Field(default_factory=OtlpExporterOptions)
    file: FileExporterOptions = Field(default_factory=FileExporterOptions)
    logfire: LogfireExporterOptions = Field(default_factory=LogfireExporterOptions)
    custom: CustomExporterOptions = Field(default_factory=CustomExporterOptions)

    # Component → log level map; "root" maps to the root logger
    log_levels: dict[str, str] = Field(
        default_factory=lambda: {
            "root": "INFO",
        }
    )

    # Dedicated control for httpx / httpcore log verbosity.
    # Defaults to WARNING (silent in normal operation).
    # Set TELEMETRY__HTTP_CLIENT_LOG_LEVEL=DEBUG to see full HTTP wire traffic.
    http_client_log_level: str = Field(default="WARNING")

    @field_validator("log_levels", mode="before")
    @classmethod
    def validate_log_levels(cls, v: dict[str, str]) -> dict[str, str]:
        valid_levels = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        for component, level in v.items():
            if level.upper() not in valid_levels:
                raise ValueError(
                    f"Invalid log level '{level}' for component '{component}'. "
                    f"Must be one of: {', '.join(sorted(valid_levels))}"
                )
        return {k: lv.upper() for k, lv in v.items()}

    @field_validator("http_client_log_level", mode="before")
    @classmethod
    def validate_http_client_log_level(cls, v: str) -> str:
        valid_levels = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if v.upper() not in valid_levels:
            raise ValueError(
                f"Invalid http_client_log_level '{v}'. "
                f"Must be one of: {', '.join(sorted(valid_levels))}"
            )
        return v.upper()


class CredentialVaultKeyStrength(str, Enum):
    """Safety classification of the configured credential-vault master key."""

    #: No key configured at all.
    missing = "missing"
    #: A shipped/example/replace-me value — never acceptable in production.
    placeholder = "placeholder"
    #: Structurally present but below strength (short or trivially low entropy).
    weak = "weak"
    #: Structurally sound.
    safe = "safe"


#: Exact shipped defaults that must be treated as placeholders.
_PLACEHOLDER_VAULT_KEYS: frozenset[str] = frozenset(
    {"change-me-32-byte-key-for-aes256!"}
)
#: Substrings that mark a configured value as a placeholder.
_PLACEHOLDER_KEY_MARKERS: tuple[str, ...] = (
    "change-me",
    "changeme",
    "replace-me",
    "placeholder",
    "example-key",
    "default-key",
)


def classify_credential_vault_key(
    key: str | None,
) -> CredentialVaultKeyStrength:
    """Classify an external master-key value for startup safety.

    Pure and value-free: accepts a raw configured value (``None`` allowed) and
    returns only its :class:`CredentialVaultKeyStrength`. Phase 7 startup
    validation consumes this so it can run against configuration objects that
    do not expose the :class:`Settings` property (tests use simple stand-ins).
    The key itself is never returned or logged.
    """
    if not key:
        return CredentialVaultKeyStrength.missing
    lowered = key.lower()
    if key in _PLACEHOLDER_VAULT_KEYS or any(
        marker in lowered for marker in _PLACEHOLDER_KEY_MARKERS
    ):
        return CredentialVaultKeyStrength.placeholder
    encoded = key.encode("utf-8")
    if len(encoded) < 32:
        return CredentialVaultKeyStrength.weak
    # Obvious low entropy: all-identical characters or a very small
    # character alphabet (e.g. "aaaa...", "ababab...").
    if len(set(encoded)) < 8:
        return CredentialVaultKeyStrength.weak
    return CredentialVaultKeyStrength.safe


class _SparseYamlSource(YamlConfigSettingsSource):
    """YamlConfigSettingsSource that drops null/empty template placeholders.

    Bare YAML keys (``provider_type:``) parse as ``None``; we treat those as
    "not set" so they don't shadow field defaults or env-var values.
    """

    def __call__(self) -> dict[str, Any]:
        data = super().__call__()
        return {k: v for k, v in data.items() if v is not None and v != ""}


# ---------------------------------------------------------------------------
# Runtime helper: detect which source resolved a value
# ---------------------------------------------------------------------------


def _load_yaml_keys(yaml_path: str) -> set[str]:
    """Return the set of top-level keys present in a YAML file.

    Returns an empty set if the file does not exist or is empty.
    """
    try:
        with open(yaml_path, "r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh)
    except Exception:
        return set()
    if isinstance(raw, dict):
        return {k for k, v in raw.items() if v is not None and v != ""}
    return set()

class Settings(BaseSettings):
    """Platform-wide settings loaded from environment variables and app.yaml.

    Priority order (highest to lowest):
    1. Environment variable / .env file
    2. config/app.yaml (application-wide static defaults)
    3. Hard-coded field default
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_nested_delimiter="__",
    )

    # Application
    app_name: str = "Parthenon AI Harness"
    app_version: str = "0.1.0"
    environment: Literal["development", "test", "production"] = "development"
    debug: bool = False

    # Database
    database_url: str = Field(
        default="postgresql+asyncpg://parthenon:parthenon@localhost:5432/parthenon"
    )
    db_pool_size: int = 10
    db_max_overflow: int = 20

    # Per-component PostgreSQL fields (override database_url when set)
    postgres_host: str | None = Field(default=None)
    postgres_port: int | None = Field(default=None)
    postgres_user: str | None = Field(default=None)
    postgres_password: str | None = Field(default=None)
    postgres_db: str | None = Field(default=None)

    @property
    def computed_database_url(self) -> str:
        """Return the composed database URL from per-component env vars.

        When any per-component PostgreSQL env var is set, composes a full
        ``postgresql+asyncpg://`` URL.  Falls back to ``database_url``
        when no per-component vars are present.
        """
        if any(
            getattr(self, f) is not None
            for f in ("postgres_host", "postgres_port", "postgres_user", "postgres_password", "postgres_db")
        ):
            host = self.postgres_host or "localhost"
            port = self.postgres_port or 5432
            user = self.postgres_user or "parthenon"
            password = self.postgres_password or ""
            db = self.postgres_db or "parthenon"
            return (
                f"postgresql+asyncpg://{user}:{password}@{host}:{port}/{db}"
            )
        return self.database_url

    # Redis
    redis_url: str = Field(default="redis://localhost:6379/0")

    # Per-component Redis fields (override redis_url when set)
    redis_host: str | None = Field(default=None)
    redis_port: int | None = Field(default=None)
    redis_password: str | None = Field(default=None)
    redis_db: int | None = Field(default=None)

    @property
    def computed_redis_url(self) -> str:
        """Return the composed Redis URL from per-component env vars.

        When any per-component Redis env var is set, composes a full
        ``redis://`` URL.  Falls back to ``redis_url`` when no
        per-component vars are present.
        """
        if any(
            getattr(self, f) is not None
            for f in ("redis_host", "redis_port", "redis_password", "redis_db")
        ):
            host = self.redis_host or "localhost"
            port = self.redis_port or 6379
            db = self.redis_db if self.redis_db is not None else 0
            password_segment = f":{self.redis_password}@" if self.redis_password else ""
            # If no password, don't include the colon
            if password_segment == ":None@":
                password_segment = "@"
            return f"redis://{password_segment}{host}:{port}/{db}" if self.redis_password else f"redis://{host}:{port}/{db}"
        return self.redis_url

    # Auth / OIDC
    oidc_provider_url: str = Field(default="http://localhost:8080/realms/parthenon")
    secret_key: str = Field(default="change-me-in-production")
    jwt_algorithm: str = Field(default="RS256")
    jwt_audience: str = Field(default="parthenon")

    # Identity provider settings — populated from DB IdentityProviderConfig at runtime
    identity_provider_type: str = Field(default="unconfigured")
    identity_realm: str = Field(default="")
    identity_setup_complete: bool = Field(default=False)
    agent_realm_name: str = Field(default="ai_agents")

    # Credential Vault — must be exactly 32 bytes for AES-256
    credential_vault_key: str = Field(default="change-me-32-byte-key-for-aes256!")

    @field_validator("credential_vault_key")
    @classmethod
    def validate_vault_key(cls, v: str) -> str:
        if len(v.encode()) < 32:
            raise ValueError("credential_vault_key must be at least 32 bytes")
        return v

    # Tenant secret envelope encryption (encrypt-tenant-secrets).
    #: Identifier of the active external master-key generation. Recorded in
    #: envelope ciphertext and in the wrapped-data-key rows.
    credential_vault_key_id: str = Field(
        default="primary",
        description=(
            "Identifier of the active external master-key (KEK) generation. "
            "Recorded in secret envelopes and tenant_data_keys rows."
        ),
    )
    #: Optional previous master key used only to unwrap/re-wrap data keys
    #: during rotation. Never used for new encryption.
    credential_vault_key_previous: str | None = Field(
        default=None,
        description=(
            "Optional previous CREDENTIAL_VAULT_KEY value used only to unwrap "
            "and re-wrap data keys while master-key rotation completes."
        ),
    )
    #: Identifier of the previous master-key generation. Must match the
    #: ``external_key_generation`` recorded in wrapped-key rows so they can be
    #: unwrapped during rotation. Defaults to ``<key_id>-previous`` only when
    #: the active identifier was never changed.
    credential_vault_key_previous_id: str | None = Field(
        default=None,
        description=(
            "Identifier of the previous master-key generation used while "
            "rotating (matches tenant_data_keys.external_key_generation)."
        ),
    )
    #: Conservative batch size for master-key re-wrap / data-key rotation work.
    secret_rotation_batch_size: int = Field(
        default=200,
        ge=1,
        description="Batch size for secret rotation (re-wrap / re-encrypt) work.",
    )
    #: Conservative batch size for legacy/plaintext -> envelope backfill work.
    secret_backfill_batch_size: int = Field(
        default=200,
        ge=1,
        description="Batch size for secret backfill (legacy -> envelope) work.",
    )

    @property
    def credential_vault_key_strength(self) -> CredentialVaultKeyStrength:
        """Classify the configured master key's safety (no refusal is enforced here).

        Phase 7 startup validation consumes this: production refuses
        ``missing`` / ``placeholder`` / ``weak``; non-production warns.
        """
        return classify_credential_vault_key(self.credential_vault_key)

    @property
    def credential_vault_key_is_safe(self) -> bool:
        """True when the configured master key passes structural safety checks."""
        return (
            self.credential_vault_key_strength is CredentialVaultKeyStrength.safe
        )

    # Bootstrap keys — Control Center reads these from env via the bootstrap endpoint.
    # Defined here so they appear in settings validation and startup logging.
    agent_runtime_bootstrap_key: str | None = Field(default=None)
    comm_hub_bootstrap_key: str | None = Field(default=None)
    # Key used by the backend integration test suite to obtain a service certificate
    test_service_bootstrap_key: str | None = Field(default=None)

    # Multi-tenancy (opt-in; the runtime switch itself lives in the
    # platform_settings table and defaults to off — these fields only
    # configure HOW tenancy works when it is switched on).
    # Base domain for subdomain tenant resolution: the Host-header label
    # immediately left of this base is taken as the tenant slug
    # (e.g. acme.parthenon.example.com -> slug "acme").
    tenant_address_base_domain: str | None = Field(default=None)
    # HMAC secret signing the tenant context headers propagated to
    # Agent Runtime / Communication Hub over mTLS. Identical value on all
    # three services (CC signs; AR/CH verify only). A development default
    # keeps local/CI setups working; production must override it.
    tenant_context_signing_key: str = Field(
        default="dev-tenant-signing-key-change-me-in-production!"
    )
    # How long a CC-signed tenant context stays fresh for verification.
    # The set is minted ONCE at execution-trigger time and forwarded
    # verbatim by AR/CH for the WHOLE agent run (they never re-sign), so
    # this must comfortably exceed the longest legitimate agent
    # execution — not just a single HTTP hop.
    tenant_signature_max_age_seconds: float = Field(default=86_400.0)
    # How long a resolved tenant (slug -> active tenant) may stay cached.
    tenant_resolution_cache_ttl_seconds: float = Field(default=30.0)

    # Service URLs for inter-service communication
    communication_hub_url: str = Field(default="http://localhost:8002")
    control_center_url: str = Field(default="http://localhost:8000")
    agent_runtime_url: str = Field(default="http://localhost:8001")

    # Public Web UI origin — used to build absolute links inside platform
    # account email (the password-reset link today).  Defaults to the Vite
    # dev server; production/self-hosted deployments set FRONTEND_BASE_URL
    # to the browser-facing origin (no trailing slash required).  This is the
    # only new configuration the password-lifecycle mail introduces — no
    # second email configuration, channel designation or provider setting.
    frontend_base_url: str = Field(default="http://localhost:5173")

    # Communication Hub — MCP protocol server feature flag (opt-in)
    # When enabled, the CH exposes a standard MCP protocol endpoint (initialize /
    # tools/list / tools/call over Streamable HTTP and SSE) authenticated by API keys.
    ch_mcp_protocol_server_enabled: bool = Field(default=False)

    # OTEL — replaced by nested TelemetrySettings
    telemetry: TelemetrySettings = Field(default_factory=TelemetrySettings)

    # Agent defaults
    default_max_agent_instances: int = 5
    agent_question_timeout_seconds: int = 300
    # FIX-20261031-091657: hard bound for one conversational LLM completion in
    # the Agent Runtime executor — a hanging provider (e.g. unreachable
    # api_base_url) previously left the turn awaiting forever. Applied both as
    # an asyncio bound around the conversational agent invocation and as the
    # LangChain client request timeout.
    conversation_llm_timeout_seconds: int = 120
    # FIX-20261031-133253: how long a conversational turn may stay paused on
    # a human_intervene confirmation before the turn gives up (must stay
    # comfortably below the CH turn watchdog bound,
    # agent_question_timeout_seconds, so the watchdog never fires first).
    conversation_intervention_timeout_seconds: int = 240
    # FIX-20261101-120618: default lower time bound (in days, from now) applied to
    # the sessions list query (GET /conversations/sessions) when no explicit
    # date range is given — keeps the default view bounded. Explicit
    # date_from/date_to params override; all_time=true disables the window.
    conversation_sessions_default_window_days: int = 7
    # Answerable window: how long a paused conversational turn stays
    # answerable after it reports ``waiting_for_human`` (the resume index
    # ``expires_at`` horizon). Must agree with the intervention window so the
    # UI never shows a waiting turn that is already unanswerable.
    # Default 24 hours; clamped to >= 30 seconds.
    conversation_turn_resume_ttl_seconds: int = 86400
    # Durable paused-turn checkpoint payload cap (opaque agent-framework state,
    # never secrets). Larger payloads are rejected before they reach the store.
    # Default 2 MB; clamped to >= 1 KiB.
    conversation_turn_checkpoint_max_bytes: int = 2 * 1024 * 1024
    # Short-lived turn claim: one Agent Runtime instance continues a paused turn
    # at a time. Lease expiry only frees the turn for failover — it never
    # changes the lifecycle state. Default 45 seconds; clamped to >= 1 second.
    conversation_turn_claim_ttl_seconds: int = 45
    # How long a resolved/unresumable turn's checkpoint payload is retained
    # after resolution before the retention sweep deletes it. The resume index
    # row always survives, so audit and outcome remain intact.
    # Default 1 hour; clamped to >= 60 seconds.
    conversation_turn_checkpoint_purge_after_seconds: int = 3600

    # ── Optimization live test (single-use, operator-approved) ────────────────
    # How long a ``pending`` live-test approval stays answerable before it is
    # closed as ``expired`` (the session then stays replay-only). Default 15
    # minutes — the same window family as the paused-turn resume TTL.
    optimizer_live_test_decision_ttl_minutes: int = 15
    # Bounded per-conversation cap on APPROVED live tests (a new need is a new
    # request + a new approval, never a remembered/always-allow mode).
    optimizer_live_test_approved_cap: int = 3
    # Hard wall-clock bound for one approved live-test run (CC → CH → AR) and
    # for each individual operation inside it. Nothing runs beyond these.
    optimizer_live_test_run_timeout_seconds: int = 120
    optimizer_live_test_operation_timeout_seconds: int = 45
    # Periodic sweep cadence for overdue ``pending`` live-test requests.
    optimizer_live_test_sweep_interval_seconds: int = 60

    @field_validator(
        "optimizer_live_test_decision_ttl_minutes",
        "optimizer_live_test_approved_cap",
        "optimizer_live_test_run_timeout_seconds",
        "optimizer_live_test_operation_timeout_seconds",
        "optimizer_live_test_sweep_interval_seconds",
        mode="after",
    )
    @classmethod
    def clamp_optimizer_live_test_settings(cls, value: int) -> int:
        """Clamp the live-test bounds to at least 1 (never zero/negative)."""
        return max(1, value)

    @field_validator(
        "conversation_turn_resume_ttl_seconds",
        "conversation_turn_checkpoint_max_bytes",
        "conversation_turn_claim_ttl_seconds",
        "conversation_turn_checkpoint_purge_after_seconds",
        mode="after",
    )
    @classmethod
    def clamp_conversation_turn_settings(
        cls, value: int, info: ValidationInfo
    ) -> int:
        """Clamp the conversational turn-resume settings to sane minimums.

        These are operator-tunable knobs (env vars
        ``CONVERSATION_TURN_*``); a zero/negative or trivially small value
        would break the resume contract (unanswerable window, unusable claim
        lease, rejected-but-valid payload, purge before resolution). Clamping
        keeps a misconfigured deployment working instead of failing startup.
        """
        minimum = _CONVERSATION_TURN_SETTING_MINIMUMS[info.field_name]
        return max(minimum, value)

    # Scheduling
    scheduler_enabled: bool = True
    scheduler_check_interval_seconds: int = 60

    # Rate limiting
    gateway_rate_limit_per_minute: int = 60

    # ══════════════════════════════════════════════════════════════════════
    # Keycloak admin credentials — SETUP TOOL ONLY
    #
    # These are consumed exclusively by the ``setup/`` CLI and the
    # ``IdentityBootstrapService`` during initial provisioning.  The
    # Control Center runtime does NOT require or load them — setting
    # them at runtime is harmless but unnecessary.
    # ══════════════════════════════════════════════════════════════════════
    keycloak_admin_user: str | None = Field(
        default=None,
        description="Keycloak master-realm admin username (setup tool only)",
    )
    keycloak_admin_password: str | None = Field(
        default=None,
        description="Keycloak master-realm admin password (setup tool only)",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Place YAML source below env vars so env always wins.

        Priority (highest to lowest):
        1. init_settings      — values passed to Settings() constructor
        2. env_settings       — environment variables
        3. dotenv_settings    — .env file
        4. app.yaml           — application-wide static defaults
        5. file_secret_settings — secrets directory
        """
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            _SparseYamlSource(settings_cls, yaml_file=_app_yaml_path()),
            file_secret_settings,
        )

    def log_config_sources(self) -> None:
        """Log the resolved source for every infrastructure connection.

        Uses INFO level.  Passwords are redacted in log output.
        Called by each service's startup event.
        """
        import logging as _logging
        _log = _logging.getLogger(__name__)

        _app_keys = _load_yaml_keys(_app_yaml_path())

        def _source(field_name: str, env_names: list[str]) -> str:
            """Infer config source: env → app.yaml → default."""
            for ename in env_names:
                if ename in os.environ:
                    return f"env:{ename}"
            if field_name in _app_keys:
                return "yaml:config/app.yaml"
            return "default"

        # PostgreSQL
        pg_source = _source(
            "database_url",
            ["POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_USER",
             "POSTGRES_PASSWORD", "POSTGRES_DB", "DATABASE_URL"],
        )
        _log.info(
            "resolved PostgreSQL from %s: %s",
            pg_source, _redact_url(self.computed_database_url),
        )

        # Redis
        redis_source = _source(
            "redis_url",
            ["REDIS_HOST", "REDIS_PORT", "REDIS_PASSWORD", "REDIS_DB", "REDIS_URL"],
        )
        _log.info(
            "resolved Redis from %s: %s",
            redis_source, _redact_url(self.computed_redis_url),
        )

        # OIDC Provider
        oidc_source = _source("oidc_provider_url", ["OIDC_PROVIDER_URL"])
        _log.info(
            "resolved OIDC provider from %s: %s",
            oidc_source, self.oidc_provider_url,
        )

        # OTEL
        otel_env_keys = [k for k in os.environ if k.startswith("TELEMETRY__")]
        otel_source = "env" if otel_env_keys else (
            "yaml:config/app.yaml" if "telemetry" in _app_keys else "default"
        )
        _log.info(
            "resolved OTEL exporters=%s traces=%s metrics=%s logs=%s from %s",
            [e.value for e in self.telemetry.exporters],
            self.telemetry.traces_enabled,
            self.telemetry.metrics_enabled,
            self.telemetry.logs_enabled,
            otel_source,
        )


import re as _re


def _redact_url(url: str) -> str:
    """Redact password from a database or Redis URL for safe logging."""
    return _re.sub(r"://[^:]+:[^@]+@", "://***:***@", url)


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
