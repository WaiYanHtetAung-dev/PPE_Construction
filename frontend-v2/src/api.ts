import type {
  Assignment,
  AuditPage,
  CameraRecord,
  DetectionState,
  DetectorModelState,
  DetectorSettings,
  IncidentPage,
  IncidentRecord,
  IncidentStatus,
  LoginResponse,
  Me,
  MediaStatus,
  Member,
  ModelPage,
  Site,
} from "./types";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message = `HTTP ${status}`,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type RequestOptions = {
  method?: "GET" | "POST" | "PATCH" | "PUT";
  body?: unknown;
  token?: string;
  signal?: AbortSignal;
};

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers = new Headers({ Accept: "application/json" });
  if (options.body !== undefined) headers.set("Content-Type", "application/json");
  if (options.token) headers.set("Authorization", `Bearer ${options.token}`);

  const response = await fetch(`/api/v1${path}`, {
    method: options.method ?? "GET",
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    credentials: "omit",
    cache: "no-store",
    signal: options.signal,
  });

  if (!response.ok) {
    let message = `HTTP ${response.status}`;
    try {
      const payload = (await response.json()) as { detail?: unknown };
      if (typeof payload.detail === "string") message = payload.detail;
    } catch {
      // Keep the status-based message when the body is not JSON.
    }
    throw new ApiError(response.status, message);
  }

  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

const orgPath = (organizationId: string) =>
  `/organizations/${encodeURIComponent(organizationId)}`;

export const api = {
  login(email: string, password: string) {
    return request<LoginResponse>("/auth/login", {
      method: "POST",
      body: { email, password },
    });
  },

  me(token: string, signal?: AbortSignal) {
    return request<Me>("/auth/me", { token, signal });
  },

  logout(token: string) {
    return request<void>("/auth/logout", { method: "POST", token });
  },

  sites(organizationId: string, token: string, signal?: AbortSignal) {
    return request<Site[]>(`${orgPath(organizationId)}/sites`, { token, signal });
  },

  createSite(organizationId: string, token: string, body: { name: string; description?: string }) {
    return request<Site>(`${orgPath(organizationId)}/sites`, {
      method: "POST",
      token,
      body,
    });
  },

  cameras(organizationId: string, siteId: string, token: string, signal?: AbortSignal) {
    return request<CameraRecord[]>(
      `${orgPath(organizationId)}/sites/${encodeURIComponent(siteId)}/cameras`,
      { token, signal },
    );
  },

  createCamera(
    organizationId: string,
    siteId: string,
    token: string,
    body: { name: string; stream_ref: string; enabled: boolean },
  ) {
    return request<CameraRecord>(
      `${orgPath(organizationId)}/sites/${encodeURIComponent(siteId)}/cameras`,
      { method: "POST", token, body },
    );
  },

  incidents(organizationId: string, token: string, signal?: AbortSignal) {
    return request<IncidentPage>(
      `${orgPath(organizationId)}/incidents?limit=100&offset=0`,
      { token, signal },
    );
  },

  transitionIncident(
    organizationId: string,
    token: string,
    incidentId: string,
    status: Exclude<IncidentStatus, "open">,
  ) {
    return request<IncidentRecord>(
      `${orgPath(organizationId)}/incidents/${encodeURIComponent(incidentId)}/status`,
      { method: "PATCH", token, body: { status } },
    );
  },

  detectorSettings(organizationId: string, token: string) {
    return request<DetectorSettings>(`${orgPath(organizationId)}/detector-settings`, { token });
  },

  updateDetectorSettings(organizationId: string, token: string, confidence: number) {
    return request<DetectorSettings>(`${orgPath(organizationId)}/detector-settings`, {
      method: "PUT",
      token,
      body: { confidence },
    });
  },

  models(organizationId: string, token: string, signal?: AbortSignal) {
    return request<ModelPage>(`${orgPath(organizationId)}/models?limit=100&offset=0`, {
      token,
      signal,
    });
  },

  detectorModel(organizationId: string, token: string, signal?: AbortSignal) {
    return request<DetectorModelState>(`${orgPath(organizationId)}/detector-model`, {
      token,
      signal,
    });
  },

  setDetectorModel(
    organizationId: string,
    token: string,
    modelVersionId: string | null,
  ) {
    return request<DetectorModelState>(`${orgPath(organizationId)}/detector-model`, {
      method: "PUT",
      token,
      body: { model_version_id: modelVersionId },
    });
  },

  members(organizationId: string, token: string, signal?: AbortSignal) {
    return request<Member[]>(`${orgPath(organizationId)}/users`, { token, signal });
  },

  auditLogs(organizationId: string, token: string, signal?: AbortSignal) {
    return request<AuditPage>(`${orgPath(organizationId)}/audit-logs?limit=100&offset=0`, {
      token,
      signal,
    });
  },

  createMember(
    organizationId: string,
    token: string,
    body: { email: string; password: string; role: Member["role"] },
  ) {
    return request<Member>(`${orgPath(organizationId)}/users`, {
      method: "POST",
      token,
      body,
    });
  },

  updateMember(
    organizationId: string,
    token: string,
    memberId: string,
    body: { role?: Member["role"]; is_active?: boolean },
  ) {
    return request<Member>(
      `${orgPath(organizationId)}/users/${encodeURIComponent(memberId)}`,
      { method: "PATCH", token, body },
    );
  },

  mediaStatus(
    organizationId: string,
    token: string,
    cameraId: string,
    signal?: AbortSignal,
  ) {
    return request<MediaStatus>(
      `${orgPath(organizationId)}/cameras/${encodeURIComponent(cameraId)}/media/status`,
      { token, signal },
    );
  },

  async mediaPreview(organizationId: string, token: string, cameraId: string, signal: AbortSignal) {
    const path = `${orgPath(organizationId)}/cameras/${encodeURIComponent(cameraId)}/media/preview`;
    const response = await fetch(`/api/v1${path}`, {
      headers: { Authorization: `Bearer ${token}`, Accept: "video/mp4" },
      credentials: "omit",
      cache: "no-store",
      redirect: "error",
      signal,
    });
    if (!response.ok) throw new ApiError(response.status);
    if (response.headers.get("Content-Type") !== "video/mp4") {
      throw new Error("Unexpected camera preview format");
    }
    return response.blob();
  },

  async mediaStream(
    organizationId: string,
    token: string,
    cameraId: string,
    signal: AbortSignal,
  ) {
    const path = `${orgPath(organizationId)}/cameras/${encodeURIComponent(cameraId)}/media/stream`;
    const response = await fetch(`/api/v1${path}`, {
      headers: { Authorization: `Bearer ${token}`, Accept: "multipart/x-mixed-replace" },
      credentials: "omit",
      cache: "no-store",
      redirect: "error",
      signal,
    });
    if (!response.ok) throw new ApiError(response.status);
    const type = response.headers.get("Content-Type") ?? "";
    if (!type.startsWith("multipart/x-mixed-replace") || !response.body) {
      throw new Error("Unexpected camera stream format");
    }
    return response.body.getReader();
  },

  async mediaWebRtc(
    organizationId: string,
    token: string,
    cameraId: string,
    offer: { sdp: string; type: "offer" },
  ) {
    const path = `${orgPath(organizationId)}/cameras/${encodeURIComponent(cameraId)}/media/webrtc`;
    const response = await fetch(`/api/v1${path}`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify(offer),
      credentials: "omit",
      cache: "no-store",
      redirect: "error",
    });
    if (!response.ok) throw new ApiError(response.status);
    const answer = (await response.json()) as { sdp?: string; type?: string };
    if (answer.type !== "answer" || typeof answer.sdp !== "string") {
      throw new Error("Unexpected WebRTC answer");
    }
    return { sdp: answer.sdp, type: "answer" as const };
  },

  detectionStatus(
    organizationId: string,
    token: string,
    cameraId: string,
    signal?: AbortSignal,
  ) {
    return request<DetectionState>(
      `${orgPath(organizationId)}/detection?camera_id=${encodeURIComponent(cameraId)}`,
      { token, signal },
    );
  },

  startDetection(organizationId: string, token: string, cameraId: string) {
    return request<DetectionState>(
      `${orgPath(organizationId)}/detection/start?camera_id=${encodeURIComponent(cameraId)}`,
      { method: "POST", token },
    );
  },

  stopDetection(organizationId: string, token: string, cameraId: string) {
    return request<DetectionState>(
      `${orgPath(organizationId)}/detection/stop?camera_id=${encodeURIComponent(cameraId)}`,
      { method: "POST", token },
    );
  },

  assignment(
    organizationId: string,
    token: string,
    cameraId: string,
    signal?: AbortSignal,
  ) {
    return request<Assignment>(
      `${orgPath(organizationId)}/cameras/${encodeURIComponent(cameraId)}/model`,
      { token, signal },
    );
  },

  assignModel(
    organizationId: string,
    token: string,
    cameraId: string,
    body: { model_version_id: string | null; expected_revision: number },
  ) {
    return request<Assignment>(
      `${orgPath(organizationId)}/cameras/${encodeURIComponent(cameraId)}/model`,
      { method: "PUT", token, body },
    );
  },
};
