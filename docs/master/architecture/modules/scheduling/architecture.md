# Scheduling Architecture

## Component Overview

The scheduler is an in-process cron manager that runs inside the **Control Center** process only, and Control Center's startup and shutdown hooks own its lifecycle. On startup every active schedule is loaded from the database and registered; when a cron trigger fires, Control Center prepares and commits an agent job, consults quota, and then hands the execution to Communication Hub, which forwards it to Agent Runtime.

```mermaid
flowchart TB
    DB[(PostgreSQL<br/>schedules · job records)]

    subgraph CC[Control Center]
        REC[Schedule recovery<br/>load active schedules at startup]
        CRON[Cron scheduler<br/>in-process]
        DISP[Dispatch<br/>quota consultation · commit job first]
        RETRY[Pending-execution retry<br/>delayed re-dispatch]
    end

    CH[Communication Hub]
    AR[Agent Runtime]

    DB -->|load active schedules| REC
    REC --> CRON
    CRON -->|cron fires| DISP
    DISP -->|record job execution| DB
    DISP -->|prepare and commit job| DB
    DISP -->|notify after commit| CH
    CH -->|trigger execution| AR
    DISP -.->|Communication Hub unavailable| RETRY
    RETRY -.->|poll pending executions| DB
    RETRY -.->|re-dispatch after delay| CH
```

## Integration Points

| Integration | Direction | Description |
|---|---|---|
| Scheduler → database | read/write | Load active schedules, record job executions |
| Scheduler → Communication Hub | outbound | Trigger agent execution through the hub |
| Configuration → scheduler | read | Scheduler enablement and check interval |
| Scheduler → agent job launch | internal | Enqueue the execution through the platform's standard launch path, inside the owning tenant |

## Quota Consultation at Dispatch

Schedule-triggered executions are tenant-owned: a cron job carries a mandatory owning tenant at creation (a tenant-less job is a hard error — none exist), dispatch resolves a **single owning tenant** (no fallback to the agent type's tenant), and the job runs fully within that tenant's context. The dispatch path consults the tenant's monthly execution quota **at dispatch time in Control Center** — before any Communication Hub or Agent Runtime involvement. An exhausted quota skips dispatch and records a quota-exhaustion audit event (OTEL-attributed, visible to the platform admin). Usage counting happens centrally in Control Center; no quota logic exists in the scheduler beyond the consultation. The dispatched execution chain carries the owning tenant's signed headers end to end.

## Key Design Decisions

- **Only Control Center connects to DB** — scheduling follows the architecture rule that database access is restricted to the Control Center service.
- **In-process scheduler** — the cron scheduler runs as a co-routine inside the Control Center event loop; no external scheduler service is needed.
- **Schedules use the standard async launch path** — dispatch enters the same gateway lifecycle path as every other execution, so there is no schedule-only execution route.
- **Two-phase dispatch with fallback** — the job is committed first and the Communication Hub is notified second; if the hub is unavailable, a retry path polls for pending executions after a delay and re-dispatches.
- **Target types are agent only** — SOP-based scheduling was removed; all schedules target an agent type for execution.
