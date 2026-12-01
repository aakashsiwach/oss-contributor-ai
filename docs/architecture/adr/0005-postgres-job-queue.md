# ADR-0005: PostgreSQL-backed job queue before Redis/Celery

- **Status:** Proposed. This deviates from the roadmap's "Redis + Celery" and needs owner acceptance.
- **Date:** 2026-12-02

## Context
Stages 2–8 need background jobs: inspection, analysis, agent runs, validation, PR status sync and scheduled discovery. Each needs durable state, retries, cancellation and visibility in the UI. The roadmap lists Redis + Celery and also says "start with the simplest reliable option". No Redis exists in the deployment today.

## Decision
Start with a **jobs table in PostgreSQL**:
- Workers claim jobs with `SELECT … FOR UPDATE SKIP LOCKED`.
- Each job has a lease with heartbeat, capped exponential-backoff retries, an idempotency key, cooperative cancellation (a `cancel_requested` flag checked between steps) and a dead-letter status.
- Job state is the same row the API exposes to the UI, so there is no dual-write between a broker and the database.
- The worker runs as a separate process from the same codebase.

Revisit when throughput exceeds what one database comfortably serves (on the order of hundreds of jobs per second), or when cross-service fan-out is needed.

## Alternatives
- **Redis + Celery:** an extra service and a dual source of truth for job state; Celery's cancellation and visibility semantics are weak for long-running tasks.
- **Managed queues (SQS etc.):** vendor coupling, plus they still need DB state.

## Consequences
One fewer infrastructure dependency, and transactional job enqueueing alongside domain writes. A worker process is required in deployment: a new Render background worker, which is an owner action.
