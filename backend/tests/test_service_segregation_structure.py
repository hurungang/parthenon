"""Phase 7.4 — structural tests for service segregation.

Pins the top-priority architecture rules that the unified Agent I/O contract
must not erode:

* Agent Runtime and Communication Hub import **no database / session
  modules** (only Control Center connects to the database);
* the pure contract module ``app/services/agents/io_contract.py`` has no
  datastore dependency (it is shared by CC and AR and must stay importable
  in a process with no database);
* internal endpoints are protected by the service-certificate dependency
  plus the signed tenant-header machinery (fail closed);
* the Communication Hub never interprets envelope payloads (its A2A relay
  performs no payload/contract branching).
"""
from __future__ import annotations

import ast
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]

# Subtree scans — every .py file under these app subtrees must stay free of
# database imports.
_AR_ROOT = BACKEND_ROOT / "app" / "agent_runtime"
_CH_ROOT = BACKEND_ROOT / "app" / "communication_hub"
_CONTRACT_MODULE = BACKEND_ROOT / "app" / "services" / "agents" / "io_contract.py"

# Import fragments that would pull the datastore (SQLAlchemy models/sessions)
# into a service that must never touch the database.
_DB_IMPORT_MARKERS = (
    "from app.db",
    "import app.db",
    "from sqlalchemy",
    "import sqlalchemy",
    "from app.db.session",
    "AsyncSessionLocal",
)

# Envelope-interpretation markers: CH must never branch on the payload's
# business content or its contract semantics. (Shape detection via
# ``is_envelope_shaped`` is sanctioned by task 3.7 — it decides
# byte-identical relay versus synthesising a transport-level failure
# envelope; it reads no business fields.)
_ENVELOPE_INTERPRET_MARKERS = (
    "validation_status ==",
    "result_type ==",
    "normalize_result_envelope",
    "build_result_envelope",
    "resolve_stored_result_type",
    "assert_contract_invariants",
)


def _python_files(root: Path) -> list[Path]:
    return sorted(root.rglob("*.py"))


def _imports_of(path: Path) -> str:
    return path.read_text()


# ── AR / CH perform no database access ───────────────────────────────────────


def test_agent_runtime_imports_no_database_modules():
    for path in _python_files(_AR_ROOT):
        source = _imports_of(path)
        for marker in _DB_IMPORT_MARKERS:
            assert marker not in source, (
                f"ARCHITECTURE VIOLATION: {path.relative_to(BACKEND_ROOT)} "
                f"imports database machinery ({marker!r}) — only Control "
                "Center may connect to the database"
            )


def test_communication_hub_imports_no_database_modules():
    for path in _python_files(_CH_ROOT):
        source = _imports_of(path)
        for marker in _DB_IMPORT_MARKERS:
            assert marker not in source, (
                f"ARCHITECTURE VIOLATION: {path.relative_to(BACKEND_ROOT)} "
                f"imports database machinery ({marker!r}) — CH is "
                "transport-only and holds no datastore access"
            )


# ── the contract module stays pure ──────────────────────────────────────────


def test_contract_module_has_no_datastore_dependency():
    source = _imports_of(_CONTRACT_MODULE)
    for marker in _DB_IMPORT_MARKERS:
        assert marker not in source, (
            f"ARCHITECTURE VIOLATION: the pure contract module "
            f"({_CONTRACT_MODULE.relative_to(BACKEND_ROOT)}) imports "
            f"{marker!r} — it must remain free of any database or session "
            "dependency (both CC and AR import it)"
        )
    # and it really imports — a pure module must import in any process.
    from app.services.agents import io_contract  # noqa: F401


def test_contract_module_exposes_the_single_resolution_surface():
    """The module owns declared-result-type normalisation, resolution and
    envelope building — consumers ask it rather than re-deriving."""
    from app.services.agents import io_contract as contract

    for symbol in (
        "normalize_declared_result_type",
        "normalize_legacy_contract",
        "resolve_contract",
        "build_contract_snapshot",
        "build_result_envelope",
        "normalize_result_envelope",
        "assert_contract_invariants",
        "resolve_stored_result_type",
    ):
        assert hasattr(contract, symbol), (
            f"contract module lost its single-origin surface: {symbol}"
        )


# ── internal endpoints are service-certificate + signed-header protected ────


def test_internal_data_plane_endpoints_require_service_certificate():

    from app.api.v1.internal import session_data

    for route in session_data.InternalSessionDataRouter.routes:
        deps = list(route.dependencies)
        dep_names = [getattr(d.dependency, "__name__", "") for d in deps]
        assert any(n == "require_service_certificate" for n in dep_names) and any(
            n == "require_internal_tenant_context" for n in dep_names
        ), (
            f"ARCHITECTURE VIOLATION: internal data-plane route "
            f"{route.path} lost its service-certificate dependency or its "
            f"signed tenant-header validation (deps: {dep_names})"
        )


def test_internal_client_surface_is_certificate_gated_at_inclusion():
    """Internal routes are only served through CC's fail-closed internal
    request validation: every internal route declares (or inherits) the
    service-certificate dependency, and the signed tenant-header machinery
    is exercised per-request (see
    tests/integration/test_internal_auth_security.py and
    tests/test_internal_endpoint_allowlist_coverage.py, which must remain
    green)."""
    from app.main import create_app

    app = create_app()
    internal_routes = [
        r
        for r in app.routes
        if getattr(r, "path", "").startswith("/api/v1/internal/")
    ]
    assert internal_routes, "internal API disappeared"
    # The app registers tenant resolution + JWT auth middleware; internal
    # fail-closed validation rides the route dependencies asserted above and
    # the dedicated suites pin the 401-without-signed-headers behaviour.
    middleware_names = [m.cls.__name__ for m in app.user_middleware]
    assert "TenantResolutionMiddleware" in middleware_names
    assert "JWTAuthMiddleware" in middleware_names


# ── CH never interprets envelope payloads ───────────────────────────────────


def test_communication_hub_does_not_interpret_envelope_payloads():
    for path in _python_files(_CH_ROOT):
        source = _imports_of(path)
        for marker in _ENVELOPE_INTERPRET_MARKERS:
            assert marker not in source, (
                f"ARCHITECTURE VIOLATION: {path.relative_to(BACKEND_ROOT)} "
                f"interprets envelope payloads ({marker!r}) — CH is a "
                "pass-through and must never branch on payload or contract "
                "semantics"
            )


def test_hub_a2a_relay_repasses_the_envelope_byte_identically():
    """Behavioural pin (Phase 3.7): the relayed result equals what the child
    persisted — no reshaping, no interpretation."""
    # covered in depth by tests/communication_hub/test_a2a_envelope_passthrough.py;
    # here we assert that suite exists so the guarantee cannot be dropped
    # silently.
    passthrough = (
        BACKEND_ROOT
        / "tests"
        / "communication_hub"
        / "test_a2a_envelope_passthrough.py"
    )
    assert passthrough.exists(), (
        "the CH envelope pass-through suite disappeared — the transport-only "
        "guarantee loses its behavioural pin"
    )


# ── no key, vault, or envelope cipher reaches AR / CH (Phase 8.4) ───────────

#: Modules that hold the sole crypto/secret machinery. Agent Runtime and
#: Communication Hub must never import them (the key is Control Center only).
_SECRET_PROTECTION_MODULES = (
    "app.core.credential_vault",
    "app.core.key_management",
    "app.core.secret_envelope",
    "app.core.secret_registry",
    "app.services.security",
    "app.services.security.backfill_service",
    "app.services.security.rotation_service",
    "app.services.security.protection_audit",
)

#: The environment variable that carries the external master key.
_SECRET_KEY_VARIABLE = "CREDENTIAL_VAULT_KEY"


def _docstring_ids(tree: ast.AST) -> set[int]:
    """ids of string constants that are module/class/function docstrings."""
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            body = getattr(node, "body", None) or []
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                ids.add(id(body[0].value))
    return ids


def _imported_modules(tree: ast.AST) -> list[tuple[int, str]]:
    """Every ``import`` / ``from ... import`` target as (lineno, dotted name)."""
    modules: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if base:
                modules.append((node.lineno, base))
            for alias in node.names:
                name = f"{base}.{alias.name}" if base else alias.name
                modules.append((node.lineno, name))
    return modules


def _string_constants(tree: ast.AST) -> list[tuple[int, str]]:
    """Non-docstring string literals (catches dynamic import machinery)."""
    docstrings = _docstring_ids(tree)
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
    ]


def _is_secret_module(name: str) -> bool:
    return any(
        name == module or name.startswith(f"{module}.")
        for module in _SECRET_PROTECTION_MODULES
    )


def _secret_protection_violations(path: Path) -> list[str]:
    """Return every secret-machinery reference in one source file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    violations: list[str] = []
    import_hits: set[tuple[int, str]] = set()
    for lineno, module in _imported_modules(tree):
        if not _is_secret_module(module):
            continue
        root = next(
            item
            for item in _SECRET_PROTECTION_MODULES
            if module == item or module.startswith(f"{item}.")
        )
        import_hits.add((lineno, f"imports {root!r} (line {lineno})"))
    violations.extend(message for _lineno, message in sorted(import_hits))
    for lineno, value in _string_constants(tree):
        if _is_secret_module(value.strip()):
            # Dynamic import (importlib / __import__) of a prohibited module.
            violations.append(f"references {value!r} in a string (line {lineno})")
        if _SECRET_KEY_VARIABLE in value:
            violations.append(
                f"reads {_SECRET_KEY_VARIABLE} (line {lineno})"
            )
    return violations


def _assert_no_secret_protection(root: Path, service: str) -> None:
    problems: list[str] = []
    for path in _python_files(root):
        for violation in _secret_protection_violations(path):
            problems.append(f"{path.relative_to(BACKEND_ROOT)} {violation}")
    assert problems == [], (
        f"ARCHITECTURE VIOLATION: {service} must hold no key and perform no "
        "decryption — only Control Center may import the vault, key manager, "
        f"envelope cipher, secret registry, or rotation/backfill services: {problems}"
    )


def test_agent_runtime_holds_no_key_or_vault():
    _assert_no_secret_protection(_AR_ROOT, "Agent Runtime")


def test_communication_hub_holds_no_key_or_vault():
    _assert_no_secret_protection(_CH_ROOT, "Communication Hub")


def test_secret_protection_scan_detects_a_prohibited_import(tmp_path: Path):
    """Robustness control: the scan fails on a newly added offending file."""
    offending = tmp_path / "future_module.py"
    offending.write_text(
        "from app.core.key_management import TenantKeyStore\n"
        "import os\n"
        "KEY = os.environ['CREDENTIAL_VAULT_KEY']\n",
        encoding="utf-8",
    )
    problems = _secret_protection_violations(offending)
    assert len(problems) == 2
    assert any("app.core.key_management" in problem for problem in problems)
    assert any("CREDENTIAL_VAULT_KEY" in problem for problem in problems)


def test_secret_protection_scan_ignores_docstring_and_comment_references(
    tmp_path: Path,
):
    """A documented (non-executable) reference is not an architecture breach."""
    harmless = tmp_path / "documented.py"
    harmless.write_text(
        '"""Talks about app.core.credential_vault and CREDENTIAL_VAULT_KEY only."""\n'
        "# A comment mentioning CREDENTIAL_VAULT_KEY and app.core.key_management\n"
        "VALUE = 'plain'\n",
        encoding="utf-8",
    )
    assert _secret_protection_violations(harmless) == []

