"""FastAPI application entry point."""
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv

# Load .env into os.environ before anything else so os.getenv() calls work
load_dotenv(Path(__file__).parent.parent / ".env", override=False)

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from app.core.cc_service_cert_renewal import renew_cc_service_certificate_if_needed
from app.core.config import get_settings
from app.core.startup_validation import validate_secret_protection_config
from app.core.telemetry import setup_telemetry
from app.middleware.auth import JWTAuthMiddleware

# Configure logging before anything else
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout)
    ]
)

# The environment key and every tenant secret must never reach a log line or
# an exception trace. Attach the process-wide redaction filter before any
# module logs its first line.
from app.core.log_redaction import attach_redaction_filter  # noqa: E402

attach_redaction_filter()

logger = logging.getLogger(__name__)
settings = get_settings()

logger.info("Starting Parthenon backend in %s mode", settings.environment)


def _log_http_client_log_policy() -> None:
    httpx_level = logging.getLevelName(logging.getLogger("httpx").getEffectiveLevel())
    httpcore_level = logging.getLevelName(logging.getLogger("httpcore").getEffectiveLevel())
    logger.info(
        "HTTP client log policy applied via telemetry log_levels: httpx=%s, httpcore=%s",
        httpx_level,
        httpcore_level,
    )

# Global rate limiter instance — shared across all route modules
limiter = Limiter(key_func=get_remote_address)

# Global OIDC Provider Registry — initialized at startup, accessed by middleware
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from app.services.oidc_provider_registry import OIDCProviderRegistry

_registry = None

def _get_registry():
    """Return the module-level OIDC Provider Registry singleton."""
    global _registry
    if _registry is None:
        from app.services.oidc_provider_registry import OIDCProviderRegistry
        _registry = OIDCProviderRegistry()
    return _registry


#: Guards the startup key validation so repeated ``create_app()`` calls (the
#: test suite builds an app per client fixture) validate/log once.
_SECRET_PROTECTION_VALIDATED = False


def _validate_secret_protection_config_once() -> None:
    """Run Phase 7 startup key validation once per process.

    Idempotent and safe for tests: the underlying validator raises a typed
    :class:`~app.core.startup_validation.SecretProtectionConfigError` only in
    production, and tests can call it directly to assert both paths.
    """
    global _SECRET_PROTECTION_VALIDATED
    if _SECRET_PROTECTION_VALIDATED:
        return
    validate_secret_protection_config(settings, warn_once=True)
    _SECRET_PROTECTION_VALIDATED = True


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    # Validate the external master key FIRST — before Telemetry, middleware,
    # routes, or any key operation. In production an unsafe key refuses
    # startup with an actionable, value-free error; elsewhere it warns.
    _validate_secret_protection_config_once()

    # Initialise OpenTelemetry before anything else so instrumentation patches apply
    setup_telemetry(settings.telemetry)

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Parthenon Enterprise AI Harness API",
        docs_url="/docs" if settings.environment != "production" else None,
        redoc_url="/redoc" if settings.environment != "production" else None,
    )

    # Attach the slowapi limiter to the app state
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]

    # ── Structured quota contract (Phase 10) ─────────────────────────────
    # Single shared HTTP mapping for ALL three enforcement gates: a
    # refused action always yields 403 with the structured payload the
    # frontend renders as-is (QuotaBlockedAlert).  The audit write uses a
    # FRESH session because the request session rolls back when the gate
    # raises.  No quota error can be produced with the tenancy switch
    # off — the quota service checks are inert in single-tenant mode.
    from app.db.models.tenant_audit_event import TenantAuditActorType
    from app.db.session import AsyncSessionLocal
    from app.schemas.tenant_quota import QUOTA_EXHAUSTED_CODE
    from app.services.tenancy.quota_service import QuotaExceededError

    @app.exception_handler(QuotaExceededError)
    async def quota_exceeded_handler(
        request: Request, exc: QuotaExceededError
    ) -> JSONResponse:
        logger.warning(
            "Quota gate refused %s %s: %s",
            request.method, request.url.path, exc.payload.model_dump(),
        )
        # Tenant attribution: the payload deliberately stays tenant-free
        # (no data leak), so the audit re-derives the tenant from the
        # request's resolved tenant context.
        try:
            from app.core.tenant_context import get_tenant_context

            context = get_tenant_context(request)
            audit_tenant_id = context.tenant_id if context.is_set else None
        except Exception:
            audit_tenant_id = None
        try:
            from app.db.models.tenant_audit_event import TenantAuditEventType
            from app.services.tenancy.tenant_audit_service import TenantAuditService

            async with AsyncSessionLocal() as audit_db:
                await TenantAuditService().record_safe(
                    audit_db,
                    TenantAuditEventType.quota_exhausted,
                    tenant_id=audit_tenant_id,
                    actor_type=TenantAuditActorType.system,
                    actor_ip=request.client.host if request.client else None,
                    target_resource=f"{request.method} {request.url.path}",
                    detail=exc.payload.model_dump(),
                )
                await audit_db.commit()
        except Exception:
            logger.exception("Failed to audit quota_exhausted event")
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": exc.payload.model_dump()},
        )

    # ── No-workspace-access contract (FIX-20260929-221449) ───────────────
    # An authenticated user WITHOUT an active membership in the resolved
    # tenant is an AUTHORIZATION denial, not an auth failure: the body is
    # serialized FLAT ({"detail": "no_access_to_workspace", ...}) so the
    # frontend surfaces a permission denial without clearing tokens or
    # redirecting to login.  Registered for the NoWorkspaceAccessError
    # subclass so it takes precedence over FastAPI's default HTTPException
    # detail envelope.
    from app.api.deps import NoWorkspaceAccessError

    @app.exception_handler(NoWorkspaceAccessError)
    async def no_workspace_access_handler(
        request: Request, exc: NoWorkspaceAccessError
    ) -> JSONResponse:
        logger.warning(
            "No workspace access: %s %s (tenant=%s)",
            request.method,
            request.url.path,
            exc.extra.get("tenant_slug"),
        )
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": exc.detail, **exc.extra},
        )

    # 422 Unprocessable Entity handler with structured field details
    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Pydantic v2 model_validator errors may include exception objects in 'ctx'
        # that are not JSON-serializable.  Convert them to strings before serialising.
        def _make_serializable(obj):  # type: ignore[no-untyped-def]
            if isinstance(obj, dict):
                return {k: _make_serializable(v) for k, v in obj.items()}
            if isinstance(obj, list):
                return [_make_serializable(item) for item in obj]
            if isinstance(obj, Exception):
                return str(obj)
            return obj

        serializable_errors = _make_serializable(exc.errors())
        # Truncate body to keep logs bounded for large payloads
        body_repr = exc.body
        if isinstance(body_repr, (dict, list)):
            body_repr = str(body_repr)
        if isinstance(body_repr, str) and len(body_repr) > 1000:
            body_repr = body_repr[:1000] + "...<truncated>"

        logger.warning(
            "Request validation failed (422): method=%s path=%s errors=%s body=%s",
            request.method,
            request.url.path,
            serializable_errors,
            body_repr,
        )

        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "detail": serializable_errors,
                "body": exc.body,
            },
        )

    # 500 Internal Server Error handler — logs the full traceback to structured logs
    @app.exception_handler(Exception)
    async def internal_server_error_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger.exception(
            "Internal server error (500): method=%s path=%s",
            request.method,
            request.url.path,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error"},
        )

    # CORS
    # Browsers reject allow_origins=["*"] + allow_credentials=True.
    # In development, explicitly allow frontend dev and preview servers.
    if settings.environment == "development":
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[
                "http://localhost:5173",  # Vite dev server
                "http://localhost:4173",  # Vite preview server
                "http://localhost:3000",  # Alternative dev port
            ],
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            # FIX-20261102-062047: expose the list contract's true total so
            # the browser can page complete result sets (no silent truncation).
            expose_headers=["X-Total-Count"],
        )
    else:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[],  # set explicit origins via env in production
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["X-Total-Count"],
        )

    # JWT Auth Middleware (applied after CORS)
    app.add_middleware(JWTAuthMiddleware)

    # Tenant Resolution Middleware — registered AFTER JWTAuthMiddleware so
    # it runs BEFORE it (Starlette: last-registered middleware executes
    # first).  Completely inert while multi-tenancy is off; fail-closed
    # tenant resolution otherwise.  See app.middleware.tenant_resolution.
    from app.middleware.tenant_resolution import TenantResolutionMiddleware
    app.add_middleware(TenantResolutionMiddleware)

    # Health check (public endpoint)
    @app.get("/health", tags=["health"])
    async def health_check() -> dict[str, str | None]:
        from app.services.certificate_authority import get_ca_certificate
        ca_cert = get_ca_certificate()
        cert_expiry: str | None = None
        if ca_cert is not None:
            cert_expiry = ca_cert.not_valid_after_utc.isoformat()
        return {
            "status": "ok",
            "service": "control-center",
            "version": settings.app_version,
            "cert_expires_at": cert_expiry,
        }

    # Register routers
    _register_routers(app)

    return app


def _register_routers(app: FastAPI) -> None:
    """Register Control Center API routers.

    REST API and internal endpoints only. WebSocket chat routes are served by
    Communication Hub (app.communication_hub.main). Agent Runtime service
    (app.agent_runtime.main) handles session dispatching.
    """
    from app.api.v1 import router as api_v1_router

    app.include_router(api_v1_router, prefix="/api/v1")


async def _run_bootstrap() -> None:
    """Run the bootstrap service to seed system roles on startup."""
    try:
        from app.db.session import AsyncSessionLocal
        from app.services.permissions.bootstrap_service import BootstrapService
        async with AsyncSessionLocal() as db:
            await BootstrapService().initialize(db)
    except Exception:
        logger.exception("Bootstrap service failed; application will continue.")


async def _cleanup_stale_sessions_on_startup() -> None:
    """Close all queued/running sessions so restart always starts clean."""
    try:
        from app.db.session import AsyncSessionLocal
        from app.services.agents.session_recovery_service import SessionRecoveryService

        async with AsyncSessionLocal() as db:
            closed_count = await SessionRecoveryService().cleanup_non_terminal_sessions(db)
            await db.commit()
        if closed_count:
            logger.warning(
                "Startup cleanup closed %d non-terminal session(s)",
                closed_count,
            )
        else:
            logger.info("Startup cleanup found no non-terminal sessions")
    except Exception:
        logger.exception("Startup session cleanup failed; application will continue.")


async def _seed_system_tools() -> None:
    """Seed system MCP server and tools into database on startup."""
    try:
        from app.db.session import AsyncSessionLocal
        from app.api.v1.mcp_hub import seed_system_tools
        async with AsyncSessionLocal() as db:
            await seed_system_tools(db)
            await db.commit()
        logger.info("System tools seeding complete")
    except Exception:
        logger.exception("System tools seeding failed; application will continue.")


async def _seed_platform_settings() -> None:
    """Seed platform settings on startup.

    Ensures the ``multi_tenancy_enabled`` row exists as false (multi-tenancy
    is opt-in and off by default).  Idempotent — existing rows are never
    overwritten.  The platform stays completely inert while the switch is
    false.
    """
    try:
        from app.db.session import AsyncSessionLocal
        from app.services.tenancy.platform_settings_service import (
            get_platform_settings_service,
        )
        async with AsyncSessionLocal() as db:
            await get_platform_settings_service().seed_defaults(db)
            await db.commit()
        logger.info("Platform settings seeding complete (multi_tenancy_enabled default false)")
    except Exception:
        logger.exception("Platform settings seeding failed; application will continue.")


async def _sweep_root_tenant() -> None:
    """Root-tenant sweep (Phase 11, idempotent).

    Ensures the root tenant exists under its canonical identity
    (``Root`` / ``root``), re-homes any legacy global (tenant-less)
    business roles into its role space, and seeds the root
    ``Platform Admin`` role for platform_admin membership holders.
    Failures are logged and never block startup.
    """
    try:
        from app.db.session import AsyncSessionLocal
        from app.services.tenancy.root_tenant import (
            ensure_root_tenant,
            rehome_global_roles,
            seed_root_platform_admin_role,
        )
        async with AsyncSessionLocal() as db:
            await ensure_root_tenant(db)
            rehomed = await rehome_global_roles(db)
            await seed_root_platform_admin_role(db)
            await db.commit()
        logger.info(
            "Root tenant sweep complete (re-homed roles: %d)", rehomed
        )
    except Exception:
        logger.exception("Root tenant sweep failed; application will continue.")


async def _sweep_default_tenant_roles() -> None:
    """Self-healing sweep for default tenant roles (idempotent).

    For every active tenant: seed any missing default tenant-scoped role
    (Tenant System Admin / Agent Manager / Agent Executor / Agent Viewer)
    and assign the tenant's system-admin role to every active root (owner)
    membership holder that lacks it.  Retro-fixes tenants created before
    default seeding existed without manual SQL; no-op when everything is
    already in place (a constant number of indexed queries).
    """
    try:
        from app.db.session import AsyncSessionLocal
        from app.services.tenancy.default_tenant_roles import (
            sweep_missing_tenant_default_roles,
        )
        async with AsyncSessionLocal() as db:
            summary = await sweep_missing_tenant_default_roles(db)
            await db.commit()
        logger.info("Default tenant roles sweep complete: %s", summary)
    except Exception:
        logger.exception("Default tenant roles sweep failed; application will continue.")


app = create_app()


@app.on_event("startup")
async def startup_event() -> None:
    """Run Control Center startup tasks.

    Session dispatching is handled by the Agent Runtime service.
    Startup validations run first — any unreachable dependency causes
    immediate exit.  Identity provider provisioning has been moved to the
    separate ``setup/`` CLI for production security.
    """
    # Phase 7: key validation is the very first startup step (no-op if the
    # app factory already validated in this process).
    _validate_secret_protection_config_once()

    _log_http_client_log_policy()

    # Log resolved configuration sources for every infrastructure connection
    settings.log_config_sources()

    # Phase 1: Validate external dependencies before doing any DB work
    await _validate_postgresql_reachable()
    await _validate_redis_reachable()
    await _validate_oidc_provider()

    # Phase 2: Internal data seeding and service initialization
    await _cleanup_stale_sessions_on_startup()
    await _run_bootstrap()
    await _seed_platform_settings()
    await _sweep_root_tenant()
    await _sweep_default_tenant_roles()
    await _seed_system_tools()
    await _cleanup_super_admin_db_records()
    await _initialize_oidc_provider_registry()
    await _run_skill_seeder()
    await _run_assistant_seeder()
    await _adopt_legacy_workflow_generation_model()
    await _seed_command_prompts()
    await _initialize_certificate_authority()
    await _start_scheduling_engine()
    _start_activity_reaper()
    _start_live_test_sweeper()


@app.on_event("shutdown")
async def shutdown_event() -> None:
    from app.core.cc_service_cert_renewal import stop_daily_renewal_task

    await stop_daily_renewal_task()
    _stop_activity_reaper()
    _stop_live_test_sweeper()
    await _stop_scheduling_engine()


def _start_activity_reaper() -> None:
    """Start the conversation activity reaper background task (Phase 2.5).

    Resolves stale / orphaned / non-resumable ``ConversationActivity`` rows to
    a terminal state so a stuck status never persists forever.  Failures are
    logged — the reaper must never block application startup.
    """
    try:
        from app.services.conversations.activity_reaper import get_activity_reaper

        get_activity_reaper().start()
    except Exception:
        logger.exception("Failed to start conversation activity reaper; continuing.")


def _stop_activity_reaper() -> None:
    try:
        from app.services.conversations.activity_reaper import get_activity_reaper

        get_activity_reaper().shutdown()
    except Exception:
        logger.exception("Failed to stop conversation activity reaper.")


def _start_live_test_sweeper() -> None:
    """Start the overdue live-test expiry sweep (optimization, single-use).

    An unanswered live-test approval must expire on its own and leave the
    session replay-only (no retry). Failures never block startup.
    """
    try:
        from app.services.conversations.live_test_expiry import (
            get_live_test_sweeper,
        )

        get_live_test_sweeper().start()
    except Exception:
        logger.exception("Failed to start the live-test expiry sweeper; continuing.")


def _stop_live_test_sweeper() -> None:
    try:
        from app.services.conversations.live_test_expiry import (
            get_live_test_sweeper,
        )

        get_live_test_sweeper().shutdown()
    except Exception:
        logger.exception("Failed to stop the live-test expiry sweeper.")


async def _cleanup_super_admin_db_records() -> None:
    """Remove super admin PlatformUser and Identity records from DB.

    Super admin is now purely env-var based — no DB records needed.
    """
    try:
        from app.db.session import AsyncSessionLocal
        from sqlalchemy import delete

        async with AsyncSessionLocal() as db:
            from app.db.models.identity import Identity as IdentityModel
            from app.db.models.platform_user import PlatformUser
            result = await db.execute(
                delete(IdentityModel).where(IdentityModel.subject.like("super_admin:%"))
            )
            deleted_ids = result.rowcount
            result2 = await db.execute(
                delete(PlatformUser).where(PlatformUser.sub.like("super_admin:%"))
            )
            deleted_users = result2.rowcount
            await db.commit()
            if deleted_ids or deleted_users:
                logger.info(
                    "Cleaned up %d super_admin Identity and %d PlatformUser records",
                    deleted_ids, deleted_users,
                )
    except Exception:
        logger.exception("Failed to clean up super admin DB records")


async def _initialize_oidc_provider_registry() -> None:
    """Load OIDC provider configs from DB into the in-memory registry."""
    try:
        from app.db.session import AsyncSessionLocal
        from app.services.oidc_provider_registry import OIDCProviderRegistry
        async with AsyncSessionLocal() as db:
            registry = _get_registry()
            await registry.initialize(db)

        has_user = registry.has_user_provider()
        has_agent = registry.has_agent_provider()
        logger.info(
            "OIDCProviderRegistry initialized: user_provider=%s, agent_provider=%s, total=%d",
            has_user, has_agent, len(registry.list_providers()),
        )
    except Exception:
        logger.exception(
            "OIDCProviderRegistry initialization failed; auth will be unavailable."
        )


async def _run_skill_seeder() -> None:
    """Idempotently seed default platform skills (save_result, send_notification)."""
    try:
        from app.db.session import AsyncSessionLocal
        from app.services.skill_seeder import SkillSeeder
        async with AsyncSessionLocal() as db:
            summary = await SkillSeeder().run(db)
            await db.commit()
        logger.info("SkillSeeder complete: %s", summary)
    except Exception:
        logger.exception("SkillSeeder failed; application will continue without default skills.")


async def _run_assistant_seeder() -> None:
    """Idempotently seed the Control Center Assistant (system AgentType + tools)."""
    try:
        from app.db.session import AsyncSessionLocal
        from app.services.agents.assistant_seeder import AssistantSeeder
        async with AsyncSessionLocal() as db:
            summary = await AssistantSeeder().run(db)
            await db.commit()
        logger.info("AssistantSeeder complete: %s", summary)
    except Exception:
        logger.exception("AssistantSeeder failed; the assistant may be unavailable.")


async def _adopt_legacy_workflow_generation_model() -> None:
    """Adopt the legacy global workflow-generation model into the root tenant.

    One-time, best-effort migration of the ``workflow_generation_model_id``
    value previously persisted in ``config/app.yaml`` into the root tenant's
    ``tenant_settings`` row (per-tenant store).  Idempotent: never overwrites
    an existing root-tenant selection.  The yaml value is left in place.
    """
    try:
        from app.db.session import AsyncSessionLocal
        from app.services.agents.workflow_generation_settings import (
            adopt_legacy_app_yaml_value,
        )

        async with AsyncSessionLocal() as db:
            adopted = await adopt_legacy_app_yaml_value(db)
            await db.commit()
        if adopted:
            logger.info(
                "Adopted legacy workflow-generation model '%s' into the root tenant.",
                adopted,
            )
    except Exception:
        logger.exception(
            "Legacy workflow-generation model adoption failed; configure the "
            "model per workspace in settings."
        )


async def _seed_command_prompts() -> None:
    """Idempotently seed the built-in command prompts (Optimize & Verify)."""
    try:
        from app.db.session import AsyncSessionLocal
        from app.services.agents.command_prompts import seed_command_prompts
        async with AsyncSessionLocal() as db:
            await seed_command_prompts(db)
            await db.commit()
        logger.info("Command prompts seeded")
    except Exception:
        logger.exception("Command prompt seeding failed; the built-in fallback will be used.")


# ── Startup validations (replaced auto-provisioning) ──────────────────────


async def _validate_postgresql_reachable() -> None:
    """Validate PostgreSQL connectivity with a lightweight query.

    On failure, logs a clear error and exits the process — the Control
    Center cannot operate without a database.
    """
    import asyncio
    import asyncpg
    from urllib.parse import urlparse

    try:
        parsed = urlparse(settings.database_url)
        host = parsed.hostname or "localhost"
        port = parsed.port or 5432
        db_name = parsed.path.lstrip("/") or "unknown"
    except Exception:
        host, port, db_name = "unknown", 5432, "unknown"

    try:
        conn = await asyncio.wait_for(
            asyncpg.connect(
                host=host,
                port=port,
                user=parsed.username or "",
                password=parsed.password or "",
                database=db_name,
                timeout=5,
            ),
            timeout=5.0,
        )
        await conn.execute("SELECT 1")
        await conn.close()
        logger.info(
            "resolved PostgreSQL from database_url: %s:%s/%s (password redacted)",
            host, port, db_name,
        )
    except Exception as exc:
        logger.error(
            "PostgreSQL is NOT reachable at %s:%s/%s: %s. "
            "Check DATABASE_URL or POSTGRES_* env vars and ensure the database is running.",
            host, port, db_name, exc,
        )
        sys.exit(1)


async def _validate_redis_reachable() -> None:
    """Validate Redis connectivity with PING.

    On failure, logs a clear error and exits the process.
    """
    import redis.asyncio as aioredis

    redis_url = getattr(settings, "computed_redis_url", None) or settings.redis_url
    try:
        client = aioredis.from_url(redis_url, socket_connect_timeout=5)
        await client.ping()
        await client.aclose()
        logger.info(
            "resolved Redis from redis_url: %s (password redacted)",
            _redact_url(redis_url),
        )
    except Exception as exc:
        logger.error(
            "Redis is NOT reachable at %s: %s. "
            "Check REDIS_URL or REDIS_* env vars and ensure Redis is running.",
            _redact_url(redis_url), exc,
        )
        sys.exit(1)


async def _validate_oidc_provider() -> None:
    """Validate the OIDC provider is reachable (when super-admin login is disabled).

    When super-admin login is enabled, the super admin may be in the middle
    of initial setup, so the check is skipped.  When disabled, the OIDC
    provider is the only auth path and must be reachable.
    """
    from app.services.super_admin_auth_service import super_admin_enabled
    from app.services.identity.realm_manager import RealmManager

    if super_admin_enabled():
        logger.info(
            "OIDC reachability validation skipped — super-admin login is enabled "
            "(PARTHENON_SUPER_ADMIN_ENABLED is set). "
            "The OIDC provider may not be configured yet."
        )
        return

    manager = RealmManager()
    reachable, error = await manager.validate_agent_realm()
    if not reachable:
        logger.error(
            "OIDC provider is NOT reachable at %s: %s. "
            "Super-admin login is disabled — the OIDC provider must be configured and running. "
            "Check OIDC_PROVIDER_URL or run the setup command to initialize the identity provider.",
            settings.oidc_provider_url,
            error,
        )
        sys.exit(1)

    logger.info(
        "OIDC provider validated at %s/.well-known/openid-configuration",
        settings.oidc_provider_url.rstrip("/"),
    )


def _redact_url(url: str) -> str:
    """Redact password from a database or Redis URL for safe logging."""
    import re
    return re.sub(r"://[^:]+:[^@]+@", "://***:***@", url)


async def _initialize_certificate_authority() -> None:
    """Initialize the Certificate Authority on startup.

    Generates (or loads) the root CA certificate used to sign and validate
    agent instance certificates.  CA is stored in memory; private key
    is encrypted at rest if CA_PRIVATE_KEY_ENCRYPTED env var is set.
    """
    try:
        from app.db.session import AsyncSessionLocal
        from app.services.certificate_authority import initialize_ca
        async with AsyncSessionLocal() as db:
            ca_cert = await initialize_ca(db)
        logger.info(
            "Certificate Authority initialized — serial=%s expires=%s",
            ca_cert.serial_number,
            ca_cert.not_valid_after_utc,
        )
        await _ensure_cc_service_certificate()
    except Exception:
        logger.exception(
            "Certificate Authority initialization failed; "
            "agent certificate issuance/validation will not work. "
            "Ensure CREDENTIAL_VAULT_KEY is set and the database is reachable."
        )


async def _ensure_cc_service_certificate() -> None:
    """Ensure Control Center has a VALID service certificate for outbound calls.

    The CommunicationHubClient requires a service certificate to make internal
    calls to the Communication Hub. If the certificate files do not exist on
    disk, generate them now; if they exist but are expired or within the
    renewal window (``CC_SERVICE_CERT_RENEWAL_DAYS``, default 30 days),
    re-issue them from the CA (self-renewal — see
    ``app.core.cc_service_cert_renewal``). Failures never crash startup.
    """
    from app.core import cc_service_cert_renewal

    try:
        renewed = await cc_service_cert_renewal.renew_cc_service_certificate_if_needed()
        if not renewed:
            logger.info("Control Center service certificate is present and valid")
    except Exception:
        logger.exception(
            "Failed to ensure Control Center service certificate; "
            "internal calls to Communication Hub will fail. "
            "Ensure the Certificate Authority is initialized."
        )
    cc_service_cert_renewal.start_daily_renewal_task()


async def _start_scheduling_engine() -> None:
    """Start the scheduling engine and recover active schedules."""
    if not settings.scheduler_enabled:
        logger.info("Scheduler is disabled — skipping scheduling engine startup")
        return
    try:
        from app.db.session import AsyncSessionLocal
        from app.services.scheduling.scheduler import get_scheduling_engine
        engine = get_scheduling_engine()
        engine.start()
        recovered = await engine.recover_schedules(AsyncSessionLocal)
        logger.info("Scheduling engine started with %d recovered schedule(s)", recovered)
    except Exception:
        logger.exception("Scheduling engine startup failed; application will continue.")


async def _stop_scheduling_engine() -> None:
    """Shutdown the scheduling engine."""
    from app.services.scheduling.scheduler import get_scheduling_engine
    try:
        engine = get_scheduling_engine()
        engine.shutdown()
        logger.info("Scheduling engine stopped")
    except Exception:
        logger.exception("Scheduling engine shutdown failed.")


# SessionDispatcher is now started by the Agent Runtime service (app.agent_runtime.main).
# It is no longer a Control Center startup responsibility.
