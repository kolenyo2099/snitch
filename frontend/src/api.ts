import type {
  AlertDetail, AreaPreview, Channel, Health, Method, Overview, Page, Problem, Recipe,
  Rehearsal, Result,
  RunDetail, SatelliteImage, Settings, Shape, SiteDetail, SiteEvent, Supply, Values, Verdict,
} from "./types";

const BASE = "/api/v1";

export class ApiError extends Error {
  /** A status of 0 means that Snitch did not answer. ``told`` is set when the page for signing
   *  in says it already. */
  constructor(message: string, readonly status: number, readonly told = false) { super(message); }
}

/** Told when the server wants a password (401) or has none to ask for (403). */
type Refused = (status: 401 | 403, why: string) => void;
let refused: Refused = () => {};
export const onRefused = (tell: Refused) => { refused = tell; };
/** How often somebody has signed in on this page. */
let entries = 0;

/** Whether the server answers. Every request finds out something about that, and a page that
 *  has been open for hours must not go on saying that all is well. */
let there = true, heardAt = Date.now();
const watchers = new Set<() => void>();
function heard(answer: boolean) {
  if (answer) heardAt = Date.now();
  if (answer !== there) { there = answer; watchers.forEach((tell) => tell()); }
}
export const server = {
  watch: (tell: () => void) => { watchers.add(tell); return () => { watchers.delete(tell); }; },
  there: () => there,
  heardAt: () => new Date(heardAt).toISOString(),
};
const gone = () => { heard(false); return new ApiError("Snitch is not answering.", 0); };

/** Nothing here takes this long, not even asking all the archives. */
const PATIENCE_MS = 90_000;

async function request<T>(method: string, path: string, body?: unknown,
                          signal?: AbortSignal): Promise<T> {
  let r: Response, answer;
  const before = entries;
  const limit = new AbortController(), stop = () => limit.abort();
  const timer = window.setTimeout(stop, PATIENCE_MS);
  signal?.addEventListener("abort", stop);
  try {
    r = await fetch(BASE + path, {
      method, signal: limit.signal,
      headers: body === undefined ? undefined : { "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    // Snitch speaks JSON, even about its own faults. Anything else comes from something in front of
    // it that answers in its place: a proxy, a page about maintenance, another program.
    if (r.status !== 204) answer = await r.json();
  } catch (e) {
    if (signal?.aborted) throw e;
    throw gone();
  } finally {
    window.clearTimeout(timer);
    signal?.removeEventListener("abort", stop);
  }
  const why = r.ok ? "" : message(answer?.detail);
  if (!r.ok && !why) throw gone();
  heard(true);
  if (r.ok) return answer;
  const shut = (r.status === 401 || r.status === 403) && !path.startsWith("/auth/");
  // Not if this request was sent before somebody signed in.
  if (shut && before === entries) refused(r.status as 401 | 403, why);
  throw new ApiError(why, r.status, shut);
}

/** FastAPI reports a malformed request as a list of places and complaints. */
function message(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail))
    return detail.map((d) => `${(d.loc || []).slice(1).join(" ")}: ${d.msg}`).join(". ");
  return "";
}

const get = <T>(path: string, signal?: AbortSignal) => request<T>("GET", path, undefined, signal);
const post = <T>(path: string, body?: unknown, signal?: AbortSignal) =>
  request<T>("POST", path, body, signal);
const patch = <T>(path: string, body: unknown) => request<T>("PATCH", path, body);
const del = (path: string) => request<void>("DELETE", path);

export function query(values: Record<string, string | number | boolean | null | undefined>) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(values))
    if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
  const text = q.toString();
  return text ? `?${text}` : "";
}

export type EventFilter = {
  site?: string; method?: string; review?: string; state?: string; severity?: string;
  since?: string; until?: string; geometry?: boolean; limit?: number; cursor?: string | null;
  sort?: string;
};
export type MethodChange = {
  params?: Values; source?: "calibrated" | "manual"; rescore?: boolean; on?: boolean;
};
export type NewSite = {
  name: string; aoi_geojson: Shape; methods: { recipe_id: string; params: Values }[];
  schedule_cron?: string; s1_relative_orbit?: number; s1_pass_direction?: string;
  start: boolean;
};

const site = (uuid: string) => `/projects/${uuid}`;
const method = (uuid: string, id: number) => `${site(uuid)}/methodologies/${id}`;

export const api = {
  session: () => get<{ in: boolean; password_set: boolean; local: boolean; why: string | null }>(
    "/auth/status"),
  login: async (password: string) => {
    await post<void>("/auth/login", { password });
    entries++;
  },
  logout: () => post<void>("/auth/logout"),

  overview: () => get<Overview>("/overview"),
  events: (f: EventFilter) => get<Page<SiteEvent> & { total: number }>(`/events${query(f)}`),
  decide: (alerts: string[], user_status: Verdict) =>
    post<{ updated: number; outdated: string[] }>("/alerts/triage", { uuids: alerts, user_status }),
  alert: (uuid: string) => get<AlertDetail>(`/alerts/${uuid}`),
  annotate: (uuid: string, body: { user_status?: Verdict; user_note?: string }) =>
    patch<AlertDetail>(`/alerts/${uuid}`, body),
  findPhotographs: (uuid: string) => post<AlertDetail>(`/alerts/${uuid}/photographs`),
  run: (uuid: string) => get<RunDetail>(`/runs/${uuid}`),
  /** Where the ground differed from normal on one image. */
  changed: (uuid: string) =>
    get<{ run: string; geometry: Shape | null }>(`/runs/${uuid}/changed`),

  preview: (aoi_geojson: unknown, signal?: AbortSignal) =>
    post<AreaPreview>("/aoi/preview", { aoi_geojson }, signal),
  supply: (aoi_geojson: Shape, signal?: AbortSignal) =>
    post<Supply>("/aoi/supply", { aoi_geojson }, signal),

  site: (uuid: string) => get<SiteDetail>(site(uuid)),
  createSite: (body: NewSite) => post<SiteDetail>("/projects", body),
  changeSite: (uuid: string, body: Values) => patch<SiteDetail>(site(uuid), body),
  deleteSite: (uuid: string) => del(site(uuid)),
  start: (uuid: string) => post<SiteDetail>(`${site(uuid)}/activate`),
  pause: (uuid: string) => post<SiteDetail>(`${site(uuid)}/pause`),
  checkNow: (uuid: string) => post<{ job_id: number }>(`${site(uuid)}/run-now`),
  history: (uuid: string, id: number) =>
    get<{ items: Result[] }>(`${site(uuid)}/history${query({ methodology: id })}`),
  images: (uuid: string, show: string, limit: number, cursor?: string | null) =>
    get<Page<SatelliteImage>>(`${site(uuid)}/images${query({ show, limit, cursor })}`),

  addMethod: (uuid: string, body: { recipe_id: string; params: Values;
                                    s1_relative_orbit?: number; s1_pass_direction?: string }) =>
    post<Method>(`${site(uuid)}/methodologies`, body),
  changeMethod: (uuid: string, id: number, body: MethodChange) =>
    patch<Method & { job_id: number | null; relearning: boolean }>(method(uuid, id), body),
  rehearse: (uuid: string, id: number, params: Values) =>
    post<Rehearsal>(`${method(uuid, id)}/rehearse`, { params }),
  removeMethod: (uuid: string, id: number) => del(method(uuid, id)),
  relearn: (uuid: string, id: number) => post<void>(`${method(uuid, id)}/relearn`),
  /** ``undefined`` years: since the start of the fighting. */
  lookBack: (uuid: string, id: number, years?: number) =>
    post<{ job_id: number; warning: string | null }>(
      `${site(uuid)}/backtest${query({ years, methodology: id })}`),
  lookedBack: (uuid: string, id: number) =>
    get<{ job: { status: string; last_error: string | null } | null; runs: Result[];
          n_runs: number }>(`${site(uuid)}/backtest${query({ methodology: id })}`),

  problems: (uuid?: string) =>
    get<{ items: Problem[] }>(`/diagnostics/summary${query({ project: uuid })}`),
  dismiss: (ids: number[]) => post<void>("/diagnostics/acknowledge", { ids }),

  recipes: () => get<Recipe[]>("/recipes"),
  health: (askSources = false) => get<Health>(`/health${query({ check_adapters: askSources })}`),
  settings: () => get<{ path: string; keys: Settings }>("/config"),
  saveSettings: (values: Values) =>
    request<{ applied: string[]; rejected: Record<string, string>; waiting: string[] }>(
      "PUT", "/config", { values }),
  channels: () => get<{ items: Channel[] }>("/notifications"),
  testChannel: (id: string) =>
    post<{ ok: boolean; error: string | null }>(`/notifications/${id}/test`),
  cleanUp: (dry: boolean) =>
    post<{ count: number; bytes: number }>(`/maintenance/gc${query({ dry_run: dry })}`),
  maskPicture: (id: number) =>
    get<{ url: string; coordinates: [number, number][] }>(`/artifacts/${id}/overlay`),
};

/** A stored picture or file. */
export const file = (id: number) => `${BASE}/artifacts/${id}/raw`;
export const download = {
  site: (uuid: string) => `${BASE}/projects/${uuid}/export`,
  alert: (uuid: string) => `${BASE}/alerts/${uuid}/export`,
  run: (uuid: string) => `${BASE}/runs/${uuid}/export`,
};
