# Phase 7 — Security, observability, reliability and capacity qualification

**Status:** PLANNED — do not assume implementation or test success.

## Scope and deliverables

OpenTelemetry metrics/traces/logging, auth/tenancy review, rate limits, secure runtime, backup/restore and load/failover.

## Design decisions and prerequisites

Use explicitly agreed SLO and RTO/RPO. No pre-made FPS guarantees; performance results reported per hardware/network.

**Critical note:** At-scale readiness not proven by unit tests.

## Execution plan

1. Read architecture, ERD and relevant current API + inference contracts. Compare real code to planned endpoints.
2. Write an ADR/design proposal for any missing ownership, security, consistency or networking decision.
3. Define typed contracts + migration plan before implementation.
4. Implement smallest vertical slice on feature branch and add tests with mocked external services.
5. Run local tests and CI, inspect PostgreSQL migration and contract diffs.
6. Complete documented acceptance cases, attach evidence, list blockers and obtain review before next phase.

## Acceptance test cases

| ID | Test | Given | When | Expected result |
|---|---|---|---|---|
| P7-01 | Brute-force control | Login API reachable in staging | Sustain failed auth attempts | Rate limit/alert thresholds according to policy |
| P7-02 | Dependency vulnerability scan | Pinned runtime/lock available | Run SCA/security checks | No unresolved release-blocking findings |
| P7-03 | Secret-safe logs | Service paths have injected fake canary credentials | Exercise errors, streaming and auth | Tokens/RTSP secrets absent in logs/traces |
| P7-04 | Tenant fuzz testing | Mixed organizations and resource IDs | Try cross-org endpoints and payload refs | No unauthorized read/write including evidence |
| P7-05 | Monitoring coverage | All services deployed in test topology | Kill DB / inference worker / camera source | Alerting and health metrics reflect outage |
| P7-06 | Database restore | Backups enabled on disposable DB | Restore to target point | Verified row consistency and measured RPO/RTO |
| P7-07 | Sustained load | Representative recordings and camera samples | Run soak test with measured FPS | Document throughput/latency/drop curves, agreed thresholds |
| P7-08 | Recovery/circuit breaker | Inference service becomes unavailable | Send requests and restore service | Bounded retries, queued or dropped work per policy, quick recovery |
| P7-09 | Expired evidence retention | Hold/expiry fixtures exist | Run purge and access deleted evidence | Policy enforcement and deletion audit |
| P7-10 | TLS/network exposure | Staging environment deployed | Inspect ports/auth and attempt prohibited access | Only approved public routes, TLS and service identities |

## Release monitoring and recovery

Use `python scripts/release_health.py --origin https://approved-origin` from
`backend-v2` as the web and database monitor. Add `--ca-file` for an approved
private CA. The probe returns exit 0 when both checks agree with the API
contract and exit 1 on failure. It verifies TLS, bounds each request and
reports status and elapsed time without printing upstream bodies. Add an alert
in the selected monitor for sustained failures or out-of-budget latency.

| Verify during rehearsal | Suggested owner action |
|---|---|
| Liveness fails | Application on-call checks ingress, TLS and the application process |
| Liveness succeeds but readiness fails | Database on-call checks database connectivity and saturation |
| Authenticated media metrics show persistent reconnects, drops, high queue depth or an offline stream | Media on-call checks publisher and gateway health |
| Pending outbox age or publish retries rise beyond the agreed budget | Events on-call checks receiver health and reconciles outstanding event IDs |
| WAL archive becomes stale or restore verification fails | Database on-call verifies archive continuity and invokes the approved recovery runbook |

Run `python -m app.scripts.outbox_status` from `backend-v2` with an operational
database identity allowed to read the outbox. It reports aggregate pending,
due and retrying counts and oldest pending age. Supply
`--fail-at-age-seconds` with the approved alert threshold to return exit 1
when the threshold is reached. Exit 2 indicates database unavailability.
Use a bounded connect timeout and an external command deadline in the monitor.

Before enabling alerts, record the actual destinations, thresholds, escalation
owners, and maintenance suppression. Check alert and recovery notifications
using simulated outages without routing them to production recipients.

The [disposable PostgreSQL restore workflow](../../../.github/workflows/postgres-restore-ci.yml)
also rehearses point-in-time recovery. In that workflow, run
`bash scripts/rehearse-postgres-pitr-ci.sh` after the logical restore checks.
It stops the disposable source and copies the physical base backup and
archived WAL through runner scratch storage into a new container with no
network access. `pg_verifybackup` checks the copied base backup before
recovery starts. The recovered cluster must pause at the named point with the
expected schema revision and camera row, excluding the later source mutation.
`PPE_POSTGRES_PITR` reports time from the start of the transfer through recovery
verification. Both containers use the same disposable runner. Production
RPO/RTO approval and off-host recovery still require the real archival storage,
retention policy and a release owner.
Backup and WAL object retention must preserve a continuous recoverable chain
for each approved target. Run an isolated off-host restore before approving
recovery objectives, and record the recovered point and measured restoration
time.

## Exit criteria

- [ ] All required cases for this phase run and their results are documented (not just specified).
- [ ] Negative auth/tenant/secret cases included for changed routes and workers.
- [ ] CI green, PostgreSQL migrations validated, contracts reviewed and exported if changed.
- [ ] A reviewer approves the security, privacy and migration impacts.
- [ ] Handoff and rollback notes recorded in `docs/PR_TEMPLATE.md`.

See also `tests/specs/P7_ACCEPTANCE.md` for scenario checkboxes and execution evidence template.
