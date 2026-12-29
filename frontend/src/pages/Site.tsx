import { useState } from "react";
import { Navigate, NavLink, useNavigate, useParams } from "react-router";
import { api, download } from "../api";
import { Confirm, ErrorBox, Icon, Loading, Spinner, State } from "../components/ui";
import { dates, daysAgo, km2, relative, schedule } from "../format";
import { useAction, useApi, useTitle } from "../hooks";
import type { SiteDetail, Work } from "../types";
import { EventBrowser } from "./Events";
import SiteImages from "./SiteImages";
import SiteOverview from "./SiteOverview";
import SiteSettings from "./SiteSettings";

const TABS = { "": "Overview", events: "Events", images: "Images", settings: "Settings" };
export type Tab = keyof typeof TABS;

export default function Site() {
  const { uuid = "", tab = "" } = useParams();
  const [fast, setFast] = useState(false);
  const { data: s, error, reload, put } = useApi(() => api.site(uuid), [uuid], fast ? 4 : 30);
  useTitle(s && `${s.name}${tab ? `, ${tab}` : ""}`);
  const working = !!s?.work;
  if (working !== fast) setFast(working);
  if (!(tab in TABS)) return <Navigate to={`/projects/${uuid}`} replace />;
  if (!s || s.uuid !== uuid)
    return error ? <ErrorBox error={error} retry={reload} /> : <Loading />;
  return (
    <>
      {error && <ErrorBox error={error} retry={reload} />}
      <Head s={s} onChange={put} reload={reload} />
      <nav className="tabs" aria-label={s.name}>
        {Object.entries(TABS).map(([path, name]) => (
          <NavLink key={path} end to={`/projects/${uuid}${path && `/${path}`}`}>{name}
            {path === "events" && s.to_review > 0 && <b>{s.to_review}</b>}</NavLink>))}
      </nav>
      {tab === "" && <SiteOverview s={s} reload={reload} />}
      {tab === "events" && <SiteEvents uuid={uuid} />}
      {tab === "images" && <SiteImages s={s} />}
      {tab === "settings" && <SiteSettings s={s} onChange={put} reload={reload} />}
    </>
  );
}

function SiteEvents({ uuid }: { uuid: string }) {
  const [review, setReview] = useState("");
  return (
    <>
      <div className="filters">
        <label className="pickone"><span>Show</span>
          <select value={review} onChange={(e) => setReview(e.target.value)}>
            <option value="">All events</option>
            <option value="waiting">To review</option>
            <option value="early">Not confirmed yet</option>
            <option value="decided">Reviewed</option>
            <option value="true">Real changes</option>
            <option value="false">False alarms</option>
          </select></label>
      </div>
      <EventBrowser filter={{ site: uuid, review }} withSite={false} />
    </>
  );
}

function Head({ s, onChange, reload }: {
  s: SiteDetail; onChange: (s: SiteDetail) => void; reload: () => void;
}) {
  const { busy, error, run, clear } = useAction();
  const [asking, setAsking] = useState(false);
  const go = useNavigate();
  const active = s.status === "active";
  return (
    <header className="sitehead">
      <div className="row between wrap top-row">
        <div>
          <h1>{s.name}</h1>
          {s.description && <p className="dim">{s.description}</p>}
        </div>
        <div className="row wrap actions">
          {active
            ? <button type="button" className="btn" disabled={!!busy || !!s.work} onClick={() =>
                run("check", async () => { await api.checkNow(s.uuid); reload(); })}>
                {busy === "check" ? <Spinner /> : <Icon name="refresh" size={16} />}Check now</button>
            : <button type="button" className="btn primary" disabled={!!busy} onClick={() =>
                run("start", async () => onChange(await api.start(s.uuid)))}>
                {busy === "start" ? <Spinner /> : <Icon name="play" size={16} />}
                {s.status === "paused" ? "Resume" : "Start watching"}</button>}
          {active && <button type="button" className="btn" disabled={!!busy} onClick={() =>
            run("pause", async () => onChange(await api.pause(s.uuid)))}>
            <Icon name="pause" size={16} />Pause</button>}
          <a className="btn" href={download.site(s.uuid)} download>
            <Icon name="download" size={16} />Export</a>
          <button type="button" className="btn icon-only" aria-label={`Delete ${s.name}`}
                  onClick={() => setAsking(true)}><Icon name="trash" size={16} /></button>
        </div>
      </div>
      <div className="stateline">
        <State level={s.state.level} title={s.state.title} />
        {s.state.text && !s.problems.some((p) => p.message === s.state.text)
          && <span>{dates(s.state.text)}</span>}
        <span className="dim">{[
          s.last_seen_at ? `Last clear image ${daysAgo(s.last_seen_at)}` : "No clear image yet",
          s.last_checked_at && `checked ${relative(s.last_checked_at)}`,
          s.next_check_at && `next check ${relative(s.next_check_at)}`,
        ].filter(Boolean).join(" · ")}</span>
        <span className="dim">{km2(s.area_km2)} · {schedule(s.schedule_cron)}</span>
      </div>
      {s.work && <Progress work={s.work} s={s} />}
      {error && !asking && <ErrorBox error={error} />}
      {asking && (
        <Confirm title={`Delete ${s.name}?`} action="Delete site" danger busy={busy === "delete"}
                 error={error} onClose={() => { setAsking(false); clear(); }}
                 onConfirm={() => run("delete", async () => {
                   await api.deleteSite(s.uuid);
                   go("/");
                 })}>
          <p>Snitch stops watching it, and its events and images disappear from every list. The
            files stay on disk. To keep them within reach, export the site first, or pause it
            instead.</p>
        </Confirm>)}
    </header>
  );
}

const DOING: Record<string, string> = {
  poll: "Looking for new images", run: "Scoring a new image",
  baseline: "Learning what is normal here", backtest: "Looking back at past images",
  reanalyse: "Scoring past images again", photographs: "Looking for photographs of a change",
};

/** What the worker is doing for this site. It waits its turn like everybody else. */
export function Progress({ work: w, s }: { work: Work; s: SiteDetail }) {
  const method = s.methods.length > 1 && s.methods.find((m) => m.id === w.methodology_id)?.name;
  const share = w.total ? (w.done ?? 0) / w.total : undefined;
  return (
    <div className="progress" role="status">
      <div className="row"><Spinner />
        <span className="grow"><strong>{DOING[w.kind] ?? "Working"}{method ? `: ${method}` : ""}</strong>
          {" "}<span className="dim">{!w.running ? "Waiting for the worker"
            : w.note && dates(w.note)}</span></span>
        {w.running && !!w.total && <span className="dim">{w.done ?? 0} of {w.total}</span>}
      </div>
      {share !== undefined && w.running
        && <div className="meter"><i style={{ width: `${share * 100}%` }} /></div>}
      {w.error && <p className="error">The last attempt failed: {w.error}</p>}
    </div>
  );
}
