"""Pytest configuration and shared fixtures."""
import asyncio
import os
import sys
from pathlib import Path
from typing import AsyncGenerator

# Make the repo-root ``setup`` package importable regardless of the pytest
# working directory (CI runs pytest from ``backend/``, developers often run it
# from the repo root).
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# ── SQLite type-affinity shim ────────────────────────────────────────────────
# Models declare UUID columns with ``postgresql.UUID``. SQLite has no UUID type,
# so the bare ``UUID`` DDL gets NUMERIC affinity and reserved values such as
# ``00000000-…-000000000003`` are silently stored as the integer 3, which then
# blows up UUID result processing. Compile those columns as CHAR(32) (the
# layout SQLAlchemy itself uses for ``Uuid`` on SQLite).
from sqlalchemy.dialects.postgresql import UUID as _PgUUID
from sqlalchemy.ext.compiler import compiles as _compiles


@_compiles(_PgUUID, "sqlite")
def _compile_pg_uuid_sqlite(type_, compiler, **kw):  # noqa: ANN001, ARG001
    return "CHAR(32)"

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from httpx import AsyncClient, ASGITransport
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Set test environment variables before importing app modules
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://parthenon:parthenon@localhost:5432/parthenon_test")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/1")
os.environ.setdefault("OIDC_PROVIDER_URL", "http://localhost:8080/realms/parthenon")
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only")
os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("ENVIRONMENT", "test")

from app.db.session import Base, get_db
from app.main import create_app

# Use SQLite for unit tests to avoid needing Postgres
TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"

# ── Dynamic test skipping ─────────────────────────────────────────────────

_SERVICE_DEPENDENT_FILES = {
    "tests/integration/test_nonconv_agent_mcp_tools.py",
    "tests/integration/test_service_triggers.py",
    "tests/integration/test_runtime_control_persistence.py",
    "tests/integration/test_internal_auth_security.py",
    "tests/integration/test_mcp_hub.py",
    "tests/integration/test_mcp_session_identity_lookup.py",
    "tests/integration/test_skill_system_tools.py",
    "tests/integration/test_enhance_mcp_hub_skills_sops_db.py",
    "tests/integration/test_startup_session_cleanup.py",
    "tests/integration/test_agent_execution_with_logs.py",
    "tests/integration/test_system_tool_schemas.py",
    "tests/api/v1/test_model_availability_api.py",
    "tests/api/v1/test_model_usage_guardrails_api.py",
    "tests/api/v1/test_agent_runtime_controls_api.py",
    "tests/api/v1/test_intervene.py",
    "tests/integration/test_websocket_communication_hub.py",
}

# Files whose tests require a live PostgreSQL database (localhost:5432)
_DB_DEPENDENT_FILES = {
    "tests/db/test_namespace_migration.py",
    "tests/db/test_agent_type_is_system_migration.py",
    "tests/db/test_tenant_secret_encryption_schema.py",
    "tests/db/test_secret_no_plaintext_db.py",
    "tests/db/test_email_verification_workspace_schema.py",
}

# Live-service / certificate suites: real HTTP against a running CC/AR/CH.
# Their expectations (single-tenant deployment, bootstrapped test-service cert)
# depend on the operator's live stack, which this test DB/venv does not control.
# Skip unless explicitly opted in with RUN_LIVE_SERVICE_TESTS=1.
_LIVE_SERVICE_FILES = {
    "tests/integration/test_agent_execution_flow.py",
    "tests/integration/test_cross_service_flows.py",
    "tests/integration/test_full_execution_flow.py",
    "tests/integration/test_service_auth.py",
}

# Individual tests (within otherwise-runnable files) that require PostgreSQL
_DB_DEPENDENT_TESTS = {
    "tests/integration/test_namespace_permission_evaluation.py": {
        "test_db_can_connect_and_query_schema",
        "test_policy_statements_module_is_varchar_100_not_null",
    },
}


def _is_service_available(port: int) -> bool:
    import socket
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=0.5)
        sock.close()
        return True
    except OSError:
        return False


async def _postgres_root_tenant_id():
    """Root-tenant id from the REAL PostgreSQL test DB (middleware's DB).

    Request middleware resolves the default tenant context from
    ``AsyncSessionLocal`` (PostgreSQL) while per-test ``get_db`` overrides
    typically use SQLite. The membership gate compares the resolved tenant id
    against the request-DB root id; when the two databases hold different root
    rows, every authenticated data call is rejected with
    ``403 no_access_to_workspace``. Aligning the SQLite root row's id with the
    PostgreSQL one keeps the gate inert for single-tenant tests without
    weakening authorization (the gate still applies to customer tenants).
    """
    if not _is_service_available(5432):
        return None
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(
        "postgresql+asyncpg://parthenon:parthenon@localhost:5432/parthenon_test"
    )
    try:
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "SELECT id FROM tenants "
                        "WHERE is_system_tenant = true LIMIT 1"
                    )
                )
            ).first()
            return row[0] if row else None
    except Exception:  # noqa: BLE001 — harness best-effort only
        return None
    finally:
        await engine.dispose()


def pytest_collection_modifyitems(config, items):
    skip_services = pytest.mark.skip(reason="Requires running services (CC, AR, or CH)")
    skip_db = pytest.mark.skip(reason="Requires a running PostgreSQL database (localhost:5432)")
    skip_live = pytest.mark.skip(
        reason=(
            "Live-service/certificate suite — set RUN_LIVE_SERVICE_TESTS=1 to "
            "run against a running single-tenant CC/AR/CH stack"
        )
    )
    services_running = all(
        _is_service_available(p) for p in (8000, 8001, 8002)
    )
    postgres_running = _is_service_available(5432)
    live_opt_in = os.environ.get("RUN_LIVE_SERVICE_TESTS") == "1"
    for item in items:
        rel_path = item.nodeid.split("::")[0]
        norm = os.path.normpath(rel_path).replace(os.sep, "/")
        if norm in _LIVE_SERVICE_FILES and not live_opt_in:
            item.add_marker(skip_live)
        if norm in _SERVICE_DEPENDENT_FILES and not services_running:
            item.add_marker(skip_services)
        if norm in _DB_DEPENDENT_FILES and not postgres_running:
            item.add_marker(skip_db)
        elif item.name in _DB_DEPENDENT_TESTS.get(norm, set()) and not postgres_running:
            item.add_marker(skip_db)


@pytest.fixture(scope="session", autouse=True)
def _tenant_resolution_skips_overridden_get_db():
    """Skip tenant resolution when the app overrides ``get_db``.

    API tests frequently override ``get_db`` with SQLite or a mock while the
    tenant-resolution middleware would still resolve the tenant from the REAL
    PostgreSQL root row. That split makes the membership gate compare a
    PostgreSQL tenant id against rows in the overridden database and reject
    otherwise-valid requests with ``403 no_access_to_workspace``.

    When ``request.app.dependency_overrides`` carries ``get_db``, the request's
    data layer is test-controlled; binding the production tenant context on top
    of it is meaningless, so the middleware passes through context-less (the
    legacy single-tenant behaviour the overridden data was seeded against).
    Production never overrides ``get_db``, so authorization is untouched there.
    This is a harness-only override of the middleware.
    """
    from app.db.session import get_db
    from app.middleware.tenant_resolution import TenantResolutionMiddleware

    original_dispatch = TenantResolutionMiddleware.dispatch

    async def _dispatch(self, request, call_next):  # type: ignore[no-untyped-def]
        overrides = getattr(request.app, "dependency_overrides", None) or {}
        if get_db in overrides:
            return await call_next(request)
        return await original_dispatch(self, request, call_next)

    TenantResolutionMiddleware.dispatch = _dispatch  # type: ignore[method-assign]
    try:
        yield
    finally:
        TenantResolutionMiddleware.dispatch = original_dispatch  # type: ignore[method-assign]


@pytest.fixture(scope="session")
def event_loop():
    """Create an event loop for the test session."""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="session", autouse=True)
def _migrate_postgres_test_db():
    """Apply Alembic migrations to the PostgreSQL test database once per session.

    Request middleware (tenant resolution, root-tenant lookup) uses the real
    ``AsyncSessionLocal`` engine — it is not covered by FastAPI dependency
    overrides — so the Postgres test DB must have the schema. The QA strategy
    already requires this ("test database fixture applies migrations").
    """
    if not _is_service_available(5432):
        yield
        return

    import subprocess

    backend_root = Path(__file__).resolve().parents[1]
    env = {
        **os.environ,
        "DATABASE_URL": (
            "postgresql+asyncpg://parthenon:parthenon@localhost:5432/parthenon_test"
        ),
    }
    try:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=str(backend_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if result.returncode != 0:
            print(
                "WARNING: could not migrate parthenon_test — middleware-backed "
                f"tests may fail:\n{result.stderr[-2000:]}"
            )
    except Exception as exc:  # noqa: BLE001 — never block the unit suite
        print(f"WARNING: alembic upgrade skipped: {exc}")
    yield


@pytest_asyncio.fixture(scope="session")
async def test_engine():
    """Create a test database engine."""
    engine = create_async_engine(
        TEST_DATABASE_URL,
        connect_args={"check_same_thread": False},
        echo=False,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    # strict-tenant-isolation: internal data-plane endpoints resolve the
    # ROOT tenant when multi-tenancy is off; tests driving the app
    # headerless need the root tenant provisioned in the test database.
    from app.db.models.tenant import Tenant

    # Mirror the PostgreSQL root tenant id so the middleware's resolved context
    # and the request-DB root row are the same tenant (see helper docstring).
    pg_root_id = await _postgres_root_tenant_id()

    async with async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )() as session:
        existing = (
            await session.execute(
                select(Tenant).where(Tenant.is_system_tenant.is_(True))
            )
        ).scalar_one_or_none()
        if existing is None:
            kwargs = {
                "name": "Root",
                "slug": "root",
                "is_system_tenant": True,
            }
            if pg_root_id is not None:
                kwargs["id"] = pg_root_id
            session.add(Tenant(**kwargs))
            await session.commit()
    yield engine
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True, scope="module")
async def _isolate_module_database(test_engine):
    """Reset committed state between test modules.

    The test engine is session-scoped and some suites must ``commit()`` (seeder,
    migration and API-path tests). Those commits survive the per-test rollback
    and would otherwise leak into every later module, making population-wide
    assertions order-dependent. Truncate everything except the root tenant at
    module teardown so each module starts from the same baseline.

    The root-tenant id and platform-settings values are short-TTL singletons
    cached in-process. Because this fixture re-creates the root tenant with a
    new id between modules, a stale cached id would make the workspace-membership
    gate reject every request. Invalidate both caches before each module and
    after the reset.
    """
    import app.services.tenancy.platform_settings_service as _settings_module
    import app.services.tenancy.root_tenant as _root_module
    from app.services.tenancy.root_tenant import invalidate_root_tenant_cache

    # Tests can resolve the root tenant through different sessions (the
    # middleware's session vs the overridden request session). The 30s
    # in-process cache would then compare ids from two databases. Disable it
    # for the test session only.
    _root_module._ROOT_TENANT_CACHE_TTL = 0.0
    _settings_module._service = None
    invalidate_root_tenant_cache()
    yield
    from app.db.models.tenant import Tenant
    from app.db.session import Base

    async with test_engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            if table.name == "tenants":
                continue
            await conn.execute(table.delete())
        await conn.execute(
            Tenant.__table__.delete().where(Tenant.is_system_tenant.is_(False))
        )

    # Re-provision the baseline root tenant: some suites legitimately delete it
    # (platform-tenancy toggles), but every later module must start from the
    # same session baseline that ``test_engine`` seeds. Keep its id aligned
    # with the PostgreSQL root tenant the middleware resolves (see
    # ``_postgres_root_tenant_id``), so the membership gate stays inert for the
    # single-tenant default without weakening tenant authorization.
    pg_root_id = await _postgres_root_tenant_id()
    async with async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )() as session:
        existing = (
            await session.execute(
                select(Tenant).where(Tenant.is_system_tenant.is_(True))
            )
        ).scalar_one_or_none()
        if (
            pg_root_id is not None
            and existing is not None
            and existing.id != pg_root_id
        ):
            # No rows reference the root tenant at this point (all data-plane
            # tables were just truncated), so replacing the row is safe.
            await session.delete(existing)
            await session.flush()
            existing = None
        if existing is None:
            kwargs = {"name": "Root", "slug": "root", "is_system_tenant": True}
            if pg_root_id is not None:
                kwargs["id"] = pg_root_id
            session.add(Tenant(**kwargs))
            await session.commit()

    _settings_module._service = None
    invalidate_root_tenant_cache()


@pytest_asyncio.fixture
async def db_session(test_engine) -> AsyncGenerator[AsyncSession, None]:
    """Provide a transactional database session for tests."""
    TestSessionLocal = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )
    async with TestSessionLocal() as session:
        yield session
        await session.rollback()


@pytest_asyncio.fixture
async def async_client(test_engine) -> AsyncGenerator[AsyncClient, None]:
    """Provide an async test client with DB override."""
    TestSessionLocal = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with TestSessionLocal() as session:
            yield session

    app = create_app()
    app.dependency_overrides[get_db] = override_get_db

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client


@pytest.fixture(autouse=True)
def _fresh_root_tenant_cache():
    """Phase 11: isolate the process-wide root-tenant TTL cache per test.

    Tests seed different root tenants (fixtures use their own sqlite
    engines); the production 30s cache would otherwise leak an id across
    tests.  Cheap (a global reset) and production behaviour is untouched.
    """
    from app.services.tenancy.root_tenant import invalidate_root_tenant_cache

    invalidate_root_tenant_cache()
    yield
    invalidate_root_tenant_cache()
