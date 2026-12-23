import {
  Bell,
  CalendarDays,
  Camera as CameraIcon,
  Cctv,
  ChevronDown,
  CircleAlert,
  Cpu,
  FileBarChart2,
  Layers3,
  LayoutDashboard,
  LogOut,
  Radio,
  ScrollText,
  Server,
  Settings as SettingsIcon,
  ShieldCheck,
  UserRound,
  Users,
  Video,
  X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { api, ApiError } from "./api";
import { BrandMark } from "./Brand";
import CameraMediaPreview from "./CameraMediaPreview";
import { dateLabel, DetectorSettingsDialog, Dialog, ModelAssignmentDialog } from "./components";
import HomeHub from "./HomeHub";
import {
  AuditPage,
  IncidentsPage,
  LivePage,
  ModelsPage,
  Overview,
  ReportsPage,
  SettingsPage,
  SitesPage,
  UsersPage,
} from "./pages";
import type {
  Camera,
  CameraRecord,
  DailyMetrics,
  Incident,
  IncidentRecord,
  Me,
  Member,
  Model,
  Period,
  Role,
  Settings,
  SiteData,
} from "./types";

type Page =
  | "home"
  | "overview"
  | "live"
  | "cameras"
  | "models"
  | "reports"
  | "incidents"
  | "audit"
  | "settings"
  | "users"
  | "device";
type MainKey = "overview" | "live" | "reports" | "settings" | "device";

const pages: Record<Page, { label: string; title: string }> = {
  home: { label: "Command hub", title: "Command hub" },
  overview: { label: "Overview", title: "Safety overview" },
  live: { label: "Live Monitoring", title: "Live CCTV monitoring" },
  cameras: { label: "Sites & Cameras", title: "Sites and cameras" },
  models: { label: "Model Management", title: "Model management" },
  reports: { label: "Reports", title: "Safety reports" },
  incidents: { label: "PPE Incidents", title: "PPE incidents" },
  audit: { label: "Audit Log", title: "Audit log" },
  settings: { label: "Settings", title: "Settings" },
  users: { label: "Users & Permissions", title: "Users and permissions" },
  device: { label: "Device", title: "Devices and cameras" },
};

const BRAND_NAME = "SMART INTELLIGENCE RECOGNITION";

const routes = Object.keys(pages) as Page[];

const mainNav: Array<{
  key: MainKey;
  label: string;
  hint: string;
  icon: typeof LayoutDashboard;
  routes: Page[];
}> = [
  {
    key: "overview",
    label: "Overview",
    hint: "Full safety picture",
    icon: LayoutDashboard,
    routes: ["overview"],
  },
  {
    key: "live",
    label: "Live Monitoring",
    hint: "CCTV wall & models",
    icon: Radio,
    routes: ["live", "cameras", "models"],
  },
  {
    key: "reports",
    label: "Reports",
    hint: "Trends & incident log",
    icon: FileBarChart2,
    routes: ["reports", "incidents", "audit"],
  },
  {
    key: "settings",
    label: "Settings",
    hint: "Account & permissions",
    icon: SettingsIcon,
    routes: ["settings", "users"],
  },
  {
    key: "device",
    label: "Device",
    hint: "Sites & add camera",
    icon: Cctv,
    routes: ["device"],
  },
];

const subMenus: Partial<
  Record<MainKey, Array<{ key: Page; label: string; icon: typeof LayoutDashboard; adminOnly?: boolean }>>
> = {
  live: [
    { key: "live", label: "Live view", icon: Video },
    { key: "cameras", label: "Sites & Cameras", icon: CameraIcon },
    { key: "models", label: "Model Management", icon: Layers3, adminOnly: true },
  ],
  reports: [
    { key: "reports", label: "Safety reports", icon: FileBarChart2 },
    { key: "incidents", label: "PPE Incidents", icon: CircleAlert },
    { key: "audit", label: "Audit log", icon: ScrollText, adminOnly: true },
  ],
  settings: [
    { key: "settings", label: "My account", icon: UserRound },
    { key: "users", label: "Users & Permissions", icon: Users, adminOnly: true },
  ],
};

const SESSION_KEY = "siteguard.token";
const EXPIRY_KEY = "siteguard.expires";
const SETTINGS_KEY = "siteguard.settings";

const restrictedFallbacks: Partial<Record<Page, Page>> = {
  models: "live",
  users: "settings",
  audit: "reports",
};

function currentPage(): Page {
  const route = location.hash.slice(1);
  return routes.find((page) => page === route) ?? "home";
}

function titleCase(value: string) {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function severityFor(violation: string): Incident["severity"] {
  const value = violation.toLowerCase();
  if (value.includes("helmet") || value.includes("harness") || value.includes("fall")) {
    return "High";
  }
  if (value.includes("vest") || value.includes("glove") || value.includes("goggle")) {
    return "Medium";
  }
  return "Low";
}

function toCamera(record: CameraRecord, zone: string): Camera {
  return {
    id: record.id,
    name: record.name,
    zone,
    status: record.enabled ? "Online" : "Offline",
    posterUrl: null,
    streamUrl: null,
    modelId: null,
    enabled: record.enabled,
    siteId: record.site_id,
    streamRef: record.stream_ref,
    mediaState: null,
  };
}

function buildHistory(incidents: IncidentRecord[], days = 30): DailyMetrics[] {
  const buckets = new Map<string, { total: number; resolved: number }>();
  const now = new Date();
  for (let index = days - 1; index >= 0; index--) {
    const date = new Date(
      Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() - index),
    );
    buckets.set(date.toISOString().slice(0, 10), { total: 0, resolved: 0 });
  }
  for (const incident of incidents) {
    const key = new Date(incident.detected_at).toISOString().slice(0, 10);
    const bucket = buckets.get(key);
    if (!bucket) continue;
    bucket.total += 1;
    if (incident.status === "resolved") bucket.resolved += 1;
  }
  return [...buckets].map(([date, bucket]) => ({
    date,
    compliance: bucket.total ? Math.round((bucket.resolved / bucket.total) * 100) : null,
    violations: bucket.total,
    workers: 0,
  }));
}

function loadSettings(siteName: string): Settings {
  const fallback: Settings = {
    siteName,
    timezone: "Asia/Yangon",
    emailAlerts: true,
    offlineAlerts: true,
  };
  try {
    const raw = localStorage.getItem(SETTINGS_KEY);
    if (!raw) return fallback;
    const saved = JSON.parse(raw) as Partial<Settings>;
    return {
      ...fallback,
      ...saved,
      siteName: saved.siteName?.trim() || fallback.siteName,
    };
  } catch {
    return fallback;
  }
}

export default function App() {
  const [token, setToken] = useState<string | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [expiresAt, setExpiresAt] = useState<string | null>(null);
  const [selectedOrg, setSelectedOrg] = useState<string | null>(null);
  const [booting, setBooting] = useState(true);
  const [loginBusy, setLoginBusy] = useState(false);
  const [authError, setAuthError] = useState("");
  const [page, setPage] = useState<Page>(currentPage);
  const [data, setData] = useState<SiteData>();
  const [loadError, setLoadError] = useState("");
  const [period, setPeriod] = useState<Period>(7);
  const [preview, setPreview] = useState<Camera>();
  const [modelCamera, setModelCamera] = useState<Camera>();
  const [detectorOpen, setDetectorOpen] = useState(false);
  const [notifications, setNotifications] = useState(false);
  const [notice, setNotice] = useState<{ message: string; error?: boolean }>();
  const [busy, setBusy] = useState(false);
  const [attempt, retry] = useState(0);
  const pending = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);

  const memberships = me?.memberships ?? [];
  const organizationId =
    memberships.find((item) => item.organization_id === selectedOrg)?.organization_id ??
    memberships[0]?.organization_id;
  const role: Role =
    (memberships.find((item) => item.organization_id === organizationId)?.role ?? "viewer")
      .toLowerCase() as Role;
  const isAdmin = role === "admin";
  const restricted = page === "models" || page === "users" || page === "audit";
  const activePage: Page =
    me && !isAdmin && restricted ? restrictedFallbacks[page] ?? "home" : page;
  const mainKey: MainKey | null =
    mainNav.find((item) => item.routes.includes(activePage))?.key ?? null;
  const subItems = mainKey
    ? (subMenus[mainKey] ?? []).filter((item) => !item.adminOnly || isAdmin)
    : [];

  const expireSession = useCallback(() => {
    sessionStorage.removeItem(SESSION_KEY);
    sessionStorage.removeItem(EXPIRY_KEY);
    setToken(null);
    setMe(null);
    setExpiresAt(null);
    setData(undefined);
    setSelectedOrg(null);
    setPreview(undefined);
    setModelCamera(undefined);
    setAuthError("Your session has ended. Sign in again.");
  }, []);

  useEffect(() => {
    const saved = sessionStorage.getItem(SESSION_KEY);
    if (!saved) {
      setBooting(false);
      return;
    }
    let active = true;
    api
      .me(saved)
      .then((user) => {
        if (!active) return;
        setToken(saved);
        setMe(user);
        setExpiresAt(sessionStorage.getItem(EXPIRY_KEY));
      })
      .catch(() => {
        sessionStorage.removeItem(SESSION_KEY);
        sessionStorage.removeItem(EXPIRY_KEY);
      })
      .finally(() => {
        if (active) setBooting(false);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!token || !expiresAt) return;
    const remaining = Date.parse(expiresAt) - Date.now();
    if (!Number.isFinite(remaining)) return;
    if (remaining <= 0) {
      expireSession();
      return;
    }
    const timer = setTimeout(expireSession, remaining);
    return () => clearTimeout(timer);
  }, [token, expiresAt, expireSession]);

  useEffect(() => {
    const onHashChange = () => {
      setPage(currentPage());
      window.scrollTo(0, 0);
      requestAnimationFrame(() => {
        heading.current?.focus({ preventScroll: true });
        window.scrollTo(0, 0);
      });
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  useEffect(() => {
    document.title = pages[activePage].title + " | " + BRAND_NAME;
  }, [activePage]);

  useEffect(() => {
    // Wait until the saved session has resolved: `me` is still null during a
    // page reload, and treating that as "not admin" would bounce admins off
    // deep-linked restricted pages.
    if (!me || isAdmin || !restricted) return;
    const fallback = restrictedFallbacks[page] ?? "home";
    setNotice({ error: true, message: "Admin access is required for that section." });
    history.replaceState(null, "", "#" + fallback);
    setPage(fallback);
  }, [me, isAdmin, restricted, page]);

  useEffect(() => {
    if (!token || !organizationId) return;
    const authToken = token;
    const orgId = organizationId;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;

    async function refresh() {
      try {
        const [sites, incidentPage] = await Promise.all([
          api.sites(orgId, authToken, controller.signal),
          api.incidents(orgId, authToken, controller.signal),
        ]);
        const cameraLists = await Promise.all(
          sites.map((site) =>
            api.cameras(orgId, site.id, authToken, controller.signal),
          ),
        );
        const modelPage = isAdmin
          ? await api.models(orgId, authToken, controller.signal)
          : null;
        const memberList: Member[] = isAdmin
          ? await api.members(orgId, authToken, controller.signal)
          : [];
        if (controller.signal.aborted) return;

        const siteNames = new Map<string, string>(sites.map((site) => [site.id, site.name]));
        const cameras = cameraLists
          .flat()
          .map((record) => toCamera(record, siteNames.get(record.site_id) ?? "Unassigned"));
        const incidents: Incident[] = incidentPage.items.map((item) => ({
          id: item.id,
          violation: item.violation_type.replaceAll("_", " "),
          cameraId: item.camera_id ?? "unassigned",
          severity: severityFor(item.violation_type),
          status: titleCase(item.status) as Incident["status"],
          occurredAt: item.detected_at,
          rawStatus: item.status,
          siteId: item.site_id,
        }));
        const models: Model[] = (modelPage?.items ?? []).map((item) => ({
          id: item.id,
          name: item.model_key,
          version: item.version,
          status: "Available",
          classes: [],
          precision: null,
        }));

        setData((previous) => {
          // Keep the last known stream state while the fresh health checks run
          // in the background, otherwise tiles briefly flash offline every refresh.
          const previousMedia = new Map(
            (previous?.cameras ?? []).map((camera) => [camera.id, camera.mediaState] as const),
          );
          return {
            cameras: cameras.map((camera) => ({
              ...camera,
              mediaState: camera.enabled
                ? previousMedia.get(camera.id) ?? null
                : "disabled",
            })),
            incidents,
            members: memberList,
            models,
            history: buildHistory(incidentPage.items),
            settings: loadSettings(sites[0]?.name ?? "Construction site"),
            observedAt: new Date().toISOString(),
            sites,
          };
        });
        setLoadError("");

        // Camera health checks can wait on offline devices, so hydrate them
        // in the background after the workspace is already on screen.
        void (async () => {
          const mediaStates = await Promise.all(
            cameras.map(async (camera) => {
              try {
                const status = await api.mediaStatus(
                  orgId,
                  authToken,
                  camera.id,
                  AbortSignal.timeout(3500),
                );
                return [camera.id, status.state] as const;
              } catch {
                return [
                  camera.id,
                  camera.enabled ? camera.mediaState ?? "offline" : "disabled",
                ] as const;
              }
            }),
          );
          if (controller.signal.aborted) return;
          const mediaByCamera = new Map(mediaStates);
          setData((site) =>
            site && {
              ...site,
              cameras: site.cameras.map((camera) => ({
                ...camera,
                mediaState: mediaByCamera.get(camera.id) ?? camera.mediaState ?? null,
              })),
            },
          );
        })();
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.status === 401) {
          expireSession();
          return;
        }
        setLoadError(
          error instanceof Error ? error.message : "Could not load site data.",
        );
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(refresh, 10000);
      }
    }

    void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [token, organizationId, isAdmin, attempt, expireSession]);

  async function submitLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAuthError("");
    const fields = new FormData(event.currentTarget);
    const email = String(fields.get("email")).trim();
    const password = String(fields.get("password"));
    if (!email || !password) return;
    setLoginBusy(true);
    try {
      const session = await api.login(email, password);
      const user = await api.me(session.access_token);
      if (!user.memberships.length) {
        setAuthError("This account is not a member of any organization.");
        return;
      }
      sessionStorage.setItem(SESSION_KEY, session.access_token);
      if (session.expires_at) sessionStorage.setItem(EXPIRY_KEY, session.expires_at);
      setToken(session.access_token);
      setMe(user);
      setExpiresAt(session.expires_at);
      setSelectedOrg(null);
      setPage("home");
      history.replaceState(null, "", "#home");
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        setAuthError("Email or password is incorrect.");
      } else {
        setAuthError(error instanceof Error ? error.message : "Could not sign in.");
      }
    } finally {
      setLoginBusy(false);
    }
  }

  async function logout() {
    const current = token;
    sessionStorage.removeItem(SESSION_KEY);
    sessionStorage.removeItem(EXPIRY_KEY);
    setToken(null);
    setMe(null);
    setExpiresAt(null);
    setSelectedOrg(null);
    setData(undefined);
    setAuthError("");
    setNotice(undefined);
    setPreview(undefined);
    setModelCamera(undefined);
    if (current) {
      try {
        await api.logout(current);
      } catch {
        // The local session is already cleared.
      }
    }
  }

  async function mutate<T>(
    operation: () => Promise<T>,
    apply: (site: SiteData, value: T) => SiteData,
    message: string,
  ) {
    if (pending.current) return false;
    pending.current = true;
    setBusy(true);
    setNotice(undefined);
    try {
      const value = await operation();
      setData((site) => site && apply(site, value));
      setNotice({ message });
      return true;
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        expireSession();
        return false;
      }
      setNotice({
        error: true,
        message: error instanceof Error ? error.message : "Could not save your changes.",
      });
      return false;
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  const navigate = (next: Page) => {
    location.hash = next;
  };

  if (booting) {
    return (
      <div className="boot-screen" role="status">
        <span className="boot-mark">
          <BrandMark size={30} />
        </span>
        Booting {BRAND_NAME}…
      </div>
    );
  }

  if (!token || !me) {
    return (
      <div className="login-shell">
        <div className="login-aurora" aria-hidden="true" />
        <div className="login-orbit" aria-hidden="true">
          <span className="login-orbit-ring r1" />
          <span className="login-orbit-ring r2" />
          <span className="login-sat sat-1"><Server size={19} /></span>
          <span className="login-sat sat-2"><CameraIcon size={19} /></span>
          <span className="login-sat sat-3"><Cpu size={19} /></span>
          <span className="login-sat sat-4"><ShieldCheck size={19} /></span>
        </div>
        <section className="login-card">
          <div className="login-brand">
            <span className="brand-icon">
              <BrandMark size={28} />
            </span>
            <span className="login-brand-copy">
              <strong>SMART INTELLIGENCE</strong>
              <small>RECOGNITION</small>
            </span>
          </div>
          <h1>Enter the command deck</h1>
          <p>
            Monitor PPE compliance, camera health and incident response across your
            construction sites.
          </p>
          <form className="form login-form" onSubmit={submitLogin}>
            <label>
              Email
              <input
                name="email"
                type="email"
                required
                autoComplete="username"
                placeholder="admin@example.com"
              />
            </label>
            <label>
              Password
              <input
                name="password"
                type="password"
                required
                autoComplete="current-password"
                placeholder="Your password"
              />
            </label>
            {authError && (
              <p className="auth-error" role="alert">
                {authError}
              </p>
            )}
            <button className="button primary" type="submit" disabled={loginBusy}>
              {loginBusy ? "Signing in…" : "Sign in"}
            </button>
          </form>
        </section>
      </div>
    );
  }

  const alerts =
    data?.incidents.filter((incident) => incident.status === "Open") ?? [];
  const offline = data?.cameras.filter((camera) => !camera.enabled).length ?? 0;
  const alertCount =
    (data?.settings.emailAlerts ? alerts.length : 0) +
    (data?.settings.offlineAlerts ? offline : 0);

  const addSite = (name: string, description: string) =>
    mutate(
      () =>
        api.createSite(organizationId!, token, {
          name,
          description: description || undefined,
        }),
      (site, created) => ({ ...site, sites: [...site.sites, created] }),
      "Site added.",
    );

  const addCamera = (
    siteId: string,
    name: string,
    streamRef: string,
    enabled: boolean,
  ) =>
    mutate(
      () => api.createCamera(organizationId!, siteId, token, { name, stream_ref: streamRef, enabled }),
      (site, created) => ({
        ...site,
        cameras: [
          ...site.cameras,
          toCamera(created, site.sites.find((row) => row.id === created.site_id)?.name ?? "Unassigned"),
        ],
      }),
      "Camera added.",
    );

  const updateIncident = (incident: Incident) => {
    const next = incident.rawStatus === "open" ? "acknowledged" : "resolved";
    void mutate(
      () => api.transitionIncident(organizationId!, token, incident.id, next),
      (site, saved) => ({
        ...site,
        incidents: site.incidents.map((row) =>
          row.id === saved.id
            ? {
                ...row,
                rawStatus: saved.status,
                status: titleCase(saved.status) as Incident["status"],
              }
            : row,
        ),
      }),
      "Incident updated.",
    );
  };

  const createMember = (email: string, password: string, memberRole: Role) =>
    mutate(
      () => api.createMember(organizationId!, token, { email, password, role: memberRole }),
      (site, created) => ({ ...site, members: [...site.members, created] }),
      "Account created.",
    );

  const updateMember = (
    memberId: string,
    changes: { role?: Role; is_active?: boolean },
  ) =>
    mutate(
      () => api.updateMember(organizationId!, token, memberId, changes),
      (site, saved) => ({
        ...site,
        members: site.members.map((member) => (member.id === saved.id ? saved : member)),
      }),
      "Account updated.",
    );

  const saveSettings = (settings: Settings) => {
    localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings));
    setData((site) => site && { ...site, settings });
    setNotice({ message: "Preferences saved." });
  };

  const pageBody = data ? (
    <>
      {activePage === "overview" && (
        <Overview
          data={data}
          navigate={navigate}
          onOpen={setPreview}
          period={period}
          setPeriod={setPeriod}
        />
      )}
      {activePage === "live" && organizationId && (
        <LivePage
          cameras={data.cameras}
          organizationId={organizationId}
          token={token}
          expireSession={expireSession}
        />
      )}
      {(activePage === "cameras" || activePage === "device") && organizationId && (
        <SitesPage
          key={organizationId + activePage}
          data={data}
          mode={activePage === "device" ? "device" : "default"}
          isAdmin={isAdmin}
          busy={busy}
          organizationId={organizationId}
          token={token}
          expireSession={expireSession}
          onAddSite={addSite}
          onAddCamera={addCamera}
          onAssignModel={isAdmin ? setModelCamera : undefined}
        />
      )}
      {activePage === "incidents" && (
        <IncidentsPage
          data={data}
          update={updateIncident}
          busy={busy}
          canOperate={role !== "viewer"}
        />
      )}
      {activePage === "reports" && (
        <ReportsPage data={data} period={period} setPeriod={setPeriod} />
      )}
      {activePage === "models" && isAdmin && organizationId && (
        <ModelsPage
          data={data}
          organizationId={organizationId}
          token={token}
          expireSession={expireSession}
        />
      )}
      {activePage === "users" && isAdmin && (
        <UsersPage
          members={data.members}
          currentUserId={me.id}
          busy={busy}
          onCreate={createMember}
          onUpdate={updateMember}
        />
      )}
      {activePage === "audit" && isAdmin && organizationId && (
        <AuditPage
          organizationId={organizationId}
          token={token}
          expireSession={expireSession}
        />
      )}
      {activePage === "settings" && (
        <SettingsPage
          settings={data.settings}
          save={saveSettings}
          busy={busy}
          accountEmail={me.email}
          role={role}
          organizationId={organizationId ?? "—"}
        />
      )}
    </>
  ) : null;

  return (
    <div className="app-shell">
      <a
        className="skip-link"
        href="#main-content"
        onClick={(event) => {
          event.preventDefault();
          document.getElementById("main-content")?.focus();
        }}
      >
        Skip to content
      </a>
      <header className="command-bar">
        <a
          href="#home"
          className="brand"
          onClick={() => {
            if (activePage === "home") window.scrollTo({ top: 0, behavior: "smooth" });
          }}
        >
          <span className="brand-icon">
            <BrandMark size={26} />
          </span>
          <span className="brand-copy">
            <strong>SMART INTELLIGENCE</strong>
            <small>RECOGNITION</small>
          </span>
        </a>
        <nav className="main-nav" aria-label="Main navigation">
          {mainNav.map((item) => {
            const Icon = item.icon;
            const active = mainKey === item.key;
            return (
              <a
                key={item.key}
                href={"#" + item.key}
                className={"main-action" + (active ? " is-active" : "")}
                aria-current={active ? "page" : undefined}
              >
                <span className="main-action-icon"><Icon size={20} /></span>
                <span className="main-action-copy">
                  <strong>{item.label}</strong>
                  <small>{item.hint}</small>
                </span>
              </a>
            );
          })}
        </nav>
        <div className="header-actions">
          <button
            className="icon-button notification-button"
            aria-label={"Notifications, " + alertCount + " alerts"}
            onClick={() => setNotifications(true)}
          >
            <Bell size={20} />
            {alertCount > 0 && <i />}
          </button>
          <button
            className="profile-button"
            onClick={() => navigate("settings")}
            aria-label="Workspace settings"
          >
            <span className="avatar">
              <ShieldCheck size={17} />
            </span>
            <span className="profile-text">
              <strong>{me.email}</strong>
              <small>{role}</small>
            </span>
            <ChevronDown size={15} />
          </button>
          <button className="icon-button" onClick={() => void logout()} aria-label="Sign out" title="Sign out">
            <LogOut size={19} />
          </button>
        </div>
      </header>

      <div className="workspace">
        <main id="main-content" tabIndex={-1}>
          {loadError && (
            <div className="panel load-state" role="alert">
              <p>{loadError}</p>
              <button className="button" onClick={() => retry((value) => value + 1)}>
                Retry connection
              </button>
            </div>
          )}
          {activePage === "home" && (
            <>
              {!data && !loadError && (
                <div className="panel load-state" role="status">
                  Loading site data…
                </div>
              )}
              {data && organizationId && (
                <HomeHub
                  data={data}
                  me={me}
                  role={role}
                  navigate={navigate}
                  organizationId={organizationId}
                  token={token}
                />
              )}
            </>
          )}
          {activePage !== "home" && (
            <>
              <div className="page-head">
                <div>
                  <span className="page-eyebrow">
                    <ShieldCheck size={14} />
                    {mainKey ? pages[activePage].label : "Command hub"}
                  </span>
                  <h1 ref={heading} tabIndex={-1}>
                    {pages[activePage].title}
                  </h1>
                </div>
                <div className="page-head-actions">
                  {data && (
                    <span className="date-chip">
                      <CalendarDays size={17} /> {dateLabel(data.observedAt, data.settings.timezone)},{" "}
                      {new Intl.DateTimeFormat("en", {
                        year: "numeric",
                        timeZone: data.settings.timezone,
                      }).format(new Date(data.observedAt))}
                    </span>
                  )}
                  <button
                    className="button"
                    onClick={() => retry((value) => value + 1)}
                    disabled={busy}
                  >
                    Refresh data
                  </button>
                  {isAdmin && organizationId && (
                    <button className="button" onClick={() => setDetectorOpen(true)} disabled={busy}>
                      Detection confidence
                    </button>
                  )}
                </div>
              </div>
              {!data && !loadError && (
                <div className="panel load-state" role="status">
                  Loading site data…
                </div>
              )}
              {data && mainKey && subItems.length > 0 ? (
                <div className="page-with-rail">
                  <aside className="sub-rail" aria-label="Section navigation">
                    <span className="rail-title">{mainNav.find((item) => item.key === mainKey)?.label}</span>
                    <nav className="rail-nav">
                      {subItems.map((item) => {
                        const Icon = item.icon;
                        const active = activePage === item.key;
                        return (
                          <a
                            key={item.key}
                            href={"#" + item.key}
                            className={"rail-link" + (active ? " is-active" : "")}
                            aria-current={active ? "page" : undefined}
                          >
                            <span className="rail-link-icon"><Icon size={18} /></span>
                            <span>{item.label}</span>
                          </a>
                        );
                      })}
                    </nav>
                    <div className="rail-glow" aria-hidden="true" />
                  </aside>
                  <div className="page-body">{pageBody}</div>
                </div>
              ) : (
                pageBody
              )}
            </>
          )}
          {notice && (
            <div
              className={"notice " + (notice.error ? "error" : "")}
              role={notice.error ? "alert" : "status"}
            >
              {notice.message}
              <button
                className="icon-button"
                aria-label="Dismiss message"
                onClick={() => setNotice(undefined)}
              >
                <X size={17} />
              </button>
            </div>
          )}
        </main>
      </div>

      {preview && organizationId && (
        <Dialog title={preview.name} close={() => setPreview(undefined)}>
          <div className="preview-dialog">
            <CameraMediaPreview
              cameraId={preview.id}
              organizationId={organizationId}
              token={token}
              expireSession={expireSession}
            />
          </div>
        </Dialog>
      )}
      {modelCamera && organizationId && (
        <ModelAssignmentDialog
          camera={modelCamera}
          organizationId={organizationId}
          token={token}
          models={data?.models ?? []}
          close={() => setModelCamera(undefined)}
          onSaved={() => setNotice({ message: "Model assignment saved." })}
        />
      )}
      {detectorOpen && organizationId && (
        <DetectorSettingsDialog
          organizationId={organizationId}
          token={token}
          expireSession={expireSession}
          close={() => setDetectorOpen(false)}
          onSaved={(confidence) =>
            setNotice({ message: `Detection confidence set to ${confidence.toFixed(2)}.` })
          }
        />
      )}
      {notifications && (
        <Dialog title="Notifications" close={() => setNotifications(false)}>
          <div className="notification-list">
            {!alertCount && <p>No active notifications.</p>}
            {data?.settings.emailAlerts &&
              alerts.map((alert) => (
                <p key={alert.id}>
                  <CircleAlert size={18} />{" "}
                  <span>
                    <strong>{alert.violation}</strong>
                    <small>
                      {alert.id} · {alert.severity} severity
                    </small>
                  </span>
                </p>
              ))}
            {data?.settings.offlineAlerts &&
              data.cameras
                .filter((camera) => !camera.enabled)
                .map((camera) => (
                  <p key={camera.id}>
                    <CameraIcon size={18} />{" "}
                    <span>
                      <strong>{camera.name} is disabled</strong>
                      <small>{camera.id}</small>
                    </span>
                  </p>
                ))}
          </div>
        </Dialog>
      )}
    </div>
  );
}
