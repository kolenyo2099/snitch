import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router";
import { api } from "../api";
import { Chart } from "../components/Chart";
import { eventName } from "../components/Events";
import { Problems } from "../components/Problems";
import { ErrorBox, Icon, Loading, Tag, useArrows } from "../components/ui";
import { area, capital, day, percent, story } from "../format";
import { useApi } from "../hooks";
import { SiteMap } from "../map";
import type { Method, SatelliteImage, SiteDetail, SiteEvent } from "../types";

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
      {s.methods.filter((m) => m.state !== "off").map((m) => (
        <MethodPanel key={m.id} s={s} m={m} stamp={stamp} />))}
    </>
  );
}

function GoingOn({ events, uuid, s }: { events: SiteEvent[]; uuid: string; s: SiteDetail }) {
  if (!events.length)
    return <p className="dim">{s.last_seen_at
      ? `Nothing differs from normal. The last clear image is from ${day(s.last_seen_at)}.`
      : "Nothing to show yet. The first images are still being checked."}</p>;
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
              {e.user_status === "new" && e.confidence === "provisional" && <Tag>Seen once</Tag>}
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
                  {i.status === "usable" ? "" : ", mostly hidden"}</option>))}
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

function MethodPanel({ s, m, stamp }: { s: SiteDetail; m: Method; stamp: string }) {
  const { data, error, reload } = useApi(() => api.history(s.uuid, m.id), [m.id, stamp]);
  return (
    <section className="panel" aria-label={m.name}>
      <div className="row between top">
        <div className="grow"><h2>{m.name}</h2><p className="dim">{m.question}</p></div>
        <Link className="btn quiet small" to={`/projects/${s.uuid}/settings`}>
          <Icon name="sliders" size={16} />Adjust</Link>
      </div>
      {m.state === "failed" && <ErrorBox error={m.error ?? "This method is not working."} />}
      {error && <ErrorBox error={error} retry={reload} />}
      {!data ? !error && <Loading />
        : data.items.length ? <Chart method={m} items={data.items} />
        : <p className="dim">{m.state === "learning"
          ? "Still learning from past images what is normal here. The first results follow."
          : "No image has been scored yet."}</p>}
    </section>
  );
}
