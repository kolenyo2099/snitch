import { useCallback, useContext, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { api } from "../api";
import { capital, SEVERITY, story, tight, VERDICT } from "../format";
import { Waiting } from "../hooks";
import type { SiteEvent, Verdict } from "../types";
import { ChipPicture, chipLabel } from "./Pictures";
import { Icon, Notice, Tag, type IconName } from "./ui";

type Given = { verdict: Verdict; alert: string };

/** Verdicts given on this page. They show at once, and are taken back if they could not be
 *  stored. News about an event (another alert) puts it up for review again. If there is some that
 *  this page does not show yet, the server says so, and ``refresh`` gets it. */
export function useVerdicts(refresh: () => void) {
  const [given, setGiven] = useState<Record<number, Given>>({});
  const [error, setError] = useState<string>();
  const { recount } = useContext(Waiting);
  const now = useRef(given); now.current = given;
  const decide = useCallback(async (events: SiteEvent[], verdict: Verdict) => {
    const before = now.current;
    setGiven({ ...before, ...Object.fromEntries(
      events.map((e) => [e.id, { verdict, alert: e.alert }])) });
    setError(undefined);
    const takeBack = (which: SiteEvent[], why: string) => {
      setGiven((later) => {
        const back = { ...later };
        for (const { id } of which)
          if (before[id]) back[id] = before[id]; else delete back[id];
        return back;
      });
      setError(why);
    };
    try {
      const { outdated } = await api.decide(events.map((e) => e.alert), verdict);
      recount();
      if (!outdated.length) return;
      takeBack(events.filter((e) => outdated.includes(e.alert)), events.length === 1
        ? "There is news about this event that you had not seen yet, so your verdict was not saved. "
          + "Please look again."
        : `There is news about ${outdated.length} of these events that you had not seen yet, so your `
          + "verdict does not count for them. Please look again.");
      refresh();
    } catch (e) {
      takeBack(events, `Your verdict was not saved. ${(e as Error).message}`);
    }
  }, [recount, refresh]);
  const verdict = useCallback((e: SiteEvent): Verdict =>
    given[e.id]?.alert === e.alert ? given[e.id].verdict : e.user_status, [given]);
  return { decide, verdict, error, clear: () => setError(undefined) };
}

/** Why a verdict does not count. It stays in view, because the list can be long. */
export const NotSaved = ({ error, onClose }: { error?: string; onClose: () => void }) =>
  error ? (
    <div className="savebar">
      <Notice tone="bad" action={
        <button type="button" className="btn quiet icon-only" aria-label="Close" onClick={onClose}>
          <Icon name="cross" /></button>}><p>{error}</p></Notice>
    </div>) : null;

/** Many people click twice where once is enough. By then the list has moved, and the second click
 *  would land on another event, or take the verdict back. */
function once(act: () => void) {
  const stop = (e: Event) => { e.preventDefault(); e.stopPropagation(); };
  window.addEventListener("click", stop, true);
  window.setTimeout(() => window.removeEventListener("click", stop, true), 500);
  act();
}

const CHOICES: [Verdict, IconName][] = [
  ["true", "check"], ["false", "cross"], ["unclear", "question"]];

/** The three verdicts. Pressing the chosen one again takes it back. */
export function Verdicts({ value, onChange, what }: {
  value: Verdict; onChange: (v: Verdict) => void; what: string;
}) {
  return (
    <div className="verdicts" role="group" aria-label={`Your verdict on ${what}`}>
      {CHOICES.map(([v, icon]) => (
        <button type="button" key={v} className={`btn verdict ${v}`} aria-pressed={value === v}
                onClick={() => once(() => onChange(value === v ? "new" : v))}>
          <Icon name={icon} size={16} />{VERDICT[v]}
        </button>
      ))}
    </div>
  );
}

export const eventName = (e: SiteEvent) => `${e.method.name}: ${tight(e.headline)}`;
export const place = (e: SiteEvent, withSite = true) =>
  [withSite && e.site.name, e.part && (withSite ? e.part : capital(e.part))]
    .filter(Boolean).join(", ");

/** Said only of what is not certain yet. */
export const Doubt = ({ e }: { e: SiteEvent }) => e.certainty.label === "confirmed" ? null
  : <Tag title={e.certainty.text}>{capital(e.certainty.label)}</Tag>;

export function Tags({ e }: { e: SiteEvent }) {
  return (
    <div className="tags">
      <Tag tone={e.severity === "high" ? "bad" : e.severity === "medium" ? "warn" : "quiet"}
           title={e.severity_basis ?? undefined}>{SEVERITY[e.severity]}</Tag>
      <Doubt e={e} />
      {e.state === "closed" && <Tag>Ended</Tag>}
      {e.caveats.slice(0, 2).map((c) => <Tag key={c.code} title={c.text}>{c.label}</Tag>)}
    </div>
  );
}

/** One event in a list: what changed, where, how sure that is, and a verdict to give. */
export function EventItem({ e, verdict, onDecide, withSite = true, picked, onPick, slim }: {
  e: SiteEvent; verdict: Verdict; onDecide: (v: Verdict) => void; withSite?: boolean;
  picked?: boolean; onPick?: (on: boolean) => void;
  /** Reduce it to a line once there is a verdict. */
  slim?: boolean;
}) {
  const to = `/alerts/${e.alert}`;
  const where = place(e, withSite);
  if (slim && verdict !== e.user_status && verdict !== "new")
    return (
      <li className="event decided">
        <Icon name={CHOICES.find(([v]) => v === verdict)?.[1] ?? "check"} size={16} />
        <span className="grow"><Link to={to}>{where}</Link>: {VERDICT[verdict].toLowerCase()}</span>
        <button type="button" className="btn quiet small" autoFocus
                onClick={() => once(() => onDecide("new"))}>
          <Icon name="undo" size={15} />Undo</button>
      </li>
    );
  const { before, after, outlined } = e.photographs?.after ? e.photographs : e.pictures;
  return (
    <li className={`event${picked ? " picked" : ""}`}>
      {onPick && (
        <label className="pick">
          <input type="checkbox" checked={picked} onChange={(x) => onPick(x.target.checked)}
                 aria-label={`Select ${where}: ${eventName(e)}`} />
        </label>)}
      <Link className="pair" to={to} tabIndex={-1} aria-hidden="true">
        {before && <figure><ChipPicture chip={before} alt="" square />
          <figcaption>{chipLabel("Before", before)}</figcaption></figure>}
        <figure><ChipPicture chip={outlined ?? after} alt="" square />
          <figcaption>{chipLabel("After", outlined ?? after)}</figcaption></figure>
      </Link>
      <div className="what">
        {where && <p className="where">{where}</p>}
        <h3><Link to={to}>{eventName(e)}</Link></h3>
        <p className="story">{story(e)}</p>
        <Tags e={e} />
        <Verdicts value={verdict} onChange={onDecide} what={`${where}, ${eventName(e)}`} />
      </div>
    </li>
  );
}

export function EventList({ children }: { children: ReactNode }) {
  return <ul className="events">{children}</ul>;
}

/** The list on screen after new data came in. What was decided on this page keeps its place
 *  as a line until the reader leaves; nothing jumps away under the pointer. */
export function keepPlaces(fresh: SiteEvent[], shown: SiteEvent[],
                           decided: (e: SiteEvent) => boolean): SiteEvent[] {
  const out = [...fresh];
  const there = new Set(fresh.map((e) => e.id));
  shown.forEach((e, i) => {
    if (!there.has(e.id) && decided(e)) out.splice(Math.min(i, out.length), 0, e);
  });
  return out;
}
