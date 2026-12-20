# PPE Construction V2 — Current handoff

Feature branch baseline: `b7ee05c` on `feature/frontend-v2-integration`.
Synthetic UAT previously passed. The branch includes the session, synthetic
incident-policy, PITR and release-monitoring slices. Keep the live camera
test, hosting and DNS as separate milestones.

## Next action — export Finalboss to an internal ONNX candidate

The operator needs to identify:

1. The original `finalboss.pt` path and the genuine checkpoint usage approval
   bound to its recorded SHA-256. Git tracks `models/finalboss.pt`, which is
   outside the active sparse checkout.
2. A dedicated, disposable Linux amd64 runner for the offline export.
3. The approved `toolchains.json` and external approval directory, if already
   prepared. A selected profile needs its local OCI image digest, exact
   offline wheel lock digest and matching exporter approval. If no bundle
   exists, prepare a candidate for review using the
   [offline host readiness runbook](docs/PHASE_2_6_READINESS.md).

Use the original checkpoint as a read-only input and put the new output
directory outside Git. Run this on the approved offline runner, from
`backend-v2`, using the path variables and version from the approved bundle:

```sh
python infra/onnx_export/run_offline.py "$CHECKPOINT" "$ONNX_OUTPUT" \
  --toolchains "$TOOLCHAINS" --approval-dir "$APPROVAL_DIR" \
  --rights-approval "$CHECKPOINT_RIGHTS_APPROVAL" \
  --version "$APPROVED_VERSION" --mode export --preflight-only
```

After the preflight succeeds, repeat the same command without
`--preflight-only`. Review the ONNX graph and export digest before registry
verification. Export mode uses the checkpoint and approved toolchain.
Reference/parity capture and real CCTV testing have their own inputs and
acceptance steps.

## Historical Phase 2 task note

# agent.md — Current Codex work item

> Project: PPE Construction V2 **business backend**, FastAPI + PostgreSQL + SQLAlchemy + Alembic.
> Status: Phase 1 starter exists; PostgreSQL integration evidence is pending. Phase 2 model registry is PLANNED.

Read `AGENTS.md` first. Then read `README.md`, `docs/CURRENT_STATUS.md`, `docs/TASK_BACKLOG.md`, `docs/PHASE_ROADMAP.md`, `docs/DECISIONS.md`, `docs/ERD.md`, `docs/API_CONTRACT.md`, `docs/INFERENCE_CONTRACT.md`, `docs/ARCHITECTURE.md`, `docs/SECURITY_AND_RISKS.md`, `docs/phases/02-model-registry.md`, and `tests/specs/P2_ACCEPTANCE.md`. Inspect actual code before describing implementation status.

## Current objective

Phase 2, **Model Registry + Camera Model Assignment**, *DESIGN ONLY* until ownership decision is explicitly approved.

1. Compare code/DB schema with existing contracts; identify implemented and missing pieces.
2. Explain ADR-004: `model_versions` currently has no `organization_id`.
3. Compare two safe designs: globally curated catalog with explicit per-tenant assignment authorization, or tenant-owned models with a migration.
4. Propose ERD/API/security/uniqueness/concurrency/audit implications, tests mapping P2-01 through P2-08, and rollback.
5. Show a narrow slice-by-slice implementation plan; **do not edit source code or migrations yet**.

After explicit approval, use `prompts/02-phase2-implement.md` to implement **one approved vertical slice**. Never import ultralytics/torch/cv2 into `app/`. No AI weights, RTSP decoding or production deployment. Report what you can and cannot test.

## Completion protocol

Use `docs/PR_TEMPLATE.md`. Update `docs/CURRENT_STATUS.md` and append evidence to `docs/DEV_LOG.md`. Do not mark Phase 2 complete until PostgreSQL migration, security negative cases and acceptance gate are verified and reviewed.

## Future phases

Phase sequence and exit gates are in `docs/PHASE_ROADMAP.md` and `docs/phases/`. Use `prompts/03-next-task-template.md` to continue only after handoff. Do not rewrite `AGENTS.md` for every feature; change `agent.md` and current-status/task files instead.
