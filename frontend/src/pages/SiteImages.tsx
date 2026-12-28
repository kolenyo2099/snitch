import { useMemo, useState } from "react";
import { Link } from "react-router";
import { api, file } from "../api";
import { outcome } from "../components/Chart";
import { Compare } from "../components/Pictures";
import { Empty, ErrorBox, Icon, Loading, Segmented, Spinner } from "../components/ui";
import { day, percent, satellite } from "../format";
import { useAction, useApi } from "../hooks";
import type { SatelliteImage, SiteDetail } from "../types";

const PAGE = 48;

/** Every image of the site and what came of it, the useless ones included. */
export default function SiteImages({ s }: { s: SiteDetail }) {
  const [show, setShow] = useState("");
  const first = useApi(() => api.images(s.uuid, show, PAGE), [s.uuid, show, s.last_checked_at]);
  const [more, setMore] = useState<{ from: unknown; items: SatelliteImage[]; next: string | null }>();
  const next = useAction();
  const rest = more?.from === first.data ? more : undefined;
  const items = [...(first.data?.items ?? []), ...(rest?.items ?? [])];
  const cursor = rest ? rest.next : first.data?.next_cursor;
  const names = Object.fromEntries(s.methods.map((m) => [m.id, m.name]));
  return (
    <>
      <TwoDates items={items} name={s.name} />
      <div className="filters">
        <Segmented label="Which images" value={show} onChange={setShow} options={[
          { value: "", label: "All" }, { value: "changed", label: "With alerts" },
          { value: "unseen", label: "Not usable" }]} />
      </div>
      {!first.data ? first.error ? <ErrorBox error={first.error} retry={first.reload} /> : <Loading />
        : !items.length ? <Empty title={show ? "No such image" : "No images yet"} />
        : <ul className="images">{items.map((i) => (
            <Image key={i.scene_id} i={i} names={s.methods.length > 1 ? names : {}} />))}</ul>}
      {next.error && <ErrorBox error={next.error} />}
      {cursor && <p className="center"><button type="button" className="btn" disabled={!!next.busy}
        onClick={() => next.run("more", async () => {
          const page = await api.images(s.uuid, show, PAGE, cursor);
          setMore({ from: first.data, items: [...(rest?.items ?? []), ...page.items],
                    next: page.next_cursor });
        })}>{next.busy && <Spinner />}Show older images</button></p>}
    </>
  );
}

function Image({ i, names }: { i: SatelliteImage; names: Record<number, string> }) {
  const alerts = i.results.reduce((n, r) => n + r.alerts.length, 0);
  const picture = i.picture
    ? <img src={file(i.picture.id)} alt="" loading="lazy" />
    : <span className="thumb"><Icon name="hidden" /><span>No picture</span></span>;
  const to = (i.results.find((r) => r.alerts.length) ?? i.results[0])?.run;
  // Said once if it is the same for every method, as it is when clouds were in the way.
  const alike = !alerts && new Set(i.results.map(outcome)).size === 1;
  const results = alike ? i.results.slice(0, 1) : i.results;
  return (
    <li className={alerts ? "changed" : i.status === "usable" ? "" : "unseen"}>
      {to ? <Link to={`/runs/${to}`} tabIndex={-1} aria-hidden="true">{picture}</Link> : picture}
      <div className="under">
        <h3>{to ? <Link to={`/runs/${to}`}>{day(i.t)}</Link> : day(i.t)}</h3>
        <p className="small dim">{satellite(i.satellite)}
          {i.visible !== null && `, ${percent(i.visible)} visible`}</p>
        {results.length ? results.map((r) => (
          <p key={r.method} className="small">
            {!alike && names[r.method] && <span className="dim">{names[r.method]}: </span>}
            <Link to={`/runs/${r.run}`} className={r.alerts.length ? "hit" : "plain"}>
              {outcome(r)}</Link></p>))
          : <p className="small">{i.reason
            ?? (i.status === "usable" ? "Used to learn what is normal" : "Not scored")}</p>}
      </div>
    </li>
  );
}

/** Any two dates on top of each other. Every picture of a site uses the same colours, so what
 *  differs between two of them differed on the ground, or in the air above it. */
function TwoDates({ items, name }: { items: SatelliteImage[]; name: string }) {
  const clear = useMemo(() => items.filter((i) => i.picture && i.status === "usable"), [items]);
  const kind = clear[0]?.picture!.about.startsWith("radar");
  const same = clear.filter((i) => i.picture!.about.startsWith("radar") === kind);
  const [pair, setPair] = useState<[string?, string?]>([]);
  const newer = same.find((i) => i.scene_id === pair[1]) ?? same[0];
  const older = same.find((i) => i.scene_id === pair[0]) ?? same.at(-1);
  const [open, setOpen] = useState(false);
  if (!newer || !older || same.length < 2) return null;
  const choose = (which: 0 | 1, label: string, value: string) => (
    <label className="pickone"><span>{label}</span>
      <select value={value} onChange={(e) => setPair((p) => which ? [p[0], e.target.value]
        : [e.target.value, p[1]])}>
        {same.map((i) => <option key={i.scene_id} value={i.scene_id}>{day(i.t)}</option>)}
      </select></label>);
  return (
    <section className="panel two" aria-label="Compare two dates">
      <div className="row between wrap">
        <h2>Compare two dates</h2>
        <button type="button" className="btn" aria-expanded={open} onClick={() => setOpen(!open)}>
          <Icon name="compare" size={16} />{open ? "Close" : "Compare"}</button>
      </div>
      {open && <>
        <div className="filters">{choose(0, "Left", older.scene_id)}
          {choose(1, "Right", newer.scene_id)}</div>
        <Compare before={file(older.picture!.id)} after={file(newer.picture!.id)} alt={name}
                 labels={[day(older.t), day(newer.t)]} />
      </>}
    </section>
  );
}
