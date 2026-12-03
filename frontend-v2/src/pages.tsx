import {
  Camera as CameraIcon,
  CircleAlert,
  Download,
  Layers3,
  Plus,
  Search,
  ShieldCheck,
  UserPlus,
  Video,
} from "lucide-react";
import { useState } from "react";
import type { FormEvent } from "react";
import {
  Badge,
  CameraFeed,
  Dialog,
  IncidentTable,
  MetricCards,
  TrendChart,
  dateLabel,
} from "./components";
import type {
  Camera,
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
  const colors = ["#ec772d", "#f2a15c", "#f6c499", "#c79b74"];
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
        style={{ background: total ? "conic-gradient(" + stops.join(",") + ")" : "#edf0f4" }}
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
  onOpen,
  onCheck,
}: {
  cameras: Camera[];
  onOpen: (camera: Camera) => void;
  onCheck: (camera: Camera) => void;
}) {
  const [status, setStatus] = useState("");
  const rows = cameras.filter((camera) => !status || camera.status === status);
  return (
    <section className="panel feed-panel">
      <div className="panel-head">
        <div>
          <h2>Site cameras</h2>
          <p>{cameras.filter((camera) => camera.enabled).length} cameras enabled</p>
        </div>
        <StatusFilter value={status} change={setStatus} options={["Online", "Offline", "Maintenance"]} />
      </div>
      {rows.length ? (
        <div className="feed-grid">
          {rows.map((camera) => (
            <CameraFeed
              key={camera.id}
              camera={camera}
              onOpen={() => onOpen(camera)}
              onCheck={() => onCheck(camera)}
            />
          ))}
        </div>
      ) : (
        <p className="empty">No matching cameras.</p>
      )}
    </section>
  );
}

export function SitesPage({
  data,
  isAdmin,
  busy,
  onAddSite,
  onAddCamera,
  onAssignModel,
}: {
  data: SiteData;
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
    const fields = new FormData(event.currentTarget);
    const siteId = String(fields.get("siteId"));
    const name = String(fields.get("name")).trim();
    const streamRef = String(fields.get("streamRef")).trim();
    const enabled = fields.get("enabled") === "on";
    if (!siteId || !name || !streamRef) return;
    if (await onAddCamera(siteId, name, streamRef, enabled)) setAddingCamera(false);
  }

  return (
    <>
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
                <th scope="col">Status</th>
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
                    <Badge value={camera.status} />
                  </td>
                  <td>{camera.mediaState ? camera.mediaState.replace("_", " ") : "Not checked"}</td>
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
              Register the camera inventory record. The media gateway resolves the stream
              reference to an RTSP source.
            </p>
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
              Stream reference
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

export function ModelsPage({ data }: { data: SiteData }) {
  return (
    <div className="model-grid">
      {data.models.map((model) => (
        <article className="panel model" key={model.id}>
          <div className="model-head">
            <span className="metric-icon purple">
              <Layers3 size={21} />
            </span>
            <Badge value={model.status} />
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
            {(model.classes.length ? model.classes : ["Verified catalog entry"]).map((label) => (
              <span key={label}>{label}</span>
            ))}
          </div>
          <p className="muted-small">Model assignments are managed from Sites &amp; Cameras.</p>
        </article>
      ))}
      {!data.models.length && <p className="empty">No detection models available.</p>}
    </div>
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
  onUpdate: (member: Member, change: { role?: Role; is_active?: boolean }) => void;
}) {
  const [adding, setAdding] = useState(false);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");

  function generatePassword() {
    const bytes = new Uint8Array(18);
    crypto.getRandomValues(bytes);
    const value = btoa(String.fromCharCode(...bytes))
      .replace(/[^A-Za-z0-9]/g, "")
      .slice(0, 20);
    setPassword(value);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    const fields = new FormData(event.currentTarget);
    const email = String(fields.get("email")).trim();
    const role = String(fields.get("role")) as Role;
    if (!email || password.length < 12) {
      setError("Password must be at least 12 characters.");
      return;
    }
    if (await onCreate(email, password, role)) {
      setAdding(false);
      setPassword("");
    }
  }

  return (
    <>
      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>Accounts &amp; permissions</h2>
            <p>{members.length} members in this organization</p>
          </div>
          <button className="button primary" onClick={() => setAdding(true)}>
            <UserPlus size={17} /> Add account
          </button>
        </div>
        <div className="table-scroll" tabIndex={0} role="region" aria-label="Organization accounts">
          <table>
            <thead>
              <tr>
                <th scope="col">Account</th>
                <th scope="col">Role</th>
                <th scope="col">Status</th>
                <th scope="col">Created</th>
                <th scope="col">Action</th>
              </tr>
            </thead>
            <tbody>
              {members.map((member) => {
                const self = member.id === currentUserId;
                return (
                  <tr key={member.id}>
                    <td>
                      <strong>{member.email}</strong>
                      <small>{member.id}{self ? " · you" : ""}</small>
                    </td>
                    <td>
                      <select
                        aria-label={"Role for " + member.email}
                        value={member.role}
                        disabled={busy || self}
                        onChange={(event) =>
                          onUpdate(member, { role: event.target.value as Role })
                        }
                      >
                        <option value="admin">Admin</option>
                        <option value="operator">Operator</option>
                        <option value="viewer">Viewer</option>
                      </select>
                    </td>
                    <td>
                      <Badge value={member.is_active ? "Active" : "Disabled"} />
                    </td>
                    <td>{dateLabel(member.created_at)}</td>
                    <td>
                      <button
                        className="button small"
                        disabled={busy || self}
                        onClick={() => onUpdate(member, { is_active: !member.is_active })}
                      >
                        {member.is_active ? "Disable" : "Enable"}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!members.length && <p className="empty">No accounts found.</p>}
        </div>
        <p className="muted-small table-note">
          Administrators manage accounts. Operators can acknowledge and resolve incidents.
          Viewers have read-only access. You cannot remove your own administrator access or
          disable the last active administrator.
        </p>
      </section>

      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>Permission matrix</h2>
            <p>Effective capabilities by organization role</p>
          </div>
        </div>
        <div className="table-scroll">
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
              {[
                ["View dashboard, sites and incidents", true, true, true],
                ["Acknowledge and resolve incidents", true, true, false],
                ["Add sites and cameras", true, false, false],
                ["Assign detection models", true, false, false],
                ["Create accounts and change roles", true, false, false],
              ].map(([capability, admin, operator, viewer]) => (
                <tr key={String(capability)}>
                  <td>{capability}</td>
                  <td>{admin ? "Allowed" : "—"}</td>
                  <td>{operator ? "Allowed" : "—"}</td>
                  <td>{viewer ? "Allowed" : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {adding && (
        <Dialog title="Add account" close={() => setAdding(false)}>
          <form className="form" onSubmit={submit}>
            <p>
              The account is created in this organization. Share the initial password through a
              secure channel and ask the user to change it.
            </p>
            <label>
              Email
              <input name="email" type="email" required autoComplete="off" placeholder="operator@example.com" />
            </label>
            <label>
              Initial password
              <input
                name="password"
                type="text"
                required
                minLength={12}
                maxLength={128}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                autoComplete="new-password"
              />
            </label>
            <button type="button" className="button small" onClick={generatePassword}>
              Generate strong password
            </button>
            <label>
              Role
              <select name="role" defaultValue="operator">
                <option value="admin">Admin</option>
                <option value="operator">Operator</option>
                <option value="viewer">Viewer</option>
              </select>
            </label>
            {error && <p role="alert" className="auth-error">{error}</p>}
            <button type="submit" className="button primary" disabled={busy}>
              <UserPlus size={17} /> Create account
            </button>
          </form>
        </Dialog>
      )}
    </>
  );
}
