# CCTV camera install and configuration guide

**Status:** Direct-LAN pilot path implemented and unit-tested. End-to-end
verification against a physical camera is **not yet run** — it needs one
selected camera on a private network. This guide is the exact sequence to run
when that camera arrives.

The dashboard never stores a camera password. It stores only an opaque alias
such as `stream:site/gate-01`. The media gateway keeps the real RTSP address in
a protected file and streams frames into the same preview API the dashboard
already uses.

## What we support

| Item | Requirement |
|---|---|
| Protocol | RTSP over TCP (`rtsp://`), ONVIF-compatible |
| Video | H.264 (preferred) or H.265 |
| Resolution | 1920x1080 or lower (the decoder rejects above 1080p) |
| Audio | Not used; the gateway reads video only |
| Auth | A dedicated read-only account, not the camera admin |
| Network | Camera and media gateway on the same private LAN for the pilot |

Production multi-site deployments should use the outbound SRT relay instead of
direct LAN reads. That decision is recorded in
[ADR-006](ADR-006-OUTBOUND-MEDIA.md); the pilot gate is in
[STAGING-CCTV-PILOT.md](STAGING-CCTV-PILOT.md).

## Choose the two deployment modes

| Mode | When | How the gateway reaches the camera |
|---|---|---|
| **Direct LAN (pilot)** | Gateway host is on the site network | `camera_url_file` binding, straight to the camera |
| **Outbound SRT (production)** | Gateway is central, camera site is remote | Site publisher reads the camera and pushes SRT to central MediaMTX; gateway reads MediaMTX |

This guide covers both. Start with direct LAN to prove the camera works.

## Step 1 — Prepare the network

1. Give the camera a **fixed IP** (static or a DHCP reservation) so the URL
   never changes. Example: `192.168.1.64`.
2. Power the camera with PoE or its adapter, and confirm link lights.
3. Set the camera clock (NTP) so incident timestamps are right.
4. Do **not** expose the camera to the public internet. No port forwarding.
5. Confirm the gateway host and camera are on the same subnet and can reach
   each other (ping the camera IP).

## Step 2 — Find the camera IP

Use any one of these:

- The router's client list (look for the camera MAC or brand).
- The vendor discovery tool (Hikvision SADP, Dahua ConfigTool, TP-Link VIGI).
- An ONVIF discovery tool such as ONVIF Device Manager.
- `arp -a` on the gateway host after the camera has been online.

## Step 3 — Enable RTSP and create a read-only account

Every brand hides this slightly differently. The goal is the same: turn on
RTSP, then create a **viewer** account for the gateway.

| Brand | Where to enable RTSP / create user |
|---|---|
| Hikvision | Configuration → Network → Advanced → Integration Protocol → enable RTSP; User Management → add a "Viewer" user |
| Dahua / Amcrest / Imou | Network → Access Platform → RTSP enabled; Account → add a user with "Live" only |
| TP-Link VIGI | Settings → Network → RTSP/Bonjour enabled; add a viewer account |
| Uniview (UNV) | Setup → Network → Port → RTSP; User → add a viewer |
| Reolink | Settings → Network → Advanced → Ports → RTSP enabled; add a user |
| Axis | System → Accounts → add a viewer; RTSP is on by default |
| Hanwha (Wisenet) | Setup → Network → RTSP; add a viewer user |
| Generic ONVIF | Enable ONVIF + RTSP; create a media/viewer user |

Use a long password. The gateway stores it only in a file under the gateway
host's protected secret directory.

## Step 4 — Build the RTSP URL

Format: `rtsp://USER:PASSWORD@IP:PORT/PATH`.

If the password contains `@`, `:`, `/` or `#`, URL-encode it (`@` → `%40`,
`:` → `%3A`). Confirm the exact path in the camera manual or ONVIF Device
Manager — path casing matters.

| Brand | Main stream URL | Sub stream URL |
|---|---|---|
| Hikvision / Ezviz | `rtsp://user:pass@IP:554/Streaming/Channels/101` | `.../102` |
| Hikvision (legacy) | `rtsp://user:pass@IP:554/h264/ch1/main/av_stream` | `/h264/ch1/sub/av_stream` |
| Dahua / Amcrest / Imou | `rtsp://user:pass@IP:554/cam/realmonitor?channel=1&subtype=0` | `subtype=1` |
| TP-Link VIGI | `rtsp://user:pass@IP:554/stream1` | `.../stream2` |
| Uniview (UNV) | `rtsp://user:pass@IP:554/unicast/c1/s0/live` | `.../s1/live` |
| Reolink | `rtsp://user:pass@IP:554/h264Preview_01_main` | `..._sub` |
| Axis | `rtsp://user:pass@IP:554/axis-media/media.amp` | add `?resolution=640x480` |
| Hanwha (Wisenet) | `rtsp://user:pass@IP:554/profile2/media.smp` | `profile5/media.smp` |
| Foscam | `rtsp://user:pass@IP:554/videoMain` | `/videoSub` |
| Vivotek | `rtsp://user:pass@IP:554/live.sdp` | — |
| Generic ONVIF | Use the URI returned by ONVIF Device Manager | — |

Prefer the **sub stream** for detection so the union of all cameras stays
light; 1080p main is fine for a single pilot camera.

## Step 5 — Probe the camera before touching the dashboard

Run this on the gateway host, on the camera LAN, from `backend-v2`:

```sh
# Keep the password out of shell history:
python -m media_gateway.camera_probe --url-file /run/secrets/cam-gate-01.url --snapshot gate.jpg
```

The file contains one line: the full `rtsp://` URL. The tool prints a
credential-free report and returns exit code `0` on success, `3` on failure:

```text
Camera reachable: rtsp://***@192.168.1.64:554/Streaming/Channels/101
  codec     h264
  size      1920x1080 (within 1920x1080)
  reported  25 fps
  measured  24.6 fps over 10 frames
  snapshot  gate.jpg
```

Open `gate.jpg` to confirm it is the correct view. If this fails, fix the
camera/URL/network before registering anything. See troubleshooting below.

> Never pass a password on the command line on a shared machine — use
> `--url-file`. The decoder passes the URL to its child process over stdin so it
> never appears in process arguments.

## Step 6 — Register the camera in the dashboard

As an **admin**, open **Sites & Cameras → Add camera** and set:

| Field | Value |
|---|---|
| Site | the site this camera guards |
| Camera name | human name, e.g. `North Gate` |
| Stream reference | an alias, e.g. `stream:north/gate-01` |
| Camera enabled | checked |

The alias is metadata only. It must be unique and match between the dashboard
and the gateway binding file.

## Step 7 — Point the media gateway at the camera

On the gateway host, create a bindings file. `camera_url_file` is a secret file
containing the RTSP URL from Step 5, so the password stays out of the JSON.

`/etc/ppe-dashboard/media-bindings.json`:

```json
{
  "<camera-uuid-from-the-dashboard>": {
    "stream_ref": "stream:north/gate-01",
    "camera_url_file": "/run/secrets/cam-gate-01.url"
  }
}
```

Then start the preview service (one of the following):

```sh
# Direct LAN pilot
MEDIA_BINDINGS_FILE=/etc/ppe-dashboard/media-bindings.json \
MEDIA_GATEWAY_TOKEN_FILE=/run/secrets/media-gateway-token \
python -m uvicorn --factory media_gateway.preview_service:from_environment \
  --host 127.0.0.1 --port 8445
```

The business API points at it with `MEDIA_GATEWAY_ORIGIN=http://127.0.0.1:8445`
and `MEDIA_GATEWAY_TOKEN_FILE`, so the two processes must share that token.
Between one and sixteen cameras are allowed per gateway process.

For the outbound SRT variant, replace `camera_url_file` with `"path": "<ingress-path>"`
and set `MEDIA_RTSP_HOST`/`MEDIA_RTSP_PORT`/`MEDIA_RTSP_USER` and
`MEDIA_RTSP_PASSWORD_FILE` to the MediaMTX ingress. See
[ADR-006](ADR-006-OUTBOUND-MEDIA.md).

## Step 8 — Verify in the dashboard

1. Sign in as admin or operator.
2. Open **Sites & Cameras**; the camera's **Media** column should show a live
   preview within a few seconds.
3. Open **Live Monitoring** and confirm the tile shows the stream.
4. Stop the camera (or unplug it). The status should flip to `offline` within
   about five seconds, then recover when the camera returns.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Probe: `Camera host must be on a private network` | public/mistyped IP | use the camera's LAN IP |
| Probe: `Camera URL needs a stream path` | missing path | add the vendor path from Step 4 |
| Probe: `Camera stream failed: FFmpegError` | wrong port/transport/credentials | try `:554`, confirm TCP RTSP, re-check the viewer password |
| Probe works, dashboard shows `not_monitored` | gateway not running or alias mismatch | check the service and that `stream_ref` equals the dashboard alias |
| Dashboard shows `offline` but probe works | gateway cannot reach the camera | run the gateway host on the same subnet; open TCP 554 outbound |
| Snapshot is black | camera stream is encrypted or privacy-masked | disable encryption/`HTTPS-only`, check privacy masks |
| H.265 stream fails on old FFmpeg | codec unavailable | switch the camera to H.264 |
| Preview stalls repeatedly | CPU saturation | lower resolution or FPS, use the sub stream |

## Security checklist

- [ ] Camera on a private VLAN, no inbound internet.
- [ ] Dedicated read-only account, unique password, rotated on a schedule.
- [ ] Password only in a protected secret file, never in the dashboard or git.
- [ ] Gateway bound to `127.0.0.1`; only the business API reaches it.
- [ ] Gateway token file owned by the gateway user, mode `0600`.
- [ ] Bindings limited to the approved site and cameras.
- [ ] Record who authorized camera and model use (see
      [STAGING-CCTV-PILOT.md](STAGING-CCTV-PILOT.md)).

## What to send the platform team next

To finish substitution of a specific camera, provide:

1. Brand and model (for example, `Hikvision DS-2CD1043G2`).
2. The chosen RTSP URL pattern and stream type (main/sub).
3. The camera's LAN IP and the gateway host's IP/subnet.
4. Confirmation that a read-only account exists.

Tests for this path live in `tests/test_camera_probe.py`. The synthetic media
pipeline is documented in [phases/04-media-gateway.md](phases/04-media-gateway.md).
