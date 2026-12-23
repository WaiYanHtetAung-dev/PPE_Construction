import {
  Activity,
  Camera as CameraIcon,
  CircleAlert,
  HardHat,
  Layers3,
  Maximize,
  ShieldCheck,
  VideoOff,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { api, ApiError } from "./api";
import type { Assignment, Camera, DailyMetrics, Incident, Model, Period, SiteData } from "./types";

export const parseTimestamp = (value: string) => {
  const hasZone = /[zZ]$|[+-]\d{2}:?\d{2}$/.test(value);
  return new Date(hasZone || !value.includes("T") ? value : `${value}Z`);
};

export const dateLabel = (value: string, timezone = "UTC") =>
  new Intl.DateTimeFormat("en-GB", {
    month: "short",
    day: "numeric",
    timeZone: timezone,
  }).format(parseTimestamp(value));

export const timeLabel = (value: string, timezone: string) =>
  new Intl.DateTimeFormat("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: timezone,
  }).format(parseTimestamp(value));

export function Dialog({
  title,
  close,
  children,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    ref.current?.showModal();
  }, []);
  return (
    <dialog
      ref={ref}
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
      aria-label={title}
    >
      <div className="dialog-head">
        <h2>{title}</h2>
        <button className="icon-button" aria-label="Close dialog" onClick={close}>
          <X size={21} />
        </button>
      </div>
      {children}
    </dialog>
  );
}

export function DetectorSettingsDialog({
  organizationId,
  token,
  expireSession,
  close,
  onSaved,
}: {
  organizationId: string;
  token: string;
  expireSession: () => void;
  close: () => void;
  onSaved: (confidence: number) => void;
}) {
  const [confidence, setConfidence] = useState(0.35);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    api
      .detectorSettings(organizationId, token)
      .then((settings) => {
        if (!active) return;
        setConfidence(settings.confidence);
        setLoaded(true);
      })
      .catch((failure) => {
        if (!active) return;
        if (failure instanceof ApiError && failure.status === 401) {
          expireSession();
          return;
        }
        setError("Could not load the current detection setting.");
        setLoaded(true);
      });
    return () => {
      active = false;
    };
  }, [organizationId, token, expireSession]);

  const save = () => {
    setBusy(true);
    setError("");
    api
      .updateDetectorSettings(organizationId, token, confidence)
      .then((settings) => {
        onSaved(settings.confidence);
        close();
      })
      .catch((failure) => {
        if (failure instanceof ApiError && failure.status === 401) {
          expireSession();
          return;
        }
        setError("Could not save the detection setting.");
      })
      .finally(() => setBusy(false));
  };

  return (
    <Dialog title="Detection confidence" close={close}>
      <div className="incident-detail">
        <p className="muted-small">
          Lower values detect smaller or more distant people but increase false
          positives. The live worker applies the new value on its next sampled frame.
        </p>
        <label htmlFor="detector-confidence">Confidence threshold</label>
        <input
          id="detector-confidence"
          type="range"
          min={0.05}
          max={0.95}
          step={0.05}
          value={confidence}
          disabled={!loaded || busy}
          onChange={(event) => setConfidence(Number(event.target.value))}
        />
        <output htmlFor="detector-confidence">{confidence.toFixed(2)}</output>
        {error && <p role="alert">{error}</p>}
        <div className="dialog-actions">
          <button className="button" onClick={save} disabled={!loaded || busy}>
            Apply
          </button>
        </div>
      </div>
    </Dialog>
  );
}

export function Badge({ value }: { value: string }) {
  return (
    <span className={"badge badge-" + value.toLowerCase()}>
      <i />
      {value}
    </span>
  );
}

const mediaText: Record<string, string> = {
  online: "ONLINE",
  offline: "OFFLINE",
  not_monitored: "NOT MONITORED",
  disabled: "DISABLED",
};

export function CameraFeed({
  camera,
  onOpen,
  onCheck,
}: {
  camera: Camera;
  onOpen?: () => void;
  onCheck?: () => void;
}) {
  const state = camera.mediaState ? mediaText[camera.mediaState] : null;
  const online = camera.mediaState === "online";
  const pillText = state ?? (camera.enabled ? "AWAITING STREAM" : "DISABLED");
  return (
    <article className="feed">
      <div className="feed-image">
        <div className="feed-placeholder">
          <VideoOff size={23} />
          {state ?? (camera.status === "Online" ? "Awaiting stream" : camera.status)}
          {onCheck && (
            <button className="button small" onClick={onCheck}>
              Check status
            </button>
          )}
        </div>
        <span className={"live-pill " + (online ? "" : "inactive")}>
          <i />
          {pillText}
        </span>
        {onOpen && (
          <button
            className="feed-button"
            aria-label={"Expand " + camera.name}
            onClick={onOpen}
          >
            <Maximize size={15} />
          </button>
        )}
        <span className="feed-id">{camera.id}</span>
      </div>
      <div className="feed-caption">
        <CameraIcon size={16} />
        <span>
          <strong>{camera.name}</strong>
          <small>{camera.zone}</small>
        </span>
      </div>
    </article>
  );
}

export function PeriodSelect({
  period,
  onChange,
}: {
  period: Period;
  onChange: (period: Period) => void;
}) {
  return (
    <select
      aria-label="Reporting period"
      value={period}
      onChange={(event) => onChange(Number(event.target.value) as Period)}
    >
      <option value={7}>Last 7 days</option>
      <option value={14}>Last 14 days</option>
      <option value={30}>Last 30 days</option>
    </select>
  );
}

export function MetricCards({ data }: { data: SiteData }) {
  const open = data.incidents.filter((incident) => incident.status === "Open").length;
  const acknowledged = data.incidents.filter(
    (incident) => incident.status === "Acknowledged",
  ).length;
  const resolved = data.incidents.filter(
    (incident) => incident.status === "Resolved",
  ).length;
  const online = data.cameras.filter((camera) => camera.enabled).length;
  const metrics = [
    {
      label: "Open incidents",
      value: open,
      icon: CircleAlert,
      color: "orange",
      note: <><b className="trend-down">{acknowledged} acknowledged</b> in review</>,
    },
    {
      label: "Resolved incidents",
      value: resolved,
      icon: ShieldCheck,
      color: "green",
      note: <><b className="trend-up">{data.incidents.length} total</b> recorded</>,
    },
    {
      label: "Active cameras",
      value: online,
      total: "/ " + data.cameras.length,
      icon: CameraIcon,
      color: "blue",
      note: <><i className="dot" />{data.cameras.length - online} disabled</>,
    },
    {
      label: "Sites",
      value: data.sites.length,
      icon: Layers3,
      color: "purple",
      note: <><b>{data.models.length}</b> verified models</>,
    },
  ];
  return (
    <div className="metrics">
      {metrics.map(({ label, value, total, icon: Icon, color, note }) => (
        <article className="metric" key={label}>
          <span className={"metric-icon " + color}>
            <Icon size={20} />
          </span>
          <div className="metric-label">{label}</div>
          <div className="metric-value">
            {value} <span>{total}</span>
          </div>
          <div className="metric-note">{note}</div>
        </article>
      ))}
    </div>
  );
}

export function TrendChart({
  history,
  period,
  onChange,
}: {
  history: DailyMetrics[];
  period: Period;
  onChange: (value: Period) => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const days = useMemo(
    () => history.slice(-period).flatMap((day) =>
      day.compliance == null ? [] : [{ ...day, compliance: day.compliance }]),
    [history, period],
  );
  const values = useMemo(() => days.map((day) => day.compliance), [days]);

  useEffect(() => {
    const element = canvas.current;
    const context = element?.getContext("2d");
    if (!element || !context || !days.length) return;

    function draw() {
      if (!element || !context) return;
      const width = element.clientWidth;
      const height = element.clientHeight;
      if (!width || !height) return;
      const ratio = window.devicePixelRatio || 1;
      element.width = width * ratio;
      element.height = height * ratio;
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      const chart = { left: 42, right: width - 16, top: 13, bottom: height - 28 };
      const minimum = Math.min(80, Math.floor(Math.min(...values) / 5) * 5);
      const y = (value: number) =>
        chart.bottom - ((value - minimum) / (100 - minimum)) * (chart.bottom - chart.top);
      const x = (index: number) =>
        chart.left + ((chart.right - chart.left) * index / Math.max(1, days.length - 1));

      context.font = "12px 'General Sans', system-ui, sans-serif";
      context.fillStyle = "#8a744a";
      context.textBaseline = "middle";
      context.textAlign = "left";
      for (let index = 0; index <= 4; index++) {
        const tick = 100 - ((100 - minimum) * index) / 4;
        const position = y(tick);
        context.fillText(Math.round(tick) + "%", 0, position);
        context.strokeStyle = "rgba(154, 107, 8, 0.14)";
        context.beginPath();
        context.moveTo(chart.left, position);
        context.lineTo(chart.right, position);
        context.stroke();
      }

      const ticks = Math.min(width < 430 ? 4 : 7, days.length);
      context.textAlign = "center";
      for (let index = 0; index < ticks; index++) {
        const day = Math.round((index * (days.length - 1)) / Math.max(1, ticks - 1));
        context.fillText(
          dateLabel(days[day].date),
          Math.min(width - 22, x(day)),
          height - 8,
        );
      }

      const gradient = context.createLinearGradient(0, chart.top, 0, chart.bottom);
      gradient.addColorStop(0, "rgba(184, 134, 11, 0.34)");
      gradient.addColorStop(1, "rgba(184, 134, 11, 0.02)");
      context.beginPath();
      values.forEach((value, index) =>
        index ? context.lineTo(x(index), y(value)) : context.moveTo(x(index), y(value)),
      );
      context.lineTo(x(days.length - 1), chart.bottom);
      context.lineTo(x(0), chart.bottom);
      context.closePath();
      context.fillStyle = gradient;
      context.fill();

      context.beginPath();
      values.forEach((value, index) =>
        index ? context.lineTo(x(index), y(value)) : context.moveTo(x(index), y(value)),
      );
      context.strokeStyle = "#b8860b";
      context.lineWidth = 2.5;
      context.lineJoin = "round";
      context.stroke();
      if (period === 7 || values.length === 1) {
        values.forEach((value, index) => {
          context.beginPath();
          context.arc(x(index), y(value), 3.5, 0, Math.PI * 2);
          context.fillStyle = "#fffdf7";
          context.fill();
          context.stroke();
        });
      }
    }

    const observer = new ResizeObserver(draw);
    observer.observe(element);
    draw();
    return () => observer.disconnect();
  }, [days, period, values]);

  return (
    <section className="panel chart">
      <div className="panel-head">
        <div>
          <h2>Incident resolution trend</h2>
          <p>Share of incidents resolved on the day they were detected</p>
        </div>
        <PeriodSelect period={period} onChange={onChange} />
      </div>
      {days.length ? (
        <canvas
          ref={canvas}
          role="img"
          aria-label={
            "Daily incident resolution rate. " +
            days.map((day) => dateLabel(day.date) + " " + day.compliance + "%").join(", ")
          }
        />
      ) : (
        <div className="empty">No incident data for this period.</div>
      )}
      <div className="chart-legend">
        <Activity size={15} /> Resolution rate
      </div>
    </section>
  );
}

export function IncidentTable({
  rows,
  data,
  onAction,
  busy,
}: {
  rows: Incident[];
  data: SiteData;
  onAction?: (incident: Incident) => void;
  busy?: boolean;
}) {
  const [selected, setSelected] = useState<Incident>();
  return (
    <>
      <div className="table-scroll" tabIndex={0} role="region" aria-label="PPE incident records">
        <table>
          <thead>
            <tr>
              <th scope="col">Incident</th>
              <th scope="col">Camera</th>
              <th scope="col">Detected</th>
              <th scope="col">Severity</th>
              <th scope="col">Status</th>
              {onAction && <th scope="col">Action</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <td>
                  <strong>{row.violation}</strong>
                  <small>
                    <button
                      type="button"
                      className="evidence-link"
                      onClick={() => setSelected(row)}
                    >
                      View details
                      <span className="sr-only"> for incident {row.id}</span>
                    </button>
                  </small>
                </td>
                <td>
                  {data.cameras.find((camera) => camera.id === row.cameraId)?.name ??
                    row.cameraId}
                </td>
                <td>
                  {dateLabel(row.occurredAt, data.settings.timezone)} ·{" "}
                  {timeLabel(row.occurredAt, data.settings.timezone)}
                </td>
                <td>
                  <Badge value={row.severity} />
                </td>
                <td>
                  <Badge value={row.status} />
                </td>
                {onAction && (
                  <td>
                    {row.status === "Resolved" ? (
                      <span className="muted-small">Closed</span>
                    ) : (
                      <button
                        className="button small"
                        disabled={busy}
                        onClick={() => onAction(row)}
                      >
                        {row.status === "Open" ? "Acknowledge" : "Resolve"}
                        <span className="sr-only"> {row.id}</span>
                      </button>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
        {!rows.length && <p className="empty">No matching incidents.</p>}
      </div>
      {selected && (
        <Dialog title={selected.violation} close={() => setSelected(undefined)}>
          <div className="incident-detail">
            <dl>
              <div><dt>Incident ID</dt><dd>{selected.id}</dd></div>
              <div><dt>Site</dt><dd>{data.sites.find((site) => site.id === selected.siteId)?.name ?? "—"}</dd></div>
              <div><dt>Camera</dt><dd>{data.cameras.find((camera) => camera.id === selected.cameraId)?.name ?? "—"}</dd></div>
              <div><dt>Detected</dt><dd>{parseTimestamp(selected.occurredAt).toLocaleString()}</dd></div>
              <div><dt>Severity</dt><dd><Badge value={selected.severity} /></dd></div>
              <div><dt>Status</dt><dd><Badge value={selected.status} /></dd></div>
            </dl>
            <p className="muted-small">
              Evidence snapshots are produced by the inference worker and are not exposed by
              this API yet.
            </p>
          </div>
        </Dialog>
      )}
    </>
  );
}

export function EmptyIcon() {
  return <HardHat size={18} />;
}

export function ModelAssignmentDialog({
  camera,
  organizationId,
  token,
  models,
  close,
  onSaved,
}: {
  camera: Camera;
  organizationId: string;
  token: string;
  models: Model[];
  close: () => void;
  onSaved: () => void;
}) {
  const [assignment, setAssignment] = useState<Assignment | null>(null);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setError("");
    setAssignment(null);
    api
      .assignment(organizationId, token, camera.id)
      .then((value) => {
        setAssignment(value);
        setSelected(value.model_version?.id ?? "");
      })
      .catch(() => setError("Could not load the model assignment."));
  }, [organizationId, token, camera.id]);

  useEffect(() => {
    load();
  }, [load]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!assignment) return;
    setBusy(true);
    setError("");
    try {
      await api.assignModel(organizationId, token, camera.id, {
        model_version_id: selected || null,
        expected_revision: assignment.revision,
      });
      onSaved();
      close();
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 409) {
        setError("The assignment changed. Refresh the current assignment before trying again.");
      } else {
        setError(
          failure instanceof Error ? failure.message : "Could not save the model assignment.",
        );
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog title={"Model assignment · " + camera.name} close={close}>
      <form className="form" onSubmit={save}>
        {error && (
          <p role="alert" className="auth-error">
            {error}
          </p>
        )}
        {!assignment && !error && <p className="muted-small">Loading assignment…</p>}
        {assignment && (
          <>
            <p className="muted-small">
              {assignment.model_version
                ? `${assignment.model_version.model_key} · Version ${assignment.model_version.version}`
                : "No model assigned"}
            </p>
            <p className="muted-small">Assignment revision {assignment.revision}</p>
            <label>
              Eligible model version
              <select value={selected} onChange={(event) => setSelected(event.target.value)}>
                <option value="">No model assigned</option>
                {models.map((model) => (
                  <option key={model.id} value={model.id}>
                    {model.name} · Version {model.version}
                  </option>
                ))}
              </select>
            </label>
          </>
        )}
        <div className="actions">
          {(assignment || error) && (
            <button type="button" className="button" onClick={load} disabled={busy}>
              Refresh model assignment
            </button>
          )}
          {assignment && (
            <button type="submit" className="button primary" disabled={busy}>
              Save model assignment
            </button>
          )}
        </div>
      </form>
    </Dialog>
  );
}
