import {
  Activity,
  Bell,
  CalendarDays,
  Camera as CameraIcon,
  ChevronDown,
  CircleAlert,
  FileBarChart2,
  HardHat,
  Layers3,
  LayoutDashboard,
  LogOut,
  Menu,
  Radio,
  ScrollText,
  Moon,
  Sun,
  Settings as SettingsIcon,
  ShieldCheck,
  Users,
  X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { api, ApiError } from "./api";
import CameraMediaPreview from "./CameraMediaPreview";
import { Badge, dateLabel, DetectorSettingsDialog, Dialog, ModelAssignmentDialog } from "./components";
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

const navigation = {
  overview: { label: "Overview", title: "Safety overview", icon: LayoutDashboard },
  live: { label: "Live Monitoring", title: "Live CCTV monitoring", icon: Radio },
  cameras: { label: "Sites & Cameras", title: "Sites and cameras", icon: CameraIcon },
  incidents: { label: "PPE Incidents", title: "PPE incidents", icon: CircleAlert },
  reports: { label: "Reports", title: "Safety reports", icon: FileBarChart2 },
  models: { label: "Model Management", title: "Model management", icon: Layers3 },
  users: { label: "Users & Permissions", title: "Users and permissions", icon: Users },
  audit: { label: "Audit Log", title: "Audit log", icon: ScrollText },
  settings: { label: "Settings", title: "Settings", icon: SettingsIcon },
};

type Page = keyof typeof navigation;
const routes = Object.keys(navigation) as Page[];
const SESSION_KEY = "siteguard.token";
const EXPIRY_KEY = "siteguard.expires";
const SETTINGS_KEY = "siteguard.settings";
const THEME_KEY = "siteguard.theme";

type Theme = "light" | "dark";

function loadTheme(): Theme {
  return localStorage.getItem(THEME_KEY) === "dark" ? "dark" : "light";
}

function currentPage(): Page {
  const route = location.hash.slice(1);
  return routes.find((page) => page === route) ?? "overview";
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
  const [showMenu, setShowMenu] = useState(false);
  const [theme, setTheme] = useState<Theme>(loadTheme);
  const [notifications, setNotifications] = useState(false);
  const [notice, setNotice] = useState<{ message: string; error?: boolean }>();
  const [busy, setBusy] = useState(false);
  const [attempt, retry] = useState(0);
  const pending = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const menuToggle = useRef<HTMLButtonElement>(null);
  const menuClose = useRef<HTMLButtonElement>(null);

  const memberships = me?.memberships ?? [];
  const organizationId =
    memberships.find((item) => item.organization_id === selectedOrg)?.organization_id ??
    memberships[0]?.organization_id;
  const role: Role =
    (memberships.find((item) => item.organization_id === organizationId)?.role ?? "viewer")
      .toLowerCase() as Role;
  const isAdmin = role === "admin";
  const activePage: Page =
    !isAdmin && (page === "models" || page === "users" || page === "audit")
      ? "overview"
      : page;
  const visibleRoutes = routes.filter(
    (route) =>
      isAdmin || (route !== "models" && route !== "users" && route !== "audit"),
  );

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
      setShowMenu(false);
      requestAnimationFrame(() => heading.current?.focus());
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  useEffect(() => {
    document.title = navigation[activePage].title + " | PPE-DETECTION";
  }, [activePage]);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem(THEME_KEY, theme);
  }, [theme]);

  useEffect(() => {
    if (isAdmin || (page !== "users" && page !== "models" && page !== "audit")) return;
    setNotice({ error: true, message: "Admin access is required for this section." });
    location.hash = "overview";
  }, [page, isAdmin]);

  useEffect(() => {
    if (!showMenu) return;
    menuClose.current?.focus();
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setShowMenu(false);
        requestAnimationFrame(() => menuToggle.current?.focus());
      }
    };
    const desktop = window.matchMedia("(min-width: 961px)");
    const resize = () => {
      if (desktop.matches) setShowMenu(false);
    };
    document.addEventListener("keydown", escape);
    desktop.addEventListener("change", resize);
    return () => {
      document.removeEventListener("keydown", escape);
      desktop.removeEventListener("change", resize);
    };
  }, [showMenu]);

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

        setData({
          cameras,
          incidents,
          members: memberList,
          models,
          history: buildHistory(incidentPage.items),
          settings: loadSettings(sites[0]?.name ?? "Construction site"),
          observedAt: new Date().toISOString(),
          sites,
        });
        setLoadError("");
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
      setPage("overview");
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
    setShowMenu(false);
    location.hash = next;
  };

  if (booting) {
    return (
      <div className="boot-screen" role="status">
        <span className="boot-mark">
          <HardHat size={26} />
        </span>
        Loading PPE-DETECTION…
      </div>
    );
  }

  if (!token || !me) {
    return (
      <div className="login-shell">
        <section className="login-card">
          <div className="login-brand">
            <span className="brand-icon">
              <HardHat size={26} />
            </span>
            <span>
              <strong>
                PPE-DETECTION<span>.</span>
              </strong>
              <small>SAFETY OPERATIONS</small>
            </span>
          </div>
          <h1>Sign in to your workspace</h1>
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
      <aside id="workspace-nav" className={"sidebar " + (showMenu ? "sidebar-open" : "")}>
        <div className="brand-row">
          <a
            href="#overview"
            onClick={() => {
              if (activePage === "overview" && showMenu) setShowMenu(false);
            }}
            className="brand"
          >
            <span className="brand-icon">
              <HardHat size={24} />
            </span>
            <span>
              <strong>
                PPE-DETECTION<span>.</span>
              </strong>
              <small>SAFETY OPERATIONS</small>
            </span>
          </a>
          <button
            ref={menuClose}
            className="icon-button mobile-close"
            aria-label="Close navigation"
            onClick={() => setShowMenu(false)}
          >
            <X size={21} />
          </button>
        </div>
        <div className="site-summary">
          <span className="site-icon">
            <Activity size={17} />
          </span>
          <span>
            <strong>{data?.settings.siteName ?? "Construction site"}</strong>
            <small>{me.email}</small>
          </span>
        </div>
        {memberships.length > 1 && (
          <label className="org-switcher">
            <span>Organization</span>
            <select
              aria-label="Organization"
              value={organizationId ?? ""}
              onChange={(event) => {
                if (event.target.value === organizationId) return;
                setPreview(undefined);
                setModelCamera(undefined);
                setData(undefined);
                setSelectedOrg(event.target.value);
              }}
            >
              {memberships.map((item) => (
                <option key={item.organization_id} value={item.organization_id}>
                  {item.organization_id}
                </option>
              ))}
            </select>
          </label>
        )}
        <nav aria-label="Main navigation">
          <div className="nav-label">WORKSPACE</div>
          {visibleRoutes.map((key) => {
            const { icon: Icon, label } = navigation[key];
            return (
              <a
                key={key}
                href={"#" + key}
                onClick={() => {
                  if (activePage === key && showMenu) setShowMenu(false);
                }}
                aria-current={activePage === key ? "page" : undefined}
              >
                <Icon size={19} />
                {label}
              </a>
            );
          })}
        </nav>
        <div className="sidebar-footer">
          <ShieldCheck size={17} />
          <span className="sidebar-role">
            <Badge value={role} />
          </span>
          <button
            type="button"
            className="theme-toggle"
            onClick={() => setTheme((value) => value === "dark" ? "light" : "dark")}
            aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
            title={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
          >
            {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
          </button>
        </div>
      </aside>
      {showMenu && (
        <button
          className="scrim"
          aria-label="Dismiss navigation"
          tabIndex={-1}
          onClick={() => setShowMenu(false)}
        />
      )}
      <div className="workspace" inert={showMenu}>
        <header className="topbar">
          <div className="breadcrumb">
            <button
              ref={menuToggle}
              className="icon-button menu"
              onClick={() => setShowMenu(true)}
              aria-label="Open navigation"
              aria-expanded={showMenu}
              aria-controls="workspace-nav"
            >
              <Menu size={23} />
            </button>
            <span>Workspace</span>
            <span className="crumb-divider">/</span>
            <strong>{navigation[activePage].label}</strong>
          </div>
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
                <SettingsIcon size={17} />
              </span>
              <span className="profile-text">{me.email}</span>
              <ChevronDown size={15} />
            </button>
            <button className="icon-button" onClick={() => void logout()} aria-label="Sign out">
              <LogOut size={19} />
            </button>
          </div>
        </header>
        <main id="main-content" tabIndex={-1}>
          <div className="page-head">
            <h1 ref={heading} tabIndex={-1}>
              {navigation[activePage].title}
            </h1>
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
              {isAdmin && organizationId && token && (
                <button className="button" onClick={() => setDetectorOpen(true)} disabled={busy}>
                  Detection confidence
                </button>
              )}
            </div>
          </div>
          {loadError && (
            <div className="panel load-state" role="alert">
              <p>{loadError}</p>
              <button className="button" onClick={() => retry((value) => value + 1)}>
                Retry connection
              </button>
            </div>
          )}
          {!data && !loadError && (
            <div className="panel load-state" role="status">
              Loading site data…
            </div>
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
          {data && (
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
              {activePage === "live" && organizationId && token && (
                <LivePage
                  cameras={data.cameras}
                  organizationId={organizationId}
                  token={token}
                  expireSession={expireSession}
                />
              )}
              {activePage === "cameras" && organizationId && (
                <SitesPage
                  key={organizationId}
                  data={data}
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
              {activePage === "models" && isAdmin && organizationId && token && (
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
              {activePage === "audit" && isAdmin && organizationId && token && (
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
      {detectorOpen && organizationId && token && (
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
