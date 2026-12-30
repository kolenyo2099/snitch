import { useMemo, useState, type KeyboardEvent, type PointerEvent } from "react";
import { Link, useNavigate } from "react-router";
import { area, day, LEAST_P, percent, score } from "../format";
import { useWidth } from "../hooks";
import type { Method, Result } from "../types";
import { Fold, Segmented } from "./ui";

const DAY = 86_400_000;
const HEIGHT = 230, TOP = 16, BOTTOM = 40, LEFT = 52, RIGHT = 14;

const EARLIER = "By an earlier version of the method";

export type Measure = "area" | "score";
type Mark = Result & { ms: number; x: number; y: number | null };

/** What came of one image, in a line. How much of it could be seen stands beside it wherever
 *  this is shown. */
export function outcome(r: Result): string {
  if (r.status === "failed") return "Could not be read";
  if (r.status === "skipped")
    return r.reason === "not_judged" ? "Not judged, there was nothing to compare it with"
      : r.reason === "misplaced" ? "Left out, it does not show this site"
      : "Not scored, too much was hidden";
  if (r.alerts.length > 1) return `${r.alerts.length} alerts`;
  if (r.alerts.length) return "1 alert";
  // Only a look back has new ground without an alert. Whether it would have been reported is
  // for the images after it to say.
  return r.reason_text ?? (r.new_area ? `${area(r.new_area)} changed for the first time`
    : "Nothing new");
}

/** Which part of the time line is on show, and the buttons to choose it. Charts that share one
 *  have the same axis, so that they can be read together. */
export function usePeriod(items: Result[]) {
  const [chosen, setChosen] = useState<string>();
  const [first, last] = useMemo(() => items.reduce(([a, b], i) => {
    const t = Date.parse(i.t);
    return [Math.min(a, t), Math.max(b, t)];
  }, [Infinity, -Infinity]), [items]);
  const days = (last - first) / DAY, period = chosen ?? (days > 500 ? "365" : "all");
  return {
    since: period === "all" ? first : Math.max(first, last - Number(period) * DAY), until: last,
    buttons: days > 120 && (
      <Segmented label="Period" value={period} onChange={setChosen} options={[
        { value: "92", label: "3 months" },
        ...(days > 400 ? [{ value: "365", label: "1 year" }] : []),
        { value: "all", label: "All" }]} />),
  };
}

/** Every image a method looked at, on a time line: how much of the site differed from normal,
 *  or how strongly. Images that showed nothing usable are marked too, because a gap would
 *  look like a quiet time. */
export function Chart({ method, items, measure, since, until, tried, table }: {
  method: Method; items: Result[]; measure: Measure; since: number; until: number;
  /** Instead of the alerts: the images that other settings were tried on, and those of them
   *  that would have been reported. */
  tried?: { images: string[]; told: string[] };
  table?: boolean;
}) {
  const [box, width] = useWidth<HTMLDivElement>();
  const [at, setAt] = useState<number>();
  const go = useNavigate();

  const plot = useMemo(() => layout(items, method, measure, since, until, width),
                       [items, method, measure, since, until, width]);
  const marks = plot.marks;
  const shown = at === undefined ? undefined : marks[Math.min(at, marks.length - 1)];

  const nearest = (e: PointerEvent<HTMLElement>) => {
    const x = e.clientX - e.currentTarget.getBoundingClientRect().left;
    let best = 0;
    marks.forEach((m, i) => { if (Math.abs(m.x - x) < Math.abs(marks[best].x - x)) best = i; });
    setAt(marks.length ? best : undefined);
  };
  const key = (e: KeyboardEvent) => {
    const last = marks.length - 1, from = at ?? last + 1;
    const to = { ArrowLeft: Math.max(0, from - 1), ArrowRight: Math.min(last, from + 1),
                 Home: 0, End: last }[e.key];
    if (to !== undefined) { e.preventDefault(); setAt(to); }
    else if (e.key === "Enter" && shown) go(`/runs/${shown.run}`);
    else if (e.key === "Escape") setAt(undefined);
  };
  if (!items.length) return null;
  const base = HEIGHT - BOTTOM;
  return (
    <div className="chart">
      <p className="legend">
        <span><i className="key" />{measure === "area" ? "Ground that differs from normal"
          : "The strongest change on the image"}</span>
        <span><i className="key hit" />{tried ? "Would have been reported"
          : "An alert was raised"}</span>
        <span><i className="key off" />Could not be used</span>
        {marks.some((m) => m.older)
          && <span><i className="key older" />{EARLIER}, not to be compared</span>}
      </p>
      <div ref={box} className="plot" tabIndex={0} role="group" onKeyDown={key}
           aria-label={`${method.name}: ${marks.length} images on a time line. The arrow keys `
             + "step through them, Enter opens one."}
           onPointerMove={nearest} onPointerDown={nearest}
           onPointerLeave={(e) => { if (e.pointerType === "mouse") setAt(undefined); }}
           onBlur={() => setAt(undefined)}
           onClick={() => shown && go(`/runs/${shown.run}`)}>
        {width > 0 && (
          <svg width={width} height={HEIGHT} aria-hidden="true">
            {plot.yTicks.map((t) => (
              <g key={t.text}>
                <line className="grid" x1={LEFT} x2={width - RIGHT} y1={t.y} y2={t.y} />
                <text className="tick" x={LEFT - 8} y={t.y + 4} textAnchor="end">{t.text}</text>
              </g>))}
            {plot.xTicks.map((t) => (
              <text key={t.x} className="tick" x={t.x} y={HEIGHT - 6} textAnchor="middle">
                {t.text}</text>))}
            <line className="axis" x1={LEFT} x2={width - RIGHT} y1={base} y2={base} />
            {shown && <line className="cross" x1={shown.x} x2={shown.x} y1={TOP} y2={base} />}
            {measure === "score" && <>
              <path className="line older" d={plot.earlier} />
              <path className="line" d={plot.line} />
            </>}
            {marks.map((m, i) => {
              const on = i === at ? " on" : "";
              const hit = ((tried ? tried.told.includes(m.t) : m.alerts.length) ? " hit" : "")
                + (m.older ? " older" : "");
              if (m.y === null)
                return <line key={m.run} className={`off${on}`} x1={m.x} x2={m.x}
                             y1={base + 5} y2={base + 13} />;
              if (measure === "score")
                return hit.includes("hit") || on || marks.length < width / 12
                  ? <circle key={m.run} className={`dot${hit}${on}`} cx={m.x} cy={m.y}
                            r={hit.includes("hit") ? 4.5 : 4} /> : null;
              // An image that showed nothing is not the same as no image: it gets a stub.
              const h = Math.max(base - m.y, 2), w = plot.bar;
              return <path key={m.run} className={`column${hit}${on}`}
                           d={column(m.x - w / 2, base - h, w, h)} />;
            })}
            {measure === "score" && plot.limit !== null && <>
              <line className="limit" x1={LEFT} x2={width - RIGHT} y1={plot.limit}
                    y2={plot.limit} />
              <text className="limit-text" {...plot.named}>{plot.name}</text>
            </>}
          </svg>
        )}
        {shown && <Tip m={shown} method={method} width={width} said={!tried || shown.status !== "ok"
          ? outcome(shown) : tried.told.includes(shown.t) ? "Would have been reported"
          : tried.images.includes(shown.t) ? "Nothing to report" : "Not tried"} />}
      </div>
      {width > 0 && !marks.length && <p className="dim">No image in this period.</p>}
      {table && marks.length > 0 && (
        <Fold title="The same as a table">{() => <Numbers marks={marks} method={method} />}</Fold>)}
    </div>
  );
}

/** What the chart draws, to look up and to copy. */
function Numbers({ marks, method }: { marks: Mark[]; method: Method }) {
  return (
    <div className="scroll">
      <table>
        <thead><tr><th>Image</th><th className="num">Visible</th><th className="num">Changed</th>
          <th className="num">Strength</th><th>Result</th></tr></thead>
        <tbody>{[...marks].reverse().map((m) => (
          <tr key={m.run} className={m.status === "ok" ? "news" : ""}>
            <td><Link to={`/runs/${m.run}`}>{day(m.t)}</Link></td>
            <td className="num">{m.visible === null ? "–" : percent(m.visible)}</td>
            <td className="num">{m.status === "ok" ? area(m.area) : "–"}</td>
            <td className="num">{m.status === "ok" ? score(m.score, method.polarity) : "–"}</td>
            <td>{outcome(m)}{m.older && <span className="dim">. {EARLIER}</span>}</td>
          </tr>))}</tbody>
      </table>
    </div>
  );
}

function Tip({ m, method, width, said }: {
  m: Mark; method: Method; width: number; said: string;
}) {
  const left = m.x > width / 2;
  return (
    <div className="tip-box" aria-live="polite" style={{ top: 8,
      ...(left ? { right: width - m.x + 12 } : { left: m.x + 12 }) }}>
      <strong>{day(m.t)}</strong>
      {m.status === "ok" && <span>{area(m.area)} differ from normal</span>}
      {m.status === "ok" && m.score !== null
        && <span>Strength {score(m.score, method.polarity)}</span>}
      <span>{said}</span>
      {m.visible !== null && <span className="dim">{percent(m.visible)} of the site visible</span>}
      {m.kind === "backtest" && <span className="dim">From looking back: nobody was told</span>}
      {m.older && <span className="dim">{EARLIER}</span>}
    </div>
  );
}

/** A column with rounded upper corners, standing on the axis. */
function column(x: number, y: number, w: number, h: number): string {
  const r = Math.min(w / 2, h, 3);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}`
    + `Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

function layout(items: Result[], method: Method, measure: Measure, since: number,
                until: number, width: number) {
  const some = items.filter((r) => Date.parse(r.t) >= since && Date.parse(r.t) <= until);
  const name = `Threshold ${score(method.threshold, method.polarity)}`;
  const none = { marks: [] as Mark[], yTicks: [], xTicks: [], line: "", earlier: "", limit: null,
                 bar: 4, name, named: {} };
  if (!some.length || !width) return none;
  const t0 = since, t1 = Math.max(until, since + 20 * DAY);
  const inner = width - LEFT - RIGHT, pad = 12;
  const x = (ms: number) => LEFT + pad + ((ms - t0) / (t1 - t0)) * (inner - 2 * pad);

  const lower = method.polarity === "lower_is_more_change";
  const value = (r: Result): number | null => r.status !== "ok" ? null
    : measure === "area" ? r.area ?? 0
    : r.score === null ? null
    : lower ? -Math.log10(Math.max(r.score, LEAST_P)) : r.score;
  const limit = method.threshold === null ? null
    : lower ? -Math.log10(method.threshold) : method.threshold;
  const values = some.map(value).filter((v): v is number => v !== null);
  const highest = Math.max(0, ...values, measure === "score" && limit ? limit * 1.3 : 0);
  const lowest = measure === "score" && !lower ? Math.min(0, ...values) : 0;
  const steps = measure === "area" ? areaTicks(highest)
    : lower ? chanceTicks(highest) : plainTicks(lowest, highest);
  const top = Math.max(highest, steps.at(-1)!.v), bottom = Math.min(lowest, steps[0].v);
  const y = (v: number) =>
    HEIGHT - BOTTOM - ((v - bottom) / (top - bottom || 1)) * (HEIGHT - TOP - BOTTOM);

  const marks = some.map((r) => {
    const v = value(r), ms = Date.parse(r.t);
    return { ...r, ms, x: x(ms), y: v === null ? null : y(v) };
  });
  const scored = marks.filter((m) => m.y !== null);
  const gaps = scored.slice(1).map((m, i) => m.x - scored[i].x).sort((a, b) => a - b);
  const line = (them: Mark[]) =>
    them.map((m, i) => `${i ? "L" : "M"}${m.x.toFixed(1)},${m.y!.toFixed(1)}`).join("");
  return {
    marks,
    line: line(scored.filter((m) => !m.older)), earlier: line(scored.filter((m) => m.older)),
    limit: limit === null ? null : y(limit),
    name, named: limit === null ? {} : freePlace(y(limit), scored, name.length * 6.6, width),
    bar: Math.min(14, Math.max(3, (gaps[0] ?? 24) - 2)),
    yTicks: steps.map((s) => ({ y: y(s.v), text: s.text })),
    xTicks: dateTicks(t0, t1, inner).map((d) => ({ x: x(d.ms), text: d.text })),
  };
}

/** Where the name of the threshold covers no data: at the right end if it can, or else at the
 *  first free place along the line, above it or below. */
function freePlace(limit: number, line: Mark[], text: number, width: number) {
  const right = width - RIGHT - text;
  const covers = (x: number, top: number) => line.some((a, i) => {
    const b = line[i + 1] ?? a, x0 = x - 6, x1 = x + text + 6;
    if (b.x < x0 || a.x > x1) return false;
    const at = (v: number) => b.x === a.x ? a.y!
      : a.y! + ((b.y! - a.y!) * (Math.min(Math.max(v, a.x), b.x) - a.x)) / (b.x - a.x);
    const [low, high] = [at(x0), at(x1)].sort((p, q) => p - q);
    return high > top - 5 && low < top + 19;
  });
  for (let x = right; x >= LEFT + 4; x -= 20) {
    if (!covers(x, limit - 18)) return { x, y: limit - 6 };
    if (limit + 20 < HEIGHT - BOTTOM && !covers(x, limit + 3)) return { x, y: limit + 16 };
  }
  return { x: right, y: limit - 6 };
}

function nice(span: number, about: number): number {
  const raw = span / about, size = 10 ** Math.floor(Math.log10(raw));
  return size * ([1, 2, 5, 10].find((m) => m * size >= raw) ?? 10);
}

function plainTicks(low: number, high: number) {
  const step = nice(high - low || 1, 4), out = [];
  for (let i = Math.floor(low / step); i * step < high + step; i++)
    out.push({ v: i * step, text: score(i * step).replace(/\.0+$|(\.\d*?)0+$/, "$1") });
  return out;
}

function areaTicks(high: number) {
  const unit = high < 10_000 ? 1 : 10_000, step = nice((high || 10_000) / unit, 4), out = [];
  for (let v = 0; v < high / unit + step; v += step)
    out.push({ v: v * unit,
               text: `${v.toLocaleString("en-GB", { maximumFractionDigits: 2 })}${
                 v === 0 ? "" : unit === 1 ? " m²" : " ha"}` });
  return out;
}

function chanceTicks(high: number) {
  const step = high <= 5 ? 1 : 3, out = [];
  for (let e = 0; e < high + step; e += step)
    out.push({ v: e, text: score(10 ** -e, "lower_is_more_change") });
  return out;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov",
                "Dec"];

/** Dates people think in: weeks, the first of a month, years. */
function dateTicks(t0: number, t1: number, width: number) {
  const days = (t1 - t0) / DAY, room = Math.max(2, width / 66);
  const out: { ms: number; text: string }[] = [];
  if (days / 14 <= room && days < 75) {
    const step = days / 7 <= room ? 7 : 14;
    for (let ms = t0; ms <= t1; ms += step * DAY) out.push({ ms, text: day(iso(ms), false) });
    return out;
  }
  const step = [1, 2, 3, 6, 12, 24, 60].find((m) => days / (30.4 * m) <= room) ?? 120;
  const d = new Date(t0);
  let month = d.getUTCFullYear() * 12 + d.getUTCMonth() + 1;
  month = Math.ceil(month / step) * step;
  for (; ; month += step) {
    const ms = Date.UTC(Math.floor(month / 12), month % 12, 1);
    if (ms > t1) break;
    const year = Math.floor(month / 12), name = MONTHS[month % 12];
    out.push({ ms, text: step >= 12 ? String(year)
      : out.length === 0 || month % 12 === 0 ? `${name} ${year}` : name });
  }
  return out;
}

const iso = (ms: number) => new Date(ms).toISOString();

/** The latest images in a few pixels: taller is more ground, orange is an alert. */
export function Spark({ items, label }: {
  items: { t: string; alert: boolean; area: number }[]; label: string;
}) {
  const w = 4, gap = 2, h = 26;
  if (items.length < 2) return null;
  const most = Math.max(...items.map((i) => i.area)) || 1;
  return (
    <svg className="spark" width={items.length * (w + gap)} height={h} role="img"
         aria-label={label}>
      {items.map((i, n) => {
        // Drawn by the square root, or one large change would flatten all the others.
        const tall = Math.max(1.5, Math.sqrt(i.area / most) * h);
        return <rect key={n} className={i.alert ? "hit" : ""} x={n * (w + gap)} y={h - tall}
                     width={w} height={tall} rx={1} />;
      })}
    </svg>
  );
}
