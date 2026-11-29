"""Pydantic v2 models for the Agent Result Envelope.

The envelope is the only result shape produced by every execution path (LLM
loop, fully-scripted run, delegated step, conversational turn, failure path).
Field dictionary: ``docs/changes/unified-agent-io-contract/tech-spec.md`` §6.

These models are **schema definitions only**. Build, normalise and validate
entry points live in :mod:`app.services.agents.io_contract` (the single import
surface for consumers); they return/accept the models defined here.

Invariants enforced by the models:

* ``result_type = typed`` requires ``contract.data_type_id``;
* a ``result_type`` other than ``typed`` must not carry ``contract.data_type_id``;
* ``validation_status`` is ``not_applicable`` whenever no contract applies
  (and always for text results);
* a failed or terminated result carries no ``result`` and must carry ``error``;
* business fields are never permitted at envelope level (``extra="forbid"``).
"""
from __future__ import annotations

import uuid
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.agents.io_contract import ContractSource, DeclaredResultType

#: Version marker of the envelope shape (re-exported for consumers).
ENVELOPE_VERSION = "agent-result/1"


class EnvelopeStatus(str, Enum):
    """Execution status — the session lifecycle vocabulary, unchanged."""

    queued = "queued"
    running = "running"
    waiting_for_human = "waiting_for_human"
    completed = "completed"
    failed = "failed"
    terminated = "terminated"


class EnvelopeValidationStatus(str, Enum):
    """Contract verdict for one result."""

    not_applicable = "not_applicable"
    valid = "valid"
    validation_error = "validation_error"


class EnvelopeErrorCategory(str, Enum):
    """Failure family, used for filtering."""

    provider_error = "provider_error"
    validation_error = "validation_error"
    guardrail_stop = "guardrail_stop"
    script_failure = "script_failure"
    timeout = "timeout"
    terminated = "terminated"
    internal_error = "internal_error"


class EnvelopeProducerPath(str, Enum):
    """Which path produced the result (derived from existing lineage)."""

    llm = "llm"
    fully_scripted = "fully_scripted"
    script_tool = "script_tool"
    delegated = "delegated"
    conversational = "conversational"


class EnvelopeFieldError(BaseModel):
    """One field-level contract problem (product language, not provider noise)."""

    model_config = ConfigDict(extra="forbid")

    field: str
    message: str


class EnvelopeContractMetadata(BaseModel):
    """The contract block of the envelope."""

    model_config = ConfigDict(extra="forbid")

    source: ContractSource = ContractSource.none
    data_type_id: uuid.UUID | None = None
    data_type_slug: str | None = None
    data_type_name: str | None = None
    schema_version: int | None = None
    errors: list[EnvelopeFieldError] = Field(default_factory=list)
    raw_payload: str | None = None
    typed_output_id: uuid.UUID | None = None


class EnvelopeError(BaseModel):
    """The error block of the envelope (failed and terminated results)."""

    model_config = ConfigDict(extra="forbid")

    message: str
    category: EnvelopeErrorCategory
    stop_reason: str | None = None
    stop_details: dict[str, Any] | None = None


class EnvelopeProducer(BaseModel):
    """Producer metadata and telemetry (never business data)."""

    model_config = ConfigDict(extra="forbid")

    path: EnvelopeProducerPath
    agent_type_id: uuid.UUID
    session_id: uuid.UUID | None = None
    parent_session_id: uuid.UUID | None = None
    plan_id: uuid.UUID | None = None
    script_version_id: uuid.UUID | None = None
    duration_ms: int | None = None
    telemetry: dict[str, Any] = Field(default_factory=dict)


class ResultEnvelope(BaseModel):
    """The only result shape. Business fields appear only inside ``result``."""

    model_config = ConfigDict(extra="forbid")

    envelope_version: str = ENVELOPE_VERSION
    status: EnvelopeStatus
    #: Declared result type. Legacy stored values (``markdown``, ``json``,
    #: ``auto``) are normalised to ``text`` on read — see the vocabulary
    #: simplification amendment.
    result_type: DeclaredResultType
    #: The business result — object for ``typed``, string for ``text``.
    result: Any | None = None
    validation_status: EnvelopeValidationStatus = EnvelopeValidationStatus.not_applicable
    contract: EnvelopeContractMetadata = Field(default_factory=EnvelopeContractMetadata)
    error: EnvelopeError | None = None
    producer: EnvelopeProducer

    @field_validator("result_type", mode="before")
    @classmethod
    def _normalize_legacy_result_type(cls, value: Any) -> Any:
        """Legacy vocabulary → the simplified declared type (read tolerance)."""
        if isinstance(value, str):
            normalised = value.strip().lower()
            if normalised in ("markdown", "json", "auto"):
                return DeclaredResultType.text
        return value

    @model_validator(mode="after")
    def _validate_invariants(self) -> "ResultEnvelope":
        failures = _envelope_invariant_failures(self)
        if failures:
            # Raise as a single ValueError so Pydantic reports every problem
            # under the model root; io_contract.validate_envelope translates.
            raise ValueError("; ".join(f"{field}: {message}" for field, message in failures))
        return self

    @property
    def has_contract(self) -> bool:
        return self.contract.source is not ContractSource.none and (
            self.contract.data_type_id is not None
            or self.contract.data_type_slug is not None
            or self.contract.data_type_name is not None
        )


_FAILED_STATUSES = frozenset({EnvelopeStatus.failed, EnvelopeStatus.terminated})
_SEMANTIC_TYPES = frozenset({DeclaredResultType.text})


def _envelope_invariant_failures(envelope: ResultEnvelope) -> list[tuple[str, str]]:
    """Return field-specific invariant problems for one envelope."""
    failures: list[tuple[str, str]] = []
    contract = envelope.contract
    has_data_type = contract.data_type_id is not None

    # typed ↔ data type (bidirectional).
    if envelope.result_type is DeclaredResultType.typed and not has_data_type:
        failures.append(
            ("contract.data_type_id", "a typed result requires a contract data type")
        )
    if envelope.result_type is not DeclaredResultType.typed and has_data_type:
        failures.append(
            (
                "contract.data_type_id",
                f"result_type '{envelope.result_type.value}' must not carry a data type",
            )
        )

    # Validation status vocabulary is driven by the contract.
    if envelope.result_type in _SEMANTIC_TYPES and (
        envelope.validation_status is not EnvelopeValidationStatus.not_applicable
    ):
        failures.append(
            (
                "validation_status",
                f"must be 'not_applicable' for result_type "
                f"'{envelope.result_type.value}'",
            )
        )
    if not has_data_type and envelope.validation_status is not EnvelopeValidationStatus.not_applicable:
        failures.append(
            (
                "validation_status",
                "must be 'not_applicable' when no data-type contract applies",
            )
        )
    if has_data_type and envelope.validation_status is EnvelopeValidationStatus.not_applicable:
        failures.append(
            (
                "validation_status",
                "a data-type contract requires 'valid' or 'validation_error'",
            )
        )
    if (
        envelope.validation_status is EnvelopeValidationStatus.validation_error
        and contract.raw_payload is None
    ):
        failures.append(
            ("contract.raw_payload", "is required when validation_status is 'validation_error'")
        )

    # Failed/terminated results carry no payload and must explain themselves.
    if envelope.status in _FAILED_STATUSES:
        if envelope.result is not None:
            failures.append(("result", "a failed or terminated result carries no result"))
        if envelope.error is None:
            failures.append(("error", "is required when the result failed or terminated"))
    elif envelope.error is not None and envelope.error.category is None:  # pragma: no cover
        failures.append(("error.category", "is required"))

    # Result shape follows the declared type.
    if envelope.result is not None:
        if envelope.result_type is DeclaredResultType.typed and not isinstance(
            envelope.result, dict
        ):
            failures.append(("result", "a typed result must be a JSON object"))
        elif envelope.result_type is DeclaredResultType.text and not isinstance(
            envelope.result, str
        ):
            failures.append(
                (
                    "result",
                    f"a {envelope.result_type.value} result must be a string",
                )
            )

    return failures
