import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import { Badge } from "./components";
import type { DetectionState, MediaState, MediaStatus } from "./types";

const labels: Record<MediaState, string> = {
  disabled: "Disabled",
  not_monitored: "Not monitored",
  offline: "Offline",
  online: "Online",
};

const SOI = [0xff, 0xd8];
const EOI = [0xff, 0xd9];
// WebRTC needs a WHEP relay with a stable camera feed; enable once that is
// provisioned (the camera drops extra RTSP sessions on this pilot network).
const WEBRTC_ENABLED = true;

function findMarker(bytes: Uint8Array, marker: number[], from = 0) {
  for (let index = from; index + marker.length <= bytes.length; index += 1) {
    let matched = true;
    for (let offset = 0; offset < marker.length; offset += 1) {
      if (bytes[index + offset] !== marker[offset]) {
        matched = false;
        break;
      }
    }
    if (matched) return index;
  }
  return -1;
}

function joinBytes(left: Uint8Array, right: Uint8Array) {
  const merged = new Uint8Array(left.length + right.length);
  merged.set(left);
  merged.set(right, left.length);
  return merged;
}

type Props = {
  cameraId: string;
  organizationId: string;
  token: string;
  expireSession: () => void;
  autoStart?: boolean;
  compact?: boolean;
};

export default function CameraMediaPreview(props: Props) {
  const [checking, setChecking] = useState(Boolean(props.autoStart));
  return (
    <div className={`camera-media ${props.compact ? "camera-media-compact" : ""}`}>
      {checking ? (
        <MediaControls {...props} />
      ) : (
        <button type="button" className="button small" onClick={() => setChecking(true)}>
          Check camera status
        </button>
      )}
    </div>
  );
}

function MediaControls({ cameraId, organizationId, token, expireSession, autoStart = false }: Props) {
  const [status, setStatus] = useState<MediaStatus | null>(null);
  const [statusError, setStatusError] = useState(false);
  const [previewError, setPreviewError] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [clipRequest, setClipRequest] = useState(0);
  const [clip, setClip] = useState<string>();
  const [liveRequest, setLiveRequest] = useState(0);
  const [liveFrame, setLiveFrame] = useState<string>();
  const [liveError, setLiveError] = useState(false);
  const [liveClock, setLiveClock] = useState(() => new Date());
  const [webrtcOn, setWebrtcOn] = useState(false);
  const [webrtcError, setWebrtcError] = useState(false);
  const [detection, setDetection] = useState<DetectionState | null>(null);
  const [detectionError, setDetectionError] = useState<string | null>(null);
  const [detectionBusy, setDetectionBusy] = useState(false);
  const webrtcRef = useRef<RTCPeerConnection | null>(null);
  const webrtcVideo = useRef<HTMLVideoElement>(null);
  const overlayCanvas = useRef<HTMLCanvasElement>(null);
  const [overlay, setOverlay] = useState<{width: number; height: number; detections: Array<{class_key: string; score: number; box: [number, number, number, number]}>} | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    async function poll() {
      try {
        const next = await api.mediaStatus(organizationId, token, cameraId, controller.signal);
        if (controller.signal.aborted) return;
        setStatus(next);
        setStatusError(false);
        if (!next.preview_available) {
          setClipRequest(0);
          setClip(undefined);
          setLiveRequest(0);
        }
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.status === 401) return expireSession();
        setStatus(null);
        setStatusError(true);
        setClipRequest(0);
        setClip(undefined);
        setLiveRequest(0);
      }
      timer = window.setTimeout(() => void poll(), 2000);
    }
    void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [cameraId, organizationId, token, expireSession, refresh]);

  useEffect(() => {
    if (autoStart && status?.preview_available && !liveRequest) setLiveRequest(1);
  }, [autoStart, status?.preview_available, liveRequest]);

  useEffect(() => {
    if (!detection?.running || !liveRequest) {
      setOverlay(null);
      return;
    }
    const controller = new AbortController();
    let timer: number | undefined;
    async function pollOverlay() {
      try {
        const response = await fetch(
          `/api/v1/organizations/${encodeURIComponent(organizationId)}/cameras/${encodeURIComponent(cameraId)}/media/overlay`,
          { headers: { Authorization: `Bearer ${token}` }, cache: "no-store", signal: controller.signal },
        );
        if (response.status === 401) return expireSession();
        if (response.ok) {
          const next = await response.json();
          setOverlay(next);
        }
      } catch {
        if (!controller.signal.aborted) setOverlay(null);
      }
      timer = window.setTimeout(() => void pollOverlay(), 1000);
    }
    void pollOverlay();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [cameraId, organizationId, token, detection?.running, liveRequest, expireSession]);

  // The canvas sits exactly over the live image, so it only has to be repainted
  // when the detection payload changes. Tying it to every live frame made the
  // effect cancel its own image load before it could draw, which made boxes
  // flicker or never appear at all.
  useEffect(() => {
    const canvas = overlayCanvas.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    canvas.width = Math.max(1, Math.round(rect.width * devicePixelRatio));
    canvas.height = Math.max(1, Math.round(rect.height * devicePixelRatio));
    const context = canvas.getContext("2d");
    if (!context) return;
    context.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
    context.clearRect(0, 0, rect.width, rect.height);
    if (!overlay) return;
    const scaleX = rect.width / overlay.width;
    const scaleY = rect.height / overlay.height;
    for (const detection of overlay.detections) {
      const [x1, y1, x2, y2] = detection.box;
      context.strokeStyle = detection.class_key === "person" ? "#ffb020" : "#ffd166";
      context.lineWidth = 3;
      context.strokeRect(x1 * scaleX, y1 * scaleY, (x2 - x1) * scaleX, (y2 - y1) * scaleY);
      context.font = "600 13px 'General Sans', 'Segoe UI', sans-serif";
      const label = `${detection.class_key} ${(detection.score * 100).toFixed(0)}%`;
      const labelWidth = context.measureText(label).width + 10;
      context.fillStyle = context.strokeStyle;
      context.fillRect(x1 * scaleX, Math.max(0, y1 * scaleY - 20), labelWidth, 20);
      context.fillStyle = "#0b0805";
      context.fillText(label, x1 * scaleX + 5, Math.max(14, y1 * scaleY - 6));
    }
  }, [overlay]);

  useEffect(() => {
    if (!clipRequest) return;
    const controller = new AbortController();
    let objectUrl: string | undefined;
    void api.mediaPreview(organizationId, token, cameraId, controller.signal)
      .then((video) => {
        if (controller.signal.aborted) return;
        objectUrl = URL.createObjectURL(video);
        setClip(objectUrl);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.status === 401) return expireSession();
        setPreviewError(true);
      });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [cameraId, organizationId, token, expireSession, clipRequest]);

  useEffect(() => {
    if (!liveRequest) return;
    const controller = new AbortController();
    let cancelled = false;
    let currentUrl: string | undefined;
    const staleUrls: string[] = [];
    let lastPaintAt = 0;

    async function connect() {
      const reader = await api.mediaStream(organizationId, token, cameraId, controller.signal);
      setLiveClock(new Date());
      let buffer = new Uint8Array(0);
      while (!cancelled) {
        const { value, done } = await reader.read();
        if (done) break;
        if (!value?.length) continue;
        buffer = joinBytes(buffer, value);
        let start = findMarker(buffer, SOI);
        while (start >= 0) {
          const end = findMarker(buffer, EOI, start + SOI.length);
          if (end < 0) break;
          const frame = buffer.slice(start, end + EOI.length);
          const now = performance.now();
          if (now - lastPaintAt < 50) {
            buffer = buffer.slice(end + EOI.length);
            start = findMarker(buffer, SOI);
            continue;
          }
          lastPaintAt = now;
          const url = URL.createObjectURL(new Blob([frame], { type: "image/jpeg" }));
          if (currentUrl) staleUrls.push(currentUrl);
          currentUrl = url;
          setLiveFrame(url);
          setLiveClock(new Date());
          while (staleUrls.length > 2) {
            const expired = staleUrls.shift();
            if (expired) URL.revokeObjectURL(expired);
          }
          buffer = buffer.slice(end + EOI.length);
          start = findMarker(buffer, SOI);
        }
        if (buffer.length > 5_000_000) buffer = new Uint8Array(0);
      }
    }

    void connect().catch((error: unknown) => {
      if (cancelled || controller.signal.aborted) return;
      if (error instanceof ApiError && error.status === 401) return expireSession();
      setLiveError(true);
    });

    return () => {
      cancelled = true;
      controller.abort();
      if (currentUrl) URL.revokeObjectURL(currentUrl);
      for (const url of staleUrls) URL.revokeObjectURL(url);
      setLiveFrame(undefined);
    };
  }, [cameraId, organizationId, token, expireSession, liveRequest]);

  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    async function poll() {
      try {
        const next = await api.detectionStatus(organizationId, token, cameraId, controller.signal);
        if (controller.signal.aborted) return;
        setDetection(next);
        setDetectionError(null);
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.status === 401) return expireSession();
        setDetectionError(error instanceof ApiError && error.status === 503
          ? "Detection is not configured on this server"
          : "Detection status unavailable");
      }
      timer = window.setTimeout(() => void poll(), 3000);
    }
    void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [cameraId, organizationId, token, expireSession]);

  async function toggleDetection() {
    if (detectionBusy) return;
    setDetectionBusy(true);
    setDetectionError(null);
    try {
      const next = detection?.running
        ? await api.stopDetection(organizationId, token, cameraId)
        : await api.startDetection(organizationId, token, cameraId);
      setDetection(next);
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) return expireSession();
      if (error instanceof ApiError && error.status === 409) {
        setDetectionError("Another camera is using the direct camera source");
      } else if (error instanceof ApiError && error.status === 503) {
        setDetectionError("Detection is not configured on this server");
      } else {
        setDetectionError("Could not change detection state");
      }
    } finally {
      setDetectionBusy(false);
    }
  }

  function stopWebRtc() {
    webrtcRef.current?.close();
    webrtcRef.current = null;
    if (webrtcVideo.current) webrtcVideo.current.srcObject = null;
    setWebrtcOn(false);
  }

  async function startWebRtc() {
    setWebrtcError(false);
    stopWebRtc();
    try {
      const pc = new RTCPeerConnection();
      webrtcRef.current = pc;
      Reflect.set(window, "__ppePc", pc);
      pc.addTransceiver("video", { direction: "recvonly" });
      pc.ontrack = (event) => {
        if (!webrtcVideo.current) return;
        webrtcVideo.current.srcObject = event.streams[0] ?? new MediaStream([event.track]);
        void webrtcVideo.current.play().catch(() => undefined);
      };
      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      await new Promise<void>((resolve) => {
        if (pc.iceGatheringState === "complete") {
          resolve();
          return;
        }
        const finish = () => {
          pc.removeEventListener("icegatheringstatechange", check);
          resolve();
        };
        const check = () => {
          if (pc.iceGatheringState === "complete") finish();
        };
        pc.addEventListener("icegatheringstatechange", check);
        window.setTimeout(finish, 2000);
      });
      const local = pc.localDescription;
      if (!local) throw new Error("Missing local session description");
      const answer = await api.mediaWebRtc(organizationId, token, cameraId, {
        sdp: local.sdp,
        type: "offer",
      });
      await pc.setRemoteDescription({ sdp: answer.sdp, type: "answer" });
      setWebrtcOn(true);
    } catch (error) {
      stopWebRtc();
      if (error instanceof ApiError && error.status === 401) return expireSession();
      setWebrtcError(true);
    }
  }

  useEffect(() => () => {
    webrtcRef.current?.close();
    webrtcRef.current = null;
  }, []);

  return (
    <>
      {status && <Badge value={labels[status.state]} />}
      {statusError && <span role="alert">Camera status unavailable</span>}
      {!statusError && !status && <span role="status">Checking camera status…</span>}
      <div className="camera-media-actions">
        <button type="button" className="button small" onClick={() => {
          setStatus(null);
          setStatusError(false);
          setPreviewError(false);
          setLiveError(false);
          setClipRequest(0);
          setClip(undefined);
          setLiveRequest(0);
          stopWebRtc();
          setWebrtcError(false);
          setRefresh((count) => count + 1);
        }}>
          Refresh camera status
        </button>
        {detectionError && <span role="alert">{detectionError}</span>}
      </div>
      {status?.preview_available && (
        <>
          <button type="button" className="button small" onClick={() => {
            setClip(undefined);
            setPreviewError(false);
            setClipRequest((count) => count + 1);
          }}>
            Load video preview
          </button>
          {previewError && <span role="alert">Camera preview unavailable</span>}
          {clip && <video src={clip} controls playsInline aria-label="Camera video preview" />}
          <button type="button" className="button small" onClick={() => {
            setLiveError(false);
            setLiveRequest((count) => (count ? 0 : 1));
          }}>
            {liveRequest ? "Stop live view" : "Start live view"}
          </button>
          {liveError && <span role="alert">Live stream unavailable</span>}
          {liveFrame && (
            <div className="live-overlay-frame">
              <img src={liveFrame} alt="Live camera stream" />
              <canvas ref={overlayCanvas} aria-label="Detection bounding boxes" />
              <span className="live-clock" aria-label="Browser live time">
                {liveClock.toLocaleTimeString([], { hour12: false })}
              </span>
            </div>
          )}
          {detection && (
            <button
              type="button"
              className={`button small detection-toggle ${detection.running ? "is-on" : ""}`}
              onClick={() => void toggleDetection()}
              disabled={detectionBusy}
              aria-pressed={detection.running}
              aria-label={`${detection.running ? "Stop" : "Start"} PPE detection`}
            >
              <span className="toggle-track" aria-hidden="true"><span /></span>
              {detectionBusy ? "Changing…" : detection.running ? "Detection on" : "Detection off"}
            </button>
          )}
        </>
      )}
      {WEBRTC_ENABLED && status && status.state !== "disabled" && (
        <>
          <button type="button" className="button small" onClick={() => {
            if (webrtcOn) {
              stopWebRtc();
            } else {
              void startWebRtc();
            }
          }}>
            {webrtcOn ? "Stop WebRTC live" : "Start WebRTC live"}
          </button>
          {webrtcError && <span role="alert">WebRTC stream unavailable</span>}
          <video ref={webrtcVideo} autoPlay playsInline muted aria-label="WebRTC camera stream" />
        </>
      )}
    </>
  );
}