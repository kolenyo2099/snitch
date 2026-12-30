import type { Level, Now, Polarity, Severity, Verdict } from "./types";

// --- time --------------------------------------------------------------------
// Images carry the day they were taken, in UTC, as the satellite's own catalogue does.
// Everything Snitch did itself is told in the reader's time.

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov",
                "Dec"];

/** Its parts stay together at the end of a line. */
export function day(iso: string | null | undefined, withYear = true): string {
  if (!iso) return "–";
  const d = new Date(iso);
  if (Number.isNaN(+d)) return "–";
  return [d.getUTCDate(), MONTHS[d.getUTCMonth()], ...(withYear ? [d.getUTCFullYear()] : [])]
    .join("\u00a0");
}

/** Text from the server, with the dates in it written like all others. */
export const dates = (text: string | null | undefined) =>
  (text ?? "").replace(/\b\d{4}-\d\d-\d\d\b/g, (d) => day(d));

/** Local date and time of something that happened on this installation. */
export function moment(iso: string | null | undefined): string {
  if (!iso) return "–";
  const d = new Date(iso);
  const time = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  return `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}, ${time}`;
}

const MINUTE = 60_000, HOUR = 60 * MINUTE, DAY = 24 * HOUR;

function span(ms: number): string {
  if (ms < 90 * MINUTE) return plural(Math.max(1, Math.round(ms / MINUTE)), "minute");
  if (ms < 36 * HOUR) return plural(Math.round(ms / HOUR), "hour");
  if (ms < 60 * DAY) return plural(Math.round(ms / DAY), "day");
  if (ms < 700 * DAY) return plural(Math.round(ms / DAY / 30.4), "month");
  return plural(Math.round(ms / DAY / 365), "year");
}

/** "3 hours ago". The clock here may be behind the server's: what has happened has happened. */
export function ago(iso: string | null | undefined): string {
  if (!iso) return "never";
  const ms = Date.now() - Date.parse(iso);
  return ms < MINUTE ? "just now" : `${span(ms)} ago`;
}

/** "in 20 minutes", about something that is still to come. */
export function ahead(iso: string): string {
  const ms = Date.parse(iso) - Date.now();
  return ms < MINUTE ? "any moment now" : `in ${span(ms)}`;
}

/** How long ago an image was taken, in whole days: the hour of the overpass says nothing. */
export function daysAgo(iso: string): string {
  const n = Math.floor(Date.now() / DAY) - Math.floor(Date.parse(iso) / DAY);
  return n <= 0 ? "today" : n === 1 ? "yesterday" : `${span(n * DAY)} ago`;
}

// --- numbers -------------------------------------------------------------------

const grouped = (n: number, digits = 0) => n.toLocaleString("en-GB", {
  minimumFractionDigits: digits, maximumFractionDigits: digits });

export const plural = (n: number, one: string, many = `${one}s`) =>
  `${grouped(n)} ${n === 1 ? one : many}`;

/** Keeps a number and its unit on one line. */
export const tight = (text: string) => text.replace(/(\d) (?=m²|ha\b|hectares?\b)/g, "$1\u00a0");

/** Ground that changed. Hectares where they read naturally, square metres below one. */
export function area(m2: number | null | undefined): string {
  if (m2 == null) return "–";
  if (m2 < 10_000) return `${grouped(m2)}\u00a0m²`;
  const ha = m2 / 10_000;
  return `${grouped(ha, ha < 100 ? 1 : 0)}\u00a0ha`;
}

/** The size of a site. */
export function km2(v: number): string {
  return `${grouped(v, v < 1 ? 2 : v < 100 ? 1 : 0)}\u00a0km²`;
}

/** Rounded down, as in ``explain.percent``: 69.7% must not read as the 70% it falls short of,
 *  and 100% means all of it. */
export const percent = (share: number) =>
  share > 0 && share < 0.01 ? "under 1%" : `${Math.floor(share * 100 + 1e-9)}%`;

const SUPER = "⁰¹²³⁴⁵⁶⁷⁸⁹";
const power = (n: number) =>
  `10${n < 0 ? "⁻" : ""}${[...String(Math.abs(n))].map((c) => SUPER[+c]).join("")}`;

/** Probabilities below this are only told apart by how the computer rounds. */
export const LEAST_P = 1e-12;

/** A score in the units of its method. A probability of one in a million must not turn
 *  into "0.00". */
export function score(v: number | null | undefined, polarity?: Polarity | null): string {
  if (v == null || !Number.isFinite(v)) return "–";
  if (polarity === "lower_is_more_change") {
    if (v >= 0.001) return String(+v.toPrecision(2));
    if (v < LEAST_P) return "under 10⁻¹²";
    const e = Math.floor(Math.log10(v));
    const m = Math.round(v / 10 ** e);
    return m === 1 ? power(e) : m === 10 ? power(e + 1) : `${m} × ${power(e)}`;
  }
  const size = Math.abs(v);
  return grouped(v, size >= 100 ? 0 : size >= 10 ? 1 : 2);
}

export function bytes(n: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1000 && i < units.length - 1) { n /= 1000; i++; }
  return `${n >= 100 || i === 0 ? Math.round(n) : n.toFixed(1)} ${units[i]}`;
}

export const coordinates = (p: { lon: number; lat: number }) =>
  `${p.lat.toFixed(5)}, ${p.lon.toFixed(5)}`;

// --- words ---------------------------------------------------------------------

export const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

export const SEVERITY: Record<Severity, string> = {
  high: "High severity", medium: "Medium severity", low: "Low severity",
};

export const VERDICT: Record<Verdict, string> = {
  new: "Not reviewed", true: "Real change", false: "False alarm", unclear: "Not sure yet",
  acknowledged: "Seen",
};

/** Not started, or paused: what has not been learned yet is not being learned either. */
export const resting = (s: { state: { level: Level } }) =>
  s.state.level === "setup" || s.state.level === "paused";

const NOW: Record<Now, string> = {
  seen: "still there", faint: "fading", hidden: "not in view", gone: "no longer visible",
  unjudged: "not judged any more",
};

/** The life of an event in a line: since when, and what the latest image that could tell
 *  shows. */
export function story(e: { opened_at: string; now: Now; now_at: string; last_seen_at: string }) {
  if (day(e.opened_at) === day(e.now_at)) return `First alert on ${day(e.opened_at)}`;
  const from = day(e.opened_at) === day(e.last_seen_at) ? `Seen on ${day(e.opened_at)} only`
    : e.now === "gone" ? `Seen from ${day(e.opened_at)} to ${day(e.last_seen_at)}`
    : `First alert on ${day(e.opened_at)}`;
  return `${from}, ${NOW[e.now]} on ${day(e.now_at)}`;
}

export const CHANNEL: Record<string, string> = {
  ntfy: "Phone", desktop: "Desktop", webhook: "Webhook", email: "Email", slack: "Slack",
  matrix: "Matrix",
};

/** When and where a result was calculated. An earlier version left some of them to Google. */
export const workedOut = (r: { started_at?: string | null; finished_at: string | null;
                               compute_backend: string }) =>
  `${moment(r.finished_at ?? r.started_at)}, ${r.compute_backend === "local"
    ? "on this installation" : "by Google Earth Engine"}`;

export function satellite(platform: string | null | undefined): string {
  if (!platform) return "Satellite";
  return capital(platform.toLowerCase()).replace(/(\d)([a-d])$/, (_, n, l) => n + l.toUpperCase());
}

// --- schedules -------------------------------------------------------------------

const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

/** A cron line in words, or as it stands if it is an unusual one. */
export function schedule(cron: string | null | undefined): string {
  const [min, hour, dom, month, dow] = (cron || "").trim().split(/\s+/);
  if (!dow || month !== "*") return cron || "–";
  const at = /^\d+$/.test(min) && /^\d+$/.test(hour)
    ? ` at ${hour.padStart(2, "0")}:${min.padStart(2, "0")} UTC` : null;
  const hours = hour.match(/^\*\/(\d+)$/);
  if (hours && dom === "*" && dow === "*") return `Every ${hours[1]} hours`;
  const days = dom.match(/^\*\/(\d+)$/);
  if (at && days && dow === "*") return `Every ${days[1]} days${at}`;
  if (at && dom === "*" && dow === "*") return `Every day${at}`;
  if (at && dom === "*" && /^[0-7]$/.test(dow)) return `Every ${WEEKDAYS[+dow % 7]}${at}`;
  return cron!;
}
