import { useEffect, useMemo, useState, type FormEvent } from "react";
import { api, type MethodChange } from "../api";
import { Chart, usePeriod } from "../components/Chart";
import { inWords, MethodFields, useDraft, type Draft } from "../components/MethodFields";
import { About, Sees } from "../components/Recipes";
import { OrbitField, ScheduleField, type Pass } from "../components/SiteFields";
import {
  Confirm, Dialog, ErrorBox, Field, Fold, Icon, Loading, Notice, Spinner, Switch, Tag, type Tone,
} from "../components/ui";
import { day, plural, resting } from "../format";
import { useAction, useApi } from "../hooks";
import type {
  Method, Recipe, Rehearsal as Rehearsed, Result, SiteDetail, Supply, Values,
} from "../types";

type Props = { s: SiteDetail; onChange: (s: SiteDetail) => void; reload: () => void };

export default function SiteSettings({ s, onChange, reload }: Props) {
  const recipes = useApi(api.recipes, []);
  const [adding, setAdding] = useState<Recipe>();
  if (!recipes.data)
    return recipes.error ? <ErrorBox error={recipes.error} retry={recipes.reload} /> : <Loading />;
  const byId = Object.fromEntries(recipes.data.map((r) => [r.id, r]));
  const unused = recipes.data.filter((r) => !s.methods.some((m) => m.recipe_id === r.id));
  return (
    <div className="narrow">
      <h2>What to watch for</h2>
      {s.methods.map((m) => (
        <MethodCard key={m.id} s={s} m={m} recipe={byId[m.recipe_id]} reload={reload} />))}
      {unused.length > 0 && (
        <Fold title="Watch for something else as well" count={unused.length}>
          <ul className="choices">
            {unused.map((r) => (
              <li key={r.id}>
                <div className="grow"><strong>{r.display_name}</strong>
                  <p className="dim">{r.plain_question}</p>
                  <Sees recipe={r} /></div>
                <button type="button" className="btn" onClick={() => setAdding(r)}>
                  <Icon name="plus" size={16} />Add</button>
              </li>))}
          </ul>
        </Fold>)}
      <h2>The site</h2>
      <Basics s={s} byId={byId} onChange={onChange} />
      {adding && <AddMethod s={s} recipe={adding} onClose={() => setAdding(undefined)}
                            onDone={() => { setAdding(undefined); reload(); }} />}
    </div>
  );
}

// --- the site itself ----------------------------------------------------------------

function Basics({ s, byId, onChange }: {
  s: SiteDetail; byId: Record<string, Recipe>; onChange: (s: SiteDetail) => void;
}) {
  const { busy, error, run } = useAction();
  // Only what somebody has touched. Everything else follows the site, which may have been changed
  // in another window, and saving must not undo that.
  const [edits, setEdits] = useState<{ name?: string; notes?: string; cron?: string; pass?: Pass }>({});
  const edit = (e: typeof edits) => setEdits((old) => ({ ...old, ...e }));
  const name = edits.name ?? s.name, notes = edits.notes ?? s.description ?? "";
  const cron = edits.cron ?? s.schedule_cron;
  const pass = edits.pass ?? { orbit: s.s1_relative_orbit, direction: s.s1_pass_direction };
  const [saved, setSaved] = useState(false);
  const radar = s.methods.some((m) => byId[m.recipe_id]?.needs_orbit);
  const supply = useAction();
  const [found, setFound] = useState<Supply>();
  const moved = pass.orbit !== s.s1_relative_orbit;
  const changes: Values = {
    ...(name.trim() !== s.name && { name }),
    ...(notes.trim() !== (s.description ?? "") && { description: notes }),
    ...(cron !== s.schedule_cron && { schedule_cron: cron }),
    ...((moved || pass.direction !== s.s1_pass_direction) && {
      s1_relative_orbit: pass.orbit, s1_pass_direction: pass.direction }),
  };
  const changed = Object.keys(changes).length > 0;
  useEffect(() => { if (changed) setSaved(false); }, [changed]);

  const save = (e: FormEvent) => {
    e.preventDefault();
    void run("save", async () => {
      onChange(await api.changeSite(s.uuid, changes));
      setEdits({});
      setSaved(true);
    });
  };
  return (
    <form className="panel" onSubmit={save}>
      <Field label="Name">{(ids) => (
        <input type="text" {...ids} value={name} maxLength={120} required
               onChange={(e) => edit({ name: e.target.value })} />)}</Field>
      <Field label="Notes" hint="optional">{(ids) => (
        <textarea rows={2} {...ids} value={notes}
                  onChange={(e) => edit({ notes: e.target.value })} />)}
      </Field>
      <ScheduleField value={cron} onChange={(to) => edit({ cron: to })} />
      {radar && <>
        <OrbitField value={pass} onChange={(to) => edit({ pass: to })} found={found} />
        {!found?.radar && <p><button type="button" className="btn small" disabled={!!supply.busy}
          onClick={() => supply.run("orbits", async () => setFound(await api.supply(s.aoi)))}>
          {supply.busy && <Spinner />}See which orbits pass here</button></p>}
        {supply.error && <ErrorBox error={supply.error} />}
        {moved && <Notice tone="warn">The radar methods of this site will learn afresh what is
          normal, because images from the old orbit do not compare with those from the new
          one.</Notice>}
      </>}
      <p className="dim small">The area cannot be changed: results from before and after would not
        compare. Make a new site for a different area.</p>
      {error && <ErrorBox error={error} />}
      <div className="row">
        <button type="submit" className="btn primary" disabled={!changed || !!busy}>
          {busy === "save" && <Spinner />}Save</button>
        {saved && !changed && <span className="done" role="status">
          <Icon name="check" size={16} />Saved</span>}
      </div>
    </form>
  );
}

// --- one method -----------------------------------------------------------------------

/** What the switch beside it does not say yet. */
const STATE: Record<Method["state"], [string, Tone] | null> = {
  watching: null, off: null, learning: ["Learning", "info"], failed: ["Not working", "bad"],
};
const YEAR = 365 * 86_400_000;

/** Battle damage compares with the time before the fighting. That is what it is, and learning it
 *  again would not change it. */
const isFixed = (recipe: Recipe) => "war_start" in recipe.defaults;

function MethodCard({ s, m, recipe, reload }: {
  s: SiteDetail; m: Method; recipe: Recipe | undefined; reload: () => void;
}) {
  const stamp = [s.last_seen_at, s.work?.kind].join();
  const history = useApi(() => api.history(s.uuid, m.id), [m.id, stamp]);
  const draft = useDraft(recipe, m.params);
  const { busy, error, run, clear } = useAction();
  const [rescore, setRescore] = useState(false);
  const [asking, setAsking] = useState<"learn" | "remove">();
  const [note, setNote] = useState<string>();
  const [tried, setTried] = useState<Tried>();
  const items = history.data?.items ?? [];
  const past = items.filter((i) => i.status !== "failed").length;
  const wrong = Object.keys(draft.errors).length > 0;
  const state = m.state === "learning" && resting(s) ? null : STATE[m.state];
  const watched = m.state !== "off";

  const change = (what: string, body: MethodChange, done?: string) => run(what, async () => {
    const got = await api.changeMethod(s.uuid, m.id, body);
    if (what !== "on") { draft.reset(); setRescore(false); }    // those are not saved yet
    reload();
    setNote(got.relearning ? "Saved. Snitch is learning afresh what is normal here."
      : got.job_id ? "Saved. Past images are being scored again." : done);
  });
  const onOff = (
    <Switch checked={watched} disabled={!!busy} label={<>
      <span className="sr-only">Watch for {m.name}</span>
      <span aria-hidden="true">{watched ? "On" : "Off"}</span></>}
            onChange={(on) => change("on", { on }, on ? "Switched on." : "Switched off. Its "
              + "results stay on record.")} />);
  if (!recipe)
    return (
      <section className="panel method" aria-label={m.name}>
        <div className="row between top"><h3>{m.name}</h3>{onOff}</div>
        {(error || (watched && m.error)) && <ErrorBox error={(error || m.error)!} />}
      </section>);
  const fixed = isFixed(recipe);
  const old = m.baseline && Date.now() - Date.parse(m.baseline.to) > 1.5 * YEAR
    && s.status === "active" && !fixed;
  return (
    <section className="panel method" aria-label={m.name}>
      <div className="row between top">
        <div className="grow">
          <h3>{m.name}{state && <> <Tag tone={state[1]}>{state[0]}</Tag></>}</h3>
          <p className="dim">{m.question}</p>
        </div>
        {onOff}
      </div>
      {m.error && m.state === "failed" && <ErrorBox error={m.error} />}
      <p className="row wrap">
        <span>{inWords(recipe, { ...m.params, ...draft.values })}</span>
        {m.needs_baseline && (!m.baseline
          ? <span className="dim">Has not learned yet what is normal here.</span>
          : fixed
            ? <span className="dim">Compares with the images of {day(m.baseline.from)} to
                {" "}{day(m.baseline.to)}, from before the fighting.</span>
            : <span className="dim">Learned what is normal from images of {day(m.baseline.from)} to
                {" "}{day(m.baseline.to)}. <button type="button" className="link" onClick={() => setAsking("learn")}>
                Learn again</button></span>)}
      </p>
      {old && <Notice title="What is normal here was learned a while ago">
        <p>Land changes slowly even where nothing happens. Learning again from the latest images
          keeps false alarms down.</p></Notice>}

      <MethodFields recipe={recipe} draft={draft} />
      <Rehearsal key={m.id} s={s} m={m} items={items} draft={draft} tried={tried} onTried={setTried} />

      {(draft.changed || rescore) && past > 0 && (
        <label className="row top"><input type="checkbox" checked={rescore}
          onChange={(e) => setRescore(e.target.checked)} />
          <span>Score the past images again with these settings
            <span className="dim small block">Otherwise they count from the next image on. Old
              results stay on record, and nobody is notified about past images.</span></span>
        </label>)}
      {error && <ErrorBox error={error} />}
      <div className="row wrap">
        <button type="button" className="btn primary" disabled={!draft.changed || wrong || !!busy}
                onClick={() => change("save", { params: draft.values, rescore,
                  source: tried?.key === keyOf(draft) ? "calibrated" : "manual" }, "Saved.")}>
          {busy === "save" && <Spinner />}Save</button>
        {draft.changed && <button type="button" className="btn quiet" onClick={() => { draft.reset(); setRescore(false); }}>
          Discard</button>}
        {!draft.changed && past > 0 && (
          <button type="button" className="btn" disabled={!!busy || !!s.work} onClick={() =>
            change("rescore", { rescore: true })}>
            {busy === "rescore" && <Spinner />}Score past images again</button>)}
        {!items.length && s.methods.length > 1 && !history.loading
          && <button type="button" className="btn quiet" onClick={() => setAsking("remove")}>Remove</button>}
        {note && !draft.changed && <span className="done" role="status">
          <Icon name="check" size={16} />{note}</span>}
      </div>
      <LookBack s={s} m={m} reload={reload} fixed={fixed} />
      <Fold title="How it works and what it cannot do"><About recipe={recipe} /></Fold>

      {asking === "learn" && (
        <Confirm title="Learn again what is normal?" action="Learn again" busy={!!busy} error={error}
                 onClose={() => { setAsking(undefined); clear(); }}
                 onConfirm={async () => {
                   if (await run("learn", () => api.relearn(s.uuid, m.id))) {
                     setAsking(undefined); reload();
                   }
                 }}>
          <p>Snitch reads the images of about the last two years once more. Watching goes on in
            the meantime with what it knows.</p>
          <p><strong>Changes that have been there for long become normal.</strong> A building that
            went up last year will no longer stand out.</p>
        </Confirm>)}
      {asking === "remove" && (
        <Confirm title={`Remove ${m.name}?`} action="Remove" danger busy={!!busy} error={error}
                 onClose={() => { setAsking(undefined); clear(); }}
                 onConfirm={async () => {
                   if (await run("remove", () => api.removeMethod(s.uuid, m.id))) reload();
                 }}>
          <p>It has no results yet, so nothing is lost.</p>
        </Confirm>)}
    </section>
  );
}

type Tried = { key: string; result: Rehearsed };
const keyOf = (draft: Draft) => JSON.stringify(draft.values);

/** What the settings do, on the images scored so far: the only way to judge a number like
 *  3.0. The line moves with the draft; the events are counted on the server, by the rules
 *  that raise the alerts. */
function Rehearsal({ s, m, items, draft, tried, onTried }: {
  s: SiteDetail; m: Method; items: Result[]; draft: Draft; tried?: Tried;
  onTried: (t: Tried) => void;
}) {
  const { busy, error, run } = useAction();
  const limit = (draft.values.threshold as number | undefined) ?? m.threshold;
  const shown = useMemo(() => ({ ...m, threshold: limit }), [m, limit]);
  const scored = useMemo(() => items.filter((i) => i.status === "ok" && i.score !== null), [items]);
  /** Those of an earlier version may mean something else by the same number. */
  const alike = useMemo(() => scored.filter((i) => !i.older), [scored]);
  const { since, until, buttons } = usePeriod(items);
  if (!scored.length || limit === null) return null;
  if (!alike.length) return (
    <p className="dim">This method works differently now and has not judged any image yet. What
      other settings would have reported can be tried as soon as it has.</p>);
  const over = alike.filter((i) => m.polarity === "lower_is_more_change"
    ? i.score! < limit : i.score! > limit).length;
  const key = keyOf(draft), got = tried?.key === key ? tried.result : undefined;
  const isNew = Object.keys(draft.values).length > 0;
  const stricter = m.threshold !== null && (m.polarity === "lower_is_more_change"
    ? limit < m.threshold : limit > m.threshold);
  return (
    <div className="rehearsal">
      <p>{over} of the {plural(alike.length, "image")} scored so far{" "}
        {over === 1 ? "shows" : "show"} a change stronger than {isNew ? "this" : "the"} threshold.</p>
      {buttons}
      <Chart method={shown} items={items} measure="score" since={since} until={until}
             tried={got && { images: got.images, told: got.then.told }} />
      <div className="row wrap">
        <button type="button" className="btn" disabled={!!busy || Object.keys(draft.errors).length > 0}
                onClick={() => run("try", async () =>
                  onTried({ key, result: await api.rehearse(s.uuid, m.id, draft.values) }))}>
          {busy && <Spinner />}How many events would that be?</button>
        <span className="grow" role="status">{got && <Verdict got={got} isNew={isNew}
                                                                        stricter={stricter} />}</span>
      </div>
      {error && <ErrorBox error={error} />}
    </div>
  );
}

function Verdict({ got, isNew, stricter }: {
  got: Rehearsed; isNew: boolean; stricter: boolean;
}) {
  const { now, then } = got;
  if (!got.images.length) return <>The scores of these images are no longer on the disk.</>;
  return (
    <>
      <strong>{plural(then.events, "event")}</strong>
      {isNew && then.events !== now.events && ` instead of ${now.events}`} on the{" "}
      {plural(got.images.length, "image")} since {day(got.images[0])}
      {isNew && then.events === now.events && ", as many as with the current settings"}.
      {then.events > 0 && ` ${then.confirmed === then.events ? "All" : then.confirmed || "None"
        } confirmed.`}
      {stricter && then.events > now.events && " A stricter threshold can break one large or "
        + "lasting event into several."}
      {got.not_shown.length > 0 && <> This leaves out “{got.not_shown.join("”, “")}”: only scoring
        the past images again shows what that does.</>}
    </>
  );
}

function LookBack({ s, m, reload, fixed }: {
  s: SiteDetail; m: Method; reload: () => void; fixed: boolean;
}) {
  // 0 stands for all of it, where that has a beginning.
  const [years, setYears] = useState(fixed ? 0 : 2);
  const [note, setNote] = useState<string>();
  const { busy, error, run } = useAction();
  const at = s.work?.kind === "backtest" && s.work.methodology_id === m.id;
  const most = fixed ? (Date.now() - Date.parse(String(m.params.war_start))) / (365 * 864e5) : 9;
  return (
    <Fold title="Look back at earlier years">
      <p>Snitch scores the images of past years as if it had been watching then. The results show
        up in the chart above and count as images scored so far. Nobody is notified.</p>
      <div className="row wrap end">
        <label className="pickone"><span>Look back</span>
          <select value={years} onChange={(e) => setYears(+e.target.value)}>
            {fixed && <option value={0}>to the start of the fighting</option>}
            {[1, 2, 3, 5].filter((n) => n < most)
              .map((n) => <option key={n} value={n}>{plural(n, "year")}</option>)}
          </select></label>
        <button type="button" className="btn" disabled={!!busy || at} onClick={() => run("back", async () => {
          const got = await api.lookBack(s.uuid, m.id, years || undefined);
          setNote(got.warning ?? "Started. New images go first in the meantime.");
          reload();
        })}>{(busy || at) && <Spinner />}{at ? "Looking back" : "Start"}</button>
      </div>
      {note && <p className="dim" role="status">{note}</p>}
      {error && <ErrorBox error={error} />}
    </Fold>
  );
}

function AddMethod({ s, recipe, onClose, onDone }: {
  s: SiteDetail; recipe: Recipe; onClose: () => void; onDone: () => void;
}) {
  const none = useMemo(() => ({}), []);
  const draft = useDraft(recipe, none);
  const [tried, setTried] = useState(false);
  const { busy, error, run } = useAction();
  const wants = recipe.needs_orbit && !s.s1_relative_orbit;
  const supply = useApi(() => wants ? api.supply(s.aoi) : Promise.resolve(null), []);
  const best = supply.data?.radar?.orbits[0];
  const [pass, setPass] = useState<Pass>();
  const now = pass ?? { orbit: best?.relative_orbit ?? null,
                        direction: best?.pass_direction ?? null };
  const add = () => {
    setTried(true);
    if (Object.keys(draft.errors).length || (wants && !now.orbit)) return;
    void run("add", async () => {
      await api.addMethod(s.uuid, { recipe_id: recipe.id, params: draft.values,
        ...(wants && { s1_relative_orbit: now.orbit!, s1_pass_direction: now.direction ?? undefined }) });
      onDone();
    });
  };
  return (
    <Dialog title={`Also watch for: ${recipe.display_name}`} wide onClose={onClose} actions={<>
      <button type="button" className="btn" onClick={onClose}>Cancel</button>
      <button type="button" className="btn primary" disabled={!!busy || (wants && supply.loading)} onClick={add}>
        {busy && <Spinner />}Add</button></>}>
      <p>{recipe.plain_question} {recipe.needs_baseline
        && "It first learns on its own what is normal here; the other methods carry on."}</p>
      <MethodFields recipe={recipe} draft={draft} show={tried} />
      {wants && (supply.loading ? <Loading what="Looking up the radar orbits" />
        : <OrbitField value={now} onChange={setPass} found={supply.data}
                      error={tried && !now.orbit ? "Radar needs an orbit." : undefined} />)}
      {supply.error && <ErrorBox error={supply.error} retry={supply.reload} />}
      {error && <ErrorBox error={error} />}
      <Fold title="How it works and what it cannot do"><About recipe={recipe} /></Fold>
    </Dialog>
  );
}
