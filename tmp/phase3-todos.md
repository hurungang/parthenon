# Phase 3 tasks 3.6–3.13 — unified-agent-io-contract

- [x] 1. (3.6) langchain_tool_wrapper.py: delegation returns the child envelope; tool_response event carries result_type/declared_type (verified; prior-session work)
- [x] 2. (3.6) session_data.py: `_validate_delegated_input` in prepare_a2a_request — invalid input → 422 field errors, no child session (verified; prior-session work)
- [x] 3. (3.7) a2a.py: envelope byte-identical relay + failed-envelope shape + structural no-DB tests
- [x] 4. (3.8) session_data.py: envelope facts persisted on both completion endpoints; termination guard records facts without changing status/attribution (verified + tests)
- [x] 5. (3.9) store.py: `content_type_for_result_type` (single content-type rule); session_data re-pointed; repository populated from envelope.result (verified + tests)
- [x] 6. (3.10) runtime_executor.py failure handlers persist failed envelopes with mapped error categories; stop attribution unchanged (verified + new run()-level tests)
- [x] 7. (3.11) runtime_executor.py: `_conversation_turn_envelope` + `_log_conversation_turn_envelope`; wired into `_run_conversation_turn` (exception paths) and `_execute_conversation_turn_from_context_inner` (timeout/guardrail/pause/success returns) and the legacy simple loop; logs/diagnostics ONLY
- [x] 8. (3.12) read paths: AgentJobStatusRead/AgentJobRead gain declared_result_type + result_validation_status; AgentOutputResponse.result_type; AutoOutputItem facts; ResultRecordRead facts; get_output/query_result tools carry result_type; export CSV gains result_type + validation_status columns
- [x] 9. (3.13) io_contract.py: `resolve_stored_result_type` read adapter (recorded fact → envelope payload → legacy __output_type/output_type marker → auto→text task / markdown conversational); used by session reads (session_service transient attribute, never written back) and the auto-outputs list
- [x] 10. Tick 3.6–3.13 in implementation-plan.md; update tech-spec Code Reference Map (new symbols + new suites)

## Test results
- tests/agent_runtime/test_delegation_envelope_contract.py — 8 passed (3.6)
- tests/communication_hub/test_a2a_envelope_passthrough.py — 7 passed (3.7)
- tests/api/v1/internal/test_session_envelope_persistence.py — 12 passed (3.8/3.9)
- tests/agent_runtime/test_failed_run_envelope.py — 6 passed (3.10)
- tests/agent_runtime/test_conversation_turn_envelope.py — 11 passed (3.11)
- tests/api/v1/internal/test_result_envelope_read_paths.py — 17 passed (3.12/3.13)
- Phase 3A suites (3.1–3.5) + all new suites — 187 passed
- tests/api/v1/internal + tests/agent_runtime + tests/communication_hub — 462 passed
- tests/unit/test_agent_runtime_executor.py, test_command_execution, script suites, data-types/output suites — 132 passed, 6 skipped
- Full backend suite (no -x) — see report; one pre-existing ordering-dependent error in tests/db/test_tenant_adoption_migration.py (passes in isolation, unrelated to this change)
