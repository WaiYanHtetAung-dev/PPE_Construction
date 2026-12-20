export type Role = "admin" | "operator" | "viewer";

export type Membership = {
  organization_id: string;
  role: Role;
};

export type Me = {
  id: string;
  email: string;
  memberships: Membership[];
};

export type LoginResponse = {
  access_token: string;
  token_type: string;
  expires_at: string;
};

export type Site = {
  id: string;
  organization_id: string;
  name: string;
  description: string | null;
  created_at: string;
};

export type CameraRecord = {
  id: string;
  site_id: string;
  name: string;
  stream_ref: string;
  enabled: boolean;
  created_at: string;
};

export type IncidentStatus = "open" | "acknowledged" | "resolved";

export type IncidentRecord = {
  id: string;
  organization_id: string;
  site_id: string;
  camera_id: string | null;
  model_version_id: string | null;
  status: IncidentStatus;
  violation_type: string;
  detected_at: string;
  created_at: string;
};

export type IncidentPage = {
  items: IncidentRecord[];
  total: number;
  limit: number;
  offset: number;
};

export type ModelRecord = {
  id: string;
  model_key: string;
  version: string;
};

export type ModelPage = {
  items: ModelRecord[];
  total: number;
  limit: number;
  offset: number;
};

export type DetectorModelOption = {
  id: string;
  model_key: string;
  version: string;
  artifact: string;
  classes: string[];
  installed: boolean;
};

export type DetectorModelState = {
  model_version_id: string | null;
  model_key: string | null;
  version: string | null;
  artifact: string | null;
  updated_at: string | null;
  directory_configured: boolean;
  fallback_model: string | null;
  options: DetectorModelOption[];
};

export type MediaState = "disabled" | "not_monitored" | "offline" | "online";

export type AssignmentModel = {
  id: string;
  model_key: string;
  version: string;
};

export type Assignment = {
  revision: number;
  model_version: AssignmentModel | null;
};

export type MediaStatus = {
  state: MediaState;
  preview_available: boolean;
};

export type DetectionState = {
  camera_id: string;
  running: boolean;
  started_at: string | null;
  exit_code: number | null;
};

export type Member = {
  id: string;
  email: string;
  role: Role;
  is_active: boolean;
  created_at: string;
};

export type AuditEntry = {
  id: string;
  action: string;
  target_type: string;
  target_id: string;
  actor_email: string | null;
  created_at: string;
};

export type AuditPage = {
  items: AuditEntry[];
  total: number;
  limit: number;
  offset: number;
};

export type CameraStatus = "Online" | "Offline" | "Maintenance";

export type Camera = {
  id: string;
  name: string;
  zone: string;
  status: CameraStatus;
  posterUrl: string | null;
  streamUrl: string | null;
  modelId: string | null;
  enabled: boolean;
  siteId: string;
  streamRef: string;
  mediaState: MediaState | null;
};

export type Incident = {
  id: string;
  violation: string;
  cameraId: string;
  severity: "High" | "Medium" | "Low";
  status: "Open" | "Acknowledged" | "Resolved";
  occurredAt: string;
  imageUrl?: string;
  rawStatus: IncidentStatus;
  siteId: string;
};

export type Model = {
  id: string;
  name: string;
  version: string;
  status: "Production" | "Available";
  classes: string[];
  precision: number | null;
};

export type DailyMetrics = {
  date: string;
  compliance: number | null;
  violations: number;
  workers: number;
};

export type Settings = {
  siteName: string;
  timezone: string;
  emailAlerts: boolean;
  offlineAlerts: boolean;
};

export type DetectorSettings = {
  confidence: number;
  updated_at: string | null;
};

export type SiteData = {
  cameras: Camera[];
  incidents: Incident[];
  members: Member[];
  models: Model[];
  history: DailyMetrics[];
  settings: Settings;
  observedAt: string;
  sites: Site[];
};

export type Period = 7 | 14 | 30;
