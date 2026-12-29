import { useMemo, useState } from "react";
import { area } from "../format";
import type { Polarity, Recipe, RecipeSetting, Values } from "../types";
import { Field, Fold } from "./ui";

/** Settings of one method while somebody is changing them. Only what was touched is kept, so
 *  whatever else changes on the server in the meantime is not overwritten. */
export interface Draft {
  text: (s: RecipeSetting) => string;
  set: (key: string, text: string) => void;
  /** What differs from the current settings. */
  values: Values;
  errors: Record<string, string>;
  changed: boolean;
  reset: () => void;
}

const written = (value: unknown) =>
  value == null ? "" : Array.isArray(value) ? value.join(", ") : String(value);

function read(s: RecipeSetting, text: string): { value: unknown } | { error: string } {
  const t = text.trim();
  if (!t) return { error: s.kind === "date" ? "Choose a date." : "Enter a value." };
  if (s.kind === "number" || s.kind === "integer") {
    const n = Number(t);
    if (!Number.isFinite(n)) return { error: "Enter a number." };
    if (s.kind === "integer" && !Number.isInteger(n)) return { error: "Enter a whole number." };
    if (s.least !== null && n < s.least) return { error: `The least is ${s.least}.` };
    if (s.most !== null && n > s.most) return { error: `The most is ${s.most}.` };
    return { value: n };
  }
  if (s.kind === "list") {
    const parts = t.split(/[,;\s]+/).filter(Boolean).map(Number);
    return parts.some((n) => !Number.isFinite(n))
      ? { error: "Enter numbers with commas between them." } : { value: parts };
  }
  return { value: t };
}

export function useDraft(recipe: Recipe | undefined, now: Values): Draft {
  const [touched, setTouched] = useState<Record<string, string>>({});
  return useMemo(() => {
    const values: Values = {}, errors: Record<string, string> = {};
    for (const s of recipe?.settings ?? []) {
      const current = now[s.key] ?? s.default;
      if (!(s.key in touched)) {
        if (current == null) errors[s.key] = s.kind === "date" ? "Choose a date." : "Enter a value.";
        continue;
      }
      if (touched[s.key].trim() === written(current)) continue;
      const got = read(s, touched[s.key]);
      if ("error" in got) errors[s.key] = got.error;
      else if (written(got.value) !== written(current)) values[s.key] = got.value;
    }
    return {
      values, errors, changed: Object.keys(values).length > 0
        || Object.keys(errors).some((k) => k in touched),
      text: (s) => touched[s.key] ?? written(now[s.key] ?? s.default),
      set: (key, text) => setTouched((t) => ({ ...t, [key]: text })),
      reset: () => setTouched({}),
    };
  }, [recipe, now, touched]);
}

const ORIGIN = {
  literature: "a published value", statistical: "it follows from the statistics of the method",
  heuristic: "our own choice, not a published value",
} as const;

/** The settings of a method: the ones anybody can judge, and the others folded away. */
export function MethodFields({ recipe, draft, show }: {
  recipe: Recipe; draft: Draft;
  /** Show what is missing or wrong even where nothing was entered yet. */
  show?: boolean;
}) {
  const everyday = recipe.settings.filter((s) => s.everyday);
  const rest = recipe.settings.filter((s) => !s.everyday);
  const all = (list: RecipeSetting[]) => (
    <div className="fields">{list.map((s) => (
      <Setting key={s.key} s={s} recipe={recipe} draft={draft} show={show} />))}</div>);
  return (
    <>
      {all(everyday)}
      {rest.length > 0 && (
        <Fold title="More settings" open={rest.some((s) => draft.errors[s.key])}>
          <p className="dim">For people who know the method. The defaults are sound.</p>
          {all(rest)}
        </Fold>)}
    </>
  );
}

function Setting({ s, recipe, draft, show }: {
  s: RecipeSetting; recipe: Recipe; draft: Draft; show?: boolean;
}) {
  const [left, setLeft] = useState(false);
  const text = draft.text(s);
  const error = show || left ? draft.errors[s.key] : undefined;
  const common = (ids: { id: string }) => ({
    ...ids, value: text, onBlur: () => setLeft(true),
    onChange: (e: { target: { value: string } }) => draft.set(s.key, e.target.value) });
  return (
    <Field label={s.label} hint={s.unit || undefined} error={error}
           help={<Help s={s} recipe={recipe} text={text} />}>
      {(ids) => s.kind === "choice"
        ? <select {...common(ids)}>{s.choices.map((c) => <option key={c}>{c}</option>)}</select>
        : s.kind === "date"
        ? <input type="date" max={new Date().toISOString().slice(0, 10)} {...common(ids)} />
        : s.kind === "list" ? <input type="text" {...common(ids)} />
        : <input type="number" step={s.kind === "integer" ? 1 : "any"} min={s.least ?? undefined}
                 max={s.most ?? undefined} {...common(ids)}
                 onWheel={(e) => e.currentTarget.blur()} />}
    </Field>
  );
}

function Help({ s, recipe, text }: { s: RecipeSetting; recipe: Recipe; text: string }) {
  const std = s.default == null ? null
    : `Default: ${written(s.default)}${s.origin ? `, ${ORIGIN[s.origin]}` : ""}.`;
  if (s.key === "threshold")
    return <>{moreAlerts(recipe.polarity)} {std}{" "}
      <details className="about"><summary>What the number means</summary>{recipe.semantics}</details></>;
  const m2 = s.unit === "m²" && Number(text) > 0 ? Number(text) : null;
  return <>{s.help}{m2 && ` ${area(m2)} is about ${side(m2)} × ${side(m2)} m.`} {std}
    {s.relearn && " Changing it means learning afresh what is normal here."}</>;
}

const side = (m2: number) => Math.round(Math.sqrt(m2) / 5) * 5;

/** Which way is more sensitive depends on what the method measures. */
export const moreAlerts = (polarity: Polarity) =>
  `A ${polarity === "lower_is_more_change" ? "higher" : "lower"} number reports weaker changes `
  + "too, and raises more false alarms.";

/** What a method will do with these settings, in a sentence. */
export function inWords(recipe: Recipe, values: Values): string {
  const get = (key: string) => Number(values[key] ?? recipe.defaults[key]);
  const n = get("consecutive_confirmations"), m2 = get("min_mapping_unit_m2");
  const images = recipe.days_apart ? `images at least ${recipe.days_apart} days apart`
    : "clear images in a row";
  return `Reports patches of ${area(m2)} or more. ${n <= 1 ? "One image is enough to confirm a change."
    : n > 1 ? `${n} ${images} confirm a change${recipe.proof ? `, or fewer if ${recipe.proof}` : ""}.`
    : `A change is confirmed once ${recipe.proof}.`}`;
}
