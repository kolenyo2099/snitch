import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api, download } from "../api";
import { colours } from "../components/Pictures";
import {
  Back, ErrorBox, Facts, Fold, Icon, Loading, Notice, Tag, useArrows,
} from "../components/ui";
import {
  area, capital, dates, day, percent, plural, satellite, score, SEVERITY, VERDICT, workedOut,
} from "../format";
import { useApi, useTitle } from "../hooks";
import { SiteMap } from "../map";
import type { RunDetail } from "../types";

/** One image and what one method made of it: what could be seen, and what came of it. */
export default function ImagePage() {
  const { uuid = "" } = useParams();
  const { data: r, error, reload } = useApi(() => api.run(uuid), [uuid]);
  useTitle(r && `Image of ${day(r.sensed_at)}, ${r.site.name}`);
  if (!r) return error ? <ErrorBox error={error} retry={reload} /> : <Loading />;
  // The one before stays up while the next is on its way, so stepping does not flicker.
  return <Inside r={r} />;
}

function Inside({ r }: { r: RunDetail }) {
  const go = useNavigate();
  useArrows((step) => {
    const to = step < 0 ? r.previous : r.next;
    if (to) go(`/runs/${to.uuid}`, { replace: true });
  });
  const image = r.image;
  const about = image?.picture?.about ? colours(image.picture.about) : null;
  return (
    <article className="imagepage">
      <Back to={`/projects/${r.site.uuid}/images`}>{r.site.name}, all images</Back>
      <header className="row between wrap">
        <div>
          <h1>Image of {day(r.sensed_at)}</h1>
          <p className="lead">{satellite(image?.platform)}{r.recipe
            && <>, looked at for: {r.recipe.display_name}</>}</p>
        </div>
        <nav className="row" aria-label="Images before and after">
          {r.previous && <Link className="btn" replace to={`/runs/${r.previous.uuid}`}>
            <Icon name="left" size={16} />{day(r.previous.sensed_at)}</Link>}
          {r.next && <Link className="btn" replace to={`/runs/${r.next.uuid}`}>
            {day(r.next.sensed_at)}<Icon name="right" size={16} /></Link>}
        </nav>
      </header>
      {r.replaced_by && (
        <Notice tone="warn" title="Another result counts for this image">
          <p>It was scored more than once.{" "}
            <Link to={`/runs/${r.replaced_by}`}>See the result that counts</Link></p>
        </Notice>)}
      <Outcome r={r} />
      <div className="split">
        <Look r={r} />
        <aside>
          <Numbers r={r} />
          {about && <p className="small dim">{capital(about.plain)}. Every picture of this site is
            drawn with the same colours{about.scale && <> ({about.scale})</>}.</p>}
        </aside>
      </div>
      <Details r={r} />
    </article>
  );
}

function Outcome({ r }: { r: RunDetail }) {
  const s = r.summary;
  if (r.status === "failed")
    return (
      <Notice tone="bad" title="This image could not be scored">
        <p>{r.error?.error ?? "Something went wrong while reading it."}</p>
        <p>It says nothing about the ground: neither that something changed nor that nothing did.</p>
      </Notice>);
  if (r.status === "skipped" || s?.valid_pixels === 0)
    return (
      <Notice tone="warn" icon="hidden" title={s?.no_alert_reason === "misplaced"
        ? "This image does not show the site"
        : r.status === "skipped" ? "Too little could be seen" : "This image was not judged"}>
        <p>{dates(s?.no_alert_reason_text ?? r.image?.rejection_reason)}</p>
        <p>A change on this day would have gone unnoticed.</p>
      </Notice>);
  if (!r.alerts.length && s?.new_area_m2 && !s.no_alert_reason_text)
    return (
      <Notice title={`${area(s.new_area_m2)} differ from normal for the first time`}>
        <p>Snitch looked back at this image later, so it opened no event and told nobody. What the
          images after it would have made of this is worked out in
          the <Link to={`/projects/${r.site.uuid}/settings`}>settings of the site</Link>.</p>
      </Notice>);
  if (!r.alerts.length)
    return s?.changed_area_m2
      ? <Notice title="Nothing new">{s.no_alert_reason_text
        && <p>{dates(s.no_alert_reason_text)}</p>}</Notice>
      : <Notice tone="good" title="Nothing differs from normal">{s?.no_alert_reason_text
        && <p>{dates(s.no_alert_reason_text)}</p>}</Notice>;
  return (
    <section aria-label="Alerts from this image">
      <h2>{plural(r.alerts.length, "alert")} from this image</h2>
      <ul className="compact panel">{r.alerts.map((a) => (
        <li key={a.uuid}><Link to={`/alerts/${a.uuid}`}>
          <span className={`dot ${a.user_status === "new" ? "hit" : "off"}`} aria-hidden="true" />
          <span className="grow"><strong>{area(a.changed_area_m2)}</strong>
            {a.reason === "grew" && a.new_area_m2 ? `, ${area(a.new_area_m2)} of it new` : ""}
            <span className="small dim">{SEVERITY[a.severity]}</span></span>
          {a.user_status !== "new" && <Tag>{VERDICT[a.user_status]}</Tag>}
          <Icon name="right" size={16} />
        </Link></li>))}</ul>
    </section>
  );
}

function Look({ r }: { r: RunDetail }) {
  const go = useNavigate();
  const [shade, setShade] = useState("");
  const differs = r.status === "ok" && !!r.summary?.changed_area_m2;
  const { data } = useApi(() => differs ? api.changed(r.uuid) : Promise.resolve(null), [r.uuid]);
  // While the next image is on its way, this is still the ground of the one before.
  const ground = data?.run === r.uuid ? data.geometry : null;
  const outlines = useMemo(() => [
    ...(ground ? [{ id: "", geometry: ground, label: "Differs from normal",
                    faint: r.alerts.length > 0 }] : []),
    // Orange is what was news on this image, whatever was made of it since.
    ...r.alerts.map((a) => ({
      id: a.uuid, geometry: a.geometry,
      label: `${area(a.changed_area_m2)}, ${SEVERITY[a.severity]}` }))], [r, ground]);
  const partly = (r.summary?.valid_fraction ?? 1) < 0.999;
  // The number of a mask on one image means nothing on the next.
  const mask = shade === "all" ? r.mask_raster_id
    : r.masks.find((m) => m.label === shade)?.id ?? null;
  return (
    <section aria-label="The image on the map">
      <SiteMap aoi={r.site.aoi} picture={r.image?.picture} outlines={outlines} mask={mask}
               label={`Image of ${day(r.sensed_at)}`} onPick={(id) => go(`/alerts/${id}`)} />
      {!r.image?.picture && <p className="dim">No picture was kept of this image.</p>}
      {ground && <p className="small dim">Outlined: ground that differs from normal{
        r.alerts.length > 0 && ", in orange where that was news"}.</p>}
      {(partly || r.masks.length > 0) && r.mask_raster_id && (
        <label className="pickone"><span>Mark on the map</span>
          <select value={mask === null ? "" : shade} onChange={(e) => setShade(e.target.value)}>
            <option value="">Nothing</option>
            <option value="all">Everything that was left out</option>
            {r.masks.map((m) => <option key={m.id}>{m.label}</option>)}
          </select></label>)}
    </section>
  );
}

function Numbers({ r }: { r: RunDetail }) {
  const s = r.summary ?? {}, unit = s.polarity;
  const ok = r.status === "ok" && s.valid_pixels !== 0;
  return (
    <Facts items={[
      ["Visible", s.valid_fraction != null && `${percent(s.valid_fraction)} of the ${
        (s.scoreable_fraction ?? 1) < 0.99 ? "ground this method judges" : "site"}`],
      ["Left out", r.hidden.length > 0 && <ul className="bare">{r.hidden.map((h) =>
        <li key={h.label}>{h.label}: {percent(h.share)} of the site</li>)}</ul>],
      ["Differs from normal", ok && s.changed_area_m2 != null && <>{area(s.changed_area_m2)}
        {!!s.new_area_m2 && s.new_area_m2 < s.changed_area_m2
          && <span className="dim">, {area(s.new_area_m2)} of it for the first time</span>}</>],
      ["Strongest patch", ok && s.score_patch != null && `${score(s.score_patch, unit)} (reported ${
        unit === "lower_is_more_change" ? "below" : "above"} ${score(s.threshold, unit)})`],
      ["Compared with", r.learned_from && `${plural(r.learned_from.n, "image")} from ${
        day(r.learned_from.first)} to ${day(r.learned_from.last)}`],
      ["Kind", r.kind === "backtest" ? "Looked back at later. Nobody was told"
        : r.kind === "reanalysis" ? "Scored again with other settings" : null],
    ]} />
  );
}

function Details({ r }: { r: RunDetail }) {
  const shown = Object.entries(r.params).filter(([k]) => !k.startsWith("_"));
  const label = (key: string) => r.recipe?.settings.find((s) => s.key === key)?.label ?? key;
  return (
    <Fold title="Settings, numbers and files">
      <Facts items={[
        ["Image", r.scene_id], ["Taken", r.sensed_at && `${r.sensed_at.replace("T", ", ").slice(0, 17)} UTC`],
        ["Source", r.image?.source],
        ["Detector", `${r.detector_id} ${r.detector_version}`],
        ["Worked out", workedOut(r)],
        ...shown.map(([k, v]) => [label(k), Array.isArray(v) ? v.join(", ") : String(v)] as
          [string, string]),
        ["Everything about it", <a href={download.run(r.uuid)} download>
          <Icon name="download" size={15} /> Pictures, rasters and numbers (ZIP)</a>],
      ]} />
      {!!r.summary?.notes?.length && <ul className="plainlist">{r.summary.notes.map((n) =>
        <li key={n}>{n}</li>)}</ul>}
      {r.error?.traceback && <pre>{r.error.traceback}</pre>}
    </Fold>
  );
}
