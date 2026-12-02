# Release access and session review

**Status** — Implementation baseline for owner review. Production access,
session lifetime and operational thresholds require release sign-off.

## Organization access

| Action | Organization admin | Organization viewer |
|---|---|---|
| Read sites, cameras and incidents within a current membership | Allow | Allow |
| Read health and authorized preview of an enabled camera within the organization | Allow | Allow |
| Create a site or camera and acknowledge or resolve an incident within the organization | Allow | Deny |
| Read the eligible model catalog and read or change a camera assignment within the organization | Allow | Deny |
| Access a resource in an organization without membership or by a mismatched resource ID | Deny | Deny |
| Publish or verify an artifact, provision a workload or administer PostgreSQL | Separate operator identity | Separate operator identity |

Evidence access is reviewed under ADR-007. Organization membership is evaluated
on each request. Inaccessible organization resources use the existing 404
response. Publisher, verifier, gateway and inference identities retain their
separate database or workload grants.

## Session behavior

- Use one HTTPS origin for the UI and API. Authenticated calls use a bearer
  token with a stored hash, an absolute expiry and server-side revocation.
  Login, identity and logout responses carry `Cache-Control: no-store`.
- Retain the existing `SESSION_TTL_HOURS` default of 12 hours as the review
  baseline. Record the approved deployment value explicitly. The API checks
  expiry, revocation and account state at request time. An expired session
  requires another login.
- Logout revokes the presented session and avoids overwriting an existing
  revocation time. Removing or reducing a membership changes subsequent
  organization authorization even when the bearer remains valid.
- Approve the absolute lifetime, any idle-timeout requirement, login throttling,
  operator account recovery, and session handling for employee offboarding.
  The current endpoints revoke the presented session only.

## Provisioning and release review

Record an owner for each human and service identity, an approved tenant and
resource scope, the secret store reference, and expiry and rotation schedules.
Use the checked-in workload provisioning commands with approved resources.
Before rollout, verify that a revoked credential is denied, the replacement
works within its scope, and logs and browser payloads contain no secrets.
Document who may page, rotate, disable, or restore an identity. Keep the
database, worker, assignment and eligibility services on private networks.

Configure the API and Alembic with `APP_ENV=production` and either
`DATABASE_URL_FILE` pointing to a read-only mounted secret containing one
UTF-8 SQLAlchemy PostgreSQL URL, or an operator-injected `DATABASE_URL`.
The file limit is 4096 bytes. Use the `postgresql+psycopg` driver and an
explicit database name. The application refuses ambiguous inputs, the
development password, public API docs and wildcard CORS in production.
For same-origin deployments, leave the CORS list empty. Restart the API with
the replacement secret after rotating the database credential. Validate
readiness and migration state before rolling out the new deployment.
Store the real URL in the approved secret store.

Run `python -m pytest -q tests/test_api.py tests/test_camera_models.py
tests/test_model_catalog.py` from `backend-v2`. Record staging TLS, ingress
throttling, credential revocation and role-matrix evidence alongside
[production release criteria](PRODUCTION_READINESS.md).
