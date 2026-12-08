"""CLI entrypoint for the Parthenon backend.

Usage:
    python -m app.cli setup-identity --help

Sub-commands:
    setup-identity  Provision the identity provider (Keycloak or external OIDC).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from typing import Optional

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


async def _run_setup_identity(args: argparse.Namespace) -> int:
    """Execute the identity bootstrap and return exit code 0/1."""
    from app.db.session import AsyncSessionLocal
    from app.schemas.identity_bootstrap import ProviderSetupRequest, ProviderType
    from app.services.identity.bootstrap_service import IdentityBootstrapService

    provider_type_str: str = args.provider_type
    try:
        provider_type = ProviderType(provider_type_str)
    except ValueError:
        logger.error(
            "Invalid --provider-type %r. Valid values: %s",
            provider_type_str,
            ", ".join(pt.value for pt in ProviderType),
        )
        return 1

    request = ProviderSetupRequest(
        provider_type=provider_type,
        keycloak_url=getattr(args, "keycloak_url", None),
        realm_name=getattr(args, "realm", None),
        client_id=getattr(args, "client_id", None),
        admin_user=getattr(args, "admin_user", None),
        admin_password=getattr(args, "admin_password", None),
        initial_admin_password=getattr(args, "initial_admin_password", None),
        client_secret=getattr(args, "client_secret", None),
        oidc_discovery_url=getattr(args, "external_oidc_url", None),
    )

    service = IdentityBootstrapService()
    async with AsyncSessionLocal() as db:
        try:
            if provider_type == ProviderType.KEYCLOAK_BUNDLED:
                result = await service.provision_bundled_keycloak(db, request)
            else:
                result = await service.provision_external_oidc(db, request)
        except Exception as exc:
            logger.error("Provisioning raised an unexpected error: %s", exc)
            return 1

    summary = {
        "success": result.success,
        "provider_type": result.provider_type,
        "oidc_provider_url": result.oidc_provider_url,
        "realm_name": result.realm_name,
        "client_id": result.client_id,
    }
    if not result.success:
        summary["error_code"] = result.error_code
        summary["detail"] = result.detail

    print(json.dumps(summary, indent=2))

    if result.success:
        logger.info("Identity provider setup complete.")
        return 0
    else:
        logger.error("Identity provider setup failed: %s", result.detail)
        return 1


async def _run_seed_skills() -> int:
    """Execute the skill seeder and return exit code 0/1."""
    from app.db.session import AsyncSessionLocal
    from app.services.skill_seeder import SkillSeeder

    async with AsyncSessionLocal() as db:
        try:
            summary = await SkillSeeder().run(db)
            await db.commit()
        except Exception as exc:
            logger.error("Skill seeder raised an unexpected error: %s", exc)
            return 1

    for skill_name, action in summary.items():
        logger.info("  %s: %s", skill_name, action)

    print(json.dumps({"status": "ok", "skills": summary}, indent=2))
    return 0


def _print_audit_report(report) -> None:
    """Print the value-free audit report (counts and locations only)."""
    print("Secret protection audit (read-only)")
    print("=" * 78)
    for location in report.locations:
        counts = ", ".join(
            f"{name}={value}"
            for name, value in location.counts.items()
            if value or name in ("envelope", "legacy", "plaintext_suspect")
        )
        marker = "  ⚠" if location.has_problems else "  ✓"
        print(
            f"{marker} {location.name} ({location.location}) "
            f"[{location.protection}] {counts}"
        )
        if location.plaintext_blob_rows:
            print(
                "      plaintext OAuth client secret still in blob: "
                f"{location.plaintext_blob_rows}"
            )
    print("-" * 78)
    if report.address_findings:
        for finding in report.address_findings:
            print(
                f"address {finding.name} ({finding.location}): "
                f"credential_bearing={finding.credential_bearing}"
            )
    else:
        print("address fields: none flagged")
    print("=" * 78)
    print("verdict:", "PASS" if report.ok else "FAIL")


async def _run_secrets_audit(args: argparse.Namespace) -> int:
    """Read-only classification of every registered secret location."""
    from app.db.session import AsyncSessionLocal
    from app.services.security.protection_audit import run_protection_audit

    async with AsyncSessionLocal() as db:
        try:
            report = await run_protection_audit(db)
        finally:
            # Read-only: never persist anything from the audit.
            await db.rollback()

    payload = report.to_dict()
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
    else:
        _print_audit_report(report)
    return 0 if report.ok else 1


async def _run_secrets_backfill(args: argparse.Namespace) -> int:
    """Resumable, idempotent legacy/plaintext-to-envelope conversion."""
    from app.core.config import get_settings
    from app.db.session import AsyncSessionLocal
    from app.services.security.backfill_service import run_backfill

    settings = get_settings()
    batch_size = getattr(args, "batch_size", None) or int(
        getattr(settings, "secret_backfill_batch_size", 0) or 0
    )
    if batch_size < 1:
        batch_size = 200

    locations = getattr(args, "location", None) or None
    async with AsyncSessionLocal() as db:
        try:
            result = await run_backfill(
                db,
                dry_run=getattr(args, "dry_run", False),
                batch_size=batch_size,
                locations=locations,
                after=getattr(args, "after", None),
                commit=True,
            )
        except ValueError as exc:
            await db.rollback()
            logger.error("Invalid backfill arguments: %s", exc)
            return 1
        except Exception as exc:  # noqa: BLE001 — operator-facing summary
            await db.rollback()
            logger.error("Secret backfill raised an unexpected error: %s", exc)
            return 1

    payload = result.to_dict()
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
    else:
        print("Secret protection backfill")
        print("=" * 78)
        if result.dry_run:
            print("MODE: dry-run (no writes)")
        for item in result.locations:
            print(
                f"- {item.location}: processed={item.processed} "
                f"converted={item.converted} skipped={item.skipped} "
                f"failed={item.failed} cursor={item.next_cursor}"
            )
        for address in result.addresses:
            print(
                f"- address {address.location}: scanned={address.scanned} "
                f"sanitized={address.sanitized}"
            )
        print("=" * 78)
        print(
            f"total: processed={result.processed} converted={result.converted} "
            f"skipped={result.skipped} failed={result.failed}"
        )
        cursors = result.next_cursor
        if cursors:
            print("next cursor (resume with --after):")
            for location, cursor in cursors.items():
                print(f"  {location}: {cursor}")
        else:
            print("next cursor: none (all selected locations complete)")
    return 0 if result.failed == 0 else 1


def _print_rotation_result(result) -> None:
    """Human-readable, value-free rotation summary."""
    print(f"Secret rotation: {result.operation}")
    print("=" * 78)
    if result.dry_run:
        print("MODE: dry-run (no writes)")
    print(f"scope: {result.scope}")
    if result.from_key_version is not None or result.to_key_version is not None:
        print(
            f"key version: {result.from_key_version} -> {result.to_key_version}"
        )
    if result.from_generation or result.to_generation:
        print(
            f"external key generation: {result.from_generation or '-'} -> "
            f"{result.to_generation or '-'}"
        )
    if result.operation == "kek_rotation" and result.dry_run:
        print(f"data keys that would be re-wrapped: {result.total_records}")
    else:
        print(
            f"records: total={result.total_records} processed={result.processed_records} "
            f"re-encrypted={result.reencrypted_records} "
            f"skipped={result.skipped_records} failed={result.failed_records}"
        )
    print(f"previous key retired: {'yes' if result.retired_previous else 'no'}")
    print(f"status: {result.status}")
    if result.resume_cursor:
        print(f"resume cursor: {result.resume_cursor}")
    if result.last_error:
        print(f"last error: {result.last_error}")
    print("=" * 78)


def _rotation_batch_size(args) -> int:
    from app.core.config import get_settings

    configured = int(
        getattr(get_settings(), "secret_rotation_batch_size", 0) or 0
    )
    batch_size = getattr(args, "batch_size", None) or configured or 200
    return max(int(batch_size), 1)


async def _run_secrets_rotate_kek(args: argparse.Namespace) -> int:
    """External master-key rotation: re-wrap data keys only."""
    from app.db.session import AsyncSessionLocal
    from app.services.security.rotation_service import (
        RotationError,
        RotationService,
    )

    async with AsyncSessionLocal() as db:
        try:
            result = await RotationService(
                batch_size=_rotation_batch_size(args)
            ).rotate_master_key(
                db,
                dry_run=getattr(args, "dry_run", False),
                resume=getattr(args, "resume", False),
            )
        except RotationError as exc:
            await db.rollback()
            logger.error("Master-key rotation refused: %s", exc)
            return 1
        except Exception as exc:  # noqa: BLE001 — operator-facing summary
            await db.rollback()
            logger.error("Master-key rotation raised an unexpected error: %s", exc)
            return 1

    if getattr(args, "json", False):
        print(json.dumps(result.to_dict(), indent=2))
    else:
        _print_rotation_result(result)
    return 0 if result.ok else 1


async def _run_secrets_rotate_tenant(args: argparse.Namespace) -> int:
    """Per-tenant (or platform-scope) data-key rotation with re-encryption."""
    from app.db.session import AsyncSessionLocal
    from app.services.security.rotation_service import (
        RotationError,
        RotationService,
        resolve_scope_reference,
    )

    async with AsyncSessionLocal() as db:
        try:
            tenant_id = await resolve_scope_reference(db, args.tenant)
            result = await RotationService(
                batch_size=_rotation_batch_size(args)
            ).rotate_tenant_data_key(
                db,
                tenant_id=tenant_id,
                dry_run=getattr(args, "dry_run", False),
                resume=getattr(args, "resume", False),
            )
        except RotationError as exc:
            await db.rollback()
            logger.error("Data-key rotation refused: %s", exc)
            return 1
        except Exception as exc:  # noqa: BLE001 — operator-facing summary
            await db.rollback()
            logger.error("Data-key rotation raised an unexpected error: %s", exc)
            return 1

    if getattr(args, "json", False):
        print(json.dumps(result.to_dict(), indent=2))
    else:
        _print_rotation_result(result)
    return 0 if result.ok else 1


def _print_rotation_status(report) -> None:
    print("Secret rotation status (read-only)")
    print("=" * 78)
    print(f"active generation: {report.active_generation or 'unavailable'}")
    print(
        "previous key configured: "
        f"{'yes' if report.previous_key_configured else 'no'}"
        + (
            f" ({report.previous_generation})"
            if report.previous_generation
            else ""
        )
    )
    print("-" * 78)
    print("data keys:")
    if not report.keys:
        print("  none")
    for key in report.keys:
        print(
            f"  {key['scope']} version={key['key_version']} "
            f"status={key['status']} generation={key['external_key_generation']}"
        )
    print("-" * 78)
    print("recent rotation runs:")
    if not report.runs:
        print("  none")
    for run in report.runs:
        print(
            f"  {run['run_id']} {run['scope_type']} scope={run['scope']} "
            f"status={run['status']} "
            f"processed={run['processed_records']}/{run['total_records']} "
            f"failed={run['failed_records']}"
        )
        if run["last_error"]:
            print(f"    last error: {run['last_error']}")
    print("=" * 78)


async def _run_secrets_rotation_status(args: argparse.Namespace) -> int:
    """Read-only key generations and rotation-run progress."""
    from app.db.session import AsyncSessionLocal
    from app.services.security.rotation_service import get_rotation_status

    async with AsyncSessionLocal() as db:
        try:
            report = await get_rotation_status(db)
        finally:
            # Read-only: never persist anything from a status read.
            await db.rollback()

    if getattr(args, "json", False):
        print(json.dumps(report.to_dict(), indent=2))
    else:
        _print_rotation_status(report)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Parthenon CLI",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # ── setup-identity sub-command ──────────────────────────────────────
    setup = subparsers.add_parser(
        "setup-identity",
        help="Provision the identity provider.",
        description=(
            "Provision a bundled Keycloak instance or register an external OIDC provider.\n\n"
            "Examples:\n"
            "  Bundled Keycloak:\n"
            "    python -m app.cli setup-identity \\\n"
            "      --provider-type keycloak_bundled \\\n"
            "      --keycloak-url http://localhost:8082 \\\n"
            "      --realm parthenon \\\n"
            "      --client-id parthenon-api \\\n"
            "      --admin-user admin \\\n"
            "      --admin-password secret \\\n"
            "      --initial-admin-password adminpass\n\n"
            "  External OIDC / Azure EntraID:\n"
            "    python -m app.cli setup-identity \\\n"
            "      --provider-type keycloak_external \\\n"
            "      --external-oidc-url https://sso.example.com/realms/myapp/.well-known/openid-configuration \\\n"
            "      --client-id parthenon \\\n"
            "      --client-secret my-secret"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    setup.add_argument(
        "--provider-type",
        required=True,
        choices=[pt.value for pt in __import__("app.schemas.identity_bootstrap", fromlist=["ProviderType"]).ProviderType],
        help="Identity provider type.",
    )
    setup.add_argument("--keycloak-url", dest="keycloak_url", help="Base URL of the Keycloak instance.")
    setup.add_argument("--realm", dest="realm", help="Keycloak realm name.")
    setup.add_argument("--client-id", dest="client_id", help="OIDC client ID.")
    setup.add_argument("--admin-user", dest="admin_user", help="Keycloak master-realm admin username.")
    setup.add_argument("--admin-password", dest="admin_password", help="Keycloak master-realm admin password.")
    setup.add_argument(
        "--initial-admin-password",
        dest="initial_admin_password",
        help="Password for the initial Parthenon admin user created in the realm.",
    )
    setup.add_argument("--client-secret", dest="client_secret", help="Pre-existing OIDC client secret.")
    setup.add_argument(
        "--external-oidc-url",
        dest="external_oidc_url",
        help="Full /.well-known/openid-configuration URL (external OIDC providers).",
    )

    # ── seed-skills sub-command ─────────────────────────────────────────
    subparsers.add_parser(
        "seed-skills",
        help="Seed default platform skills (save_result, send_notification).",
        description=(
            "Idempotently creates the default platform skills if they do not already exist.\n\n"
            "Example:\n"
            "  python -m app.cli seed-skills"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    # ── secrets-audit sub-command ───────────────────────────────────────
    audit = subparsers.add_parser(
        "secrets-audit",
        help="Read-only audit of every secret-bearing location.",
        description=(
            "Classify every registered secret location as envelope / legacy /\n"
            "plaintext_suspect / hashed / unreadable, flag credential-bearing base\n"
            "addresses, and print counts and location names only (never a value).\n"
            "Exits non-zero when legacy or plaintext-suspect values remain.\n\n"
            "Examples:\n"
            "  python -m app.cli secrets-audit\n"
            "  python -m app.cli secrets-audit --json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    audit.add_argument(
        "--json",
        action="store_true",
        help="Emit the machine-readable report (CI/ops).",
    )

    # ── secrets-backfill sub-command ────────────────────────────────────
    backfill = subparsers.add_parser(
        "secrets-backfill",
        help="Resumable backfill of legacy/plaintext secrets to envelopes.",
        description=(
            "Convert legacy single-key ciphertext and plaintext OAuth client\n"
            "secrets into tenant/platform-bound envelopes. Resumable (cursor in\n"
            "platform_settings) and idempotent (re-running is a no-op).\n\n"
            "Examples:\n"
            "  python -m app.cli secrets-backfill --dry-run\n"
            "  python -m app.cli secrets-backfill --batch-size 100\n"
            "  python -m app.cli secrets-backfill --location mcp_servers.encrypted_oauth_client_secret\n"
            "  python -m app.cli secrets-backfill --after <cursor>"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    backfill.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        help="Classify and count without writing anything.",
    )
    backfill.add_argument(
        "--batch-size",
        dest="batch_size",
        type=int,
        default=None,
        help="Rows per batch (default: SECRET_BACKFILL_BATCH_SIZE or 200).",
    )
    backfill.add_argument(
        "--location",
        dest="location",
        action="append",
        default=None,
        metavar="TABLE.COLUMN",
        help="Restrict to a registered location (repeatable).",
    )
    backfill.add_argument(
        "--after",
        dest="after",
        default=None,
        help="Resume after this primary-key cursor.",
    )
    backfill.add_argument(
        "--json",
        action="store_true",
        help="Emit the machine-readable summary.",
    )

    # ── secrets-rotate-kek sub-command ──────────────────────────────────
    rotate_kek = subparsers.add_parser(
        "secrets-rotate-kek",
        help="Rotate the external master key (re-wrap data keys only).",
        description=(
            "Unwrap every stored data key with CREDENTIAL_VAULT_KEY_PREVIOUS and\n"
            "re-wrap it with the active CREDENTIAL_VAULT_KEY. No tenant data is\n"
            "rewritten, so the operation is fast and safe to interrupt. Rows\n"
            "already on the active generation are skipped (idempotent).\n\n"
            "Examples:\n"
            "  python -m app.cli secrets-rotate-kek --dry-run\n"
            "  python -m app.cli secrets-rotate-kek\n"
            "  python -m app.cli secrets-rotate-kek --resume"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    rotate_kek.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        help="Count data keys that would be re-wrapped; writes nothing.",
    )
    rotate_kek.add_argument(
        "--resume",
        dest="resume",
        action="store_true",
        help="Resume an interrupted/failed master-key rotation run.",
    )
    rotate_kek.add_argument(
        "--batch-size",
        dest="batch_size",
        type=int,
        default=None,
        help="Data keys per batch (default: SECRET_ROTATION_BATCH_SIZE or 200).",
    )
    rotate_kek.add_argument(
        "--json",
        action="store_true",
        help="Emit the machine-readable summary.",
    )

    # ── secrets-rotate-tenant sub-command ───────────────────────────────
    rotate_tenant = subparsers.add_parser(
        "secrets-rotate-tenant",
        help="Rotate one scope's data key and re-encrypt its secrets in batches.",
        description=(
            "Create a new data-key generation for a tenant (or the platform\n"
            "scope, for pre-adoption data), re-encrypt that scope's sealed values\n"
            "in resumable batches, and retire the previous key only after every\n"
            "row is confirmed converted. Reads keep working throughout. Other\n"
            "scopes are untouched.\n\n"
            "Use `--tenant platform` to rotate the platform (tenant-less) scope.\n\n"
            "Examples:\n"
            "  python -m app.cli secrets-rotate-tenant --tenant acme --dry-run\n"
            "  python -m app.cli secrets-rotate-tenant --tenant acme\n"
            "  python -m app.cli secrets-rotate-tenant --tenant platform\n"
            "  python -m app.cli secrets-rotate-tenant --tenant acme --resume"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    rotate_tenant.add_argument(
        "--tenant",
        dest="tenant",
        required=True,
        metavar="SLUG|ID|platform",
        help="Tenant slug or UUID, or `platform` for the tenant-less scope.",
    )
    rotate_tenant.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        help="Count values that would be re-encrypted; writes nothing.",
    )
    rotate_tenant.add_argument(
        "--resume",
        dest="resume",
        action="store_true",
        help="Resume an interrupted/failed run for this scope from its cursor.",
    )
    rotate_tenant.add_argument(
        "--batch-size",
        dest="batch_size",
        type=int,
        default=None,
        help="Rows per batch (default: SECRET_ROTATION_BATCH_SIZE or 200).",
    )
    rotate_tenant.add_argument(
        "--json",
        action="store_true",
        help="Emit the machine-readable summary.",
    )

    # ── secrets-rotation-status sub-command ─────────────────────────────
    rotation_status = subparsers.add_parser(
        "secrets-rotation-status",
        help="Read-only rotation status (keys and runs).",
        description=(
            "Print the active/previous master-key identifiers, every wrapped data\n"
            "key's scope/version/generation/status, and recent rotation runs with\n"
            "counts and cursors. Contains no key material or secret values.\n\n"
            "Examples:\n"
            "  python -m app.cli secrets-rotation-status\n"
            "  python -m app.cli secrets-rotation-status --json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    rotation_status.add_argument(
        "--json",
        action="store_true",
        help="Emit the machine-readable report.",
    )

    return parser


def main() -> None:
    """CLI entry point."""
    parser = _build_parser()
    args = parser.parse_args()

    if args.command == "setup-identity":
        exit_code = asyncio.run(_run_setup_identity(args))
        sys.exit(exit_code)
    elif args.command == "seed-skills":
        exit_code = asyncio.run(_run_seed_skills())
        sys.exit(exit_code)
    elif args.command == "secrets-audit":
        exit_code = asyncio.run(_run_secrets_audit(args))
        sys.exit(exit_code)
    elif args.command == "secrets-backfill":
        exit_code = asyncio.run(_run_secrets_backfill(args))
        sys.exit(exit_code)
    elif args.command == "secrets-rotate-kek":
        exit_code = asyncio.run(_run_secrets_rotate_kek(args))
        sys.exit(exit_code)
    elif args.command == "secrets-rotate-tenant":
        exit_code = asyncio.run(_run_secrets_rotate_tenant(args))
        sys.exit(exit_code)
    elif args.command == "secrets-rotation-status":
        exit_code = asyncio.run(_run_secrets_rotation_status(args))
        sys.exit(exit_code)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
