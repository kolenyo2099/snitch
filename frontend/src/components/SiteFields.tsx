import { useState } from "react";
import { capital, percent, plural, schedule } from "../format";
import type { Orbit, Supply } from "../types";
import { Field, Notice } from "./ui";

export const DAILY = "23 3 * * *";
const PRESETS = [DAILY, "23 */6 * * *", "23 3 * * 1"];

/** How often to ask for new images. */
export function ScheduleField({ value, onChange, error }: {
  value: string; onChange: (cron: string) => void; error?: string;
}) {
  const [own, setOwn] = useState(false);
  const options = PRESETS.includes(value) || own ? PRESETS : [value, ...PRESETS];
  return (
    <>
      <Field label="How often to look for new images" error={own ? undefined : error}
             help={"The satellites pass every few days. A daily look finds each image within a "
               + "day of its release and costs one small request."}>
        {(ids) => (
          <select {...ids} value={own ? "own" : value} onChange={(e) => {
            setOwn(e.target.value === "own");
            if (e.target.value !== "own") onChange(e.target.value);
          }}>
            {options.map((c) => (
              <option key={c} value={c}>{schedule(c)}{c === DAILY ? " (recommended)" : ""}</option>))}
            <option value="own">Another schedule…</option>
          </select>)}
      </Field>
      {own && (
        <Field label="Schedule" hint="cron, in UTC" error={error}
               help="Minute, hour, day of the month, month, weekday. 0 6 * * 1,4 is Monday and Thursday at 06:00.">
          {(ids) => <input type="text" {...ids} value={value} spellCheck={false}
                           onChange={(e) => onChange(e.target.value)} />}
        </Field>)}
    </>
  );
}

export type Pass = { orbit: number | null; direction: Orbit["pass_direction"] | null };

const describe = (o: Orbit) => `Orbit ${o.relative_orbit}, ${o.pass_direction.toLowerCase()}: `
  + `${plural(o.images_per_90_days, "image")} in 90 days`
  + (o.covers < 0.95 ? `, but it sees only ${percent(o.covers)} of the site` : "");

/** From which side radar looks at the site. Images from different orbits cannot be compared. */
export function OrbitField({ value, onChange, found, error }: {
  value: Pass; onChange: (p: Pass) => void; error?: string;
  /** What looking up the orbits has brought, once it has. */
  found?: Supply | null;
}) {
  const orbits = found?.radar?.orbits;
  const help = "Radar looks at the ground from the side. Only images taken from the same orbit "
    + "can be compared, so one is used throughout.";
  if (orbits?.length) {
    const known = orbits.some((o) => o.relative_orbit === value.orbit);
    return (
      <Field label="Radar orbit" help={help} error={error}>
        {(ids) => (
          <select {...ids} value={value.orbit ?? ""} onChange={(e) => {
            const o = orbits.find((x) => x.relative_orbit === +e.target.value);
            if (o) onChange({ orbit: o.relative_orbit, direction: o.pass_direction });
          }}>
            {!known && <option value={value.orbit ?? ""} disabled={value.orbit === null}>
              {value.orbit === null ? "Choose an orbit" : `Orbit ${value.orbit}, no recent images`}
            </option>}
            {orbits.map((o, i) => (
              <option key={o.relative_orbit} value={o.relative_orbit}>
                {describe(o)}{i === 0 ? " (best)" : ""}</option>))}
          </select>)}
      </Field>
    );
  }
  return (<>
    {found && <Notice tone="warn" title={orbits ? "Radar has not seen this place lately"
      : "The orbits could not be looked up"}>
      <p>{orbits ? "The archive has no radar image of it from the last 90 days. Radar methods will "
        + "have nothing to look at here."
        : `The radar archive did not answer (${found.errors.radar ?? "no reason given"}). Try again `
        + "later, or fill in the orbit yourself if you know it."}</p></Notice>}
    <div className="fields">
      <Field label="Radar orbit" hint="1 to 175" help={help} error={error}>
        {(ids) => <input type="number" min={1} max={175} {...ids} value={value.orbit ?? ""}
          onChange={(e) => onChange({ ...value, orbit: e.target.value ? +e.target.value : null })} />}
      </Field>
      <Field label="Direction of flight">
        {(ids) => (
          <select {...ids} value={value.direction ?? ""} onChange={(e) =>
            onChange({ ...value, direction: (e.target.value || null) as Pass["direction"] })}>
            <option value="">Not known</option>
            {(["ASCENDING", "DESCENDING"] as const).map((d) => (
              <option key={d} value={d}>{capital(d.toLowerCase())}</option>))}
          </select>)}
      </Field>
    </div>
  </>);
}
