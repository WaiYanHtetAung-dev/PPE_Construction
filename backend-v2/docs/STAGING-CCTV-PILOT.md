# Hosted staging and CCTV pilot preparation

## Hosted synthetic rehearsal

Use a dedicated Linux Docker host and an access-restricted HTTPS origin for
the first rehearsal. Record the host, DNS name, allowed testers, deployment
identity and rollback owner. Give the approved HTTPS edge access to the web
proxy only, over loopback or an isolated container network. Keep the staging
dashboard behind a VPN or equivalent access control. The LAN overlay uses a
private test CA and expects a LAN address.

1. Select a feature-branch commit whose Compose, backend and Docker checks
   have passed. Download the `ppe-v2-staging-<commit SHA>` artifact from its
   [Compose run](../../.github/workflows/synthetic-compose-ci.yml). CI builds
   and tests an extracted copy of this source bundle before uploading it.
   Transfer the archive and its checksum file together. Generate a fresh
   synthetic environment file on the staging host.
2. Use the three files from the [Compose runbook](SYNTHETIC_COMPOSE.md) with a
   distinct lab project and volumes. Point the approved HTTPS edge to the
   loopback port returned by `docker compose port frontend 8080`, using the
   same project options. The edge needs to preserve relative `/api/v1` routes
   and restrict incoming access to approved testers. Verify certificate trust
   through the browser used for acceptance.
3. Check login, organization switching, camera status and playback. Switch
   North's signed synthetic model from version 1 to version 2, run the ONNX
   probe for version 2, then restore version 1 and re-run the probe. Confirm
   the saved revisions and assignment history. Keep the internal APIs,
   database and worker services private.
4. To roll back, restrict access at the HTTPS edge, run
   `docker compose down` with the same lab project options and restore the
   previously verified source bundle. Keep the project volumes and environment
   file for investigation. Each new synthetic rehearsal may use a fresh
   project and environment file.

To extract a candidate from its artifact directory on the staging host:

```sh
sha='<full feature-branch commit SHA>'
archive="ppe-v2-staging-${sha}.tar.gz"
sha256sum --check "${archive}.sha256"
mkdir "ppe-v2-${sha}"
tar -xzf "$archive" -C "ppe-v2-${sha}"
cd "ppe-v2-${sha}/ppe-v2/backend-v2"
```

Run the Compose startup commands there using the isolated host's Docker
context. Use a project name and credentials generated on that host.

## Real-camera pilot gate

Approve the site and camera scope under [ADR-006](ADR-006-OUTBOUND-MEDIA.md)
and record authorization to use the camera and model. Follow
[CCTV_SETUP.md](CCTV_SETUP.md) for the install, probe and bindings sequence.
Use the site-local publisher to read private RTSP and establish outbound authenticated, encrypted
SRT to central MediaMTX. Keep central-to-camera routing and inbound router
forwarding disabled. Provision a dedicated publisher identity for the
approved stream path and store credentials at the site or in the relevant
production secret store. Validate reconnect and credential revocation before
expanding scope.

The synthetic lab verifies model switching and inference using two independently
signed fixtures. Pilot tests require an approved real artifact, model verification,
private workload access and an authorized camera feed. The gate for live
incident rules, evidence capture and notifications remains tracked in
[ADR-005](ADR-005-INCIDENT-RULES-AND-DELIVERY.md) and
[ADR-007](ADR-007-EVIDENCE-AND-NOTIFICATIONS.md).
