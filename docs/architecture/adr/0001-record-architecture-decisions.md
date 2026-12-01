# ADR-0001: Record architecture decisions

- **Status:** Accepted
- **Date:** 2026-12-02

## Context
Two engineers (backend and frontend agents) and a supervisor work asynchronously. Decisions made in chat or in PR comments get lost, and stage exit criteria require "architecture decision records".

## Decision
Keep numbered ADRs in `docs/architecture/adr/`. Each states context, decision, alternatives and consequences. Changing a decision means a new ADR that supersedes the old one. Cross-boundary decisions are announced in `docs/agent-coordination.md`.

## Consequences
Decisions are reviewable in PRs and are linked from the coordination log. There is a small documentation overhead per significant decision.
