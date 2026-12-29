import { useCallback, useEffect, useMemo, useState, type FormEvent, type ReactNode }
  from "react";
import { useNavigate } from "react-router";
import { api, type ApiError } from "../api";
import { inWords, MethodFields, useDraft } from "../components/MethodFields";
import { About, Sees } from "../components/Recipes";
import { DAILY, OrbitField, ScheduleField, type Pass } from "../components/SiteFields";
import { ErrorBox, Field, Fold, Icon, Loading, Notice, Spinner } from "../components/ui";
import { km2, plural } from "../format";
import { readArea } from "../geometry";
import { useAction, useApi, useTitle } from "../hooks";
import { DrawMap } from "../map";
import type { AreaPreview, Recipe, Shape, Supply, Values } from "../types";

/** What people most often want to know, first. */
const ORDER = ["vegetation_loss_optical", "construction_optical", "flood_radar",
  "burn_severity_optical", "water_extent_optical", "general_change_optical",
  "site_activity_radar", "forest_disturbance_radar", "battle_damage_radar"];
const rank = (r: Recipe) => (ORDER.indexOf(r.id) + ORDER.length + 1) % (ORDER.length + 1);

type Settings = Record<string, { values: Values; wrong: boolean }>;

export default function NewSite() {
  useTitle("New site");
  const go = useNavigate();
  const recipes = useApi(api.recipes, []);
  const [shape, setShape] = useState<Shape | null>(null);
  const { area, supply, asking, problem, again } = useArea(shape);
  const [chosen, setChosen] = useState<string[]>([]);
  const [settings, setSettings] = useState<Settings>({});
  const [name, setName] = useState("");
  const [suggested, setSuggested] = useState("");
  const [cron, setCron] = useState(DAILY);
  const [picked, setPicked] = useState<Pass>();
  const [tried, setTried] = useState(false);
  const { busy, error, run } = useAction();
  useEffect(() => setPicked(undefined), [shape]);

  const report = useCallback((id: string, values: Values, wrong: boolean) =>
    setSettings((s) => ({ ...s, [id]: { values, wrong } })), []);
  const all = [...(recipes.data ?? [])].sort((a, b) => rank(a) - rank(b));
  const methods = all.filter((r) => chosen.includes(r.id));
  const radar = methods.some((r) => r.needs_orbit);
  const best = supply?.radar?.orbits[0];
  const pass = picked ?? { orbit: best?.relative_orbit ?? null,
                           direction: best?.pass_direction ?? null };
  const title = (name || suggested).trim();
  const missing = [
    !shape && "an area", area?.too_large && "a smaller area", !methods.length && "what to watch for",
    methods.some((r) => settings[r.id]?.wrong) && "a setting marked in red",
    radar && !pass.orbit && !asking && "a radar orbit", !title && "a name",
  ].filter((m): m is string => !!m);

  const start = (e: FormEvent) => {
    e.preventDefault();
    setTried(true);
    if (missing.length) return;
    void run("start", async () => {
      const site = await api.createSite({
        // The server reads the area once more, so nobody has to wait for the preview.
        name: title, aoi_geojson: area?.aoi ?? shape!, start: true,
        methods: methods.map((r) => ({ recipe_id: r.id, params: settings[r.id]?.values ?? {} })),
        schedule_cron: cron === DAILY ? undefined : cron,
        ...(radar && { s1_relative_orbit: pass.orbit!,
                       s1_pass_direction: pass.direction ?? undefined }),
      });
      go(`/projects/${site.uuid}`, { replace: true });
    });
  };
  return (
    <form className="newsite" onSubmit={start} noValidate>
      <h1>Watch a new site</h1>

      <Step n={1} title="Where">
        <DrawMap value={shape} onDraw={setShape} onPlace={setSuggested} />
        <FromText onArea={setShape} />
        {problem && <ErrorBox error={problem} retry={again} />}
        {area && <Seen area={area} supply={supply} asking={asking}
                       optical={methods.some((r) => r.sensor === "S2")} />}
      </Step>

      <Step n={2} title="What to watch for">
        <p className="dim">Choose one or more. Each one learns on its own what is normal there and
          is reported on its own.</p>
        {recipes.error && <ErrorBox error={recipes.error} retry={recipes.reload} />}
        {!recipes.data && !recipes.error && <Loading />}
        <ul className="cards">{all.map((r) => (
          <Choice key={r.id} recipe={r} on={chosen.includes(r.id)} show={tried} report={report}
                  onChange={(on) => setChosen((c) => on ? [...c, r.id]
                    : c.filter((id) => id !== r.id))} />))}</ul>
      </Step>

      <Step n={3} title="Name and schedule">
        <Field label="Name" error={tried && !title ? "Give the site a name." : undefined}>
          {(ids) => <input type="text" {...ids} maxLength={120} value={name}
                           placeholder={suggested || "For example: North harbour"}
                           onChange={(e) => setName(e.target.value)} />}
        </Field>
        <ScheduleField value={cron} onChange={setCron} />
        {radar && (asking ? <Loading what="Looking up the radar orbits" />
          : <OrbitField value={pass} onChange={setPicked} found={supply}
                        error={tried && !pass.orbit ? "Radar needs an orbit." : undefined} />)}
      </Step>

      <footer className="finish">
        {tried && missing.length > 0 && <p className="error" role="alert">Still needed: {
          missing.join(", ")}.</p>}
        {error && <ErrorBox error={error} />}
        <button type="submit" className="btn primary big" disabled={!!busy || (radar && asking)}>
          {busy ? <Spinner /> : <Icon name="eye" />}Start watching</button>
        <p className="dim">Snitch first learns from past images what is normal there. That takes a
          while. You can close this page, and pause or change everything later except the area.</p>
      </footer>
    </form>
  );
}

function Step({ n, title, children }: { n: number; title: string; children: ReactNode }) {
  return (
    <section className="step">
      <h2><span className="n" aria-hidden="true">{n}</span>{title}</h2>
      {children}
    </section>
  );
}

/** What the server makes of the area, and how often satellites see it. */
function useArea(shape: Shape | null) {
  const [area, setArea] = useState<AreaPreview>();
  const [supply, setSupply] = useState<Supply>();
  const [asking, setAsking] = useState(false);
  const [problem, setProblem] = useState<string>();
  const [turn, setTurn] = useState(0);
  useEffect(() => {
    setArea(undefined); setSupply(undefined); setProblem(undefined); setAsking(!!shape);
    if (!shape) return;
    const stop = new AbortController();
    void (async () => {
      try {
        const read = await api.preview(shape, stop.signal);
        if (stop.signal.aborted) return;
        setArea(read);
        if (read.too_large) return;
        const got = await api.supply(read.aoi, stop.signal).catch((e: ApiError) => (
          { optical: null, radar: null, errors: { optical: e.message, radar: e.message } }));
        if (!stop.signal.aborted) setSupply(got);
      } catch (e) {
        if (!stop.signal.aborted) setProblem((e as Error).message);
      } finally {
        if (!stop.signal.aborted) setAsking(false);
      }
    })();
    return () => stop.abort();
  }, [shape, turn]);
  return { area, supply, asking, problem, again: () => setTurn((n) => n + 1) };
}

function Seen({ area, supply, asking, optical }: {
  area: AreaPreview; supply?: Supply; asking: boolean; optical: boolean;
}) {
  if (area.too_large)
    return <Notice tone="bad" title="This is too large for one site"><p>{area.too_large}</p></Notice>;
  const o = supply?.optical, r = supply?.radar;
  return (
    <div className="seen" role="status">
      <p><strong>{km2(area.area_km2)}</strong>{area.slow
        && ". That is large: learning and looking back will take hours."}</p>
      {asking && <Loading what="Asking the archives how often this place is seen" />}
      {o && <p>Photographs: {o.images_per_year
        ? <>about {plural(o.images_per_year, "image")} a year, {o.clear_per_year} of them mostly free
            of cloud.</>
        : "none. The satellite does not cover this place, so methods that need clear sky will not work here."
      }</p>}
      {r && <p>Radar: {r.orbits.length
        ? `${plural(r.orbits[0].images_per_90_days, "image")} in the last 90 days from the best orbit.`
        : "no image in the last 90 days. Radar methods will not work here."}</p>}
      {supply && Object.entries(supply.errors).map(([what, why]) => (
        <p key={what} className="dim">{what === "radar" ? "Radar" : "Photographs"}: the archive did
          not answer ({why}). You can go on.</p>))}
      {o && optical && o.images_per_year > 0 && o.clear_per_year < 15 && (
        <Notice tone="warn" title="Clouds will often hide this place">
          <p>A change may only be seen weeks later. Methods marked “Sees through cloud” work here
            all year.</p></Notice>)}
    </div>
  );
}

function Choice({ recipe, on, onChange, report, show }: {
  recipe: Recipe; on: boolean; onChange: (on: boolean) => void; show: boolean;
  report: (id: string, values: Values, wrong: boolean) => void;
}) {
  const none = useMemo(() => ({}), []);
  const draft = useDraft(recipe, none);
  const wrong = Object.keys(draft.errors).length > 0;
  useEffect(() => report(recipe.id, draft.values, wrong), [recipe.id, draft, wrong, report]);
  // Something only the person setting it up can know, such as when the fighting began.
  const asks = recipe.settings.some((s) => s.everyday && s.default == null);
  return (
    <li className={`card${on ? " on" : ""}${recipe.missing ? " off" : ""}`}>
      <label>
        <input type="checkbox" checked={on} disabled={!!recipe.missing}
               onChange={(e) => onChange(e.target.checked)} />
        <span className="grow"><strong>{recipe.display_name}</strong>
          <span className="dim block">{recipe.plain_question}</span></span>
      </label>
      <Sees recipe={recipe} />
      {recipe.missing && <p className="small">Not set up: it needs {recipe.missing}. The README says
        how to set it up.</p>}
      {on && (
        <div className="chosen">
          <p>{inWords(recipe, draft.values)}</p>
          {asks ? <MethodFields recipe={recipe} draft={draft} show={show} />
            : <Fold title="Adjust" open={wrong && show}>
                <MethodFields recipe={recipe} draft={draft} show={show} /></Fold>}
          <Fold title="How it works and what it cannot do"><About recipe={recipe} /></Fold>
        </div>)}
    </li>
  );
}

/** An area from a file or the clipboard. */
function FromText({ onArea }: { onArea: (shape: Shape) => void }) {
  const [text, setText] = useState("");
  const { busy, error, run } = useAction();
  const use = (content: string) => run("area", async () => {
    onArea((await api.preview(readArea(content))).aoi);
    setText("");
  });
  return (
    <Fold title="Use a file or paste an area">
      <div className="row wrap">
        <label className="btn file"><Icon name="upload" size={16} />Choose a file
          <input type="file" accept=".geojson,.json,.kml,application/geo+json,application/json"
                 onChange={async (e) => {
                   const input = e.target, chosen = input.files?.[0];
                   if (chosen) await use(await chosen.text());
                   input.value = "";
                 }} /></label>
        <span className="dim">GeoJSON or KML, in longitude and latitude</span>
      </div>
      <Field label="Or paste GeoJSON or KML">{(ids) => (
        <textarea rows={4} className="mono" spellCheck={false} {...ids} value={text}
                  onChange={(e) => setText(e.target.value)} />)}</Field>
      <button type="button" className="btn" disabled={!text.trim() || !!busy}
              onClick={() => use(text)}>{busy && <Spinner />}Use this area</button>
      {error && <ErrorBox error={error} />}
    </Fold>
  );
}
