/** What the API sends. The words are the ones used on screen: a site is a place, a method
 *  is what to watch it for, an event is one change on one piece of ground, and an alert is
 *  one moment at which there was news about it. */

export type Point = [number, number];
export type Shape =
  | { type: "Polygon"; coordinates: Point[][] }
  | { type: "MultiPolygon"; coordinates: Point[][][] };

export type Level = "watching" | "learning" | "attention" | "blind" | "paused" | "setup";
export type Severity = "low" | "medium" | "high";
export type Verdict = "new" | "true" | "false" | "unclear" | "acknowledged";
export type Polarity = "higher_is_more_change" | "lower_is_more_change";
export type Named = { uuid: string; name: string };

export interface Problem {
  code: string;
  title: string;
  message: string;
  remedy: string | null;
  severity: "info" | "warning" | "error";
  /** A change could go unnoticed because of it. */
  blocking: boolean;
  since: string;
  last_seen_at: string;
  n: number;
  ids: number[];
  site: Named | null;
}

export interface Work {
  kind: "poll" | "run" | "baseline" | "backtest" | "reanalyse" | string;
  running: boolean;
  since: string;
  done: number | null;
  total: number | null;
  note: string | null;
  error: string | null;
  methodology_id: number | null;
}

export type Values = Record<string, unknown>;

export interface Method {
  id: number;
  recipe_id: string;
  recipe_version: string;
  name: string;
  question: string | null;
  sensor: "S1" | "S2" | null;
  units: string | null;
  polarity: Polarity | null;
  semantics: string | null;
  threshold: number | null;
  params: Values;
  state: "off" | "failed" | "watching" | "learning";
  error: string | null;
  baseline: { from: string; to: string } | null;
  needs_baseline: boolean;
  /** Only in the overview. */
  recent?: { t: string; alert: boolean; area: number }[];
}

export interface Site {
  uuid: string;
  name: string;
  description: string | null;
  status: "active" | "paused" | "draft" | "calibrating";
  area_km2: number;
  aoi: Shape;
  center: Point;
  schedule_cron: string;
  state: { level: Level; title: string; text: string | null };
  last_seen_at: string | null;
  last_checked_at: string | null;
  next_check_at: string | null;
  picture: number | null;
  open_events: number;
  to_review: number;
  methods: Method[];
  problems: Problem[];
  work: Work | null;
}

/** One site on its own page: the same, and what can be changed about it. */
export interface SiteDetail extends Site {
  created_at: string;
  s1_relative_orbit: number | null;
  s1_pass_direction: "ASCENDING" | "DESCENDING" | null;
}

/** Not judged: the method has stopped looking at this ground, for example because no trees
 *  stand there. */
export type Now = "seen" | "faint" | "hidden" | "gone" | "unjudged";
export interface Caveat { code: string; label: string; text: string }

/** A picture of a change and its surroundings, with a caption drawn below it. Older ones do
 *  not say when they were taken or how large the picture above the caption is. */
export interface Chip {
  id: number; taken: string | null; about: string | null; size: [number, number] | null;
}

export interface Pictures { before: Chip | null; after: Chip | null; outlined: Chip | null }

export interface SiteEvent {
  id: number;
  state: "open" | "closed";
  opened_at: string;
  closed_at: string | null;
  last_seen_at: string;
  /** What the latest image that could tell showed on this ground, and how many could not
   *  since. */
  now: Now;
  now_at: string;
  blind_since: number;
  user_status: Verdict;
  user_note: string | null;
  decided_at: string | null;
  confidence: "confirmed" | "provisional";
  /** The same in words, and what it rests on. A confirmed change can have grown in a way that
   *  is not confirmed yet. */
  certainty: { label: string; text: string };
  severity: Severity;
  severity_basis: string | null;
  headline: string;
  area_m2: number;
  new_area_m2: number | null;
  largest_area_m2: number | null;
  /** Whether that is confirmed, and not what a single image showed. */
  largest_confirmed: boolean;
  /** The alert that stands for it as it is now, which is also the address of the event. */
  alert: string;
  sensed_at: string;
  reason: string;
  n_alerts: number;
  caveats: Caveat[];
  pictures: Pictures;
  /** Only for what radar found, whose own pictures are hard to read. Whether Snitch is
   *  looking for some right now is said for a single event, not in lists. */
  photographs: (Pictures & {
    looked_at: string | null; error: string | null; looking?: boolean;
  }) | null;
  location: { lon: number; lat: number } | null;
  part: string | null;
  site: Named;
  method: {
    id: number; recipe_id: string | null; name: string;
    units: string | null; polarity: Polarity | null;
  };
  geometry?: Shape;
}

export interface Message {
  channel: string; status: "sent" | "failed" | "waiting" | "skipped"; reason: string | null;
  error: string | null; at: string;
}
export interface EventAlert {
  uuid: string; sensed_at: string; raised_at: string; headline: string; reason: string;
  confidence: "confirmed" | "provisional"; severity: Severity; area_m2: number;
  new_area_m2: number | null; messages: Message[];
}
export interface Sighting { t: string; state: Now; area: number | null; run: string }

export interface AlertDetail {
  uuid: string;
  sensed_at: string;
  raised_at: string;
  score: number;
  threshold: number;
  changed_area_m2: number;
  changed_fraction: number;
  geometry: Shape;
  direction: Record<string, number> | null;
  explanation_text: string;
  explanation_llm: string | null;
  run: Run;
  recipe: Recipe | null;
  site: Named & { status: string; aoi: Shape };
  event: (SiteEvent & {
    alerts: EventAlert[];
    sightings: Sighting[];
    /** The last clear look at this ground without the change, and the first one with it. The
     *  latter has a run of its own only if it is older than the first alert. `likely`: single
     *  images show it only faintly, so all of them were weighed against each other. `trees`: radar
     *  can miss felled ones for months, so the look without the change is a photograph. */
    happened: { after: { t: string; run: string | null } | null;
                by: { t: string; run: string | null }; likely: boolean; trees: boolean };
  }) | null;
  replaced_by: { run: string; alert: string | null } | null;
}

export interface Summary {
  changed_area_m2?: number;
  new_area_m2?: number;
  score_patch?: number;
  threshold?: number;
  valid_fraction?: number;
  n_components?: number;
  largest_component_m2?: number;
  direction?: Record<string, number> | null;
  units?: string;
  polarity?: Polarity;
  notes?: string[];
  aux?: { mask_layers?: Record<string, number> } & Record<string, unknown>;
  /** The share of the site that the method ever judges. ``valid_fraction`` is a share of this. */
  scoreable_fraction?: number;
  mask_summary?: Record<string, number>;
  /** Ground that got a score. With none of it, the result says nothing about this image. */
  valid_pixels?: number;
  no_alert_reason?: string | null;
  no_alert_reason_text?: string | null;
}

export interface Run {
  uuid: string;
  kind: "forward" | "backtest" | "reanalysis";
  status: "ok" | "skipped" | "failed";
  detector_id: string;
  detector_version: string;
  compute_backend: string;
  params: Values;
  summary: Summary | null;
  error: { error: string; traceback?: string } | null;
  mask_raster_id: number | null;
  score_raster_id: number | null;
  sensed_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  scene_id: string | null;
}

export type Corners = [Point, Point, Point, Point];
export interface Picture { id: number; corners: Corners; about: string }

export interface RunDetail extends Run {
  site: Named & { aoi: Shape };
  recipe: Recipe | null;
  alerts: {
    uuid: string; severity: Severity; confidence: string; reason: string;
    changed_area_m2: number; new_area_m2: number | null; user_status: Verdict;
    incident_id: number | null; geometry: Shape;
  }[];
  replaced_by: string | null;
  image: {
    scene_id: string; platform: string | null; source: string; status: string;
    valid_fraction: number | null; rejection_reason: string | null; picture: Picture | null;
  } | null;
  /** Where each mask took ground away, as rasters to lay on the map. */
  masks: { id: number; label: string }[];
  /** What kept ground from being judged, and how much of the site that was. */
  hidden: { label: string; share: number }[];
  learned_from: { n: number; first: string; last: string } | null;
  previous: { uuid: string; sensed_at: string } | null;
  next: { uuid: string; sensed_at: string } | null;
}

/** What the alert rules make of the stored scores, with nothing written. */
export interface Rehearsal {
  /** When the images were taken that it went by, oldest first. */
  images: string[];
  now: Rehearsed; then: Rehearsed;
  /** Changed settings that this leaves out, because they change the scores themselves. */
  not_shown: string[];
}
export interface Rehearsed { events: number; confirmed: number; told: string[] }

/** What one method made of one image. */
export interface Result {
  run: string;
  t: string;
  status: "ok" | "skipped" | "failed";
  kind: Run["kind"];
  satellite: string | null;
  visible: number | null;
  area: number | null;
  new_area: number | null;
  score: number | null;
  threshold: number | null;
  reason: string | null;
  reason_text: string | null;
  picture: number | null;
  alert: string | null;
  alerts: string[];
  /** By an earlier version of the method that measured something else: not to be compared. */
  older: boolean;
}

export interface SatelliteImage {
  scene_id: string;
  t: string;
  satellite: string | null;
  source: string | null;
  visible: number | null;
  status: "usable" | "partial" | "rejected" | "misplaced" | "failed";
  reason: string | null;
  picture: Picture | null;
  results: (Result & { method: number })[];
}

export interface Page<T> { items: T[]; next_cursor: string | null }

export interface Overview {
  at: string;
  sites: Site[];
  problems: Problem[];
  review: SiteEvent[];
  to_review: number;
  /** Changes that only one image showed so far. */
  early: number;
  channels: string[];
}

export interface RecipeSetting {
  key: string;
  label: string;
  kind: "number" | "integer" | "date" | "choice" | "list" | "boolean" | string;
  unit: string;
  help: string;
  least: number | null;
  most: number | null;
  choices: string[];
  everyday: boolean;
  default: unknown;
  origin: "literature" | "statistical" | "heuristic" | null;
  /** Changing it means learning again what is normal. */
  relearn: boolean;
}

export interface Recipe {
  id: string;
  version: string;
  display_name: string;
  plain_question: string;
  sensor: "S1" | "S2";
  secondary_sensor?: "S1";
  resolution_m: number;
  defaults: Values;
  limitations: string[];
  /** How the method works, in plain words. */
  how: string;
  reference: { citation?: string; url: string; note?: string } & Record<string, unknown>;
  settings: RecipeSetting[];
  units: string;
  polarity: Polarity;
  semantics: string;
  needs_baseline: boolean;
  needs_orbit: boolean;
  /** How far apart two images have to be to confirm each other. 0 if it does not matter. */
  days_apart: number;
  /** What the method itself takes for proof, going on from "once". It can take the place of
   *  counting images. */
  proof: string | null;
}

export interface Orbit {
  relative_orbit: number;
  pass_direction: "ASCENDING" | "DESCENDING";
  images_per_90_days: number;
  covers: number;
}
export interface Supply {
  errors: Record<string, string>;
  optical: { source: string; images_per_year: number; clear_per_year: number } | null;
  radar: { source: string; orbits: Orbit[] } | null;
}
export interface AreaPreview {
  aoi: Shape; area_km2: number; slow: boolean;
  /** What the worker needs for it. */
  memory_gb: number;
  /** Why no image could be read for this area, or null. */
  too_large: string | null;
}

export interface Setting {
  value: unknown;
  /** For secrets, which are never sent: whether there is one. */
  set: boolean | null;
  default: unknown;
  type: "str" | "int" | "float" | "bool" | "list" | string;
  label: string;
  help: string;
  secret: boolean;
  choices: string[];
  minimum: number | null; maximum: number | null;
  env: string | null;
  readOnly: boolean;
}
export type Settings = Record<string, Setting>;

export interface Channel {
  id: string;
  enabled: boolean;
  last: { status: "sent" | "failed"; error: string | null; at: string } | null;
}

export interface Health {
  worker: { ok: boolean; last_seen_at: string | null; hint: string | null };
  problems: Problem[];
  adapters: { adapter: string; ok: boolean; status?: number; error?: string }[] | null;
  credentials: Record<string, Record<string, boolean>>;
  storage: { artifact_bytes: number; disk_free_bytes: number; gc_enabled: boolean };
}
