import { useRef } from "react";
import { Link } from "react-router";
import { api, file } from "../api";
import { Spark } from "../components/Chart";
import { EventItem, EventList, keepPlaces, NotSaved, useVerdicts } from "../components/Events";
import { Problems } from "../components/Problems";
import { ErrorBox, Icon, Loading, Notice, Segmented, State } from "../components/ui";
import { ahead, daysAgo, plural } from "../format";
import { useApi, useMedia, useRemembered, useTitle } from "../hooks";
import { WorldMap } from "../map";
import type { Level, Overview as Data, Site, SiteEvent } from "../types";

/** Two questions, in this order: did anything change, and would I know if it had? */
export default function Overview() {
  useTitle("Overview");
  const { data, error, reload } = useApi(api.overview, [], 30);
  if (!data) return error ? <ErrorBox error={error} retry={reload} /> : <Loading />;
  const failed = error && <ErrorBox error={error} retry={reload} />;
  if (!data.sites.length)
    return <>{failed}<SystemProblems data={data} reload={reload} /><First /></>;
  return <>{failed}<Inside data={data} known={!error} reload={reload} /></>;
}

/** ``known`` is false when the page could not be brought up to date. */
function Inside({ data, known, reload }: { data: Data; known: boolean; reload: () => void }) {
  const { decide, verdict, error, clear } = useVerdicts(reload);
  const shown = useRef<SiteEvent[]>([]);
  const review = keepPlaces(data.review, shown.current, (e) => verdict(e) !== "new");
  shown.current = review;
  const left = data.to_review - data.review.filter((e) => verdict(e) !== "new").length;
  const paused = new Set(data.sites.filter((s) => s.status !== "active").map((s) => s.uuid));
  // What goes on at a site that is watched is more urgent than what one that is paused left.
  const groups = bySite(review).sort((a, b) =>
    +paused.has(a.site.uuid) - +paused.has(b.site.uuid));
  const phone = useMedia("(max-width: 640px)");
  const each = Math.max(phone ? 1 : 2, Math.floor((phone ? 3 : 6) / Math.max(1, groups.length)));
  return (
    <>
      <header className="hello">
        <h1>{left > 0 ? `${plural(left, "change")} to review`
          : known ? "Nothing to review" : "Overview"}</h1>
        {known ? <Watched sites={data.sites} />
          : <p className="watched bad"><Icon name="warning" size={18} />
              Whether your {data.sites.length === 1 ? "site is" : "sites are"} being watched is not
              known right now.</p>}
      </header>
      <SystemProblems data={data} reload={reload} />
      <Nudge channels={data.channels} />
      <div className={`columns${groups.length ? "" : " single"}`}>
        {groups.length > 0 && (
          <section aria-label="To review">
            {groups.map(({ site, events }) => {
              const open = events.filter((e) => verdict(e) === "new").length;
              const list = firstFew(events, each, (e) => verdict(e) !== "new");
              const more = events.length - list.length;
              return (
                <div className="group" key={site.uuid}>
                  <h2><Link to={`/projects/${site.uuid}`}>{site.name}</Link>
                    <span className="count">{open ? `${open} to review` : "all reviewed"}</span>
                  </h2>
                  <EventList>
                    {list.map((e) => (
                      <EventItem key={e.id} e={e} verdict={verdict(e)} withSite={false} slim
                                 onDecide={(v) => decide([e], v)} />))}
                  </EventList>
                  {more > 0 && (
                    <Link className="more" to={`/events?review=waiting&site=${site.uuid}`}>
                      {plural(more, "more change")} at this site<Icon name="right" size={16} />
                    </Link>)}
                </div>
              );
            })}
            {data.to_review > data.review.length && (
              <Link className="more" to="/events">See all {data.to_review} events
                <Icon name="right" size={16} /></Link>)}
            <NotSaved error={error} onClose={clear} />
          </section>)}
        <Sites data={data} />
      </div>
    </>
  );
}

function bySite(events: SiteEvent[]) {
  const groups = new Map<string, { site: SiteEvent["site"]; events: SiteEvent[] }>();
  for (const e of events) {
    if (!groups.has(e.site.uuid)) groups.set(e.site.uuid, { site: e.site, events: [] });
    groups.get(e.site.uuid)!.events.push(e);
  }
  return [...groups.values()];
}

/** A few open ones per site. One busy building site must not push a flood elsewhere off the
 *  screen. Those just decided stay where they are and do not count. */
function firstFew(events: SiteEvent[], n: number, decided: (e: SiteEvent) => boolean) {
  let open = 0;
  return events.filter((e) => decided(e) || ++open <= n);
}

/** The same for somebody with one site, where counting would sound odd. */
const ONLY: Record<Level, string> = {
  watching: "Your site is being watched.",
  attention: "Your site needs attention.",
  blind: "Your site cannot be seen right now.",
  learning: "Snitch is still learning what is normal at your site.",
  setup: "Nothing is being watched yet.",
  paused: "Your site is paused, so nothing is being watched.",
};

const NOT_WATCHED: [Level, (n: number) => string][] = [
  ["attention", (n) => `${n} ${n === 1 ? "needs" : "need"} attention`],
  ["blind", (n) => `${n} cannot be seen right now`],
  ["learning", (n) => `${n} still learning what is normal`],
  ["setup", (n) => `${n} not started`],
  ["paused", (n) => `${n} paused`],
];

/** Would I know? Silence only means something if every site is being watched. */
function Watched({ sites }: { sites: Site[] }) {
  const count = (level: Level) => sites.filter((s) => s.state.level === level).length;
  const fine = count("watching"), all = fine === sites.length;
  const rest = NOT_WATCHED.map(([level, say]) => [count(level), say] as const)
    .filter(([n]) => n > 0).map(([n, say]) => say(n));
  const trouble = count("attention") + count("blind") > 0;
  return (
    <p className={`watched ${trouble ? "bad" : all ? "good" : ""}`}>
      <Icon name={trouble ? "warning" : "eye"} size={18} />
      {sites.length === 1 ? ONLY[sites[0].state.level]
        : all ? `All ${sites.length} sites are being watched.`
        : `${fine} of ${plural(sites.length, "site")} ${fine === 1 ? "is" : "are"} being watched: ${
          rest.join(", ")}.`}
    </p>
  );
}

function SystemProblems({ data, reload }: { data: Data; reload: () => void }) {
  return data.problems.length ? <Problems items={data.problems} onChange={reload} /> : null;
}

function Nudge({ channels }: { channels: string[] }) {
  const [hidden, hide] = useRemembered("no-messages", "");
  if (channels.length || hidden) return null;
  return (
    <Notice icon="bell" title="Nobody is told when something changes"
            action={<div className="row">
              <Link className="btn" to="/settings">Set up messages</Link>
              <button type="button" className="btn quiet" onClick={() => hide("yes")}>Not now</button></div>}>
      <p>Alerts only show up here. Snitch can send them to your phone, without an account, or by
        email, Slack, Matrix or webhook.</p>
    </Notice>
  );
}

const ORDER: Level[] = ["attention", "blind", "learning", "watching", "setup", "paused"];

function Sites({ data }: { data: Data }) {
  const [view, setView] = useRemembered("sites", "list");
  const sites = [...data.sites].sort((a, b) =>
    ORDER.indexOf(a.state.level) - ORDER.indexOf(b.state.level) || b.to_review - a.to_review);
  return (
    <section aria-label="Sites" className="sites-box">
      <div className="row between">
        <h2>Sites</h2>
        <Segmented label="Show sites as" value={view} onChange={setView} options={[
          { value: "list", label: "List" }, { value: "map", label: "Map" }]} />
      </div>
      {view === "map" ? <WorldMap sites={data.sites} />
        : <ul className="sites">{sites.map((s) => <SiteRow key={s.uuid} s={s} />)}</ul>}
      {data.early > 0 && (
        <p className="small"><Link to="/events?review=early">{plural(data.early, "small change")}
          {data.early === 1 ? " is" : " are"} not confirmed yet</Link>. Another clear image has to
          show {data.early === 1 ? "it" : "them"} first.</p>)}
    </section>
  );
}

function SiteRow({ s }: { s: Site }) {
  const on = s.methods.filter((m) => m.state !== "off");
  const recent = on.flatMap((m) => m.recent?.length ? [m] : [])[0]?.recent ?? [];
  const alerts = recent.filter((r) => r.alert).length;
  return (
    <li>
      <Link to={`/projects/${s.uuid}`}>
        {s.picture ? <img src={file(s.picture)} alt="" loading="lazy" />
          : <span className="thumb"><Icon name="image" /></span>}
        <div className="grow">
          <div className="row between top"><h3>{s.name}</h3>
            {s.to_review > 0 && <span className="badge">{s.to_review} to review</span>}</div>
          <State level={s.state.level} title={s.state.title} />
          <p className="small dim">
            {on.map((m) => m.name).join(", ")}<br />
            {s.last_seen_at ? `Last clear image ${daysAgo(s.last_seen_at)}` : "No image yet"}
            {s.next_check_at && `, next check ${ahead(s.next_check_at)}`}
          </p>
        </div>
        <Spark items={recent.slice(-24)} label={`Ground that differed from normal on the last ${
          Math.min(24, recent.length)} images. ${alerts} of the last ${recent.length} led to alerts.`} />
      </Link>
    </li>
  );
}

function First() {
  return (
    <div className="empty first">
      <h1>Watch your first place</h1>
      <p>Mark an area and say what to look for: cleared forest, new buildings, floods, fire. Snitch
        checks every new satellite image of it and tells you when something changed.</p>
      <ol>
        <li><strong>It learns first.</strong> From about two years of past images it works out
          what is normal there in every season.</li>
        <li><strong>Then it checks every image,</strong> day and night, and shows you before and
          after.</li>
        <li><strong>It also tells you when it cannot see:</strong> clouds for weeks, a source that
          is down.</li>
      </ol>
      <p><Link className="btn primary" to="/new"><Icon name="plus" />Choose a place</Link></p>
    </div>
  );
}
