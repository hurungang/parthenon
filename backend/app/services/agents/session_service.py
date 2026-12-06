"""AgentSessionService — manages AgentJob lifecycle: enqueue, status transitions, persistence."""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket
from opentelemetry import trace
from sqlalchemy import func, select

from app.db.models.agents import AgentInputType, AgentJob, AgentJobStatus, AgentType
from app.db.models.identity import Identity

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)


def _job_declared_result_type(job: AgentJob) -> str | None:
    """Resolve a session row's declared result type at READ time (3.12/3.13).

    The recorded envelope fact wins; a historical row resolves through the
    single legacy read adapter (``resolve_stored_result_type`` — auto reads as
    text for task agents, markdown for conversational agents, and the legacy
    ``__output_type`` payload marker is respected). Pure derivation on the
    loaded row: nothing is written back and no retroactive validation runs.
    """
    agent_type = getattr(job, "agent_type", None)
    try:
        from app.services.agents.io_contract import resolve_stored_result_type

        declared = resolve_stored_result_type(
            recorded=getattr(job, "result_type", None),
            payload=getattr(job, "output_data", None),
            stored_result_type=getattr(agent_type, "output_type", None),
            input_type=getattr(agent_type, "input_type", None),
            has_output_data_type=(
                bool(getattr(agent_type, "output_data_type_id", None))
                if agent_type is not None
                else None
            ),
        )
        return declared.value if declared is not None else None
    except Exception:  # defensive: a read must never fail on resolution
        logger.debug("Failed to resolve declared result type for session %s", getattr(job, "id", None))
        recorded = getattr(job, "result_type", None)
        return getattr(recorded, "value", None)


@dataclass(frozen=True)
class OptimizationGate:
    """Read-only plan/optimize preconditions for an agent type.

    Composed (cheap, computed, no stored flag) in ``get_optimization_gate``:

    1. the agent must not be conversational (plans do not exist for them),
    2. the workspace authoring model must be configured AND enabled,
    3. at least one ``completed`` normal execution must exist.

    ``reason`` / ``reason_code`` describe the FIRST unmet precondition in that
    order (both ``None`` when ``can_optimize`` is true).  ``can_generate_plan``
    is the base-plan precondition (1+2); the execution precondition only gates
    the optimization run.
    """

    can_optimize: bool
    successful_executions: int
    reason: str | None
    #: Base-plan generation precondition (authoring model + non-conversational).
    can_generate_plan: bool = False
    #: Derived "not configured / re-select" state of the workspace authoring model.
    workflow_model_configured: bool = False
    #: Raw stored authoring model id (echoed even when unusable, so the UI can
    #: say "<id> is no longer available — re-select").
    workflow_model_id: str | None = None
    is_conversational: bool = False
    reason_code: str | None = None
    #: Optimization-CONVERSATION availability (distinct from the one-shot
    #: ``can_optimize``): conversational subjects are allowed here, and a
    #: missing plan is information, not a block.
    optimization_conversation_available: bool = False
    optimization_conversation_reason_code: str | None = None
    #: Derived optimizer-model state (explicit selection else authoring).
    optimizer_model_configured: bool = False
    optimizer_model_id: str | None = None
    optimizer_model_source: str | None = None
    optimizer_model_reason_code: str | None = None
    #: An optimization run is queued/running/paused right now.
    optimization_in_flight: bool = False


#: ``reason_code`` values shared by the gate, the optimize trigger, and the
#: explicit plan-generation endpoint (mirrored in frontend copy).
REASON_CONVERSATIONAL_AGENT = "conversational_agent"
REASON_NO_SUCCESSFUL_EXECUTION = "no_successful_execution"
#: The agent configuration changed after the latest successful execution —
#: the optimizer needs a fresh reference execution of the CURRENT config.
REASON_CONFIG_CHANGED_SINCE_LAST_EXECUTION = "config_changed_since_last_execution"


class AgentSessionService:
    """
    Provides async methods to create, track, and transition AgentJob sessions.

    State machine:
        queued → running → completed
                         → failed
    """

    async def enqueue(
        self,
        agent_type_id: uuid.UUID,
        input_data: dict[str, Any] | None,
        user_id: uuid.UUID | None,
        db: AsyncSession,
        parent_job_id: uuid.UUID | None = None,
        tenant_id: uuid.UUID | None = None,
        client_id: uuid.UUID | None = None,
    ) -> AgentJob:
        """Create a new AgentJob with status=queued and return it immediately.

        ``tenant_id`` stamps the owning (calling) tenant so the job is
        tenant-bound from creation — delegation must never create a
        tenant-less session (strict tenant isolation).
        ``client_id`` records third-party client invocation provenance
        (integration gateway) for the runtime monitor's trigger column.
        """
        with tracer.start_as_current_span(
            "session_service.enqueue",
            attributes={
                "agent_type_id": str(agent_type_id),
                "user_id": str(user_id) if user_id else "anonymous",
            },
        ):
            # Delegation inheritance: a delegated child job (parent_job_id set)
            # with no explicit user inherits its parent's triggered_by_user_id,
            # so the runtime monitor shows the original triggering user for the
            # whole delegation chain.  The child's delegation_depth is the
            # parent's depth + 1 so the topology tree reflects real nesting.
            effective_user_id = user_id
            delegation_depth = 0
            if parent_job_id is not None:
                parent_job = await db.get(AgentJob, parent_job_id)
                if parent_job is not None:
                    if effective_user_id is None:
                        effective_user_id = parent_job.triggered_by_user_id
                    delegation_depth = (parent_job.delegation_depth or 0) + 1

            job = AgentJob(
                tenant_id=tenant_id,
                agent_type_id=agent_type_id,
                triggered_by_user_id=effective_user_id,
                triggered_by_client_id=client_id,
                input_data=input_data,
                status=AgentJobStatus.queued,
                parent_job_id=parent_job_id,
                delegation_depth=delegation_depth,
            )
            db.add(job)
            await db.flush()
            await db.refresh(job)
            logger.info(
                "Enqueued AgentJob %s for type %s (user=%s)",
                job.id,
                agent_type_id,
                effective_user_id,
            )
            return job

    async def mark_running(self, session_id: uuid.UUID, db: AsyncSession) -> AgentJob:
        """Transition a queued session to running."""
        with tracer.start_as_current_span(
            "session_service.mark_running",
            attributes={"session_id": str(session_id)},
        ):
            job = await self._get_or_raise(session_id, db)
            job.status = AgentJobStatus.running
            job.started_at = datetime.now(timezone.utc)
            await db.flush()
            await db.refresh(job)
            logger.info("Session %s transitioned to running", session_id)
            return job

    async def mark_completed(
        self,
        session_id: uuid.UUID,
        output_data: dict[str, Any],
        db: AsyncSession,
    ) -> AgentJob:
        """Transition a running session to completed and persist output_data."""
        with tracer.start_as_current_span(
            "session_service.mark_completed",
            attributes={"session_id": str(session_id)},
        ):
            job = await self._get_or_raise(session_id, db)
            job.status = AgentJobStatus.completed
            job.completed_at = datetime.now(timezone.utc)
            job.output_data = output_data
            
            # Extract output_id from output_data if present (set by typed output persistence)
            if isinstance(output_data, dict) and "output_id" in output_data:
                output_id_str = output_data["output_id"]
                if isinstance(output_id_str, str):
                    try:
                        job.output_id = uuid.UUID(output_id_str)
                    except ValueError:
                        logger.warning("Invalid output_id format: %s", output_id_str)
                elif isinstance(output_id_str, uuid.UUID):
                    job.output_id = output_id_str
            
            await db.flush()
            await db.refresh(job)
            logger.info("Session %s completed successfully", session_id)
            return job

    async def mark_failed(
        self,
        session_id: uuid.UUID,
        error_message: str,
        db: AsyncSession,
    ) -> AgentJob:
        """Transition a session to failed and record the error message."""
        with tracer.start_as_current_span(
            "session_service.mark_failed",
            attributes={"session_id": str(session_id), "error": error_message},
        ):
            job = await self._get_or_raise(session_id, db)
            job.status = AgentJobStatus.failed
            job.completed_at = datetime.now(timezone.utc)
            job.error_message = error_message
            await db.flush()
            await db.refresh(job)
            logger.error("Session %s failed: %s", session_id, error_message)
            return job

    async def count_successful_executions(
        self, db: AsyncSession, agent_type_id: uuid.UUID
    ) -> int:
        """Count completed executions for an agent type (read-only).

        A completed job is "successful" even when its business result is
        legitimately empty — the optimization run only needs a real reference
        execution to learn from.
        """
        result = await db.execute(
            select(func.count())
            .select_from(AgentJob)
            .where(
                AgentJob.agent_type_id == agent_type_id,
                AgentJob.status == AgentJobStatus.completed,
            )
        )
        return int(result.scalar_one() or 0)

    async def is_optimization_in_flight(
        self, db: AsyncSession, agent_type_id: uuid.UUID
    ) -> bool:
        """True when an ``optimize-and-verify`` run is queued/running/paused.

        Used by the optimization gate so the UI can show live progress (and
        keep the trigger disabled) while a run is in flight — including a run
        started from another surface.
        """
        from app.services.agents.command_prompts import OPTIMIZE_AND_VERIFY_SLUG

        result = await db.execute(
            select(AgentJob.id)
            .where(
                AgentJob.agent_type_id == agent_type_id,
                AgentJob.status.in_(
                    [
                        AgentJobStatus.queued,
                        AgentJobStatus.running,
                        AgentJobStatus.waiting_for_human,
                    ]
                ),
                AgentJob.input_data["__command"].as_string()
                == OPTIMIZE_AND_VERIFY_SLUG,
            )
            .limit(1)
        )
        # Materialize rows: the tenant-scoping audit proxy wraps results.
        return bool(result.all())

    async def _last_successful_execution_at(
        self, db: AsyncSession, agent_type_id: uuid.UUID
    ) -> Any:
        """Latest ``completed_at`` across completed executions (or None)."""
        result = await db.execute(
            select(func.max(AgentJob.completed_at))
            .select_from(AgentJob)
            .where(
                AgentJob.agent_type_id == agent_type_id,
                AgentJob.status == AgentJobStatus.completed,
            )
        )
        return result.scalar_one()

    async def get_optimization_gate(
        self,
        db: AsyncSession,
        agent_type_id: uuid.UUID,
        *,
        agent_type: AgentType | None = None,
    ) -> OptimizationGate:
        """Return the composed plan/optimize preconditions for an agent type.

        Precedence of the reported blocker: conversational agent → authoring
        model (unset / no longer enabled) → no successful execution.  Everything
        is computed from existing rows — no stored counter, no DB writes.

        Args:
            agent_type: Optional already-loaded ``AgentType`` (avoids a second
                read when the caller has one); loaded by id otherwise.
        """
        # CC-only resolver, imported locally: this module is imported by Agent
        # Runtime, which must not pull Control-Center DB services at import time.
        from app.services.agents.workflow_generation_settings import (
            get_authoring_model_state,
        )

        if agent_type is None:
            agent_type = await db.get(AgentType, agent_type_id)
        is_conversational = (
            agent_type is not None
            and agent_type.input_type == AgentInputType.conversation
        )

        model_state = await get_authoring_model_state(db)
        successful = await self.count_successful_executions(db, agent_type_id)

        can_generate_plan = model_state.usable and not is_conversational

        reason: str | None = None
        reason_code: str | None = None
        if is_conversational:
            reason_code = REASON_CONVERSATIONAL_AGENT
            reason = (
                "Plan generation and optimization are not available for "
                "conversational agents — they have no implementation plan."
            )
        elif not model_state.usable:
            reason_code = model_state.reason_code
            reason = model_state.reason
        elif successful == 0:
            reason_code = REASON_NO_SUCCESSFUL_EXECUTION
            reason = (
                "Optimization requires at least one successful execution of "
                "this agent. Run the agent successfully first so the optimizer "
                "has a real reference execution to learn from."
            )
        else:
            # A config change after the latest successful execution means the
            # reference run predates the CURRENT configuration — instructions,
            # bindings, SOP content, skill content and data types (incl.
            # children). The optimizer must learn from a fresh run.
            #
            # ``config_changed_at`` is PUSH-STAMPED at every impacting config
            # write (see ``AgentConfigChangeService``), so this is an O(1)
            # comparison — no traversal of the config surface per gate read.
            config_changed_at = (
                getattr(agent_type, "config_changed_at", None) if agent_type else None
            )
            last_run_at = await self._last_successful_execution_at(
                db, agent_type_id
            )
            from app.services.agents.config_change_service import (
                AgentConfigChangeService,
            )

            if AgentConfigChangeService.changed_after(
                config_changed_at, last_run_at
            ):
                reason_code = REASON_CONFIG_CHANGED_SINCE_LAST_EXECUTION
                reason = (
                    "This agent was changed after its latest successful "
                    "execution. Run the agent once with the current "
                    "configuration, then optimize so the optimizer learns "
                    "from a reference execution of the CURRENT behaviour."
                )

        can_optimize = (
            can_generate_plan and successful > 0 and reason_code is None
        )

        # ── Conversation availability (additive; does NOT change can_optimize) ─
        # The optimization conversation is a mode of the agent itself, so it is
        # available for typed AND conversational subjects. A missing plan does
        # not block it; the optimizer model and a reference execution do.
        from app.services.agents.optimization_mode import (
            get_optimization_conversation_availability,
        )

        conversation = await get_optimization_conversation_availability(
            db,
            agent_type,
            successful_executions=successful,
        )

        return OptimizationGate(
            optimization_in_flight=await self.is_optimization_in_flight(
                db, agent_type_id
            ),
            can_optimize=can_optimize,
            successful_executions=successful,
            reason=reason,
            can_generate_plan=can_generate_plan,
            workflow_model_configured=model_state.usable,
            workflow_model_id=model_state.model_id,
            is_conversational=is_conversational,
            reason_code=reason_code,
            optimization_conversation_available=conversation.available,
            optimization_conversation_reason_code=conversation.reason_code,
            optimizer_model_configured=conversation.optimizer_model.enabled,
            optimizer_model_id=conversation.optimizer_model.effective_model_id,
            optimizer_model_source=conversation.optimizer_model.source,
            optimizer_model_reason_code=conversation.optimizer_model.reason_code,
        )

    async def get_session(
        self, session_id: uuid.UUID, db: AsyncSession
    ) -> AgentJob | None:
        """Fetch an AgentJob by ID with agent_type eagerly loaded. Returns None if not found."""
        from sqlalchemy.orm import joinedload

        stmt = (
            select(AgentJob)
            .options(joinedload(AgentJob.agent_type))
            .where(AgentJob.id == session_id)
        )
        result = await db.execute(stmt)
        job = result.unique().scalar_one_or_none()
        if job:
            await self._populate_agent_job_names(job, db)
        return job

    async def _populate_agent_job_names(
        self, job: AgentJob, db: AsyncSession
    ) -> None:
        """Set agent_type_name, triggered_by_user_name, and output_type on a single AgentJob.

        Also resolves the read-time envelope facts (tasks 3.12/3.13):
        ``declared_result_type`` is the recorded fact for new rows and is
        derived through the legacy read adapter for historical rows — a
        transient attribute, never written back.
        """
        job.agent_type_name = job.agent_type.name if job.agent_type else None
        job.output_type = job.agent_type.output_type if job.agent_type else None
        job.declared_result_type = _job_declared_result_type(job)
        if job.triggered_by_user_id:
            identity_stmt = select(Identity).where(Identity.id == job.triggered_by_user_id)
            identity_result = await db.execute(identity_stmt)
            identity = identity_result.scalar_one_or_none()
            job.triggered_by_user_name = identity.display_name if identity else None
        else:
            job.triggered_by_user_name = None

    async def list_sessions(
        self,
        user_id: uuid.UUID | None,
        db: AsyncSession,
        status: AgentJobStatus | None = None,
        from_date: datetime | None = None,
        to_date: datetime | None = None,
        agent_type_id: uuid.UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[AgentJob]:
        """List AgentJobs triggered by the given user (or all if user_id is None),
        with optional filters for status, date range, and agent type."""
        from sqlalchemy.orm import joinedload

        query = (
            select(AgentJob)
            .options(
                joinedload(AgentJob.agent_type),
            )
            .order_by(AgentJob.created_at.desc())
        )
        if user_id is not None:
            query = query.where(AgentJob.triggered_by_user_id == user_id)
        if status is not None:
            query = query.where(AgentJob.status == status)
        if from_date is not None:
            query = query.where(AgentJob.created_at >= from_date)
        if to_date is not None:
            query = query.where(AgentJob.created_at <= to_date)
        if agent_type_id is not None:
            query = query.where(AgentJob.agent_type_id == agent_type_id)
        query = query.limit(limit).offset(offset)
        result = await db.execute(query)
        jobs = list(result.unique().scalars().all())

        # Populate agent_type_name and triggered_by_user_name
        user_ids = {job.triggered_by_user_id for job in jobs if job.triggered_by_user_id}
        identity_map = {}
        if user_ids:
            identity_stmt = select(Identity).where(Identity.id.in_(user_ids))
            identity_result = await db.execute(identity_stmt)
            identity_map = {ident.id: ident.display_name for ident in identity_result.scalars().all()}
        for job in jobs:
            job.agent_type_name = job.agent_type.name if job.agent_type else None
            job.triggered_by_user_name = (
                identity_map.get(job.triggered_by_user_id) if job.triggered_by_user_id else None
            )
            # Task 3.12/3.13: read-time envelope facts (transient, never
            # written back) so lists can filter on the declared result type.
            job.declared_result_type = _job_declared_result_type(job)

        return jobs

    async def handle_chat_websocket(
        self,
        session_id: uuid.UUID,
        websocket: WebSocket,
        db: AsyncSession,
        conv_session_id: uuid.UUID | None = None,
    ) -> None:
        """
        Maintain a bidirectional WebSocket connection for conversational agents.

        Messages from the client are forwarded to the runtime executor's chat queue.
        Responses from the executor are forwarded back to the client.

        When conv_session_id is provided, the first user message triggers
        SessionAutoNamer as a background task, which pushes a title_update event
        to this client when complete.

        This is a simplified implementation; production would use Redis pub/sub.
        """
        import asyncio

        from app.services.conversations.auto_namer import SessionAutoNamer

        with tracer.start_as_current_span(
            "session_service.chat_websocket",
            attributes={"session_id": str(session_id)},
        ):
            message_count = 0
            try:
                while True:
                    data = await websocket.receive_json()
                    message = data.get("message", "")
                    message_count += 1
                    logger.debug("Chat message for session %s: %s", session_id, message)

                    # Echo acknowledgement — real implementation dispatches to runtime
                    await websocket.send_json({
                        "type": "ack",
                        "session_id": str(session_id),
                        "message": "Message received — processing",
                    })

                    # Trigger auto-naming after the first user message
                    if message_count == 1 and conv_session_id and message:
                        asyncio.create_task(
                            self._auto_name_and_push(
                                conv_session_id=conv_session_id,
                                first_message=message,
                                websocket=websocket,
                            )
                        )
            except Exception as exc:
                logger.debug("Chat WebSocket closed for session %s: %s", session_id, exc)

    async def _auto_name_and_push(
        self,
        conv_session_id: uuid.UUID,
        first_message: str,
        websocket: WebSocket,
    ) -> None:
        """Background task: generate a session title and push title_update to the WebSocket."""
        from app.db.session import AsyncSessionLocal
        from app.db.models.conversations import ConversationSession
        from app.services.conversations.auto_namer import SessionAutoNamer

        try:
            async with AsyncSessionLocal() as db:
                conv_session = await db.get(ConversationSession, conv_session_id)
                agent_type_id = conv_session.agent_type_id if conv_session else None
                namer = SessionAutoNamer()
                title = await namer.generate_and_save(
                    session_id=conv_session_id,
                    first_user_message=first_message,
                    agent_type_id=agent_type_id,
                    db=db,
                )
            await websocket.send_json({"type": "title_update", "title": title})
        except Exception as exc:
            logger.warning("Auto-naming background task failed: %s", exc)

    # ── Internal helpers ───────────────────────────────────────────────────────

    async def _get_or_raise(self, session_id: uuid.UUID, db: AsyncSession) -> AgentJob:
        """Fetch an AgentJob or raise ValueError if not found."""
        job = await db.get(AgentJob, session_id)
        if not job:
            raise ValueError(f"AgentJob {session_id} not found")
        return job
