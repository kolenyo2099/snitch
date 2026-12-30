import { useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, Navigate, useLocation, useNavigate, useParams } from "react-router";
import { api, ApiError, download, file } from "../api";
import { eventName, place, Tags, Verdicts } from "../components/Events";
import { ChipPicture, chipLabel, colours, Compare } from "../components/Pictures";
import { About } from "../components/Recipes";
import {
  Back, CopyButton, ErrorBox, Facts, Fold, Icon, Loading, Notice, Segmented, Spinner, Switch,
} from "../components/ui";
import {
  ago, area, capital, CHANNEL, coordinates, dates, day, percent, plural, score, SEVERITY, story,
  tight, workedOut,
} from "../format";
import { useAction, useApi, useRemembered, useTitle, Waiting } from "../hooks";
import { SiteMap } from "../map";
import type { AlertDetail, Message, Now } from "../types";

/** One change: what it looks like, where it is, how sure that is, and what became of it. */
export default function EventPage() {
  const { uuid = "" } = useParams();
  const [soon, setSoon] = useState(false);
  const { data: a, error, reload, put } = useApi(() => api.alert(uuid), [uuid], soon ? 4 : 120);
  // Why a verdict did not count. That there is news often means another address, and it goes along,
  // once: it is not to come back when the page is loaded again.
  const passed: string | undefined = useLocation().state?.late, go = useNavigate();
  const [late, setLate] = useState(passed);
  useEffect(() => { if (passed) go(".", { replace: true, state: null }); }, [passed]);
  const looking = !!a?.event?.photographs?.looking;
  useEffect(() => setSoon(looking), [looking]);
  useTitle(a && `${a.event ? eventName(a.event) : "Event"}, ${a.site.name}`);
  if (!a || a.uuid !== uuid)
    return error ? <ErrorBox error={error} retry={reload} /> : <Loading />;
  // An event has one page. A link in an older message leads to where it stands today.
  const latest = a.event && a.event.alert !== uuid ? a.event.alert : a.replaced_by?.alert;
  if (latest) return <Navigate to={`/alerts/${latest}`} replace state={{ late }} />;
  if (!a.event) return <Alone a={a} />;
  return (
    <>
      {error && <ErrorBox error={error} retry={reload} />}
      <Inside key={uuid} a={a} e={a.event} late={late}
              onChange={(now) => { setLate(undefined); put(now); }}
              onLate={(why) => { setLate(why); void reload(); }} />
    </>
  );
}

type Event = NonNullable<AlertDetail["event"]>;

function Inside({ a, e, late, onChange, onLate }: {
  a: AlertDetail; e: Event; late?: string; onChange: (a: AlertDetail) => void;
  onLate: (why: string) => void;
}) {
  const { busy, error, run } = useAction();
  const { recount } = useContext(Waiting);
  const save = (what: string, body: Parameters<typeof api.annotate>[1]) => run(what, async () => {
    try {
      onChange(await api.annotate(a.uuid, body));
      recount();
    } catch (x) {
      if (!(x instanceof ApiError && x.status === 409)) throw x;
      onLate(x.message);
    }
  });
  const [writing, setWriting] = useState(false);
  // The explanation usually says them already.
  const caveats = e.caveats.filter((c) => !a.explanation_text.includes(c.text));
  return (
    <article className="eventpage">
      <Back to={`/projects/${a.site.uuid}`}>{a.site.name}</Back>
      <header>
        <h1>{eventName(e)}</h1>
        <p className="lead">{[place(e, false), story(e)].filter(Boolean).join(". ")}.</p>
        <Tags e={e} />
      </header>
      {a.replaced_by && (
        <Notice tone="warn" title="This change is no longer found">
          <p>The image was scored again with other settings, and nothing was reported on this
            ground any more. <Link to={`/runs/${a.replaced_by.run}`}>See the new result</Link></p>
        </Notice>)}
      <section className="decide" aria-label="Your verdict">
        <div className="row wrap">
          <h2>Is this a real change?</h2>
          <Verdicts value={e.user_status} what="this event"
                    onChange={(user_status) => save("verdict", { user_status })} />
          <span className="dim small grow" role="status">{busy === "verdict" ? "Saving…"
            : e.user_status !== "new" && e.decided_at ? `Decided ${ago(e.decided_at)}` : ""}</span>
          {!e.user_note && !writing && (
            <button type="button" className="btn quiet" onClick={() => setWriting(true)}>
              <Icon name="note" size={16} />Add a note</button>)}
          <NextEvent uuid={a.uuid} />
        </div>
        {writing
          ? <NoteForm note={e.user_note ?? ""} busy={busy === "note"} onClose={() => setWriting(false)}
                      onSave={(user_note) => save("note", { user_note })} />
          : e.user_note && (
            <p className="note"><Icon name="note" size={16} />
              <span className="grow">{e.user_note}</span>
              <button type="button" className="btn quiet small" onClick={() => setWriting(true)}>Edit</button></p>)}
        {(error || late) && <ErrorBox error={(error || late)!} />}
      </section>
      <div className="split">
        <div>
          <Look e={e} looking={busy === "photographs" || !!e.photographs?.looking}
                onLook={() => run("photographs", async () =>
                  onChange(await api.findPhotographs(a.uuid)))} />
          <p className="explain">{dates(a.explanation_text)}</p>
          {a.explanation_llm && (
            <Notice icon="info" title="A vision model describes it like this (unverified)">
              <p>{a.explanation_llm}</p></Notice>)}
          {caveats.length > 0 && (
            <section>
              <h2>Keep in mind</h2>
              <ul className="plainlist">{caveats.map((c) =>
                <li key={c.code}><strong>{c.label}.</strong> {c.text}</li>)}</ul>
            </section>)}
        </div>
        <aside>
          <Where a={a} e={e} />
          <Numbers e={e} />
        </aside>
      </div>
      <Story e={e} />
      <Details a={a} e={e} />
    </article>
  );
}

function NextEvent({ uuid }: { uuid: string }) {
  const { data } = useApi(() => api.events({ review: "waiting", limit: 100 }), [uuid]);
  if (!data) return null;
  const at = data.items.findIndex((e) => e.alert === uuid);
  const others = data.items.filter((e) => e.alert !== uuid);
  const next = data.items[at + 1] ?? others[0];
  if (!next || next.alert === uuid) return null;
  const left = data.total - (at >= 0 ? 1 : 0);
  return (
    <Link className="btn" to={`/alerts/${next.alert}`}>Next to review ({left})
      <Icon name="right" size={16} /></Link>
  );
}

function NoteForm({ note, busy, onSave, onClose }: {
  note: string; busy: boolean; onSave: (note: string) => Promise<boolean>; onClose: () => void;
}) {
  const [text, setText] = useState(note);
  return (
    <form className="noteform" onSubmit={async (e) => {
      e.preventDefault();
      if (text === note || await onSave(text)) onClose();
    }}>
      <textarea autoFocus rows={3} maxLength={5000} aria-label="Note" value={text}
                placeholder="What do you know about this place?"
                onChange={(e) => setText(e.target.value)} />
      <div className="row">
        <button type="submit" className="btn primary" disabled={busy}>{busy && <Spinner />}Save note</button>
        <button type="button" className="btn quiet" onClick={onClose}>Cancel</button>
      </div>
    </form>
  );
}

function Look({ e, looking, onLook }: { e: Event; looking: boolean; onLook: () => void }) {
  const photos = e.photographs;
  const [kind, setKind] = useState<"photos" | "radar">("photos");
  const [marked, setMarked] = useRemembered("outline", "yes");
  const { before, after, outlined } = photos?.outlined && kind === "photos" ? photos : e.pictures;
  const plain = after ?? before;
  const now = marked === "yes" ? outlined ?? plain : plain ?? outlined;
  const what = now?.about ? colours(now.about) : null;
  if (!now) return <ChipPicture chip={null} alt="" />;
  return (
    <figure className="look">
      {photos?.outlined && (
        <Segmented label="Pictures" value={kind} onChange={setKind} options={[
          { value: "photos", label: "Photographs" }, { value: "radar", label: "Radar" }]} />)}
      {before && after
        ? <Compare before={file(before.id)} after={file(now.id)} alt={eventName(e)}
                   ratio={now.size ? now.size[0] / now.size[1] : undefined}
                   labels={[chipLabel("Before", before), chipLabel("After", now)]} />
        : <ChipPicture chip={now}
                       alt={`${eventName(e)}, ${chipLabel(after ? "after" : "before", now)}`} />}
      <figcaption>
        <Switch checked={marked === "yes"} label="Outline the change"
                onChange={(on) => setMarked(on ? "yes" : "no")} />
        <span className="dim small">
          {!before && "There is no clear picture from before. "}
          {what && <span title={what.scale}>{capital(what.plain)}.</span>}</span>
      </figcaption>
      {photos && <Photographs of={photos} happened={e.happened} looking={looking}
                              onLook={onLook} />}
    </figure>
  );
}

/** Radar finds things under cloud, but its pictures take training to read. This says what
 *  there is to look at instead, and offers to look for more. */
function Photographs({ of: p, happened, looking, onLook }: {
  of: NonNullable<Event["photographs"]>; happened: Event["happened"]; looking: boolean;
  onLook: () => void;
}) {
  const unsure = happened.trees && !happened.after;
  if (p.before && p.after)
    return <p className="dim small">Radar found this change. {unsure
      ? `On no clear photograph of the year before it can Snitch be sure that the trees still
        stood. The earlier one shown is the oldest of them.`
      : `The photographs show the place on a clear day ${happened.trees
        ? "on which the trees still stood" : "before it"} and on one after it.`}</p>;
  const ask = (label: string) => (
    <button type="button" className="btn small" onClick={onLook}>
      <Icon name="image" size={16} />{label}</button>);
  const say = (text: ReactNode, button?: ReactNode) => (
    <div className="row wrap photographs" role="status"><p className="grow">{text}</p>{button}</div>);
  if (looking) return say(<><Spinner /> Looking for clear photographs of this place…</>);
  if (p.error)
    return say(`The archive of photographs could not be asked (${p.error}).`, ask("Try again"));
  if (p.after) return null;
  if (p.before)
    return say(`No clear photograph has been taken since. This one is from ${
      day(p.before.taken)}${unsure ? ". The trees may have been gone by then."
        : ", before the change, and shows what kind of place it is."}`, ask("Look again"));
  return p.looked_at
    ? say("There is no clear photograph of this place from around that time.", ask("Look again"))
    : say("Radar found this change, and its pictures are hard to read.",
          ask("Look for photographs"));
}

function Where({ a, e }: { a: AlertDetail; e: Event }) {
  const outlines = useMemo(() => [{ id: a.uuid, geometry: a.geometry, at: e.location,
                                    label: capital(tight(e.headline)) }], [a.uuid]);
  const at = e.location;
  const point = at && `${at.lat.toFixed(5)},${at.lon.toFixed(5)}`;
  return (
    <section>
      <SiteMap aoi={a.site.aoi} outlines={outlines} label="Where the change is" />
      {at && (
        <p className="row wrap small links">
          <span className="mono">{coordinates(at)}</span>
          <CopyButton text={coordinates(at)} label="Copy the coordinates" />
          <a href={`https://www.openstreetmap.org/?mlat=${at.lat.toFixed(5)}&mlon=${
               at.lon.toFixed(5)}#map=15/${at.lat.toFixed(5)}/${at.lon.toFixed(5)}`}
             target="_blank" rel="noopener noreferrer">OpenStreetMap<Icon name="external" size={13} /></a>
          <a href={`https://www.google.com/maps/@?api=1&map_action=map&center=${
               encodeURIComponent(point!)}&zoom=16&basemap=satellite`}
             target="_blank" rel="noopener noreferrer">Google Maps<Icon name="external" size={13} /></a>
        </p>)}
    </section>
  );
}

const LATEST: Record<Now, string> = {
  seen: "The change is there", faint: "The change is fading",
  hidden: "This ground was not in view", gone: "The change is not visible",
  unjudged: "This method does not judge this ground any more",
};

/** Between which images it happened. Looking back can find it years before the first alert. */
function Happened({ after, by, likely, trees }: Event["happened"]) {
  const image = (i: { t: string; run: string | null }) =>
    i.run ? <Link to={`/runs/${i.run}`}>{day(i.t)}</Link> : day(i.t);
  if (trees) return after
    ? <>Between {image(after)}, when a photograph still showed the trees, and {image(by)}, when
      radar first showed them gone</>
    : <>Before {image(by)}, when radar first showed it. That can be weeks or months after the trees
      were felled</>;
  if (!after) return by.run
    ? <>Before {image(by)}. No earlier image shows this ground without it</>
    : <>Before {day(by.t)}, when it was first seen</>;
  if (likely) return <>Most likely between {image(after)} and {image(by)}, judging by all images
    from the same angle</>;
  return <>Between {image(after)}, when a clear image did not show it, and {image(by)}
    {by.run && ", when one did"}</>;
}

function Numbers({ e }: { e: Event }) {
  return (
    <Facts items={[
      ["Happened", <Happened {...e.happened} />],
      ["Latest image", `${day(e.now_at)}: ${LATEST[e.now].toLowerCase()}${e.blind_since
        ? `. Not in view on ${plural(e.blind_since, "image")} since` : ""}`],
      ["Size", <>{area(e.area_m2)}{(e.largest_area_m2 ?? 0) > e.area_m2 * 1.05
        && <span className="dim">{e.largest_confirmed ? `, ${area(e.largest_area_m2)} at its largest`
          : `. One image showed ${area(e.largest_area_m2)}`}</span>}</>],
      [SEVERITY[e.severity], e.severity_basis],
      ["Certainty", `${capital(e.certainty.label)}. ${e.certainty.text}`],
      ["State", e.state === "closed" ? `Ended on ${day(e.closed_at)}` : "Going on"],
    ]} />
  );
}

const SAW: Record<Now, string> = {
  seen: "Change visible", faint: "Fading", hidden: "Ground not in view", gone: "Not visible",
  unjudged: "Ground not judged any more",
};

function told(messages: Message[]): string | null {
  if (!messages.length) return null;
  // How each channel stands now. Attempts that failed before it got through are history.
  const now = new Map<string, Message>();
  for (const m of messages)
    if (m.status === "sent" || now.get(m.channel)?.status !== "sent") now.set(m.channel, m);
  const all = [...now.values()], name = (m: Message) => CHANNEL[m.channel] ?? m.channel;
  const sent = all.filter((m) => m.status === "sent"), failed = all.filter((m) => m.status === "failed");
  const quiet = all.find((m) => (m.status === "skipped" || m.status === "waiting") && m.reason);
  const but = sent.filter((m) => m.error).map((m) => m.error).join(", ");
  return [sent.length && `Sent by ${sent.map(name).join(", ")}${but && `, but ${but}`}`,
          ...failed.map((m) => `${name(m)} has not got through yet (${m.error}), Snitch keeps trying`),
          !sent.length && !failed.length && quiet
            && `Not sent${quiet.status === "waiting" ? " yet" : ""}: ${quiet.reason}`,
  ].filter(Boolean).join(". ");
}

/** Every image since it began, and every time there was news. */
function Story({ e }: { e: Event }) {
  const [all, setAll] = useState(false);
  const rows = useMemo(() => {
    const alerts = new Map(e.alerts.map((a) => [a.sensed_at, a]));
    const out = e.sightings.map((s) => ({ ...s, alert: alerts.get(s.t) }));
    const seen = new Set(e.sightings.map((s) => s.t));
    for (const a of e.alerts)
      if (!seen.has(a.sensed_at))
        out.push({ t: a.sensed_at, state: "seen", area: a.area_m2, run: "", alert: a });
    return out.sort((x, y) => y.t.localeCompare(x.t));
  }, [e]);
  const few = 8, shown = all ? rows : rows.filter((r, i) => i < few || r.alert);
  return (
    <section>
      <h2>How it went</h2>
      <div className="scroll history">
        <table>
          <thead><tr><th>Image</th><th>What it showed</th><th className="num">Size</th><th>News</th></tr></thead>
          <tbody>{shown.map((r) => (
            <tr key={r.t} className={r.alert ? "news" : ""}>
              <td>{r.run ? <Link to={`/runs/${r.run}`}>{day(r.t)}</Link> : day(r.t)}</td>
              <td>{SAW[r.state]}</td>
              <td className="num">{r.area ? area(r.area) : ""}</td>
              <td>{r.alert && <><strong>{capital(tight(r.alert.headline))}</strong>
                {told(r.alert.messages) && <span className="small dim block">{told(r.alert.messages)}
                  </span>}</>}</td>
            </tr>))}</tbody>
        </table>
      </div>
      {shown.length < rows.length && <button type="button" className="btn quiet" onClick={() => setAll(true)}>
        Show all {rows.length} images</button>}
    </section>
  );
}

function Details({ a, e }: { a: AlertDetail; e: Event }) {
  const r = a.run;
  return (
    <Fold title="Method, numbers and files">
      <Facts items={[
        ["Strength", `${score(a.score, e.method.polarity)} (reported ${
          e.method.polarity === "lower_is_more_change" ? "below" : "above"} ${
          score(a.threshold, e.method.polarity)})`],
        ["Share of the site", percent(a.changed_fraction)],
        ["Detector", `${r.detector_id} ${r.detector_version}`],
        ["Worked out", workedOut(r)],
        ["Image", <Link to={`/runs/${r.uuid}`}>{r.scene_id}</Link>],
        ["Everything about it", <a href={download.alert(a.uuid)} download>
          <Icon name="download" size={15} /> Pictures, outline, numbers and settings (ZIP)</a>],
      ]} />
      {a.recipe && <About recipe={a.recipe} />}
    </Fold>
  );
}

/** From the first versions, which did not tie alerts together to events. */
function Alone({ a }: { a: AlertDetail }) {
  return (
    <article className="eventpage">
      <Back to={`/projects/${a.site.uuid}`}>{a.site.name}</Back>
      <h1>Change on {day(a.sensed_at)}</h1>
      <p className="explain">{dates(a.explanation_text)}</p>
      <p><Link className="btn" to={`/runs/${a.run.uuid}`}>See the image</Link></p>
    </article>
  );
}
