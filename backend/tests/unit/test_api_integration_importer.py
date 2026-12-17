"""Unit tests for the OpenAPI 3.x importer/validator (Task 5.2).

Covers parsing (JSON/YAML), version/structure rejection (Swagger 2.0,
unsupported/missing version, malformed documents, missing info/paths),
credential-bearing server URLs, ``base_url`` snapshot, full-catalogue
extraction, parameter/request-body → input-schema conversion, operation key
and tool-name derivation/de-duplication, warnings and parse status.

The importer is pure (no database I/O).
"""
from __future__ import annotations

import copy
import json

import pytest
import yaml

from app.db.models.api_integration import (
    ApiSpecParseStatus,
    ApiSpecSourceFormat,
    HttpMethod,
)
from app.services.api_integration.openapi_importer import (
    ROUTING_METADATA_KEY,
    OpenApiImportError,
    OpenApiImporter,
    diff_operation_facts,
)
from tests.services._api_integration_helpers import (
    SPEC_JSON,
    make_spec_no_operation_id,
    make_spec_with_undescribed,
    spec_copy,
    spec_with_second_server,
)

SLUG = "widgets"


def _parse(content, *, slug=SLUG, source_format=None):
    return OpenApiImporter().parse(content, slug=slug, source_format=source_format)


def _error_codes(exc: OpenApiImportError) -> set[str]:
    return {p["code"] for p in exc.errors}


def _error_fields(exc: OpenApiImportError) -> set[str]:
    return {p["field"] for p in exc.errors}


# ── JSON / YAML parsing ──────────────────────────────────────────────────────


class TestJsonAndYaml:
    def test_valid_json_spec_parses_metadata_and_full_catalogue(self):
        parsed = _parse(json.dumps(SPEC_JSON), source_format="json")
        assert parsed.source_format == ApiSpecSourceFormat.json
        assert parsed.spec_title == "Widget API"
        assert parsed.spec_version == "1.0.0"
        assert parsed.base_url == "https://api.widgets.test/v1"
        assert parsed.parse_status == ApiSpecParseStatus.valid
        assert parsed.warnings == []
        assert parsed.parse_errors == []
        assert len(parsed.content_hash) == 64
        assert {op.operation_key for op in parsed.operations} == {
            "getWidget",
            "deleteWidget",
            "createWidget",
        }
        # All catalogue operations are extracted (no selection concept here).
        assert len(parsed.operations) == 3

    def test_valid_yaml_spec_matches_json_catalogue_and_metadata(self):
        yaml_text = yaml.safe_dump(copy.deepcopy(SPEC_JSON), sort_keys=False)
        from_json = _parse(json.dumps(SPEC_JSON), source_format="json")
        from_yaml = _parse(yaml_text, source_format="yaml")

        assert from_yaml.source_format == ApiSpecSourceFormat.yaml
        assert from_yaml.spec_title == from_json.spec_title
        assert from_yaml.spec_version == from_json.spec_version
        assert from_yaml.base_url == from_json.base_url
        # Canonical hash is computed from the parsed document object.
        assert from_yaml.content_hash == from_json.content_hash
        assert [o.operation_key for o in from_yaml.operations] == [
            o.operation_key for o in from_json.operations
        ]
        assert [o.tool_name for o in from_yaml.operations] == [
            o.tool_name for o in from_json.operations
        ]
        assert [o.facts for o in from_yaml.operations] == [
            o.facts for o in from_json.operations
        ]

    def test_auto_detect_parses_both_formats(self):
        assert _parse(json.dumps(SPEC_JSON)).source_format == ApiSpecSourceFormat.json
        yaml_text = yaml.safe_dump(copy.deepcopy(SPEC_JSON), sort_keys=False)
        assert _parse(yaml_text).source_format == ApiSpecSourceFormat.yaml

    def test_formats_are_deterministic(self):
        first = _parse(json.dumps(SPEC_JSON))
        second = _parse(json.dumps(SPEC_JSON))
        assert first.content_hash == second.content_hash


# ── Version / structure rejection ───────────────────────────────────────────


class TestValidationRejections:
    def test_swagger_2_0_rejected_with_actionable_message(self):
        doc = {
            "swagger": "2.0",
            "info": {"title": "Legacy", "version": "1.0"},
            "paths": {},
        }
        with pytest.raises(OpenApiImportError) as info:
            _parse(json.dumps(doc))
        exc = info.value
        codes = _error_codes(exc)
        assert "unsupported_version" in codes
        fields = _error_fields(exc)
        assert "swagger" in fields
        messages = " ".join(p["problem"] + " " + p["remedy"] for p in exc.errors)
        assert "Swagger 2.0" in messages
        assert "3.0" in messages or "3.x" in messages

    def test_unsupported_version_names_allowed_versions(self):
        doc = spec_copy()
        doc["openapi"] = "4.0.0"
        with pytest.raises(OpenApiImportError) as info:
            _parse(json.dumps(doc))
        exc = info.value
        assert "unsupported_version" in _error_codes(exc)
        assert _error_fields(exc) >= {"openapi"}
        remedies = " ".join(p["remedy"] for p in exc.errors)
        assert "3.0.x" in remedies and "3.1.x" in remedies

    def test_missing_openapi_version_rejected(self):
        doc = spec_copy()
        del doc["openapi"]
        with pytest.raises(OpenApiImportError) as info:
            _parse(json.dumps(doc))
        assert "unsupported_version" in _error_codes(info.value)

    @pytest.mark.parametrize("version", ["3.0.0", "3.0.3", "3.1.0"])
    def test_openapi_3x_versions_accepted(self, version):
        doc = spec_copy()
        doc["openapi"] = version
        parsed = _parse(json.dumps(doc))
        assert parsed.spec_title == "Widget API"
        assert parsed.spec_version == "1.0.0"

    def test_missing_info_and_paths_rejected(self):
        doc = {"openapi": "3.0.3"}
        with pytest.raises(OpenApiImportError) as info:
            _parse(json.dumps(doc))
        codes = _error_codes(info.value)
        assert "missing_info" in codes
        assert "missing_paths" in codes
        assert _error_fields(info.value) >= {"info", "paths"}

    def test_malformed_json_rejected_with_field_and_problem(self):
        with pytest.raises(OpenApiImportError) as info:
            _parse('{"openapi": "3.0.3", ', source_format="json")
        exc = info.value
        assert "malformed_json" in _error_codes(exc)
        assert "content" in _error_fields(exc)
        assert any("syntax" in p["problem"].lower() for p in exc.errors)

    def test_malformed_yaml_rejected_with_field_and_problem(self):
        with pytest.raises(OpenApiImportError) as info:
            _parse("openapi: [3.0.3\n  bad: indent", source_format="yaml")
        exc = info.value
        assert "malformed_yaml" in _error_codes(exc)
        assert "content" in _error_fields(exc)

    def test_auto_detect_malformed_document_rejected(self):
        with pytest.raises(OpenApiImportError) as info:
            _parse("this: [is: not valid")
        assert "malformed_document" in _error_codes(info.value)

    def test_non_object_root_rejected(self):
        with pytest.raises(OpenApiImportError) as info:
            _parse("[1, 2, 3]", source_format="json")
        assert "invalid_document_root" in _error_codes(info.value)

    def test_empty_content_rejected(self):
        with pytest.raises(OpenApiImportError) as info:
            _parse("   ")
        assert "empty_document" in _error_codes(info.value)

    def test_unsupported_source_format_rejected(self):
        with pytest.raises(OpenApiImportError) as info:
            _parse(json.dumps(SPEC_JSON), source_format="xml")
        assert "invalid_source_format" in _error_codes(info.value)

    def test_no_operations_rejected(self):
        doc = spec_copy()
        doc["paths"] = {"/empty": {}}
        with pytest.raises(OpenApiImportError) as info:
            _parse(json.dumps(doc))
        assert "no_operations" in _error_codes(info.value)

    def test_invalid_path_item_and_path_rejected(self):
        doc = spec_copy()
        doc["paths"]["no-leading-slash"] = {"get": {"description": "x"}}
        doc["paths"]["/bad"] = "not-an-object"
        with pytest.raises(OpenApiImportError) as info:
            _parse(json.dumps(doc))
        codes = _error_codes(info.value)
        assert "invalid_path_item" in codes
        assert "invalid_path" in codes

    def test_duplicate_operation_id_rejected(self):
        doc = spec_copy()
        doc["paths"]["/widgets"]["get"] = {
            "operationId": "getWidget",
            "description": "duplicate id",
            "responses": {"200": {"description": "ok"}},
        }
        with pytest.raises(OpenApiImportError) as info:
            _parse(json.dumps(doc))
        assert "duplicate_operation_id" in _error_codes(info.value)


# ── Credential-bearing URLs and base_url snapshot ───────────────────────────


class TestBaseUrl:
    def test_base_url_snapshot_from_first_server_and_trailing_slash_stripped(self):
        doc = spec_copy()
        doc["servers"] = [{"url": "https://api.widgets.test/v1/"}]
        parsed = _parse(json.dumps(doc))
        assert parsed.base_url == "https://api.widgets.test/v1"

    def test_credential_bearing_server_url_rejected_without_echoing_secret(self):
        doc = spec_copy()
        doc["servers"] = [{"url": "https://user:super-secret@api.widgets.test/v1"}]
        with pytest.raises(OpenApiImportError) as info:
            _parse(json.dumps(doc))
        exc = info.value
        assert "credential_in_url" in _error_codes(exc)
        assert "servers[0].url" in _error_fields(exc)
        rendered = json.dumps(exc.to_detail())
        assert "super-secret" not in rendered
        assert "https://user:" not in rendered

    def test_credential_query_parameter_server_url_rejected(self):
        doc = spec_copy()
        doc["servers"] = [{"url": "https://api.widgets.test/v1?api_key=leakme"}]
        with pytest.raises(OpenApiImportError) as info:
            _parse(json.dumps(doc))
        assert "credential_in_url" in _error_codes(info.value)
        assert "leakme" not in json.dumps(info.value.to_detail())

    def test_relative_or_non_http_server_url_rejected(self):
        doc = spec_copy()
        doc["servers"] = [{"url": "/relative/base"}]
        with pytest.raises(OpenApiImportError) as info:
            _parse(json.dumps(doc))
        assert "invalid_server_url" in _error_codes(info.value)

    def test_deep_legitimate_schema_nesting_is_supported(self):
        doc = spec_copy()
        nested = {"type": "string"}
        for index in range(25):
            nested = {
                "type": "object",
                "properties": {f"level_{index}": nested},
            }
        doc.setdefault("components", {}).setdefault("schemas", {})["DeepModel"] = nested
        doc["paths"]["/widgets"]["post"] = {
            "operationId": "createWidget",
            "summary": "Create widget",
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {
                        "schema": {"$ref": "#/components/schemas/DeepModel"}
                    }
                },
            },
            "responses": {"200": {"description": "OK"}},
        }
        parsed = _parse(json.dumps(doc))
        create = next(op for op in parsed.operations if op.operation_key == "createWidget")
        assert create.input_schema["properties"]["level_24"]["properties"]["level_23"]
        assert parsed.parse_status == ApiSpecParseStatus.valid

    def test_relative_server_url_resolved_against_source_url(self):
        doc = spec_copy()
        doc["servers"] = [{"url": "/api"}]
        parsed = OpenApiImporter().parse(
            json.dumps(doc),
            slug=SLUG,
            source_url="https://logfire-us.pydantic.dev/api/openapi.json",
        )
        assert parsed.base_url == "https://logfire-us.pydantic.dev/api"
        assert parsed.parse_status == ApiSpecParseStatus.valid

    def test_relative_path_server_url_resolved_against_document_directory(self):
        doc = spec_copy()
        doc["servers"] = [{"url": "v2"}]
        parsed = OpenApiImporter().parse(
            json.dumps(doc),
            slug=SLUG,
            source_url="https://api.example.test/docs/openapi.json",
        )
        assert parsed.base_url == "https://api.example.test/docs/v2"

    def test_server_without_url_rejected(self):
        doc = spec_copy()
        doc["servers"] = [{"description": "no url"}]
        with pytest.raises(OpenApiImportError) as info:
            _parse(json.dumps(doc))
        assert "invalid_server_url" in _error_codes(info.value)

    def test_missing_servers_warns_and_empty_base_url(self):
        doc = spec_copy()
        del doc["servers"]
        parsed = _parse(json.dumps(doc))
        assert parsed.base_url == ""
        assert parsed.parse_status == ApiSpecParseStatus.valid_with_warnings
        assert "missing_servers" in {w["code"] for w in parsed.warnings}

    def test_multiple_servers_warns_and_uses_first(self):
        parsed = _parse(json.dumps(spec_with_second_server()))
        assert parsed.base_url == "https://api.widgets.test/v1"
        assert parsed.parse_status == ApiSpecParseStatus.valid_with_warnings
        assert "multiple_servers" in {w["code"] for w in parsed.warnings}

    def test_server_variables_substituted_by_default(self):
        doc = spec_copy()
        doc["servers"] = [
            {
                "url": "https://{env}.widgets.test/{basePath}",
                "variables": {
                    "env": {"default": "api"},
                    "basePath": {"default": "v2"},
                },
            }
        ]
        parsed = _parse(json.dumps(doc))
        assert parsed.base_url == "https://api.widgets.test/v2"

    def test_unresolved_server_variable_rejected(self):
        doc = spec_copy()
        doc["servers"] = [
            {"url": "https://{env}.widgets.test", "variables": {}}
        ]
        with pytest.raises(OpenApiImportError) as info:
            _parse(json.dumps(doc))
        assert "unresolved_server_variable" in _error_codes(info.value)


# ── Parameter / request body / response schema conversion ────────────────────


class TestSchemaConversion:
    def test_parameter_locations_and_flags_convert_to_input_schema(self):
        parsed = _parse(json.dumps(SPEC_JSON))
        op = next(o for o in parsed.operations if o.operation_key == "getWidget")
        schema = op.input_schema
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        props = schema["properties"]

        assert props["widget_id"]["type"] == "string"
        assert props["widget_id"]["description"] == "Widget identifier"
        assert props["widget_id"]["x-in"] == "path"
        assert props["widget_id"]["x-param-name"] == "widget_id"

        assert props["verbose"]["type"] == "boolean"
        assert props["verbose"]["x-in"] == "query"

        assert props["X-Trace-Id"]["x-in"] == "header"
        assert props["session_cookie"]["x-in"] == "cookie"

        assert schema["required"] == ["widget_id"]

        routing = schema[ROUTING_METADATA_KEY]
        by_name = {(p["in"], p["name"]): p for p in routing["parameters"]}
        assert set(by_name) == {
            ("path", "widget_id"),
            ("query", "verbose"),
            ("header", "X-Trace-Id"),
            ("cookie", "session_cookie"),
        }
        assert by_name[("path", "widget_id")]["required"] is True
        assert by_name[("query", "verbose")]["required"] is False

    def test_nested_request_body_and_body_policy(self):
        parsed = _parse(json.dumps(SPEC_JSON))
        op = next(o for o in parsed.operations if o.operation_key == "createWidget")
        schema = op.input_schema
        props = schema["properties"]
        assert set(props) == {"name", "size", "tags"}
        assert props["name"]["type"] == "string"
        assert props["name"]["description"] == "Widget name"
        assert props["name"]["x-in"] == "body"
        assert props["size"]["enum"] == [1, 2, 3]
        assert props["tags"]["type"] == "array"
        assert props["tags"]["items"] == {"type": "string"}
        assert schema["required"] == ["name"]
        assert schema["additionalProperties"] is False
        routing_body = schema[ROUTING_METADATA_KEY]["body"]
        assert routing_body["mode"] == "flattened"
        assert routing_body["content_type"] == "application/json"
        assert routing_body["required"] is True
        assert routing_body["additional_properties"] is False
        assert {p["name"] for p in routing_body["properties"]} == {
            "name",
            "size",
            "tags",
        }

    def test_nested_object_body_falls_back_to_single_body_property(self):
        doc = spec_copy()
        body_schema = doc["paths"]["/widgets"]["post"]["requestBody"]["content"][
            "application/json"
        ]["schema"]
        # A name collision with a parameter forces the single-body mode.
        doc["paths"]["/widgets"]["post"]["parameters"] = [
            {
                "name": "name",
                "in": "query",
                "required": False,
                "schema": {"type": "string"},
            }
        ]
        parsed = _parse(json.dumps(doc))
        op = next(o for o in parsed.operations if o.operation_key == "createWidget")
        props = op.input_schema["properties"]
        assert "name" in props  # the query parameter
        assert "body" in props  # nested body preserved
        assert props["body"]["x-in"] == "body"
        assert props["body"]["type"] == "object"
        routing_body = op.input_schema[ROUTING_METADATA_KEY]["body"]
        assert routing_body["mode"] == "single"
        assert body_schema["required"] == ["name"]

    def test_response_schema_derived_from_selected_success_response(self):
        parsed = _parse(json.dumps(SPEC_JSON))
        get_op = next(o for o in parsed.operations if o.operation_key == "getWidget")
        assert get_op.response_schema == {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "name": {"type": "string"},
            },
        }
        create_op = next(o for o in parsed.operations if o.operation_key == "createWidget")
        assert create_op.response_schema == {
            "type": "object",
            "properties": {"id": {"type": "string"}},
        }
        # 204 has no content -> nothing derived.
        delete_op = next(o for o in parsed.operations if o.operation_key == "deleteWidget")
        assert delete_op.response_schema is None

    def test_local_refs_are_resolved(self):
        doc = spec_copy()
        doc["components"] = {
            "schemas": {
                "WidgetIn": {
                    "type": "object",
                    "required": ["name"],
                    "properties": {
                        "name": {"type": "string"},
                        "kind": {
                            "type": "string",
                            "enum": ["basic", "premium"],
                        },
                    },
                }
            }
        }
        doc["paths"]["/widgets"]["post"]["requestBody"]["content"][
            "application/json"
        ]["schema"] = {"$ref": "#/components/schemas/WidgetIn"}
        parsed = _parse(json.dumps(doc))
        op = next(o for o in parsed.operations if o.operation_key == "createWidget")
        assert op.input_schema["properties"]["kind"]["enum"] == ["basic", "premium"]
        assert op.input_schema["required"] == ["name"]

    def test_path_level_parameters_merge_and_operation_overrides(self):
        doc = spec_copy()
        doc["paths"]["/widgets/{widget_id}"]["parameters"] = [
            {
                "name": "widget_id",
                "in": "path",
                "required": True,
                "schema": {"type": "string"},
            },
            {
                "name": "shared",
                "in": "query",
                "required": False,
                "schema": {"type": "string"},
                "description": "path level",
            },
        ]
        doc["paths"]["/widgets/{widget_id}"]["get"]["parameters"] = [
            {
                "name": "shared",
                "in": "query",
                "required": False,
                "schema": {"type": "string"},
                "description": "operation override",
            }
        ]
        parsed = _parse(json.dumps(doc))
        op = next(o for o in parsed.operations if o.operation_key == "getWidget")
        assert op.input_schema["properties"]["shared"]["description"] == "operation override"
        assert op.input_schema["required"] == ["widget_id"]

    def test_unsupported_parameter_location_warns_and_is_skipped(self):
        doc = spec_copy()
        doc["paths"]["/widgets/{widget_id}"]["get"]["parameters"].append(
            {
                "name": "legacy",
                "in": "body",
                "required": False,
                "schema": {"type": "string"},
            }
        )
        parsed = _parse(json.dumps(doc))
        warnings = {w["code"] for w in parsed.warnings}
        assert "unsupported_parameter_location" in warnings
        assert parsed.parse_status == ApiSpecParseStatus.valid_with_warnings
        op = next(o for o in parsed.operations if o.operation_key == "getWidget")
        assert "legacy" not in op.input_schema["properties"]


# ── Keys, tool names, warnings ──────────────────────────────────────────────


class TestIdentityAndToolNames:
    def test_tool_names_use_four_underscore_canonical_format(self):
        parsed = _parse(json.dumps(SPEC_JSON), slug="widgets")
        names = {o.operation_key: o.tool_name for o in parsed.operations}
        assert names["getWidget"] == "widgets____getWidget"
        assert names["createWidget"] == "widgets____createWidget"
        assert names["deleteWidget"] == "widgets____deleteWidget"
        for tool_name in names.values():
            assert "____" in tool_name
            assert tool_name.count("____") == 1

    def test_operation_key_falls_back_to_normalized_method_path_with_warning(self):
        parsed = _parse(json.dumps(make_spec_no_operation_id()), slug="noids")
        assert len(parsed.operations) == 1
        op = parsed.operations[0]
        assert op.operation_id is None
        assert op.operation_key == "get_things_thing_id"
        assert op.method == HttpMethod.get
        assert op.tool_name == "noids____get_things_thing_id"
        assert parsed.parse_status == ApiSpecParseStatus.valid_with_warnings
        warning = next(w for w in parsed.warnings if w["code"] == "missing_operation_id")
        assert warning["path"] == "/things/{thing_id}"
        assert warning["operation_key"] == "get_things_thing_id"

    def test_tool_name_dedup_within_integration_is_predictable(self):
        doc = {
            "openapi": "3.0.3",
            "info": {"title": "Dedup", "version": "1"},
            "servers": [{"url": "https://dedup.test"}],
            "paths": {
                "/a": {
                    "get": {
                        "operationId": "a b",
                        "description": "first",
                        "responses": {"200": {"description": "ok"}},
                    }
                },
                "/b": {
                    "get": {
                        "operationId": "a?b",
                        "description": "second",
                        "responses": {"200": {"description": "ok"}},
                    }
                },
            },
        }
        parsed = _parse(json.dumps(doc), slug="dedup")
        by_key = {o.operation_key: o for o in parsed.operations}
        assert by_key["a b"].tool_name == "dedup____a_b"
        assert by_key["a?b"].tool_name == "dedup____a_b_2"

    def test_missing_title_warns_and_uses_placeholder(self):
        doc = spec_copy()
        doc["info"] = {"version": "1.0"}
        parsed = _parse(json.dumps(doc))
        assert parsed.spec_title == "Untitled API"
        assert parsed.parse_status == ApiSpecParseStatus.valid_with_warnings
        assert "missing_title" in {w["code"] for w in parsed.warnings}

    def test_missing_options_and_description_may_be_none(self):
        parsed = _parse(json.dumps(make_spec_with_undescribed()), slug="undesc")
        op = parsed.operations[0]
        assert op.summary is None
        assert op.api_description is None
        assert op.response_schema is None
        assert op.input_schema["properties"] == {}

    def test_fact_fingerprint_and_diff_labels(self):
        parsed = _parse(json.dumps(SPEC_JSON), slug="widgets")
        op = next(o for o in parsed.operations if o.operation_key == "getWidget")
        assert len(op.fact_fingerprint) == 64

        old = op.facts
        assert diff_operation_facts(old, copy.deepcopy(old)) == []

        new = copy.deepcopy(old)
        new["path"] = "/widgets/{widget_id}/detail"
        new["method"] = "post"
        new["api_description"] = "changed"
        labels = diff_operation_facts(old, new)
        assert set(labels) == {"path", "method", "API description"}
