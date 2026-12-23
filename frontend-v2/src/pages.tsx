import {
  Camera as CameraIcon,
  Check,
  CircleAlert,
  Download,
  Layers3,
  Minus,
  Plus,
  Search,
  ShieldCheck,
  Video,
} from "lucide-react";
import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { api, ApiError } from "./api";
import CameraMediaPreview from "./CameraMediaPreview";
import {
  Badge,
  CameraFeed,
  Dialog,
  IncidentTable,
  MetricCards,
  TrendChart,
  dateLabel,
  parseTimestamp,
} from "./components";
import type {
  AuditPage as AuditPageData,
  Camera,
  DetectorModelState,
  Incident,
  Member,
  Period,
  Role,
  Settings,
  SiteData,
} from "./types";

export function Overview({
  data,
  navigate,
  onOpen,
  period,
  setPeriod,
}: {
  data: SiteData;
  navigate: (page: "live" | "incidents") => void;
  onOpen: (camera: Camera) => void;
  period: Period;
  setPeriod: (period: Period) => void;
}) {
  return (
    <>
      <MetricCards data={data} />
      <div className="analytics">
        <TrendChart history={data.history} period={period} onChange={setPeriod} />
        <section className="panel distribution">
          <div className="panel-head">
            <div>
              <h2>Violation breakdown</h2>
              <p>By PPE category in this period</p>
            </div>
            <span className="section-icon">
              <CircleAlert size={18} />
            </span>
          </div>
          <Breakdown data={data} period={period} />
        </section>
      </div>
      <section className="panel feed-panel">
        <div className="panel-head">
          <h2>Camera overview</h2>
          <button className="button" onClick={() => navigate("live")}>
            <Video size={16} /> View cameras
          </button>
        </div>
        {data.cameras.length ? (
          <div className="feed-grid">
            {data.cameras.slice(0, 3).map((camera) => (
              <CameraFeed key={camera.id} camera={camera} onOpen={() => onOpen(camera)} />
            ))}
          </div>
        ) : (
          <p className="empty">No cameras have been added.</p>
        )}
      </section>
      <section className="panel">
        <div className="panel-head">
          <h2>Recent PPE incidents</h2>
          <button className="button" onClick={() => navigate("incidents")}>
            View incidents
          </button>
        </div>
        <IncidentTable rows={data.incidents.slice(0, 4)} data={data} />
      </section>
    </>
  );
}

function Breakdown({ data, period }: { data: SiteData; period: Period }) {
  const days = data.history.slice(-period);
  const first = days[0]?.date;
  const last = days.at(-1)?.date;
  const dateFormatter = new Intl.DateTimeFormat("en-CA", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    timeZone: data.settings.timezone,
  });
  const counts = new Map<string, number>();
  if (first && last) {
    for (const incident of data.incidents) {
      const parts = dateFormatter.formatToParts(new Date(incident.occurredAt));
      const day = ["year", "month", "day"]
        .map((part) => parts.find((value) => value.type === part)?.value)
        .join("-");
      if (day >= first && day <= last) {
        counts.set(incident.violation, (counts.get(incident.violation) ?? 0) + 1);
      }
    }
  }
  const breakdown = [...counts].sort((a, b) => b[1] - a[1]);
  const total = breakdown.reduce((sum, [, count]) => sum + count, 0);
  const colors = ["#d4af37", "#b8860b", "#f0d47a", "#8a6408"];
  let offset = 0;
  const stops = breakdown.map(([, count], index) => {
    const start = offset;
    offset += (count / total) * 100;
    return colors[index % colors.length] + " " + start + "% " + offset + "%";
  });
  return (
    <>
      <div
        className="donut"
        style={{ background: total ? "conic-gradient(" + stops.join(",") + ")" : "rgba(184, 134, 11, 0.18)" }}
      >
        <div>
          <strong>{total}</strong>
          <small>Incidents logged</small>
        </div>
      </div>
      <div className="breakdown-list">
        {breakdown.map(([label, count], index) => (
          <div key={label}>
            <i style={{ background: colors[index % colors.length] }} />
            <span>{label}</span>
            <b>{count}</b>
          </div>
        ))}
        {!total && <p className="empty">No incidents in this period.</p>}
      </div>
    </>
  );
}

function StatusFilter({
  value,
  change,
  options,
}: {
  value: string;
  change: (value: string) => void;
  options: string[];
}) {
  return (
    <select aria-label="Filter by status" value={value} onChange={(event) => change(event.target.value)}>
      <option value="">All statuses</option>
      {options.map((option) => (
        <option key={option}>{option}</option>
      ))}
    </select>
  );
}

export function LivePage({
  cameras,
  organizationId,
  token,
  expireSession,
}: {
  cameras: Camera[];
  organizationId: string;
  token: string;
  expireSession: () => void;
}) {
  const [status, setStatus] = useState("");
  const [layout, setLayout] = useState<1 | 4 | 8 | 16>(4);
  const stateLabels: Record<string, string> = {
    online: "Online",
    offline: "Offline",
    not_monitored: "Offline",
    disabled: "Disabled",
  };
  const stateOf = (camera: Camera) =>
    camera.enabled ? camera.mediaState ?? "offline" : "disabled";
  const rows = cameras.filter((camera) => {
    if (!camera.enabled) return false;
    const label = stateLabels[stateOf(camera)] ?? "Offline";
    return !status || label === status;
  });
  const layouts: Array<1 | 4 | 8 | 16> = [1, 4, 8, 16];

  return (
    <section className="panel feed-panel cctv-panel">
      <div className="panel-head">
        <div>
          <h2>Live CCTV wall</h2>
          <p>{rows.length} cameras in view · {layout}-view layout</p>
        </div>
        <div className="cctv-toolbar">
          <div className="layout-selector" role="group" aria-label="CCTV grid layout">
            {layouts.map((value) => (
              <button
                key={value}
                type="button"
                className={layout === value ? "is-selected" : ""}
                aria-pressed={layout === value}
                onClick={() => setLayout(value)}
              >
                {value}
              </button>
            ))}
          </div>
          <StatusFilter value={status} change={setStatus} options={["Online", "Offline"]} />
        </div>
      </div>
      {rows.length ? (
        <div className={`cctv-grid cctv-grid-${layout}`}>
          {rows.map((camera) => {
            const state = stateOf(camera);
            const online = state === "online";
            return (
              <article className={"cctv-tile" + (online ? "" : " is-offline")} key={camera.id}>
                <div className="cctv-tile-head">
                  <div>
                    <strong>{camera.name}</strong>
                    <small>{camera.zone}</small>
                  </div>
                  <span className={online ? "cctv-online" : "cctv-offline"}>
                    <i /> {stateLabels[state] ?? "Offline"}
                  </span>
                </div>
                <CameraMediaPreview
                  cameraId={camera.id}
                  organizationId={organizationId}
                  token={token}
                  expireSession={expireSession}
                  autoStart
                  compact
                />
              </article>
            );
          })}
        </div>
      ) : (
        <p className="empty">No enabled cameras match this view.</p>
      )}
    </section>
  );
}

export function SitesPage({
  data,
  mode = "default",
  isAdmin,
  busy,
  onAddSite,
  onAddCamera,
  onAssignModel,
  organizationId,
  token,
  expireSession,
}: {
  data: SiteData;
  mode?: "default" | "device";
  isAdmin: boolean;
  busy: boolean;
  onAddSite: (name: string, description: string) => Promise<boolean>;
  onAddCamera: (
    siteId: string,
    name: string,
    streamRef: string,
    enabled: boolean,
  ) => Promise<boolean>;
  onAssignModel?: (camera: Camera) => void;
  organizationId: string;
  token: string;
  expireSession: () => void;
}) {
  const [addingSite, setAddingSite] = useState(false);
  const [addingCamera, setAddingCamera] = useState(false);
  const [status, setStatus] = useState("");
  const rows = data.cameras.filter(
    (camera) => !status || status === (camera.enabled ? "Online" : "Offline"),
  );

  async function submitSite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const name = String(fields.get("name")).trim();
    const description = String(fields.get("description")).trim();
    if (!name) return;
    if (await onAddSite(name, description)) setAddingSite(false);
  }

  async function submitCamera(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const siteId = String(fields.get("siteId"));
    const name = String(fields.get("name")).trim();
    const streamRef = String(fields.get("streamRef")).trim();
    const enabled = fields.get("enabled") === "on";
    if (!siteId || !name || !streamRef) return;
    if (await onAddCamera(siteId, name, streamRef, enabled)) {
      setAddingCamera(false);
      form.reset();
    }
  }

  const cameraFields = (
    <>
      <label>
        Site
        <select name="siteId" required defaultValue={data.sites[0]?.id ?? ""}>
          {data.sites.map((site) => (
            <option key={site.id} value={site.id}>{site.name}</option>
          ))}
        </select>
      </label>
      <label>
        Camera name
        <input name="name" required maxLength={160} pattern=".*\S.*" placeholder="e.g. North Gate" />
      </label>
      <label>
        Stream reference (alias)
        <input
          name="streamRef"
          required
          minLength={8}
          maxLength={255}
          pattern="stream:[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*"
          placeholder="stream:site/camera-01"
        />
      </label>
      <label className="check">
        <input type="checkbox" name="enabled" defaultChecked /> Camera enabled
      </label>
    </>
  );

  return (
    <>
      {mode === "device" && (
        <section className="panel device-hero">
          <div className="panel-head">
            <div>
              <h2>Register a new camera</h2>
              <p>
                Add a CCTV device to a site. The stream reference is an opaque alias; the
                media gateway maps it to the camera&apos;s real RTSP address.
              </p>
            </div>
            {isAdmin && (
              <button className="button" onClick={() => setAddingSite(true)}>
                <Plus size={17} /> Add site
              </button>
            )}
          </div>
          {isAdmin && data.sites.length ? (
            <form className="form device-form" onSubmit={submitCamera}>
              {cameraFields}
              <small className="muted-small">
                Keep the alias unique (for example <code>stream:site/camera-01</code>). An admin
                then adds the matching source to the gateway bindings file.
              </small>
              <button type="submit" className="button primary" disabled={busy}>
                <CameraIcon size={17} /> Add camera
              </button>
            </form>
          ) : (
            <p className="form-note muted-small">
              {isAdmin
                ? "Create a site first, then register its first camera here."
                : "Only administrators can register new cameras."}
            </p>
          )}
        </section>
      )}
      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>Sites</h2>
            <p>{data.sites.length} registered construction sites</p>
          </div>
          {isAdmin && (
            <button className="button primary" onClick={() => setAddingSite(true)}>
              <Plus size={17} /> Add site
            </button>
          )}
        </div>
        <div className="site-grid">
          {data.sites.map((site) => (
            <article className="site-card" key={site.id}>
              <span className="metric-icon orange">
                <Layers3 size={19} />
              </span>
              <div>
                <strong>{site.name}</strong>
                <small>{site.description || "No description"}</small>
                <code>{site.id}</code>
              </div>
              <b>{data.cameras.filter((camera) => camera.siteId === site.id).length} cameras</b>
            </article>
          ))}
          {!data.sites.length && <p className="empty">No sites registered yet.</p>}
        </div>
      </section>

      <section className="panel" id="cameras">
        <div className="panel-head">
          <div>
            <h2>Camera inventory</h2>
            <p>{data.cameras.length} registered devices</p>
          </div>
          <div className="actions">
            <StatusFilter value={status} change={setStatus} options={["Online", "Offline"]} />
            {isAdmin && (
              <button
                className="button primary"
                onClick={() => setAddingCamera(true)}
                disabled={!data.sites.length}
              >
                <CameraIcon size={17} /> Add camera
              </button>
            )}
          </div>
        </div>
        <div className="table-scroll" tabIndex={0} role="region" aria-label="Camera inventory">
          <table>
            <thead>
              <tr>
                <th scope="col">Camera</th>
                <th scope="col">Site</th>
                <th scope="col">Stream reference</th>
                <th scope="col">Configuration</th>
                <th scope="col">Media</th>
                {onAssignModel && <th scope="col">Action</th>}
              </tr>
            </thead>
            <tbody>
              {rows.map((camera) => (
                <tr key={camera.id}>
                  <td>
                    <strong>{camera.name}</strong>
                    <small>{camera.id}</small>
                  </td>
                  <td>{camera.zone}</td>
                  <td>
                    <code>{camera.streamRef}</code>
                  </td>
                  <td>
                    <Badge value={camera.enabled ? "Enabled" : "Disabled"} />
                  </td>
                  <td>
                    <CameraMediaPreview
                      cameraId={camera.id}
                      organizationId={organizationId}
                      token={token}
                      expireSession={expireSession}
                    />
                  </td>
                  {onAssignModel && (
                    <td>
                      <button
                        className="button small"
                        onClick={() => onAssignModel(camera)}
                        disabled={busy}
                      >
                        View model assignment
                      </button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
          {!rows.length && <p className="empty">No matching cameras.</p>}
        </div>
      </section>

      {addingSite && (
        <Dialog title="Add site" close={() => setAddingSite(false)}>
          <form className="form" onSubmit={submitSite}>
            <p>Create a construction site inside the current organization.</p>
            <label>
              Site name
              <input name="name" required maxLength={160} pattern=".*\S.*" placeholder="e.g. Yangon Tower" />
            </label>
            <label>
              Description
              <input name="description" maxLength={2000} placeholder="Optional" />
            </label>
            <button type="submit" className="button primary" disabled={busy}>
              <Layers3 size={17} /> Add site
            </button>
          </form>
        </Dialog>
      )}

      {addingCamera && (
        <Dialog title="Add camera" close={() => setAddingCamera(false)}>
          <form className="form" onSubmit={submitCamera}>
            <p>
              Register the camera inventory record. The stream reference is an
              opaque alias such as <code>stream:north/gate-01</code>; the media
              gateway maps that alias to the camera&apos;s real RTSP address, so
              camera passwords never enter the dashboard.
            </p>
            {cameraFields}
            <small className="muted-small">
              Pick the matching site and keep the alias unique. An admin then adds
              it to the gateway bindings file; see the CCTV setup guide.
            </small>
            <button type="submit" className="button primary" disabled={busy}>
              <CameraIcon size={17} /> Add camera
            </button>
          </form>
        </Dialog>
      )}
    </>
  );
}

export function IncidentsPage({
  data,
  update,
  busy,
  canOperate,
}: {
  data: SiteData;
  update: (incident: Incident) => void;
  busy: boolean;
  canOperate: boolean;
}) {
  const [status, setStatus] = useState("");
  const [query, setQuery] = useState("");
  const rows = data.incidents.filter(
    (row) =>
      (!status || row.status === status) &&
      [row.id, row.violation, data.cameras.find((camera) => camera.id === row.cameraId)?.name]
        .join(" ")
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  );
  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <h2>Incident log</h2>
          <p>{rows.length} matching records</p>
        </div>
        <div className="actions">
          <label className="search">
            <Search size={17} />
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search incidents"
              aria-label="Search incidents"
            />
          </label>
          <StatusFilter value={status} change={setStatus} options={["Open", "Acknowledged", "Resolved"]} />
        </div>
      </div>
      <IncidentTable
        data={data}
        rows={rows}
        onAction={canOperate ? update : undefined}
        busy={busy}
      />
    </section>
  );
}

export function ReportsPage({
  data,
  period,
  setPeriod,
}: {
  data: SiteData;
  period: Period;
  setPeriod: (period: Period) => void;
}) {
  const rows = data.history.slice(-period);
  function download() {
    const csv = [
      "Date,Incidents,Resolved,Open,Resolution rate (%)",
      ...rows.map((row) =>
        [
          row.date,
          row.violations,
          Math.round((row.compliance ?? 0) * row.violations / 100),
          row.violations - Math.round((row.compliance ?? 0) * row.violations / 100),
          row.compliance ?? "",
        ].join(","),
      ),
    ].join("\r\n");
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "ppe-incident-report-" + period + "-days.csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return (
    <>
      <TrendChart history={data.history} period={period} onChange={setPeriod} />
      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>Daily safety report</h2>
            <p>{rows.length} reporting days</p>
          </div>
          <button className="button primary" onClick={download} disabled={!rows.length}>
            <Download size={17} /> Export CSV
          </button>
        </div>
        <div className="table-scroll" tabIndex={0} role="region" aria-label="Daily safety report">
          <table>
            <thead>
              <tr>
                {["Date", "Incidents", "Resolved", "Open", "Resolution rate"].map((label) => (
                  <th scope="col" key={label}>{label}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...rows].reverse().map((row) => {
                const resolved = Math.round(((row.compliance ?? 0) * row.violations) / 100);
                return (
                  <tr key={row.date}>
                    <td>{dateLabel(row.date)}</td>
                    <td>{row.violations}</td>
                    <td>{resolved}</td>
                    <td>{row.violations - resolved}</td>
                    <td>{row.compliance == null ? "—" : row.compliance + "%"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!rows.length && <p className="empty">No reports for this period.</p>}
        </div>
      </section>
    </>
  );
}

export function ModelsPage({
  data,
  organizationId,
  token,
  expireSession,
}: {
  data: SiteData;
  organizationId: string;
  token: string;
  expireSession: () => void;
}) {
  const [state, setState] = useState<DetectorModelState | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    api
      .detectorModel(organizationId, token, controller.signal)
      .then((next) => {
        if (controller.signal.aborted) return;
        setState(next);
        setSelected(next.model_version_id);
      })
      .catch((failure) => {
        if (controller.signal.aborted) return;
        if (failure instanceof ApiError && failure.status === 401) {
          expireSession();
          return;
        }
        setError("Could not load the detector model selection.");
      });
    return () => controller.abort();
  }, [organizationId, token, expireSession]);

  const dirty = state !== null && selected !== state.model_version_id;

  function apply() {
    if (!dirty || busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    api
      .setDetectorModel(organizationId, token, selected)
      .then((next) => {
        setState(next);
        setSelected(next.model_version_id);
        setNotice(
          next.model_key
            ? `Detection now uses ${next.model_key} ${next.version}.`
            : "Detection now uses the deployment default model.",
        );
      })
      .catch((failure) => {
        if (failure instanceof ApiError && failure.status === 401) {
          expireSession();
          return;
        }
        setError(
          failure instanceof ApiError && failure.status === 409
            ? "That model artifact is not installed on this server."
            : "Could not save the detector model.",
        );
      })
      .finally(() => setBusy(false));
  }

  return (
    <>
      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>Active detection model</h2>
            <p>
              {state?.model_key
                ? `Workers load ${state.model_key} ${state.version} (${state.artifact}).`
                : state?.fallback_model
                  ? `Workers load the deployment default (${state.fallback_model}).`
                  : state
                    ? "No detector artifact is configured yet."
                    : error
                      ? "Detector model selection is unavailable right now."
                      : "Loading detector model selection…"}
            </p>
          </div>
          <div className="actions">
            <button className="button primary" onClick={apply} disabled={!dirty || busy}>
              {busy ? "Applying…" : "Save & apply"}
            </button>
          </div>
        </div>
        <p className="muted-small">
          Saving restarts the running detection workers of this organization so
          they pick up the new model.
        </p>
        {state && (
          <label className="model-picker">
            <input
              type="radio"
              name="detector-model"
              value=""
              checked={selected === null}
              disabled={busy}
              onChange={() => {
                setSelected(null);
                setNotice("");
              }}
            />
            Deployment default
            {state.fallback_model ? ` (${state.fallback_model})` : ""}
          </label>
        )}
        {!state?.directory_configured && (
          <p role="alert">
            No local model directory is configured, so only the deployment
            default model can run.
          </p>
        )}
        {error && <p role="alert">{error}</p>}
        {notice && <p role="status">{notice}</p>}
      </section>
      <div className="model-grid">
        {data.models.map((model) => {
          const option = state?.options.find((item) => item.id === model.id);
          const isSelected = selected === model.id;
          const isActive = state?.model_version_id === model.id;
          const blocked = option ? !option.installed : true;
          return (
            <article
              className={`panel model ${isSelected ? "model-selected" : ""}`}
              key={model.id}
            >
              <div className="model-head">
                <span className="metric-icon purple">
                  <Layers3 size={21} />
                </span>
                <Badge value={isActive ? "Active" : model.status} />
              </div>
              <h2>{model.name}</h2>
              <p>Version {model.version}</p>
              <div className="model-stats">
                <div>
                  <strong>{model.precision == null ? "—" : model.precision + "%"}</strong>
                  <small>Validation precision</small>
                </div>
                <div>
                  <strong>{data.cameras.filter((camera) => camera.modelId === model.id).length}</strong>
                  <small>Assigned cameras</small>
                </div>
              </div>
              <div className="tags">
                {(option?.classes.length
                  ? option.classes
                  : model.classes.length
                    ? model.classes
                    : ["Verified catalog entry"]
                ).map((label) => (
                  <span key={label}>{label}</span>
                ))}
              </div>
              <label className="model-picker">
                <input
                  type="radio"
                  name="detector-model"
                  value={model.id}
                  checked={isSelected}
                  disabled={blocked || busy || !state}
                  onChange={() => {
                    setSelected(model.id);
                    setNotice("");
                  }}
                />
                {!state
                  ? error
                    ? "Selection unavailable"
                    : "Checking artifact…"
                  : blocked
                    ? "Artifact not installed"
                    : "Use this model"}
              </label>
            </article>
          );
        })}
        {!data.models.length && <p className="empty">No detection models available.</p>}
      </div>
    </>
  );
}

export function SettingsPage({
  settings,
  save,
  busy,
  accountEmail,
  role,
  organizationId,
}: {
  settings: Settings;
  save: (settings: Settings) => void;
  busy: boolean;
  accountEmail: string;
  role: Role;
  organizationId: string;
}) {
  const [draft, setDraft] = useState(settings);
  return (
    <div className="settings-layout">
      <section className="panel settings-panel">
        <div className="panel-head">
          <div>
            <h2>Site preferences</h2>
            <p>Browser-local display preferences for this workspace</p>
          </div>
        </div>
        <form
          className="form"
          onSubmit={(event) => {
            event.preventDefault();
            save({ ...draft, siteName: draft.siteName.trim() });
          }}
        >
          <label>
            Display name
            <input
              required
              pattern=".*\S.*"
              value={draft.siteName}
              onChange={(event) => setDraft({ ...draft, siteName: event.target.value })}
            />
          </label>
          <label>
            Display time zone
            <select
              value={draft.timezone}
              onChange={(event) => setDraft({ ...draft, timezone: event.target.value })}
            >
              {[...new Set([settings.timezone, "Asia/Yangon", "Asia/Bangkok", "Asia/Singapore", "Europe/London", "America/New_York", "UTC"])].map((zone) => (
                <option key={zone}>{zone}</option>
              ))}
            </select>
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={draft.emailAlerts}
              onChange={(event) => setDraft({ ...draft, emailAlerts: event.target.checked })}
            /> In-app PPE incident alerts
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={draft.offlineAlerts}
              onChange={(event) => setDraft({ ...draft, offlineAlerts: event.target.checked })}
            /> Camera offline alerts
          </label>
          <button className="button primary" type="submit" disabled={busy}>
            Save preferences
          </button>
        </form>
      </section>

      <section className="panel settings-panel">
        <div className="panel-head">
          <div>
            <h2>Account</h2>
            <p>Signed-in identity and organization</p>
          </div>
          <span className="metric-icon green"><ShieldCheck size={19} /></span>
        </div>
        <div className="account-hero">
          <span className="account-avatar" aria-hidden="true">
            {accountEmail.slice(0, 2).toUpperCase()}
          </span>
          <span className="account-hero-copy">
            <strong>{accountEmail}</strong>
            <small>Signed in · {roleLabels[role]}</small>
          </span>
          <Badge value={role} />
        </div>
        <dl className="account-list">
          <div><dt>Email</dt><dd>{accountEmail}</dd></div>
          <div><dt>Role</dt><dd><Badge value={role} /></dd></div>
          <div><dt>Organization ID</dt><dd><code>{organizationId}</code></dd></div>
          <div><dt>API</dt><dd><code>/api/v1</code></dd></div>
        </dl>
        <p className="muted-small">
          Display preferences are stored in this browser. Account, role and organization data
          come from FastAPI and PostgreSQL.
        </p>
      </section>
    </div>
  );
}

const roleLabels: Record<Role, string> = {
  admin: "Admin — full control",
  operator: "Operator — day-to-day access",
  viewer: "Viewer — read only",
};

const capabilities: Array<{ label: string; admin: boolean; operator: boolean; viewer: boolean }> = [
  { label: "View overview, live CCTV and reports", admin: true, operator: true, viewer: true },
  { label: "Acknowledge and resolve PPE incidents", admin: true, operator: true, viewer: false },
  { label: "Start / stop camera PPE detection", admin: true, operator: true, viewer: false },
  { label: "Manage sites and add cameras", admin: true, operator: false, viewer: false },
  { label: "Select and apply the detector model", admin: true, operator: false, viewer: false },
  { label: "Create accounts, assign roles and disable users", admin: true, operator: false, viewer: false },
  { label: "View the organization audit log", admin: true, operator: false, viewer: false },
];

export function UsersPage({
  members,
  currentUserId,
  busy,
  onCreate,
  onUpdate,
}: {
  members: Member[];
  currentUserId: string;
  busy: boolean;
  onCreate: (email: string, password: string, role: Role) => Promise<boolean>;
  onUpdate: (memberId: string, changes: { role?: Role; is_active?: boolean }) => Promise<boolean>;
}) {
  const [role, setRole] = useState<Role>("viewer");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const email = String(fields.get("email")).trim();
    const password = String(fields.get("password"));
    if (!email || password.length < 12) return;
    if (await onCreate(email, password, role)) {
      form.reset();
      setRole("viewer");
    }
  }

  return (
    <div className="settings-layout">
      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>Accounts</h2>
            <p>{members.length} people can sign in to this organization</p>
          </div>
        </div>
        <div className="table-scroll" tabIndex={0} role="region" aria-label="Organization accounts">
          <table>
            <thead>
              <tr>
                <th scope="col">Email</th>
                <th scope="col">Role</th>
                <th scope="col">Status</th>
                <th scope="col">Created</th>
                <th scope="col">Actions</th>
              </tr>
            </thead>
            <tbody>
              {members.map((member) => {
                const self = member.id === currentUserId;
                return (
                  <tr key={member.id}>
                    <td>
                      <strong>{member.email}</strong>
                      {self && <small>You</small>}
                    </td>
                    <td>
                      <select
                        aria-label={"Role for " + member.email}
                        value={member.role}
                        disabled={busy || self}
                        onChange={(event) =>
                          void onUpdate(member.id, { role: event.target.value as Role })
                        }
                      >
                        {(Object.keys(roleLabels) as Role[]).map((value) => (
                          <option key={value} value={value}>
                            {value}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <Badge value={member.is_active ? "Active" : "Disabled"} />
                    </td>
                    <td>{parseTimestamp(member.created_at).toLocaleDateString()}</td>
                    <td>
                      <button
                        type="button"
                        className="button small"
                        disabled={busy || self}
                        onClick={() => void onUpdate(member.id, { is_active: !member.is_active })}
                      >
                        {member.is_active ? "Disable" : "Enable"}
                      </button>
                    </td>
                  </tr>
                );
              })}
              {!members.length && (
                <tr>
                  <td colSpan={5} className="empty">No accounts yet.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>Create account</h2>
            <p>Add a teammate who can sign in to this organization</p>
          </div>
        </div>
        <form className="form" onSubmit={submit}>
          <label>
            Email
            <input name="email" type="email" required autoComplete="off" placeholder="teammate@example.com" />
          </label>
          <label>
            Temporary password
            <input
              name="password"
              type="password"
              required
              minLength={12}
              maxLength={128}
              autoComplete="new-password"
              placeholder="At least 12 characters"
            />
          </label>
          <label>
            Role
            <select value={role} onChange={(event) => setRole(event.target.value as Role)}>
              {(Object.keys(roleLabels) as Role[]).map((value) => (
                <option key={value} value={value}>
                  {roleLabels[value]}
                </option>
              ))}
            </select>
          </label>
          <button className="button primary" type="submit" disabled={busy}>
            Create account
          </button>
        </form>
      </section>

      <section className="panel permissions-panel">
        <div className="panel-head">
          <div>
            <h2>Role permissions</h2>
            <p>What each role can do inside this organization</p>
          </div>
          <span className="section-icon"><ShieldCheck size={18} /></span>
        </div>
        <div className="table-scroll" tabIndex={0} role="region" aria-label="Role permission matrix">
          <table className="matrix">
            <thead>
              <tr>
                <th scope="col">Capability</th>
                <th scope="col">Admin</th>
                <th scope="col">Operator</th>
                <th scope="col">Viewer</th>
              </tr>
            </thead>
            <tbody>
              {capabilities.map((row) => (
                <tr key={row.label}>
                  <td>{row.label}</td>
                  {(["admin", "operator", "viewer"] as const).map((roleKey) => (
                    <td key={roleKey}>
                      {row[roleKey] ? (
                        <span className="perm-yes" title="Allowed">
                          <Check size={16} aria-hidden="true" />
                          <span className="sr-only">Allowed</span>
                        </span>
                      ) : (
                        <span className="perm-no" title="Not allowed">
                          <Minus size={16} aria-hidden="true" />
                          <span className="sr-only">Not allowed</span>
                        </span>
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="muted-small table-note">
          Change a person&apos;s role in the Accounts table above — it takes effect immediately and
          the backend enforces the same permissions on every API request.
        </p>
      </section>
    </div>
  );
}

export function AuditPage({
  organizationId,
  token,
  expireSession,
}: {
  organizationId: string;
  token: string;
  expireSession: () => void;
}) {
  const [data, setData] = useState<AuditPageData>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [attempt, retry] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    api
      .auditLogs(organizationId, token, controller.signal)
      .then((result) => {
        setData(result);
        setError("");
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        if (cause instanceof ApiError && cause.status === 401) {
          expireSession();
          return;
        }
        setError(
          cause instanceof ApiError ? cause.message : "Could not load the audit log.",
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [organizationId, token, expireSession, attempt]);

  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <h2>Audit log</h2>
          <p>
            {data ? `${data.total} recorded actions` : "Account and incident changes"}
          </p>
        </div>
        <button
          className="button"
          type="button"
          disabled={loading}
          onClick={() => retry((value) => value + 1)}
        >
          Refresh
        </button>
      </div>
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
      <div className="table-scroll" tabIndex={0} role="region" aria-label="Audit log entries">
        <table>
          <thead>
            <tr>
              <th scope="col">When</th>
              <th scope="col">Actor</th>
              <th scope="col">Action</th>
              <th scope="col">Target</th>
            </tr>
          </thead>
          <tbody>
            {data?.items.map((entry) => (
              <tr key={entry.id}>
                <td>{parseTimestamp(entry.created_at).toLocaleString()}</td>
                <td>{entry.actor_email ?? "System"}</td>
                <td>
                  <code>{entry.action}</code>
                </td>
                <td>
                  {entry.target_type} · {entry.target_id.slice(0, 8)}
                </td>
              </tr>
            ))}
            {!loading && data && !data.items.length && (
              <tr>
                <td colSpan={4} className="empty">No recorded actions yet.</td>
              </tr>
            )}
            {loading && !data && (
              <tr>
                <td colSpan={4} className="empty">Loading audit log…</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
