"""Phase 7.1 — contract-matrix regression test across agent configurations.

Exercises the FULL resolution matrix through the REST API:

* task agents — input type (none / text / typed) × declared result type
  (text / typed) × output data-type presence —
  asserting the allowed/rejected outcome of every save and, for allowed
  cells, the normalised declared result type on the read payload plus a
  valid envelope built from that cell's contract;
* conversational agents — no selectable result type, no data-type contract,
  effective result type always text;
* legacy states read through the API without being rewritten — legacy
  ``auto``/``markdown``/``json`` → text (task and conversational),
  typed-without-data-type → text, legacy free-text schemas surfaced
  read-only.

Every cell of the matrix has an asserted expectation (implementation-plan
§7.1 done condition).
"""
from __future__ import annotations

import uuid
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import require_permission
from app.core.resource_types import RT_AGENT, RT_AGENT_DATA_TYPES, RT_AGENT_SKILLS
from app.middleware.auth import JWTAuthMiddleware
from app.db.models.agents import AgentInputType, AgentOutputType, AgentType
from app.db.session import get_db
from app.main import create_app
from app.services.agents import io_contract as contract
from app.schemas.result_envelope import EnvelopeProducer, EnvelopeProducerPath


# ── fixtures / helpers (pattern from tests/test_agent_io_contract.py) ────────


def _bypass_auth():
    from unittest.mock import patch

    async def patched_dispatch(self, request, call_next):
        request.state.identity = {"sub": "test-admin", "roles": ["admin"]}
        return await call_next(request)

    return patch.object(JWTAuthMiddleware, "dispatch", patched_dispatch)


def _allow():
    def override():
        return {"sub": "test-admin", "roles": ["admin"], "permissions": ["*::*"]}

    return override


@pytest_asyncio.fixture
async def client(test_engine):
    app = create_app()
    for resource in (RT_AGENT, RT_AGENT_SKILLS, RT_AGENT_DATA_TYPES):
        for action in ("read", "create", "update", "delete", "manage"):
            app.dependency_overrides[require_permission(resource, action)] = _allow()

    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def override_db():
        async with SessionLocal() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_db] = override_db

    # The bypassed auth middleware never runs its PlatformUser upsert, so
    # seed the identity the permission gate resolves (idempotent).
    from app.db.models.platform_user import PlatformUser
    from sqlalchemy import select as _select

    async with SessionLocal() as session:
        existing = (
            await session.execute(
                _select(PlatformUser).where(PlatformUser.sub == "test-admin")
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                PlatformUser(
                    sub="test-admin",
                    email="test-admin@parthenon.test",
                    display_name="Test Admin",
                )
            )
            await session.commit()

    with _bypass_auth():
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as http_client:
            yield http_client


async def _bindables(client: AsyncClient) -> tuple[str, str]:
    suffix = uuid.uuid4().hex[:8]
    skill = await client.post(
        "/api/v1/skills", json={"name": f"matrix-skill-{suffix}", "tool_ids": []}
    )
    assert skill.status_code == 201, skill.text
    skill_id = skill.json()["id"]
    role = await client.post(
        "/api/v1/agents/roles",
        json={"name": f"matrix-role-{suffix}", "skill_ids": [skill_id], "sop_ids": []},
    )
    assert role.status_code == 201, role.text
    return skill_id, role.json()["id"]


async def _data_type(client: AsyncClient) -> dict[str, Any]:
    suffix = uuid.uuid4().hex[:8]
    resp = await client.post(
        "/api/v1/data-types",
        json={
            "name": f"matrix-dt-{suffix}",
            "slug": f"matrix-dt-{suffix}",
            "fields": [{"name": "booking_ref", "type": "string", "required": True}],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _create_agent(
    client: AsyncClient,
    *,
    skill_id: str,
    role_id: str,
    **overrides: Any,
) -> Any:
    payload: dict[str, Any] = {
        "name": f"matrix-agent-{uuid.uuid4().hex[:8]}",
        "role_id": role_id,
        "skill_bindings": [{"skill_id": skill_id, "order": 1}],
    }
    payload.update(overrides)
    return await client.post("/api/v1/agents/types", json=payload)


def _problem_fields(response) -> set[str]:
    detail = response.json().get("detail", {})
    if isinstance(detail, str):
        return set()
    return {problem["field"] for problem in detail.get("problems", [])}


# ── matrix definition ────────────────────────────────────────────────────────

_RESULT_TYPES = ("text", "typed")


class TestTaskAgentResultTypeMatrix:
    """Declared result type × output data-type presence (input type none)."""

    @pytest_asyncio.fixture(autouse=True)
    async def _setup(self, client):
        self.client = client
        self.skill_id, self.role_id = await _bindables(client)
        self.data_type = await _data_type(client)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("result_type", _RESULT_TYPES)
    async def test_with_output_data_type(self, result_type: str):
        resp = await _create_agent(
            self.client,
            skill_id=self.skill_id,
            role_id=self.role_id,
            output_type=result_type,
            output_data_type_id=self.data_type["id"],
        )
        if result_type == "typed":
            # typed + data type is the only allowed combination with a type.
            assert resp.status_code == 201, resp.text
            body = resp.json()
            assert body["declared_result_type"] == "typed"
            assert body["output_data_type_id"] == self.data_type["id"]
            # Allowed cell: the resulting envelope is valid and typed.
            envelope = contract.build_result_envelope(
                status="completed",
                result_type=result_type,
                result={"booking_ref": "BR-1"},
                producer=EnvelopeProducer(
                    path=EnvelopeProducerPath.llm,
                    agent_type_id=body["id"],
                ),
                snapshot=None,
                contract={"data_type_id": self.data_type["id"]},
            )
            assert envelope.result_type is contract.DeclaredResultType.typed
            assert envelope.validation_status.value == "valid"
            assert envelope.contract.data_type_id == uuid.UUID(self.data_type["id"])
        else:
            # A data type requires the typed result type — rejected, naming
            # the field to change.
            assert resp.status_code == 422, resp.text
            assert "output_data_type_id" in _problem_fields(resp)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("result_type", _RESULT_TYPES)
    async def test_without_output_data_type(self, result_type: str):
        resp = await _create_agent(
            self.client,
            skill_id=self.skill_id,
            role_id=self.role_id,
            output_type=result_type,
        )
        if result_type == "typed":
            # typed requires an output data type.
            assert resp.status_code == 422, resp.text
            assert "output_data_type_id" in _problem_fields(resp)
        else:
            assert resp.status_code == 201, resp.text
            body = resp.json()
            assert body["declared_result_type"] == result_type
            assert body["output_data_type_id"] is None
            # Allowed cell: the resulting envelope is valid with the declared
            # type and no data-type contract identity.
            envelope = contract.build_result_envelope(
                status="completed",
                result_type=result_type,
                result="ok" if result_type != "typed" else {"ok": True},
                producer=EnvelopeProducer(
                    path=EnvelopeProducerPath.llm,
                    agent_type_id=body["id"],
                ),
            )
            assert envelope.result_type.value == result_type
            assert envelope.contract.data_type_id is None
            assert envelope.status.value == "completed"

    @pytest.mark.asyncio
    async def test_auto_is_rejected_for_new_task_agents(self):
        resp = await _create_agent(
            self.client,
            skill_id=self.skill_id,
            role_id=self.role_id,
            output_type="auto",
        )
        assert resp.status_code == 422, resp.text
        assert "output_type" in _problem_fields(resp)

    @pytest.mark.asyncio
    async def test_update_existing_auto_row_reads_then_saves_with_explicit_value(
        self, test_engine
    ):
        """A legacy auto row remains readable and becomes saveable once it
        chooses an explicit value (no retroactive invalidation)."""
        skill_id, role_id = await _bindables(self.client)
        SessionLocal = async_sessionmaker(
            bind=test_engine, class_=AsyncSession, expire_on_commit=False
        )
        async with SessionLocal() as session:
            agent = AgentType(
                name=f"legacy-auto-{uuid.uuid4().hex[:8]}",
                role_id=uuid.UUID(role_id),
                output_type=AgentOutputType.auto,
            )
            session.add(agent)
            await session.commit()
            agent_id = str(agent.id)

        read = await self.client.get(f"/api/v1/agents/types/{agent_id}")
        assert read.status_code == 200, read.text
        body = read.json()
        assert body["output_type"] == "auto"  # stored value never rewritten
        assert body["declared_result_type"] == "text"  # normalised on read
        assert body["legacy_auto"] is True

        # Saving without choosing still mentions output_type.
        keep = await self.client.put(
            f"/api/v1/agents/types/{agent_id}",
            json={
                "output_type": "auto",
                "skill_bindings": [{"skill_id": self.skill_id, "order": 1}],
            },
        )
        assert keep.status_code == 422, keep.text
        assert "output_type" in _problem_fields(keep)

        # Choosing an explicit value unblocks the save (bindings preserved).
        fixed = await self.client.put(
            f"/api/v1/agents/types/{agent_id}",
            json={
                "role_id": role_id,
                "output_type": "text",
                "skill_bindings": [{"skill_id": skill_id, "order": 1}],
            },
        )
        assert fixed.status_code == 200, fixed.text
        assert fixed.json()["declared_result_type"] == "text"


class TestTaskAgentInputMatrix:
    """Input type (none / typed) × input data-type presence."""

    @pytest_asyncio.fixture(autouse=True)
    async def _setup(self, client):
        self.client = client
        self.skill_id, self.role_id = await _bindables(client)
        self.data_type = await _data_type(client)

    @pytest.mark.asyncio
    async def test_typed_input_with_data_type_is_allowed(self):
        resp = await _create_agent(
            self.client,
            skill_id=self.skill_id,
            role_id=self.role_id,
            input_type="typed",
            input_data_type_id=self.data_type["id"],
            output_type="text",
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["input_data_type_id"] == self.data_type["id"]
        assert body["declared_result_type"] == "text"

    @pytest.mark.asyncio
    async def test_text_input_requires_description(self):
        resp = await _create_agent(
            self.client,
            skill_id=self.skill_id,
            role_id=self.role_id,
            input_type="text",
            output_type="text",
        )
        assert resp.status_code == 422, resp.text
        assert "input_description" in _problem_fields(resp)

    @pytest.mark.asyncio
    async def test_text_input_with_description_is_allowed(self):
        resp = await _create_agent(
            self.client,
            skill_id=self.skill_id,
            role_id=self.role_id,
            input_type="text",
            input_description="provide the booking reference",
            output_type="text",
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["input_type"] == "text"
        assert body["input_description"] == "provide the booking reference"

    @pytest.mark.asyncio
    async def test_typed_input_without_data_type_is_rejected(self):
        resp = await _create_agent(
            self.client,
            skill_id=self.skill_id,
            role_id=self.role_id,
            input_type="typed",
            output_type="text",
        )
        assert resp.status_code == 422, resp.text
        assert "input_data_type_id" in _problem_fields(resp)

    @pytest.mark.asyncio
    async def test_input_data_type_requires_typed_input(self):
        resp = await _create_agent(
            self.client,
            skill_id=self.skill_id,
            role_id=self.role_id,
            input_type="none",
            input_data_type_id=self.data_type["id"],
            output_type="text",
        )
        assert resp.status_code == 422, resp.text
        assert "input_data_type_id" in _problem_fields(resp)

    @pytest.mark.asyncio
    async def test_unknown_output_data_type_reference_is_rejected(self):
        resp = await _create_agent(
            self.client,
            skill_id=self.skill_id,
            role_id=self.role_id,
            output_type="typed",
            output_data_type_id=str(uuid.uuid4()),
        )
        assert resp.status_code == 422, resp.text
        assert "output_data_type_id" in _problem_fields(resp)


class TestConversationalMatrix:
    """Conversational agents: no result-type selector, no data-type contract."""

    @pytest_asyncio.fixture(autouse=True)
    async def _setup(self, client):
        self.client = client
        self.skill_id, self.role_id = await _bindables(client)
        self.data_type = await _data_type(client)

    async def _create_conversational(self, **overrides: Any) -> Any:
        return await _create_agent(
            self.client,
            skill_id=self.skill_id,
            role_id=self.role_id,
            input_type="conversation",
            **overrides,
        )

    @pytest.mark.asyncio
    async def test_plain_conversational_create_resolves_text(self):
        resp = await self._create_conversational()
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["is_conversational"] is True
        assert body["declared_result_type"] == "text"
        assert body["input_data_type_id"] is None
        assert body["output_data_type_id"] is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "result_type", ("json", "typed")
    )
    async def test_conversational_rejects_selectable_result_types(
        self, result_type: str
    ):
        resp = await self._create_conversational(output_type=result_type)
        assert resp.status_code == 422, resp.text
        assert "output_type" in _problem_fields(resp)

    @pytest.mark.asyncio
    async def test_conversational_auto_stored_value_normalises_to_text(self):
        # A stored legacy `auto` value on a conversational agent is the
        # expected pre-change state — it is normalised to text on save
        # and read, never rejected.
        resp = await self._create_conversational(output_type="auto")
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["declared_result_type"] == "text"
        assert body["output_data_type_id"] is None

    @pytest.mark.asyncio
    async def test_conversational_accepts_text_selector_as_contract_free(self):
        # text is the fixed effective value — submitting it explicitly is
        # accepted as the no-op value but never exposes a data-type contract.
        resp = await self._create_conversational(output_type="text")
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["declared_result_type"] == "text"
        assert body["output_data_type_id"] is None

    @pytest.mark.asyncio
    async def test_conversational_rejects_input_data_type(self):
        resp = await self._create_conversational(
            input_data_type_id=self.data_type["id"]
        )
        assert resp.status_code == 422, resp.text
        assert "input_data_type_id" in _problem_fields(resp)

    @pytest.mark.asyncio
    async def test_conversational_rejects_output_data_type(self):
        resp = await self._create_conversational(
            output_type="typed", output_data_type_id=self.data_type["id"]
        )
        assert resp.status_code == 422, resp.text
        assert "output_data_type_id" in _problem_fields(resp)


class TestLegacyStateMatrix:
    """Legacy states resolve on read through the adapter; nothing is written
    back. Rows are seeded directly to represent pre-change data."""

    @pytest_asyncio.fixture(autouse=True)
    async def _setup(self, client, test_engine):
        self.client = client
        SessionLocal = async_sessionmaker(
            bind=test_engine, class_=AsyncSession, expire_on_commit=False
        )
        self._session_local = SessionLocal

    async def _seed(self, **kwargs: Any) -> str:
        async with self._session_local() as session:
            agent = AgentType(
                name=f"legacy-{uuid.uuid4().hex[:8]}",
                role_id=uuid.uuid4(),
                **kwargs,
            )
            session.add(agent)
            await session.commit()
            return str(agent.id)

    async def _read(self, agent_id: str) -> dict[str, Any]:
        resp = await self.client.get(f"/api/v1/agents/types/{agent_id}")
        assert resp.status_code == 200, resp.text
        return resp.json()

    @pytest.mark.asyncio
    async def test_legacy_auto_task_agent_reads_as_text(self):
        agent_id = await self._seed(input_type=AgentInputType.none, output_type=AgentOutputType.auto)
        body = await self._read(agent_id)
        assert body["output_type"] == "auto"
        assert body["declared_result_type"] == "text"
        assert body["legacy_auto"] is True
        assert body["legacy_contract"] is True

    @pytest.mark.asyncio
    async def test_legacy_auto_conversational_reads_as_text(self):
        agent_id = await self._seed(
            input_type=AgentInputType.conversation, output_type=AgentOutputType.auto
        )
        body = await self._read(agent_id)
        assert body["output_type"] == "auto"
        assert body["declared_result_type"] == "text"
        # auto is the EXPECTED stored value on conversational agents — not a
        # legacy marker.
        assert body["legacy_auto"] is False

    @pytest.mark.asyncio
    async def test_typed_without_data_type_reads_as_text(self):
        agent_id = await self._seed(
            input_type=AgentInputType.typed, output_type=AgentOutputType.typed
        )
        body = await self._read(agent_id)
        assert body["output_type"] == "typed"
        assert body["declared_result_type"] == "text"
        assert body["typed_without_data_type"] is True
        assert body["legacy_contract"] is True

    @pytest.mark.asyncio
    async def test_legacy_free_text_schemas_surface_read_only(self):
        schema = {
            "type": "object",
            "properties": {
                "legacy_field": {"type": "string"},
                "nested": {
                    "type": "object",
                    "properties": {"deep": {"type": "string"}},
                },
            },
            "required": ["legacy_field"],
        }
        agent_id = await self._seed(
            input_type=AgentInputType.typed,
            output_type=AgentOutputType.auto,
            input_schema=schema,
            output_schema=schema,
        )
        body = await self._read(agent_id)
        assert body["declared_result_type"] == "text"
        assert body["legacy_input_schema"] is True
        assert body["legacy_output_schema"] is True
        assert body["legacy_contract"] is True
        # The legacy definition itself is surfaced, never enforced or dropped.
        assert body["input_schema"] == schema
        assert body["output_schema"] == schema

    @pytest.mark.asyncio
    async def test_typed_with_attached_data_type_pre_change_reads_typed(self, client, test_engine):
        """Pre-change rows with an output data type attached read as typed —
        the attached data type is honoured (legacy adapter)."""
        data_type = await _data_type(client)
        agent_id = await self._seed(
            input_type=AgentInputType.typed,
            output_type=AgentOutputType.typed,
            output_data_type_id=uuid.UUID(data_type["id"]),
        )
        body = await self._read(agent_id)
        assert body["declared_result_type"] == "typed"
        assert body["output_data_type_id"] == data_type["id"]
