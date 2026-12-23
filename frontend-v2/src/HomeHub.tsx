import {
  Camera as CameraIcon,
  Cctv,
  Cpu,
  FileBarChart2,
  LayoutDashboard,
  Radio,
  Server,
  Settings as SettingsIcon,
  Sparkles,
  Zap,
} from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "./api";
import { BrandMark } from "./Brand";
import type { MediaState, Me, Role, SiteData } from "./types";

type HubPage =
  | "overview"
  | "live"
  | "reports"
  | "settings"
  | "device"
  | "cameras"
  | "models"
  | "incidents"
  | "audit"
  | "users";

const orbitActions: Array<{
  key: HubPage;
  label: string;
  hint: string;
  icon: typeof LayoutDashboard;
}> = [
  { key: "overview", label: "Overview", hint: "Full safety picture", icon: LayoutDashboard },
  { key: "live", label: "Live Monitoring", hint: "CCTV wall & models", icon: Radio },
  { key: "reports", label: "Reports", hint: "Trends & incident log", icon: FileBarChart2 },
  { key: "settings", label: "Settings", hint: "Account & permissions", icon: SettingsIcon },
  { key: "device", label: "Device", hint: "Register cameras", icon: Cctv },
];

export default function HomeHub({
  data,
  me,
  role,
  navigate,
  organizationId,
  token,
}: {
  data: SiteData;
  me: Me;
  role: Role;
  navigate: (page: HubPage) => void;
  organizationId: string;
  token: string;
}) {
  const [media, setMedia] = useState<Record<string, MediaState>>(() =>
    Object.fromEntries(
      data.cameras.map((camera) => [camera.id, camera.mediaState ?? (camera.enabled ? "offline" : "disabled")]),
    ),
  );

  // Poll only when the camera roster changes, not on every 10s site refresh.
  const cameraKey = data.cameras
    .map((camera) => `${camera.id}:${camera.enabled ? 1 : 0}`)
    .join("|");

  useEffect(() => {
    let active = true;
    const cameras = data.cameras;
    async function load() {
      const entries = await Promise.all(
        cameras.map(async (camera): Promise<readonly [string, MediaState | null]> => {
          if (!camera.enabled) return [camera.id, "disabled"] as const;
          try {
            const status = await api.mediaStatus(organizationId, token, camera.id);
            return [camera.id, status.state] as const;
          } catch {
            // Keep the last known state on a transient timeout instead of
            // flapping every camera to offline at once.
            return [camera.id, null] as const;
          }
        }),
      );
      if (!active) return;
      setMedia((previous) => {
        const next = { ...previous };
        for (const [id, state] of entries) {
          if (state) next[id] = state;
          else if (!next[id]) next[id] = "offline";
        }
        return next;
      });
    }
    void load();
    const timer = window.setInterval(() => void load(), 8000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cameraKey, organizationId, token]);

  const [activeModel, setActiveModel] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api
      .detectorModel(organizationId, token)
      .then((state) => {
        if (!active) return;
        setActiveModel(
          state.model_key
            ? `${state.model_key} ${state.version ?? ""}`.trim()
            : state.fallback_model
              ? `default (${state.fallback_model})`
              : "not configured",
        );
      })
      .catch(() => {
        if (active) setActiveModel(null);
      });
    return () => {
      active = false;
    };
  }, [organizationId, token]);

  const activeCameras = data.cameras.filter((camera) => camera.enabled).length;
  const onlineCameras = data.cameras.filter((camera) => media[camera.id] === "online").length;
  const openIncidents = data.incidents.filter((incident) => incident.status === "Open").length;
  const totalIncidents = data.incidents.length;
  const siteName = data.settings.siteName;
  const modelName = activeModel ?? data.models[0]?.name ?? "Detector";

  const stats = [
    { label: "Cameras online", value: `${onlineCameras}`, total: `/ ${data.cameras.length}`, note: `${activeCameras} enabled`, tone: "amber" },
    { label: "Open incidents", value: `${openIncidents}`, total: "", note: `${totalIncidents} total recorded`, tone: "gold" },
    { label: "Sites", value: `${data.sites.length}`, total: "", note: siteName, tone: "amber" },
    { label: "Verified models", value: `${data.models.length}`, total: "", note: modelName, tone: "gold" },
  ];

  return (
    <div className="home-hub">
      <section className="swarm-stage">
        <div className="swarm-copy">
          <span className="eyebrow"><Sparkles size={14} /> SYSTEM ONLINE · {siteName}</span>
          <h1 className="hero-title">
            Command <em>Swarm</em>
          </h1>
          <p className="hero-sub">
            Welcome back, <strong>{me.email}</strong>. Your PPE detection core is live — launch any
            workspace from the orbit, or follow the signal from system to server to every camera.
          </p>
          <div className="swarm-stats">
            {stats.map((stat) => (
              <article className={"swarm-stat tone-" + stat.tone} key={stat.label}>
                <small>{stat.label}</small>
                <strong>
                  {stat.value} <span>{stat.total}</span>
                </strong>
                <em>{stat.note}</em>
              </article>
            ))}
          </div>
          <div className="swarm-hints">
            <span><i className="hint-dot" /> {role} signed in</span>
            <span><Zap size={14} /> Hover a node to wake it</span>
          </div>
        </div>

        <div className="swarm-stage-art">
          <div className="swarm-dots" aria-hidden="true" />
          <div className="swarm-orbit" role="group" aria-label="Quick actions">
            <div className="orbit-halo" aria-hidden="true" />
            <div className="orbit-ring ring-outer" aria-hidden="true" />
            <div className="orbit-ring ring-inner" aria-hidden="true" />
            <span className="orbit-tick tick-a" aria-hidden="true">+</span>
            <span className="orbit-tick tick-b" aria-hidden="true">+</span>
            <span className="orbit-tick tick-c" aria-hidden="true">+</span>
            <span className="orbit-tick tick-d" aria-hidden="true">+</span>

            <button
              type="button"
              className="orbit-core"
              onClick={() => navigate("live")}
              aria-label="Open live CCTV monitoring"
              title="Live Monitoring"
            >
              <span className="orbit-core-inner">
                <BrandMark size={34} />
              </span>
            </button>

            {orbitActions.map((action, index) => {
              const Icon = action.icon;
              return (
                <button
                  key={action.key}
                  type="button"
                  className={"orbit-node orbit-node-" + index}
                  onClick={() => navigate(action.key)}
                  aria-label={action.label + " — " + action.hint}
                  title={action.label}
                  style={{ ["--i" as string]: index }}
                >
                  <span className="orbit-node-tile">
                    <Icon size={27} />
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      </section>

      <section className="panel topology-panel">
        <div className="panel-head">
          <div>
            <h2>System ↔ Server ↔ CCTV</h2>
            <p>Example working flow — how the detection core reaches the edge server and camera feeds.</p>
          </div>
          <span className="topo-live-badge"><i /> EXAMPLE FLOW</span>
        </div>

        <div
          className="topology"
          role="group"
          aria-label="Example working flow from system to edge server to CCTV cameras"
        >
          <div className="topo-node topo-system" title="System" role="img" aria-label="System">
            <span className="topo-node-icon"><Cpu size={28} /></span>
            <span className="topo-pulse" aria-hidden="true" />
          </div>

          <div className="topo-wire" aria-hidden="true">
            <span className="packet p1" />
            <span className="packet p2" />
            <span className="packet p3" />
          </div>

          <div className="topo-node topo-server" title="Edge server" role="img" aria-label="Edge server">
            <span className="topo-node-icon"><Server size={28} /></span>
            <span className="topo-pulse" aria-hidden="true" />
          </div>

          <div className="topo-wire topo-wire-fan" aria-hidden="true">
            <span className="fan-line fan-1" />
            <span className="fan-line fan-2" />
            <span className="fan-line fan-3" />
          </div>

          <div className="topo-cams" role="group" aria-label="Example cameras">
            {[0, 1, 2, 3].map((slot) => (
              <button
                type="button"
                key={slot}
                className="topo-cam"
                onClick={() => navigate("live")}
                aria-label={`Open live CCTV monitoring (example camera ${slot + 1})`}
                title="Live Monitoring"
                style={{ ["--i" as string]: slot }}
              >
                <CameraIcon size={25} />
              </button>
            ))}
          </div>
        </div>
      </section>
    </div>
  );
}
