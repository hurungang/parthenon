"""OpenAPI 3.x importer / validator for API integrations.

Pure service (no database I/O): parses a JSON or YAML OpenAPI 3.x document,
validates its structure, extracts the **full** operation catalogue (stable
identity, routing facts, agent-facing input JSON Schema, response schema
view), derives deterministic ``<slug>____<operation>`` tool names, extracts a
credential-free ``base_url`` snapshot, computes a content hash and emits
non-blocking warnings.

Invalid documents raise :class:`OpenApiImportError` carrying structured
``{code, field, problem, remedy}`` problems — callers must never persist a
version from an invalid parse.

Routing metadata (parameter locations + request body mapping) is persisted
inside the operation's ``input_schema`` under the JSON-Schema extension key
``x-parthenon-routing`` (plus per-property ``x-in`` / ``x-param-name``
annotations). The REST executor reads this metadata to build outbound HTTP
requests, and the version comparer reconstructs the operation facts from the
stored columns + this metadata — no extra database column is required.
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from app.db.models.api_integration import (
    ApiSpecParseStatus,
    ApiSpecSourceFormat,
    HttpMethod,
)
from app.services.agents.tool_naming import build_tool_name

#: JSON-Schema extension key carrying the operation's HTTP routing metadata.
ROUTING_METADATA_KEY = "x-parthenon-routing"

#: HTTP methods recognised as OpenAPI path-item operations, in stable order.
_HTTP_METHODS: tuple[str, ...] = (
    "get",
    "post",
    "put",
    "patch",
    "delete",
    "head",
    "options",
)

_PARAMETER_LOCATIONS = frozenset({"path", "query", "header", "cookie"})

#: Request body methods that cannot carry a body per the OpenAPI spec.
_NO_BODY_METHODS = frozenset({"get", "head", "delete", "options"})

_TOOL_SEGMENT_RE = re.compile(r"[^A-Za-z0-9_-]+")
_PATH_NORMALIZE_RE = re.compile(r"[^A-Za-z0-9]+")
_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")


# ── Structured errors ────────────────────────────────────────────────────────


def _problem(code: str, field: str, problem: str, remedy: str) -> dict[str, str]:
    return {
        "code": code,
        "field": field,
        "problem": problem,
        "remedy": remedy,
    }


class OpenApiImportError(Exception):
    """Structured OpenAPI validation/parse failure.

    ``errors`` is a list of ``{code, field, problem, remedy}`` dicts; invalid
    specifications never become versions.
    """

    code = "invalid_openapi"

    def __init__(
        self,
        message: str,
        errors: list[dict[str, str]] | None = None,
        *,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.errors = list(errors or [])
        if code:
            self.code = code

    def to_detail(self) -> dict[str, Any]:
        return {
            "error": self.code,
            "message": self.message,
            "problems": self.errors,
        }


# ── Parsed result dataclasses ────────────────────────────────────────────────


@dataclass
class ParsedOperation:
    """One extracted OpenAPI operation with stable identity and facts."""

    operation_key: str
    operation_id: str | None
    method: HttpMethod
    path: str
    summary: str | None
    api_description: str | None
    input_schema: dict[str, Any]
    response_schema: dict[str, Any] | None
    tool_name: str
    facts: dict[str, Any] = field(default_factory=dict)

    @property
    def fact_fingerprint(self) -> str:
        return _canonical_hash(self.facts)


@dataclass
class ParsedSpec:
    """Parsed OpenAPI specification snapshot (no credentials)."""

    source_format: ApiSpecSourceFormat
    spec_title: str
    spec_version: str
    base_url: str
    source_document: dict[str, Any]
    content_hash: str
    parse_status: ApiSpecParseStatus
    operations: list[ParsedOperation]
    warnings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def parse_errors(self) -> list[dict[str, Any]]:
        # Invalid specifications are rejected before a ParsedSpec is produced.
        return []


# ── Fact helpers (shared with the version comparer) ──────────────────────────


def _enum_value(value: Any) -> str:
    return value.value if hasattr(value, "value") else str(value)


def _canonical_hash(value: Any) -> str:
    canonical = json.dumps(
        value, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _routing_metadata(input_schema: Any) -> dict[str, Any]:
    if not isinstance(input_schema, dict):
        return {}
    routing = input_schema.get(ROUTING_METADATA_KEY)
    return routing if isinstance(routing, dict) else {}


def operation_facts(
    *,
    method: Any,
    path: str,
    summary: str | None,
    api_description: str | None,
    input_schema: Any,
    response_schema: Any,
) -> dict[str, Any]:
    """Reconstruct comparable operation facts from stored operation columns.

    This is the single source of truth for change comparison: parsed
    operations derive their facts through the same function so facts are
    fully recoverable from persisted fields.
    """
    routing = _routing_metadata(input_schema)
    raw_parameters = routing.get("parameters") or []
    parameters = sorted(
        (
            {
                "arg": p.get("arg"),
                "in": p.get("in"),
                "name": p.get("name"),
                "required": bool(p.get("required")),
                "schema": p.get("schema") or {},
                "description": p.get("description"),
            }
            for p in raw_parameters
            if isinstance(p, dict)
        ),
        key=lambda p: (str(p.get("in") or ""), str(p.get("name") or ""), str(p.get("arg") or "")),
    )
    body_raw = routing.get("body")
    request_body: dict[str, Any] | None = None
    if isinstance(body_raw, dict) and body_raw.get("mode") not in (None, "none"):
        request_body = {
            "mode": body_raw.get("mode"),
            "content_type": body_raw.get("content_type"),
            "required": bool(body_raw.get("required", False)),
            "schema": body_raw.get("schema"),
        }
    return {
        "method": _enum_value(method).lower(),
        "path": path or "",
        "summary": (summary or "").strip(),
        "api_description": (api_description or "").strip(),
        "parameters": parameters,
        "request_body": request_body,
        "response_schema": response_schema or None,
    }


def diff_operation_facts(
    old_facts: dict[str, Any], new_facts: dict[str, Any]
) -> list[str]:
    """Human-readable labels of the facts that changed (empty when equal)."""
    labels: list[str] = []
    if old_facts.get("method") != new_facts.get("method"):
        labels.append("method")
    if old_facts.get("path") != new_facts.get("path"):
        labels.append("path")
    if old_facts.get("parameters") != new_facts.get("parameters"):
        labels.append("parameters")
    if old_facts.get("request_body") != new_facts.get("request_body"):
        labels.append("request body")
    if old_facts.get("response_schema") != new_facts.get("response_schema"):
        labels.append("response schema")
    if old_facts.get("summary") != new_facts.get("summary"):
        labels.append("summary")
    if old_facts.get("api_description") != new_facts.get("api_description"):
        labels.append("API description")
    return labels


# ── Schema / reference helpers ───────────────────────────────────────────────

#: Maximum nesting depth allowed while resolving a JSON Schema. Legitimate
#: generated specifications (e.g. nested Pydantic models) can exceed 20 levels.
_MAX_SCHEMA_DEPTH = 64


def _json_pointer_get(document: dict[str, Any], ref: str) -> Any:
    if not isinstance(ref, str) or not ref.startswith("#/"):
        raise ValueError(f"unsupported $ref '{ref}' (only local '#/...' references are supported)")
    node: Any = document
    for raw_part in ref[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list):
            try:
                node = node[int(part)]
            except (ValueError, IndexError) as exc:
                raise ValueError(f"unresolvable $ref '{ref}'") from exc
        else:
            raise ValueError(f"unresolvable $ref '{ref}'")
    return node


def _deref(
    document: dict[str, Any],
    obj: Any,
    *,
    seen: frozenset[str] = frozenset(),
    depth: int = 0,
) -> Any:
    """Resolve a single ``$ref`` chain on a non-schema object."""
    if depth > 20:
        raise ValueError("$ref chain too deep")
    if not isinstance(obj, dict) or "$ref" not in obj:
        return obj
    ref = obj.get("$ref")
    if not isinstance(ref, str):
        return obj
    if ref in seen:
        raise ValueError(f"circular $ref '{ref}'")
    target = _json_pointer_get(document, ref)
    merged = _deref(document, target, seen=seen | {ref}, depth=depth + 1)
    siblings = {k: v for k, v in obj.items() if k != "$ref"}
    if siblings and isinstance(merged, dict):
        return {**merged, **siblings}
    return merged


def _resolve_schema(
    document: dict[str, Any],
    schema: Any,
    *,
    seen: frozenset[str] = frozenset(),
    depth: int = 0,
) -> Any:
    """Recursively resolve local ``$ref``s inside a JSON Schema."""
    if depth > _MAX_SCHEMA_DEPTH:
        raise ValueError("schema nesting too deep")
    if isinstance(schema, list):
        return [
            _resolve_schema(document, item, seen=seen, depth=depth + 1)
            for item in schema
        ]
    if not isinstance(schema, dict):
        return schema
    if "$ref" in schema:
        ref = schema.get("$ref")
        if not isinstance(ref, str):
            return schema
        if ref in seen:
            raise ValueError(f"circular $ref '{ref}'")
        target = _json_pointer_get(document, ref)
        resolved = _resolve_schema(
            document, target, seen=seen | {ref}, depth=depth + 1
        )
        siblings = {k: v for k, v in schema.items() if k != "$ref"}
        if siblings and isinstance(resolved, dict):
            resolved_siblings = {
                k: _resolve_schema(document, v, seen=seen, depth=depth + 1)
                for k, v in siblings.items()
            }
            return {**resolved, **resolved_siblings}
        return resolved

    resolved_dict: dict[str, Any] = {}
    for key, value in schema.items():
        if key in ("properties", "patternProperties", "$defs", "definitions"):
            if isinstance(value, dict):
                resolved_dict[key] = {
                    prop: _resolve_schema(
                        document, prop_schema, seen=seen, depth=depth + 1
                    )
                    for prop, prop_schema in value.items()
                }
            else:
                resolved_dict[key] = value
        elif key in ("allOf", "anyOf", "oneOf", "prefixItems"):
            if isinstance(value, list):
                resolved_dict[key] = [
                    _resolve_schema(document, item, seen=seen, depth=depth + 1)
                    for item in value
                ]
            else:
                resolved_dict[key] = value
        elif key in (
            "items",
            "additionalProperties",
            "not",
            "contains",
            "if",
            "then",
            "else",
            "propertyNames",
        ):
            if isinstance(value, dict):
                resolved_dict[key] = _resolve_schema(
                    document, value, seen=seen, depth=depth + 1
                )
            else:
                resolved_dict[key] = value
        else:
            resolved_dict[key] = value
    return resolved_dict


# ── Naming helpers ───────────────────────────────────────────────────────────


def _normalize_path(path: str) -> str:
    collapsed = _PATH_NORMALIZE_RE.sub("_", path).strip("_")
    return collapsed.lower() or "root"


def _derived_operation_key(method: str, path: str) -> str:
    return f"{method}_{_normalize_path(path)}"


def _sanitize_tool_segment(raw: str) -> str:
    cleaned = _TOOL_SEGMENT_RE.sub("_", raw).strip("_")
    return cleaned or "operation"


def _strip_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


# ── Importer ─────────────────────────────────────────────────────────────────


class OpenApiImporter:
    """Parse and validate OpenAPI 3.x JSON/YAML specifications."""

    def parse(
        self,
        content: str | dict[str, Any],
        *,
        slug: str,
        source_format: ApiSpecSourceFormat | str | None = None,
        source_url: str | None = None,
    ) -> ParsedSpec:
        """Parse *content* and return a full :class:`ParsedSpec`.

        Raises :class:`OpenApiImportError` with structured problems when the
        document is malformed, unsupported or missing required structure.
        """
        document, detected_format = self._load_document(content, source_format)
        self._validate_structure(document)

        warnings: list[dict[str, Any]] = []
        info = document.get("info") or {}
        spec_title = _strip_or_none(info.get("title"))
        if not spec_title:
            spec_title = "Untitled API"
            warnings.append(
                {
                    "code": "missing_title",
                    "message": "The specification has no info.title; using 'Untitled API'.",
                }
            )
        # The user-facing API version comes from info.version (e.g. the API's
        # release version); fall back to the OpenAPI protocol version only when
        # the document omits it.
        spec_version = str(
            info.get("version") or document.get("openapi") or ""
        ).strip()

        base_url = self._extract_base_url(
            document, warnings, source_url=source_url
        )
        operations, errors = self._extract_operations(document, slug, warnings)
        if errors:
            raise OpenApiImportError(
                "The OpenAPI specification contains errors.",
                errors,
            )
        if not operations:
            raise OpenApiImportError(
                "The OpenAPI specification contains no operations.",
                [
                    _problem(
                        "no_operations",
                        "paths",
                        "No HTTP operations were found under 'paths'.",
                        "Provide an OpenAPI 3.x document with at least one operation "
                        "(get/post/put/patch/delete under a path item).",
                    )
                ],
            )

        content_hash = _canonical_hash(document)
        parse_status = (
            ApiSpecParseStatus.valid_with_warnings
            if warnings
            else ApiSpecParseStatus.valid
        )
        return ParsedSpec(
            source_format=detected_format,
            spec_title=spec_title,
            spec_version=spec_version,
            base_url=base_url,
            source_document=document,
            content_hash=content_hash,
            parse_status=parse_status,
            operations=operations,
            warnings=warnings,
        )

    # ── Loading / detection ───────────────────────────────────────────────

    def _load_document(
        self,
        content: str | dict[str, Any],
        source_format: ApiSpecSourceFormat | str | None,
    ) -> tuple[dict[str, Any], ApiSpecSourceFormat]:
        requested: str | None = None
        if isinstance(source_format, ApiSpecSourceFormat):
            requested = source_format.value
        elif isinstance(source_format, str) and source_format.strip():
            requested = source_format.strip().lower()
        if requested is not None and requested not in ("json", "yaml", "yml"):
            raise OpenApiImportError(
                "Unsupported specification format.",
                [
                    _problem(
                        "invalid_source_format",
                        "source_format",
                        f"Unknown format '{requested}'.",
                        "Provide 'json' or 'yaml' (or omit it to auto-detect).",
                    )
                ],
            )
        if requested == "yml":
            requested = "yaml"

        if isinstance(content, dict):
            detected = ApiSpecSourceFormat(requested or "json")
            return content, detected

        if not isinstance(content, str) or not content.strip():
            raise OpenApiImportError(
                "The specification document is empty.",
                [
                    _problem(
                        "empty_document",
                        "content",
                        "No specification content was provided.",
                        "Paste or upload an OpenAPI 3.x JSON/YAML document.",
                    )
                ],
            )

        text = content.strip()

        if requested == "json":
            parsed = self._loads_json(text)
            return parsed, ApiSpecSourceFormat.json
        if requested == "yaml":
            parsed = self._loads_yaml(text)
            return parsed, ApiSpecSourceFormat.yaml

        # Auto-detect: JSON first, then YAML.
        json_error: Exception | None = None
        try:
            return self._loads_json(text), ApiSpecSourceFormat.json
        except OpenApiImportError as exc:
            json_error = exc
        yaml_doc, yaml_error = self._try_loads_yaml(text)
        if yaml_error is None and yaml_doc is not None:
            return yaml_doc, ApiSpecSourceFormat.yaml
        raise OpenApiImportError(
            "The specification could not be parsed as JSON or YAML.",
            [
                _problem(
                    "malformed_document",
                    "content",
                    "The document is not valid JSON or YAML.",
                    "Check the specification syntax (paste the full, valid document).",
                )
            ],
        ) from json_error

    @staticmethod
    def _loads_json(text: str) -> dict[str, Any]:
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError) as exc:
            raise OpenApiImportError(
                "The specification is not valid JSON.",
                [
                    _problem(
                        "malformed_json",
                        "content",
                        f"JSON syntax error: {exc}",
                        "Fix the JSON syntax and re-import.",
                    )
                ],
            ) from exc
        if not isinstance(parsed, dict):
            raise OpenApiImportError(
                "The specification root must be a JSON object.",
                [
                    _problem(
                        "invalid_document_root",
                        "$",
                        "The document root is not an object.",
                        "Provide an OpenAPI 3.x JSON/YAML object.",
                    )
                ],
            )
        return parsed

    @staticmethod
    def _loads_yaml(text: str) -> dict[str, Any]:
        doc, error = OpenApiImporter._try_loads_yaml(text)
        if error is not None:
            raise OpenApiImportError(
                "The specification is not valid YAML.",
                [
                    _problem(
                        "malformed_yaml",
                        "content",
                        f"YAML parse error: {error}",
                        "Fix the YAML syntax and re-import.",
                    )
                ],
            )
        if not isinstance(doc, dict):
            raise OpenApiImportError(
                "The specification root must be a YAML mapping.",
                [
                    _problem(
                        "invalid_document_root",
                        "$",
                        "The document root is not an object.",
                        "Provide an OpenAPI 3.x JSON/YAML object.",
                    )
                ],
            )
        return doc

    @staticmethod
    def _try_loads_yaml(text: str) -> tuple[Any, Exception | None]:
        try:
            import yaml  # type: ignore
        except Exception as exc:  # pragma: no cover — environment dependency guard
            return None, exc
        try:
            return yaml.safe_load(text), None
        except Exception as exc:  # noqa: BLE001 — surface as structured error
            return None, exc

    # ── Structure validation ──────────────────────────────────────────────

    def _validate_structure(self, document: dict[str, Any]) -> None:
        errors: list[dict[str, str]] = []
        if "swagger" in document:
            errors.append(
                _problem(
                    "unsupported_version",
                    "swagger",
                    "Swagger 2.0 specifications are not supported.",
                    "Convert the document to OpenAPI 3.x (openapi: 3.0.x or 3.1.x).",
                )
            )
        openapi = document.get("openapi")
        if not isinstance(openapi, str) or not openapi.strip().startswith("3."):
            errors.append(
                _problem(
                    "unsupported_version",
                    "openapi",
                    "Only OpenAPI 3.x specifications are supported"
                    + (f" (got '{openapi}')" if openapi is not None else ""),
                    "Provide a document whose 'openapi' field is 3.0.x or 3.1.x.",
                )
            )
        info = document.get("info")
        if not isinstance(info, dict):
            errors.append(
                _problem(
                    "missing_info",
                    "info",
                    "The specification is missing the required 'info' object.",
                    "Add an 'info' object with at least a title and version.",
                )
            )
        paths = document.get("paths")
        if not isinstance(paths, dict):
            errors.append(
                _problem(
                    "missing_paths",
                    "paths",
                    "The specification is missing the required 'paths' object.",
                    "Add a 'paths' object containing the API operations.",
                )
            )
        if errors:
            raise OpenApiImportError(
                "The document is not a valid OpenAPI 3.x specification.",
                errors,
            )

    # ── Base URL extraction ───────────────────────────────────────────────

    def _extract_base_url(
        self,
        document: dict[str, Any],
        warnings: list[dict[str, Any]],
        *,
        source_url: str | None = None,
    ) -> str:
        servers = document.get("servers")
        if not isinstance(servers, list) or not servers:
            warnings.append(
                {
                    "code": "missing_servers",
                    "message": (
                        "No servers are defined in the specification; the "
                        "base_url snapshot is empty and activation will require "
                        "an editable specification with a server URL."
                    ),
                }
            )
            return ""

        first = servers[0]
        if not isinstance(first, dict) or not isinstance(first.get("url"), str) or not first["url"].strip():
            raise OpenApiImportError(
                "The specification's first server has no URL.",
                [
                    _problem(
                        "invalid_server_url",
                        "servers[0].url",
                        "The first server entry is missing a URL.",
                        "Define servers[0].url as an absolute http(s) URL with no credentials.",
                    )
                ],
            )
        if len(servers) > 1:
            warnings.append(
                {
                    "code": "multiple_servers",
                    "message": (
                        f"The specification defines {len(servers)} servers; "
                        "using the first server as the base_url snapshot."
                    ),
                }
            )

        url = self._substitute_server_variables(document, first).strip()
        # OpenAPI server URLs may be relative (e.g. "/api"). Resolve them
        # against the document URL when the specification was retrieved from
        # a URL (RFC 3986), so canonical locations like
        # https://host/api/openapi.json + servers[0].url="/api" work.
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            if source_url and str(source_url).strip():
                url = urllib.parse.urljoin(str(source_url).strip(), url)
        from app.core.url_sanitizer import UnsafeURLError, sanitize_base_url

        try:
            url = sanitize_base_url(url)
        except UnsafeURLError as exc:
            raise OpenApiImportError(
                "The specification's server URL embeds credentials.",
                [
                    _problem(
                        "credential_in_url",
                        "servers[0].url",
                        str(exc),
                        "Remove the embedded credential from the server URL; "
                        "configure credentials in an API session instead.",
                    )
                ],
            ) from exc

        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise OpenApiImportError(
                "The specification's server URL must be an absolute http(s) URL.",
                [
                    _problem(
                        "invalid_server_url",
                        "servers[0].url",
                        f"Server URL '{url}' is not an absolute http(s) URL.",
                        "Use an absolute URL such as https://api.example.com/v1, "
                        "or import the specification from a URL so relative server "
                        "URLs can be resolved against the document URL.",
                    )
                ],
            )
        return url.rstrip("/")

    @staticmethod
    def _substitute_server_variables(
        document: dict[str, Any], server: dict[str, Any]
    ) -> str:
        url = str(server.get("url") or "")
        variables = server.get("variables")
        variables = variables if isinstance(variables, dict) else {}

        def _replace(match: re.Match[str]) -> str:
            name = match.group(1)
            spec = variables.get(name)
            default = spec.get("default") if isinstance(spec, dict) else None
            if default is None:
                raise OpenApiImportError(
                    "The specification's server URL has an unresolved variable.",
                    [
                        _problem(
                            "unresolved_server_variable",
                            "servers[0].url",
                            f"Server URL variable '{{{name}}}' has no default value.",
                            "Provide a default value for the server variable or "
                            "use a concrete server URL.",
                        )
                    ],
                )
            return str(default)

        return re.sub(r"\{([^{}]+)\}", _replace, url)

    # ── Operation extraction ──────────────────────────────────────────────

    def _extract_operations(
        self,
        document: dict[str, Any],
        slug: str,
        warnings: list[dict[str, Any]],
    ) -> tuple[list[ParsedOperation], list[dict[str, str]]]:
        errors: list[dict[str, str]] = []
        operations: list[ParsedOperation] = []
        used_keys: dict[str, str] = {}
        used_tool_names: set[str] = set()
        paths = document.get("paths") or {}

        for path in sorted(paths.keys()):
            path_item = paths.get(path)
            if not isinstance(path_item, dict):
                errors.append(
                    _problem(
                        "invalid_path_item",
                        f"paths.{path}",
                        "The path item is not an object.",
                        "Define the path item as an object of HTTP operations.",
                    )
                )
                continue
            if not isinstance(path, str) or not path.startswith("/"):
                errors.append(
                    _problem(
                        "invalid_path",
                        f"paths.{path}",
                        "OpenAPI paths must begin with '/'.",
                        "Prefix the path with '/'.",
                    )
                )
                continue

            path_parameters = path_item.get("parameters")
            if path_parameters is not None and not isinstance(path_parameters, list):
                errors.append(
                    _problem(
                        "invalid_parameters",
                        f"paths.{path}.parameters",
                        "Path-level parameters must be an array.",
                        "Provide parameters as a JSON array.",
                    )
                )
                path_parameters = []
            path_parameters = path_parameters or []

            for method in _HTTP_METHODS:
                operation = path_item.get(method)
                if operation is None:
                    continue
                if not isinstance(operation, dict):
                    errors.append(
                        _problem(
                            "invalid_operation",
                            f"paths.{path}.{method}",
                            "The operation is not an object.",
                            "Define the operation as an object.",
                        )
                    )
                    continue

                field_prefix = f"paths.{path}.{method}"
                operation_id = _strip_or_none(operation.get("operationId"))
                if operation_id:
                    operation_key = operation_id
                else:
                    operation_key = _derived_operation_key(method, path)
                    warnings.append(
                        {
                            "code": "missing_operation_id",
                            "message": (
                                f"Operation {method.upper()} {path} has no operationId; "
                                f"derived stable identity '{operation_key}'."
                            ),
                            "path": path,
                            "operation_key": operation_key,
                        }
                    )

                if len(operation_key) > 400:
                    errors.append(
                        _problem(
                            "operation_key_too_long",
                            f"{field_prefix}.operationId",
                            "The operation identity exceeds 400 characters.",
                            "Use a shorter operationId.",
                        )
                    )
                    continue
                if operation_key in used_keys:
                    errors.append(
                        _problem(
                            "duplicate_operation_id",
                            f"{field_prefix}.operationId",
                            f"Duplicate operation identity '{operation_key}' "
                            f"(also used by {used_keys[operation_key]}).",
                            "Make operationId values unique within the specification.",
                        )
                    )
                    continue
                used_keys[operation_key] = f"{method.upper()} {path}"

                # Deterministic tool name with predictable de-duplication.
                segment = _sanitize_tool_segment(operation_key)
                candidate = build_tool_name(slug, segment)
                suffix = 2
                while candidate in used_tool_names:
                    candidate = build_tool_name(slug, f"{segment}_{suffix}")
                    suffix += 1
                used_tool_names.add(candidate)

                try:
                    input_schema, response_schema = self._build_schemas(
                        document, method, path, operation, path_parameters,
                        errors, field_prefix, warnings,
                    )
                except OpenApiImportError as exc:
                    errors.extend(exc.errors)
                    continue
                except ValueError as exc:
                    errors.append(
                        _problem(
                            "invalid_reference",
                            field_prefix,
                            str(exc),
                            "Use valid local '#/...' component references.",
                        )
                    )
                    continue

                summary = _strip_or_none(operation.get("summary"))
                api_description = _strip_or_none(operation.get("description"))
                facts = operation_facts(
                    method=HttpMethod(method),
                    path=path,
                    summary=summary,
                    api_description=api_description,
                    input_schema=input_schema,
                    response_schema=response_schema,
                )
                operations.append(
                    ParsedOperation(
                        operation_key=operation_key,
                        operation_id=operation_id,
                        method=HttpMethod(method),
                        path=path,
                        summary=summary,
                        api_description=api_description,
                        input_schema=input_schema,
                        response_schema=response_schema,
                        tool_name=candidate,
                        facts=facts,
                    )
                )

        return operations, errors

    # ── Schema conversion ─────────────────────────────────────────────────

    def _build_schemas(
        self,
        document: dict[str, Any],
        method: str,
        path: str,
        operation: dict[str, Any],
        path_parameters: list[Any],
        errors: list[dict[str, str]],
        field_prefix: str,
        warnings: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        properties: dict[str, Any] = {}
        required: list[str] = []
        used_args: set[str] = set()
        routing_parameters: list[dict[str, Any]] = []
        parameter_facts: list[dict[str, Any]] = []

        # Merge path-level and operation-level parameters (operation overrides
        # the same (in, name) couple).
        merged: dict[tuple[str, str], dict[str, Any]] = {}
        for raw in list(path_parameters) + list(operation.get("parameters") or []):
            param = _deref(document, raw)
            if not isinstance(param, dict):
                errors.append(
                    _problem(
                        "invalid_parameter",
                        f"{field_prefix}.parameters",
                        "A parameter entry is not an object.",
                        "Define each parameter as an OpenAPI parameter object.",
                    )
                )
                continue
            name = _strip_or_none(param.get("name"))
            location = _strip_or_none(param.get("in"))
            if not name or not location:
                errors.append(
                    _problem(
                        "invalid_parameter",
                        f"{field_prefix}.parameters",
                        "A parameter is missing its 'name' or 'in' field.",
                        "Provide both 'name' and 'in' (path/query/header/cookie).",
                    )
                )
                continue
            location = location.lower()
            if location not in _PARAMETER_LOCATIONS:
                warnings.append(
                    {
                        "code": "unsupported_parameter_location",
                        "message": (
                            f"Skipping parameter '{name}' on {method.upper()} {path}: "
                            f"unsupported location '{location}'."
                        ),
                    }
                )
                continue
            merged[(location, name)] = param

        for (location, name), param in sorted(merged.items()):
            arg = name
            if arg in used_args:
                arg = f"{name}_{location}"
            counter = 2
            base_arg = arg
            while arg in used_args:
                arg = f"{base_arg}_{counter}"
                counter += 1
            used_args.add(arg)

            param_schema = param.get("schema")
            if param_schema is None:
                content = param.get("content")
                if isinstance(content, dict) and content:
                    first_media = next(iter(content.values()))
                    if isinstance(first_media, dict):
                        param_schema = first_media.get("schema")
            if isinstance(param_schema, dict):
                resolved = _resolve_schema(document, param_schema)
            else:
                resolved = {"type": "string"}
            if not isinstance(resolved, dict):
                resolved = {"type": "string"}
            resolved = dict(resolved)
            description = _strip_or_none(param.get("description"))
            if description and not resolved.get("description"):
                resolved["description"] = description
            resolved["x-in"] = location
            resolved["x-param-name"] = name

            is_required = location == "path" or bool(param.get("required", False))
            properties[arg] = resolved
            if is_required and arg not in required:
                required.append(arg)

            routing_parameters.append(
                {
                    "arg": arg,
                    "in": location,
                    "name": name,
                    "required": is_required,
                    "description": description,
                    "schema": resolved,
                }
            )
            parameter_facts.append(
                {
                    "arg": arg,
                    "in": location,
                    "name": name,
                    "required": is_required,
                    "description": description,
                    "schema": resolved,
                }
            )

        # Request body → flattened object properties when possible, else one
        # nested `body` property.
        body_meta: dict[str, Any] = {"mode": "none"}
        request_body_raw = operation.get("requestBody")
        if request_body_raw is not None and method not in _NO_BODY_METHODS:
            request_body = _deref(document, request_body_raw)
            if isinstance(request_body, dict):
                content = request_body.get("content")
                if isinstance(content, dict) and content:
                    content_type, media = self._choose_media_type(content)
                    media = media if isinstance(media, dict) else {}
                    body_schema = media.get("schema")
                    if body_schema is not None:
                        resolved_body = _resolve_schema(document, body_schema)
                    else:
                        resolved_body = {"type": "object"}
                    if not isinstance(resolved_body, dict):
                        resolved_body = {"type": "object"}
                    resolved_body = dict(resolved_body)
                    required_body = bool(request_body.get("required", False))
                    body_props = resolved_body.get("properties")
                    body_required = set(
                        resolved_body.get("required")
                        if isinstance(resolved_body.get("required"), list)
                        else []
                    )
                    can_flatten = (
                        isinstance(body_props, dict)
                        and bool(body_props)
                        and not (set(body_props) & used_args)
                        and (
                            resolved_body.get("type") in (None, "object")
                            or "properties" in resolved_body
                        )
                    )
                    if can_flatten:
                        body_property_entries: list[dict[str, Any]] = []
                        for prop_name, prop_schema in body_props.items():
                            prop_resolved = (
                                dict(prop_schema) if isinstance(prop_schema, dict) else {"type": "string"}
                            )
                            prop_resolved["x-in"] = "body"
                            prop_resolved["x-param-name"] = prop_name
                            properties[prop_name] = prop_resolved
                            used_args.add(prop_name)
                            prop_required = prop_name in body_required
                            if prop_required and prop_name not in required:
                                required.append(prop_name)
                            body_property_entries.append(
                                {
                                    "arg": prop_name,
                                    "name": prop_name,
                                    "required": prop_required,
                                }
                            )
                        body_meta = {
                            "mode": "flattened",
                            "content_type": content_type,
                            "required": required_body,
                            "properties": body_property_entries,
                            "schema": resolved_body,
                            "additional_properties": bool(
                                resolved_body.get("additionalProperties", False)
                            ),
                        }
                    else:
                        body_arg = "body"
                        counter = 2
                        while body_arg in used_args:
                            body_arg = f"body_{counter}"
                            counter += 1
                        used_args.add(body_arg)
                        prop_schema = dict(resolved_body)
                        prop_schema["x-in"] = "body"
                        prop_schema["x-param-name"] = body_arg
                        properties[body_arg] = prop_schema
                        if required_body and body_arg not in required:
                            required.append(body_arg)
                        body_meta = {
                            "mode": "single",
                            "content_type": content_type,
                            "required": required_body,
                            "properties": [
                                {
                                    "arg": body_arg,
                                    "name": body_arg,
                                    "required": required_body,
                                }
                            ],
                            "schema": resolved_body,
                        }

        routing_metadata = {
            "version": 1,
            "parameters": routing_parameters,
            "body": body_meta,
        }
        input_schema: dict[str, Any] = {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
            ROUTING_METADATA_KEY: routing_metadata,
        }
        if not properties:
            input_schema["properties"] = {}

        response_schema = self._extract_response_schema(document, operation)
        return input_schema, response_schema

    @staticmethod
    def _choose_media_type(content: dict[str, Any]) -> tuple[str, Any]:
        for preferred in ("application/json", "application/*+json"):
            if preferred in content:
                return preferred, content[preferred]
        for key in sorted(content.keys()):
            if "json" in key.lower():
                return key, content[key]
        first_key = next(iter(content.keys()))
        return first_key, content[first_key]

    def _extract_response_schema(
        self, document: dict[str, Any], operation: dict[str, Any]
    ) -> dict[str, Any] | None:
        responses = operation.get("responses")
        if not isinstance(responses, dict) or not responses:
            return None
        key: str | None = None
        for preferred in ("200", "201", "202", "204"):
            if preferred in responses:
                key = preferred
                break
        if key is None:
            success_keys = sorted(
                k for k in responses if isinstance(k, str) and k.startswith("2")
            )
            if success_keys:
                key = success_keys[0]
        if key is None and "default" in responses:
            key = "default"
        if key is None:
            return None
        response_obj = _deref(document, responses.get(key), seen=frozenset())
        if not isinstance(response_obj, dict):
            return None
        content = response_obj.get("content")
        if not isinstance(content, dict) or not content:
            return None
        _, media = self._choose_media_type(content)
        if not isinstance(media, dict) or media.get("schema") is None:
            return None
        try:
            resolved = _resolve_schema(document, media.get("schema"))
        except ValueError:
            return None
        return resolved if isinstance(resolved, dict) else None
