# V2 local stack — runbook

How to run the V2 dashboard with a live camera on one Windows machine.

```
camera (RTSP) ──► media gateway :8445 ──► dashboard tiles (MJPEG / WebRTC)
                        │
                        └──► rules worker (PPE detection) ──► incident ingest :8001
                                                                      │
dashboard :8443 ──► API :8000 ──────────────────────────────────────► SQLite/Postgres
```

| Service | Port | Command |
| --- | --- | --- |
| incident ingest | 8001 | `uvicorn app.incident_ingestion:from_environment --factory` |
| media gateway | 8445 | `uvicorn media_gateway.preview_service:from_environment --factory` |
| business API | 8000 | `uvicorn app.main:app` |
| dashboard (Vite) | 8443 | `npm run dev` (proxies `/api` to :8000) |

## 1. Prerequisites

- Windows PowerShell 5.1+
- **Python 3.12** with `backend-v2/requirements.txt`, `requirements-media-test.txt`,
  `requirements-webrtc.txt` and `requirements-inference-cpu.txt` installed into a venv
- **Node 20+** with `npm install` already run in `frontend-v2`
- The camera reachable from *this machine* (`Test-NetConnection <camera> -Port 554`)

```powershell
cd backend-v2
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -U pip
python -m pip install -r requirements.txt -r requirements-media-test.txt `
  -r requirements-webrtc.txt -r requirements-inference-cpu.txt

cd ..\frontend-v2
npm install
```

## 2. State folder

Runtime state is **machine-specific** and git-ignored (`backend-v2/.gitignore`):

```
<StateRoot>/                 default: backend-v2\.local
  demo.sqlite                business database
  ingest.token               shared internal bearer token (32+ random bytes)
  bindings.json              camera UUID -> stream alias + RTSP URL file
  camera.url                 RTSP URL with credentials (never commit)
  finalboss-raw.onnx         approved default detector (optional but recommended)
  models/                    locally registered detectors (see §4)
  evidence/                  confirmed-violation snapshots
  logs/                      service logs
```

```powershell
$state = 'backend-v2\.local'
New-Item -ItemType Directory -Force -Path $state | Out-Null

# shared internal token
[Convert]::ToHexString((1..32 | ForEach-Object { Get-Random -Max 256 })).ToLower() |
  Set-Content -Encoding ascii -NoNewline (Join-Path $state 'ingest.token')

# camera RTSP URL (sub-stream keeps latency low)
'rtsp://USER:PASSWORD@10.0.0.50:554/Streaming/Channels/102' |
  Set-Content -Encoding ascii -NoNewline (Join-Path $state 'camera.url')

# one binding per camera; keys are the camera UUIDs from the dashboard
@'
{
  "<camera-uuid>": {
    "stream_ref": "stream:site/gate-01",
    "camera_url_file": "C:\\path\\to\\camera.url"
  }
}
'@ | Set-Content -Encoding ascii (Join-Path $state 'bindings.json')
```

`bindings.json` must hold **1–16 entries** — the gateway refuses to start with none.
`stream_ref` must match the camera record exactly (create the camera in the UI first).

### Database

```powershell
cd backend-v2
$env:DATABASE_URL = 'sqlite+pysqlite:///C:/path/to/state/demo.sqlite'
$env:PYTHONPATH = (Get-Location).Path
python -m alembic upgrade head                       # or create the schema per your setup
python -m app.scripts.bootstrap --email admin@example.com --organization "Construction Demo"
```

Use PostgreSQL for anything shared (`compose.yaml` starts one on `127.0.0.1:5432`);
SQLite is for a single-machine pilot only.

## 3. Run and stop

```powershell
.\scripts\start-v2.ps1                      # state defaults to backend-v2\.local
.\scripts\start-v2.ps1 -StateRoot D:\ppe-state -PythonExe D:\ppe-state\.venv\Scripts\python.exe
.\scripts\stop-v2.ps1
```

`start-v2.ps1` stops leftovers first, then waits for every port. Logs land in
`<StateRoot>\logs\`.

Manual alternative — set the environment once, then run each service in its own shell:

```powershell
$repo = 'D:\path\to\PPE_Construction_V2_Integration'
$state = "$repo\backend-v2\.local"
$env:PYTHONPATH = "$repo\backend-v2"
$env:DATABASE_URL = "sqlite+pysqlite:///$(($state -replace '\\','/'))/demo.sqlite"
$env:MEDIA_BINDINGS_FILE = "$state\bindings.json"
$env:MEDIA_GATEWAY_TOKEN_FILE = "$state\ingest.token"
$env:MEDIA_GATEWAY_ORIGIN = 'http://127.0.0.1:8445'
$env:PPE_RTSP_TRANSPORT = 'tcp'
$env:DETECTION_ENABLED = 'true'
$env:DETECTION_SOURCE = 'gateway'
$env:DETECTION_GATEWAY_ORIGIN = 'http://127.0.0.1:8445'
$env:DETECTION_GATEWAY_TOKEN_FILE = "$state\ingest.token"
$env:DETECTION_MODEL_PATH = "$state\finalboss-raw.onnx"
$env:DETECTION_MODEL_DIR = "$state\models"
$env:MODEL_ARTIFACT_NAMESPACE = 'local'
$env:DETECTION_INGEST_URL = 'http://127.0.0.1:8001'
$env:DETECTION_INGEST_TOKEN_FILE = "$state\ingest.token"
$env:DETECTION_EVIDENCE_DIR = "$state\evidence"
$env:DETECTOR_SETTINGS_FILE = "$repo\backend-v2\detector-settings.json"
$env:INCIDENT_INGESTION_TOKEN_FILE = "$state\ingest.token"
```

## 4. Detector models

The dashboard offers every **verified** model version. Two sources:

- the approved Finalboss artifact (`DETECTION_MODEL_PATH`, always available), and
- locally supplied YOLO checkpoints registered with:

```powershell
cd backend-v2
$env:DETECTION_MODEL_DIR = 'C:\path\to\state\models'
$env:MODEL_ARTIFACT_NAMESPACE = 'local'
$env:DATABASE_URL = 'sqlite+pysqlite:///C:/path/to/state/demo.sqlite'
python -m local_models.sync --source 'D:\wyha\Models'
```

`local_models.sync` converts `.pt` checkpoints, re-stamps `.onnx` exports onto the
generic profile, registers each usable detector with its canonical class map
(`person`, `helmet`, `vest`) and skips files that expose no PPE class.

Then open **Model Management → select a model → Save & apply**. Saving writes
`detector-model.json` next to `DETECTOR_SETTINGS_FILE` and **restarts the running
detection workers** so they load the new artifact. Models that only report people
disable the helmet/vest rules and show person boxes only.

## 5. Camera network

The USB Ethernet adapter must sit on the camera subnet while the pilot runs; the
rest of the machine keeps using Wi-Fi.

```powershell
# point the adapter at the camera network (Administrator)
netsh interface ip set address name="Ethernet 5" static 10.103.5.10 255.255.255.128 none
Test-NetConnection 10.103.5.5 -Port 554
```

Helper scripts (`-Verb RunAs`): `switch-to-hikvision.ps1` / `switch-to-dahua.ps1`
in the pilot operator folder. Keep camera credentials in the URL file only.

## 6. Verify

| Check | Expected |
| --- | --- |
| `http://127.0.0.1:8000/health/ready` | `{"status":"ready"}` |
| `http://127.0.0.1:8443/#live` | camera tiles with a live image, no delay |
| Tile badge | `Online` |
| **Detection on** | bounding boxes over people / helmets / vests |
| **Detection off** | no boxes (canvas is cleared immediately) |
| Model Management | selected model shows as `Active` |
| `<StateRoot>\logs\detection.log` | `runtime: …`, `sample N: people=… missing=…` |

## 7. Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| Tile says `Offline`, gateway metric `decoded_frames_total: 0` | camera unreachable from *this* host, wrong subnet/VLAN, or the camera allows only one RTSP session |
| `TcpTestSucceeded: False` for port 554 | cable on another network, firewall/VLAN, or wrong adapter IP |
| Detection toggle missing | `preview_available` false — no decoded frame yet |
| `Detection is not configured on this server` | `DETECTION_ENABLED`/`DETECTION_*` paths unset |
| `409 Model artifact is not installed on this host` | artifact missing under `DETECTION_MODEL_DIR` |
| Worker exits with `Unexpected ONNX profile` | model was not produced by `local_models.sync` / `local_models.convert` |
| Port already in use | `.\scripts\stop-v2.ps1` then start again |

## 8. Security notes

- Never commit `camera.url`, `ingest.token`, `demo.sqlite`, `detector-model.json`,
  `detector-settings*.json`, `evidence/` or model weights. They are git-ignored.
- Camera passwords live only in the protected URL file the gateway reads.
- Rotate the gateway token (`ingest.token`) when handing the machine over.
- The API is bound to `127.0.0.1`; do not expose it without TLS + a real proxy.

## 9. Known limitations / next work

- Cameras are still onboarded by editing `bindings.json` + a URL file and
  restarting the gateway; a UI-driven "add RTSP camera" flow does not exist yet.
- One Ethernet adapter means only one camera network at a time.
- SQLite is single-machine only; use PostgreSQL and the Alembic migrations for
  anything shared.
- Container packaging for the V2 stack (API + gateway + ingest + dashboard) is
  described in `backend-v2/docs/V2_DOCKER.md` once added.