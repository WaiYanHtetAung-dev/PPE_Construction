# Incident detection pipeline (pilot)

Turns a live RTSP camera into confirmed PPE incidents on the dashboard.

```
RTSP camera
   │  PyAV (TCP)
   ▼
rules_worker ──► raw ONNX detector (onnx_cpu profile finalboss-yolo11-raw-v1)
   │                    │
   │                    ▼
   │            person ↔ helmet/vest association
   │                    │
   │            temporal confirmation (N consecutive samples)
   ▼
POST /internal/v1/incidents  (app.incident_ingestion, private bearer token)
   │
   ▼
incidents + incident_outbox ──► FastAPI /api/v1 ──► dashboard
```

The inference side only reports objects. The rules worker is the component that
decides a violation is real; the ingestion endpoint only accepts already
confirmed events.

## Components

| Component | Entry point | Responsibility |
| --- | --- | --- |
| Rules worker | `python -m rules_worker` | decode, detect, associate, confirm, deliver |
| Association | `rules_worker/association.py` | head/torso zone matching of helmets and vests |
| Confirmation | `rules_worker/state.py` | de-bounce single-frame misses, reminder cooldown, clear |
| Evidence | `rules_worker/evidence.py` | atomic local snapshot + JSON sidecar per confirmed violation |
| Ingestion | `app.incident_ingestion:from_environment` | authenticated, idempotent incident + outbox write |

## Model artifact

The detector is the Finalboss checkpoint (8 classes: person, vest and six helmet
colours) exported to the raw ONNX profile the `inference_worker.onnx_cpu`
adapter already validates.

```powershell
python scripts/export_finalboss_onnx.py `
  --weights D:/wyha/PPE_Construction/PPE_Construction/models/finalboss.pt `
  --output C:/path/finalboss-raw.onnx
```

The exporter stamps `ppe.profile=finalboss-yolo11-raw-v1` and
`ppe.labels=[...]` and then runs `validate_graph`, so an unexpected class map or
output shape fails immediately. **This local exporter is a pilot convenience and
is not the approved offline release flow under `infra/onnx_export`; it produces
no signed release evidence.**

Preprocessing must match the reference evaluation: the frame is letterboxed to
the fixed 640x640 square with `cv2.INTER_LINEAR` and 114-grey padding before the
`/255` conversion. The adapter previously used PIL's antialiased bilinear
downscale, which shifted scores by up to 0.14 against the same `.pt` model and
flipped borderline detections; it now uses the identical cv2 resampling so
detections reproduce the validated checkpoint.

## Evidence snapshots

When the tracker confirms a violation, the triggering frame is written to
`--evidence-dir` (default `evidence/` in the working directory) as
`YYYYMMDDTHHMMSSZ-<random>.jpg` with an adjacent `.json` sidecar:

```json
{
  "captured_at": "2026-12-09T08:39:11.712184+00:00",
  "violations": ["missing_helmet", "missing_vest"],
  "incidents": [
    {"violation_type": "missing_helmet", "incident_id": "..."},
    {"violation_type": "missing_vest", "incident_id": "..."}
  ]
}
```

- Writes are atomic (temporary file then rename), so a crash never leaves a
  partial JPEG.
- Non-JPEG or oversized payloads (> 5 MiB) are rejected and logged; the incident
  is still submitted, so evidence loss cannot suppress a real violation.
- Up to 500 snapshots are kept; older image/sidecar pairs are pruned.
- Filenames never contain the camera name, URL or credentials.
- This is local pilot storage. Object storage, signed URLs and long-term
  retention remain with the production evidence pipeline (`evidence_assets`).

## Live view (pilot)

The preview gateway keeps the newest frames (640x360, configurable with
`PPE_PREVIEW_FPS`, default 15) per camera. `GET .../cameras/{id}/media/preview`
returns a short MP4 clip; `GET .../cameras/{id}/media/stream` returns a
continuous MJPEG stream. For low-latency full-rate video the optional WHEP
service below feeds the browser over WebRTC.

```powershell
# separate virtualenv: aiortc needs cryptography < 50
python -m venv C:\venvs\ppe-webrtc
C:\venvs\ppe-webrtc\Scripts\pip install -r requirements-webrtc.txt
C:\venvs\ppe-webrtc\Scripts\python -m media_gateway.webrtc_service `
  --url-file C:\secrets\cam-preview.url --port 8890
```

Point the API at it with `MEDIA_WEBRTC_WHEP_URL=http://127.0.0.1:8890/whep`.
The API authorizes the user and proxies the SDP exchange, so port 8890 stays
loopback-only. In the dashboard open **Live Monitoring**, press **Check camera
status**, then **Start WebRTC live**.

## Run it

### Dashboard detection control

Operators can run the worker from the camera dialog: **Start detection**
spawns `python -m rules_worker` for that camera and **Stop detection**
terminates only that camera's worker. Workers are keyed by organization and
camera, so several cameras can be monitored at once and each camera has its own
start time and exit code. Enable it with `DETECTION_ENABLED=true` plus
`DETECTION_PYTHON`, `DETECTION_MODEL_PATH`, `DETECTION_INGEST_TOKEN_FILE`,
`DETECTION_EVIDENCE_DIR` and optionally `DETECTION_LOG_FILE` and
`DETECTION_MAX_WORKERS` (default 8). The API never imports detector code; it only
supervises the same process an operator would start by hand.

Set `DETECTION_SOURCE=gateway` (with `DETECTION_GATEWAY_ORIGIN` and
`DETECTION_GATEWAY_TOKEN_FILE`) to run several cameras concurrently: the worker
then reads that camera's frames from the preview gateway by ID and stream alias.
With the default `DETECTION_SOURCE=rtsp`, the single protected
`DETECTION_CAMERA_URL_FILE` can only feed one camera, so starting detection on a
second camera returns `409` until the first is stopped.

```powershell
# 1. Private ingestion listener (separate DB connection, dedicated token)
$env:DATABASE_URL = 'postgresql+psycopg://...'
$env:INCIDENT_INGESTION_TOKEN_FILE = 'C:\secrets\ingest.token'
python -m uvicorn app.incident_ingestion:from_environment --factory `
  --host 127.0.0.1 --port 8001

# 2. Rules worker
python -m rules_worker `
  --url-file C:\secrets\camera.url `
  --model C:\models\finalboss-raw.onnx `
  --ingest-url http://127.0.0.1:8001 `
  --ingest-token-file C:\secrets\ingest.token `
  --organization <org-uuid> --site <site-uuid> --camera <camera-uuid> `
  --interval 1.0 --confidence 0.35 --required 3 --cooldown 120 --clear 5 `
  --evidence-dir C:\evidence\ppe
```

The RTSP URL is read from the protected file and redacted from all output; the
ingestion token is read from its own file. Neither is passed on the command line.
Set `--evidence-dir ''` to disable local snapshots.

RTSP is read over TCP by default. If the camera answers but video stalls on TCP
(interleaved RTP over large packets, common behind a reduced-MTU path), set
`PPE_RTSP_TRANSPORT=udp` for the rules worker, the preview gateway and
`media_gateway.camera_probe`. UDP keeps RTP on the LAN while RTSP control stays
on TCP; the protocol whitelist is always `tcp,udp,rtp`.

## Tuning

| Setting | Default | Effect |
| --- | --- | --- |
| `--interval` | 1.0 s | detection sampling rate; 1 Hz is enough for PPE state |
| `--confidence` | 0.35 | detector threshold; lower only for badly framed scenes |
| `--required` | 3 | consecutive unsecured samples before an incident exists |
| `--cooldown` | 120 s | reminder interval while the violation continues |
| `--clear` | 5 s | continuous compliance needed to close the active violation |

A violation that stops before `--required` samples is discarded, so a single
occluded frame does not create an incident. Persistence is tracked per camera by
the worker process, not in the database.

## Live confidence tuning

Operators change the threshold from the dashboard without restarting the worker.
`GET/PUT /api/v1/organizations/{id}/detector-settings` reads and writes a small
JSON document (`DETECTOR_SETTINGS_FILE`, default `detector-settings.json` in the
API working directory); the worker points at the same file with
`--settings-file` and reloads it on the next sampled frame.

```json
{"confidence": 0.2, "updated_at": "2026-12-09T08:39:11+00:00"}
```

- `0.05`–`0.95` is accepted; anything else is rejected with 422.
- Changing the value requires the `admin` role and writes an audit entry
  (`detector.confidence`).
- Missing, partial or out-of-range content keeps the worker's last good value, so
  a bad write cannot silently disable detection.
- The file holds only the threshold and timestamp — never a camera, model,
  credential or evidence path.

## Security and limits

- The worker is a private workload: it trusts the loopback ingestion endpoint
  and the protected secret files. Do not expose either listener publicly.
- A failure on one frame (decoder, detector or evidence write) is logged and
  sampling continues; RTSP drops trigger a reconnect loop instead of exiting.
- This pilot path calls the ONNX runtime directly. The production path still
  requires the signed artifact, eligibility lease and independent inference
  service described in `docs/MODEL_ARTIFACT_VERIFICATION.md` and
  `docs/INFERENCE_SECURITY_INTEGRATION.md`.
- Evidence upload, Postgres idempotency races, process supervision as a service
  and camera scheduling beyond the simple per-camera supervisor remain follow-ups.

## Tests

```powershell
python -m pytest -q tests/test_rules_worker.py tests/test_detector_settings.py
```

Covers association zones, missing-PPE unions, temporal confirmation, reminder
cooldown, clearing, and end-to-end submission ordering with a fake detector and
ingest client.
