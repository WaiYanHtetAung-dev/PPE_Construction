import { useEffect, useState } from "react";
import { api, ApiError } from "./api";
import { Badge } from "./components";
import type { MediaState, MediaStatus } from "./types";

const labels: Record<MediaState, string> = {
  disabled: "Disabled",
  not_monitored: "Not monitored",
  offline: "Offline",
  online: "Online",
};

type Props = {
  cameraId: string;
  organizationId: string;
  token: string;
  expireSession: () => void;
};

export default function CameraMediaPreview(props: Props) {
  const [checking, setChecking] = useState(false);
  return (
    <div className="camera-media">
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

function MediaControls({ cameraId, organizationId, token, expireSession }: Props) {
  const [status, setStatus] = useState<MediaStatus | null>(null);
  const [statusError, setStatusError] = useState(false);
  const [previewError, setPreviewError] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [clipRequest, setClipRequest] = useState(0);
  const [clip, setClip] = useState<string>();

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
        }
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.status === 401) return expireSession();
        setStatus(null);
        setStatusError(true);
        setClipRequest(0);
        setClip(undefined);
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

  return (
    <>
      {status && <Badge value={labels[status.state]} />}
      {statusError && <span role="alert">Camera status unavailable</span>}
      {!statusError && !status && <span role="status">Checking camera status…</span>}
      <button type="button" className="button small" onClick={() => {
        setStatus(null);
        setStatusError(false);
        setPreviewError(false);
        setClipRequest(0);
        setClip(undefined);
        setRefresh((count) => count + 1);
      }}>
        Refresh camera status
      </button>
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
        </>
      )}
    </>
  );
}
