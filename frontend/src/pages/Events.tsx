import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { api, type EventFilter } from "../api";
import { EventItem, EventList, useVerdicts, Verdicts } from "../components/Events";
import { Empty, ErrorBox, Icon, Loading, Segmented, Spinner } from "../components/ui";
import { plural, SEVERITY } from "../format";
import { useAction, useApi, useRemembered, useTitle } from "../hooks";
import type { Severity, SiteEvent } from "../types";

const PAGE = 25;
const KEYS = ["review", "site", "method", "severity", "state", "since", "until"] as const;
type Key = (typeof KEYS)[number];

/** Every event of every site. The filter is in the address, so a view can be kept or sent. */
export default function Events() {
  useTitle("Events");
  const [params, setParams] = useSearchParams();
  const get = (k: Key) => params.get(k) ?? "";
  const set = (k: Key, v: string) => setParams((old) => {
    const next = new URLSearchParams(old);
    if (v || k === "review") next.set(k, v); else next.delete(k);
    return next;
  }, { replace: true });
  const review = params.get("review") ?? "waiting";
  const filter: EventFilter = Object.fromEntries(
    KEYS.map((k) => [k, k === "review" ? review : get(k)]));
  const sites = useApi(api.overview, []);
  const recipes = useApi(api.recipes, []);
  const methods = new Set(sites.data?.sites.flatMap((s) => s.methods.map((m) => m.recipe_id)));
  const used = KEYS.filter((k) => k !== "review" && get(k)).length;
  const [open, setOpen] = useState(false);

  return (
    <>
      <h1>Events</h1>
      <p className="lead">One entry is one change on one piece of ground, however many images
        show it.</p>
      <div className="row between wrap which">
        <Segmented label="Which events" value={review} onChange={(v) => set("review", v)}
                   options={[{ value: "waiting", label: "To review" },
                             { value: "early", label: "Seen once" },
                             { value: "decided", label: "Reviewed" },
                             { value: "", label: "All" }]} />
        <button type="button" className="btn quiet narrow-only" aria-expanded={open} onClick={() => setOpen(!open)}>
          <Icon name="sliders" size={16} />Filters{used > 0 && ` (${used})`}</button>
      </div>
      <div className={`filters${open ? " open" : ""}`}>
        <Pick label="Site" value={get("site")} onChange={(v) => set("site", v)}
              options={(sites.data?.sites ?? []).map((s) => [s.uuid, s.name])} />
        <Pick label="Method" value={get("method")} onChange={(v) => set("method", v)}
              options={(recipes.data ?? []).filter((r) => methods.has(r.id))
                .map((r) => [r.id, r.display_name])} />
        <Pick label="Severity" value={get("severity")} onChange={(v) => set("severity", v)}
              options={(["high", "medium", "low"] as Severity[]).map((s) => [s, SEVERITY[s]])} />
        <Pick label="State" value={get("state")} onChange={(v) => set("state", v)}
              options={[["open", "Going on"], ["closed", "Ended"]]} />
        <label className="pickone"><span>From</span>
          <input type="date" value={get("since")} max={get("until") || undefined}
                 onChange={(e) => set("since", e.target.value)} /></label>
        <label className="pickone"><span>To</span>
          <input type="date" value={get("until")} min={get("since") || undefined}
                 onChange={(e) => set("until", e.target.value)} /></label>
        {used > 0 && <button type="button" className="btn quiet" onClick={() =>
          setParams({ review }, { replace: true })}>Clear filters</button>}
      </div>
      <EventBrowser filter={filter} narrowed={used > 0} />
    </>
  );
}

function Pick({ label, value, options, onChange }: {
  label: string; value: string; options: [string, string][]; onChange: (v: string) => void;
}) {
  return (
    <label className="pickone"><span>{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">All</option>
        {options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
      </select></label>
  );
}

const NOTHING: Record<string, string> = {
  waiting: "Nothing to review",
  early: "Nothing is waiting for a second image",
  decided: "Nothing reviewed yet",
  true: "No change was judged real yet",
  false: "No false alarms yet",
  "": "No events yet",
};

/** A list of events with verdicts, one by one or many at once. */
export function EventBrowser({ filter, narrowed, withSite = true }: {
  filter: EventFilter; narrowed?: boolean; withSite?: boolean;
}) {
  const [sort, setSort] = useRemembered("sort", "newest");
  const query = { ...filter, sort, limit: PAGE }, asked = JSON.stringify(query);
  const first = useApi(() => api.events(query), [asked]);
  const [more, setMore] = useState<{ items: SiteEvent[]; next: string | null }>();
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const { decide, verdict, error } = useVerdicts();
  const next = useAction();
  useEffect(() => { setMore(undefined); setPicked(new Set()); }, [asked, first.data]);

  if (!first.data)
    return first.error ? <ErrorBox error={first.error} retry={first.reload} /> : <Loading />;
  const events = [...first.data.items, ...(more?.items ?? [])];
  const cursor = more ? more.next : first.data.next_cursor;
  const chosen = events.filter((e) => picked.has(e.id));
  const pick = (id: number, on: boolean) => setPicked((old) => {
    const s = new Set(old);
    if (on) s.add(id); else s.delete(id);
    return s;
  });
  if (!events.length)
    return (
      <Empty title={narrowed ? "No event matches these filters" : NOTHING[filter.review ?? ""] ?? "Nothing here"}>
        <p>{filter.review === "waiting" && !narrowed
          && "New changes appear here as soon as an image shows them."}</p>
      </Empty>
    );
  return (
    <div className={first.loading ? "stale" : ""}>
      <div className="row between listhead">
        <Everything all={events} chosen={chosen.length}
                    onChange={(on) => setPicked(new Set(on ? events.map((e) => e.id) : []))} />
        <span className="row"><span className="dim">{events.length < first.data.total
          ? `${events.length} of ${plural(first.data.total, "event")}`
          : plural(first.data.total, "event")}</span>
          {first.data.total > 1 && (
            <select aria-label="Order" value={sort} onChange={(e) => setSort(e.target.value)}>
              <option value="newest">Newest first</option>
              <option value="largest">Largest first</option>
            </select>)}</span>
      </div>
      {error && <ErrorBox error={error} />}
      <EventList>
        {events.map((e) => (
          <EventItem key={e.id} e={e} verdict={verdict(e)} withSite={withSite}
                     onDecide={(v) => decide([e], v)} picked={picked.has(e.id)}
                     onPick={(on) => pick(e.id, on)} />))}
      </EventList>
      {next.error && <ErrorBox error={next.error} />}
      {cursor && (
        <p className="center"><button type="button" className="btn" disabled={!!next.busy} onClick={() =>
          next.run("more", async () => {
            const page = await api.events({ ...query, cursor });
            setMore({ items: [...(more?.items ?? []), ...page.items], next: page.next_cursor });
          })}>{next.busy && <Spinner />}Show more</button></p>)}
      {chosen.length > 0 && (
        <div className="bulk" role="region" aria-label="Verdict on the selected events">
          <span className="grow">{plural(chosen.length, "event")} selected</span>
          <Verdicts value="new" what="the selected events" onChange={(v) => {
            void decide(chosen, v);
            setPicked(new Set());
          }} />
          <button type="button" className="btn quiet icon-only" aria-label="Clear the selection"
                  onClick={() => setPicked(new Set())}><Icon name="cross" /></button>
        </div>)}
    </div>
  );
}

function Everything({ all, chosen, onChange }: {
  all: SiteEvent[]; chosen: number; onChange: (on: boolean) => void;
}) {
  const box = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (box.current) box.current.indeterminate = chosen > 0 && chosen < all.length;
  }, [chosen, all.length]);
  return (
    <label className="row all"><input ref={box} type="checkbox" checked={chosen === all.length}
      onChange={(e) => onChange(e.target.checked)} />Select all {all.length}</label>
  );
}
