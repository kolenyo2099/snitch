import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router";
import { api } from "../api";
import { Chart, usePeriod, type Measure } from "../components/Chart";
import { Doubt, eventName } from "../components/Events";
import { Problems } from "../components/Problems";
import { ErrorBox, Icon, Loading, Segmented, Tag, useArrows } from "../components/ui";
import { area, capital, day, percent, resting, story } from "../format";
import { useApi } from "../hooks";
import { SiteMap } from "../map";
import type { SatelliteImage, SiteDetail, SiteEvent } from "../types";

/** The place itself: what it looks like, what changed on it, and how that went over time. */
export default function SiteOverview({ s, reload }: { s: SiteDetail; reload: () => void }) {
  // Anything new to load shows in one of these.
  const stamp = [s.last_checked_at, s.last_seen_at, s.open_events, s.to_review].join();
  const events = useApi(() => api.events({ site: s.uuid, state: "open", geometry: true,
                                           limit: 200 }), [s.uuid, stamp]);
  const images = useApi(() => api.images(s.uuid, "", 60), [s.uuid, stamp]);
  return (
    <>
      {s.problems.length > 0 && <Problems items={s.problems} onChange={reload} />}
      <div className="place">
        <Look s={s} images={images.data?.items ?? []} events={events.data?.items ?? []} />
        <section className="going-on" aria-label="Going on now">
          <h2>Going on now {!!events.data?.total
            && <span className="count">{events.data.total}</span>}</h2>
          {events.error && <ErrorBox error={events.error} retry={events.reload} />}
          {events.data ? <GoingOn events={events.data.items} uuid={s.uuid} s={s} />
            : !events.error && <Loading />}
        </section>
      </div>
      <OverTime s={s} stamp={stamp} />
    </>
  );
}

function GoingOn({ events, uuid, s }: { events: SiteEvent[]; uuid: string; s: SiteDetail }) {
  if (!events.length)
    return <p className="dim">{s.last_seen_at
      ? `Nothing differs from normal. The last clear image is from ${day(s.last_seen_at)}.`
      : s.state.level === "learning" ? "Nothing to show yet. The first images are still being checked."
      : !s.last_checked_at ? "Nothing to show yet. No image has been checked."
      : "No image has shown enough of this site yet."}</p>;      // why not, it says at the top
  const by = { high: 0, medium: 1, low: 2 };
  const list = [...events].sort((a, b) => by[a.severity] - by[b.severity] || b.area_m2 - a.area_m2);
  return (
    <>
      <ul className="compact">
        {list.slice(0, 7).map((e) => (
          <li key={e.id}>
            <Link to={`/alerts/${e.alert}`}>
              <span className={`dot ${e.user_status === "new" ? "hit" : "off"}`} aria-hidden="true" />
              <span className="grow"><strong>{capital(e.part ?? "somewhere")}, {area(e.area_m2)}</strong>
                <span className="small dim">{e.method.name} · {story(e)}</span></span>
              {e.user_status === "true" && <Tag tone="good" icon="check">Real</Tag>}
              {e.user_status === "false" && <Tag icon="cross">False</Tag>}
              {e.user_status === "new" && <Doubt e={e} />}
            </Link>
          </li>))}
      </ul>
      {events.length > 7 && <Link className="more" to={`/projects/${uuid}/events`}>
        See all events<Icon name="right" size={16} /></Link>}
    </>
  );
}

/** The site on the map, on any date there is a picture of. */
function Look({ s, images, events }: {
  s: SiteDetail; images: SatelliteImage[]; events: SiteEvent[];
}) {
  const go = useNavigate();
  const pictures = useMemo(() => images.filter((i) => i.picture).reverse(), [images]);
  const [chosen, setChosen] = useState<string>();
  const latest = [...pictures].reverse().find((i) => i.status === "usable") ?? pictures.at(-1);
  const now = pictures.find((i) => i.scene_id === chosen) ?? latest;
  const at = now ? pictures.indexOf(now) : -1;
  const step = (by: -1 | 1) => {
    const next = pictures[at + by];
    if (next) setChosen(next.scene_id);
  };
  useArrows(step);
  const outlines = useMemo(() => events.filter((e) => e.geometry).map((e) => ({
    id: e.alert, geometry: e.geometry!, at: e.location, faint: e.user_status !== "new",
    label: capital(`${eventName(e)}`) })), [events]);
  return (
    <section className="look" aria-label="The site on the map">
      <SiteMap aoi={s.aoi} picture={now?.picture} outlines={outlines}
               label={`Map of ${s.name}`} onPick={(alert) => go(`/alerts/${alert}`)} />
      {now && (
        <div className="stepper">
          <button type="button" className="btn icon-only" aria-label="Earlier image" disabled={at <= 0}
                  onClick={() => step(-1)}><Icon name="left" /></button>
          <label className="grow">
            <span className="sr-only">Image</span>
            <select value={now.scene_id} onChange={(e) => setChosen(e.target.value)}>
              {[...pictures].reverse().map((i) => (
                <option key={i.scene_id} value={i.scene_id}>{day(i.t)}
                  {i.status === "usable" ? "" : i.status === "misplaced" ? ", other ground"
                    : ", mostly hidden"}</option>))}
            </select>
          </label>
          <button type="button" className="btn icon-only" aria-label="Later image"
                  disabled={at >= pictures.length - 1} onClick={() => step(1)}>
            <Icon name="right" /></button>
          <span className="small dim about">
            {now.visible !== null && `${percent(now.visible)} visible · `}
            {now.picture!.about.split(",")[0]}</span>
          <Link className="small" to={`/projects/${s.uuid}/images`}>All images</Link>
        </div>)}
    </section>
  );
}

/** One chart per method. They share the buttons and the time axis, so that what one method saw
 *  can be looked up in the others. */
function OverTime({ s, stamp }: { s: SiteDetail; stamp: string }) {
  const methods = s.methods.filter((m) => m.state !== "off");
  const { data, error, reload } = useApi(async () => Object.fromEntries(await Promise.all(
    methods.map(async (m) => [m.id, (await api.history(s.uuid, m.id)).items] as const))),
    [methods.map((m) => m.id).join(), stamp]);
  const all = useMemo(() => Object.values(data ?? {}).flat(), [data]);
  const [measure, setMeasure] = useState<Measure>("area");
  const { since, until, buttons } = usePeriod(all);
  return (
    <section className="overtime" aria-labelledby="overtime">
      <div className="row wrap between">
        <h2 id="overtime">Over time</h2>
        {all.length > 0 && <div className="row wrap">
          <Segmented label="What to show" value={measure} onChange={setMeasure} options={[
            { value: "area", label: "Changed area" }, { value: "score", label: "Strength" }]} />
          {buttons}</div>}
      </div>
      {error && <ErrorBox error={error} retry={reload} />}
      {methods.map((m) => {
        const items = data?.[m.id];
        return (
          <section key={m.id} className="panel" aria-label={m.name}>
            <div className="row between top">
              <div className="grow"><h3>{m.name}</h3><p className="dim">{m.question}</p></div>
              <Link className="btn quiet small" to={`/projects/${s.uuid}/settings`}>
                <Icon name="sliders" size={16} />Adjust</Link>
            </div>
            {m.state === "failed" && <ErrorBox error={m.error ?? "This method is not working."} />}
            {!items ? !error && <Loading />
              : items.length ? <Chart method={m} items={items} measure={measure} since={since}
                                      until={until} table />
              : <p className="dim">{m.state === "learning" && !resting(s)
                ? "Still learning from past images what is normal here. The first results follow."
                : "No image has been scored yet."}</p>}
          </section>
        );
      })}
    </section>
  );
}
