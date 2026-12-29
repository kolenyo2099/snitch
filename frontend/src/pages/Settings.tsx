import { useMemo, useState, type FormEvent, type ReactNode } from "react";
import { api } from "../api";
import { Commands, Problems } from "../components/Problems";
import {
  Confirm, ErrorBox, Facts, Field, Fold, Icon, Loading, Notice, Spinner, Switch, Tag,
} from "../components/ui";
import { ago, bytes, capital, CHANNEL, moment, plural } from "../format";
import { useAction, useApi, useTitle } from "../hooks";
import type { Channel, Health, Setting, Settings as All, Values } from "../types";

const RULES = ["alerts.notify_min_severity", "alerts.notify_first_sighting",
  "alerts.notification_cooldown_hours", "alerts.notify_problems", "alerts.sign_of_life_days"];
const ACCESS = ["ui.base_url", "ui.password", "ui.trust_local"];
const SOURCES = ["earthsearch", "planetary"];
const STORAGE = ["storage.max_artifact_gb", "storage.gc_enabled"];
const CHANNELS = {
  "Without an account": ["ntfy", "desktop", "webhook"],
  "With an account you have": ["email", "slack", "matrix"],
};

/** Settings while they are being changed. Nothing counts until it is saved. */
interface Form {
  keys: All;
  /** What the control shows: the text as it was typed, or else the setting itself. */
  value: (key: string) => unknown;
  /** ``null`` removes a saved secret. An empty field only keeps it. */
  set: (key: string, value: unknown) => void;
  removed: (key: string) => boolean;
  changed: (prefix: string) => boolean;
  errors: Record<string, string>;
}

/** What was typed, as the server wants it: numbers as numbers, and one entry per line. */
const read = (s: Setting, v: unknown) => typeof v !== "string" ? v
  : s.type === "list" ? v.split("\n").map((x) => x.trim()).filter(Boolean)
  : (s.type === "int" || s.type === "float") && v.trim() && Number.isFinite(+v) ? +v : v;

const differs = (s: Setting, v: unknown) => s.secret
  // What a secret holds is never sent to the browser.
  ? v === null ? !!s.set : v !== ""
  : s.type === "bool" ? !!v !== !!s.value
  : JSON.stringify(v ?? "") !== JSON.stringify(s.value ?? "");

export default function Settings() {
  useTitle("Settings");
  const { data, error, reload } = useApi(api.settings, []);
  const channels = useApi(api.channels, []);
  const health = useApi(() => api.health(), [], 60);
  const [edits, setEdits] = useState<Values>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [note, setNote] = useState<string>();
  const { busy, error: failed, run } = useAction();
  if (!data) return error ? <ErrorBox error={error} retry={reload} /> : <Loading />;

  const keys = data.keys;
  /** What was typed into a channel that is switched off again is out of sight, and so would be
   *  whatever is wrong with it. */
  const visible = (k: string) => {
    const channel = /^notifications\.\w+\./.exec(k)?.[0];
    return !channel || k === `${channel}enabled`
      || !!(edits[`${channel}enabled`] ?? keys[`${channel}enabled`].value);
  };
  const changes = Object.fromEntries(Object.entries(edits).filter(([k]) => visible(k))
    .map(([k, v]) => [k, read(keys[k], v)] as const).filter(([k, v]) => differs(keys[k], v)));
  const form: Form = {
    keys, errors, value: (k) => k in edits ? edits[k] : keys[k]?.value,
    set: (k, v) => {
      setNote(undefined);
      // The switch was only refused because of what stands below it.
      setErrors((old) => Object.fromEntries(Object.entries(old).filter(([e]) => e !== k
        && !(e.endsWith("enabled") && k.startsWith(e.slice(0, -"enabled".length))))));
      setEdits((e) => ({ ...e, [k]: v }));
    },
    removed: (k) => keys[k].secret && k in changes && changes[k] === null,
    changed: (prefix) => Object.keys(changes).some((k) => k.startsWith(prefix)),
  };
  const n = Object.keys(changes).length;
  const save = (e: FormEvent) => {
    e.preventDefault();
    void run("save", async () => {
      const { rejected, waiting } = await api.saveSettings(changes);
      // First the new values, then away with what was typed: the other way round, the old
      // values would show for a moment, next to the word "Saved".
      await reload();
      setErrors(rejected);
      setEdits(Object.fromEntries(Object.entries(edits)
        .filter(([k]) => k in rejected || waiting.includes(k))));
      setNote(Object.keys(rejected).length ? undefined : "Saved");
      await Promise.all([channels.reload(), health.reload()]);
    });
  };
  const shown = new Set([...RULES, ...ACCESS, ...STORAGE, ...SOURCES.map((s) => `adapters.${s}.enabled`),
    ...Object.keys(keys).filter((k) => k.startsWith("notifications."))]);
  const rest = Object.keys(keys).filter((k) => !shown.has(k));

  return (
    <form className="settings narrow" onSubmit={save} noValidate>
      <h1>Settings</h1>
      {!!health.data?.problems.length
        && <Problems items={health.data.problems} onChange={health.reload} />}

      <Part title="Messages" text="How you hear about a change when this page is not open.">
        {!channels.data?.items.some((c) => c.enabled) && channels.data && (
          <Notice tone="warn" icon="bell" title="Nobody is told when something changes">
            <p>Switch on at least one way below, save, and send a test message.</p></Notice>)}
        {Object.entries(CHANNELS).map(([title, ids]) => (
          <section key={title} aria-label={title}><h3>{title}</h3>
            <ul className="channels">{ids.map((id) => (
              <ChannelCard key={id} id={id} form={form} onTested={channels.reload}
                           state={channels.data?.items.find((c) => c.id === id)} />))}</ul>
          </section>))}
        <h3>When to send</h3>
        <Rows keys={RULES} form={form} />
      </Part>

      <Part title="Access">
        <Rows keys={ACCESS} form={form} />
        <SignOut />
      </Part>

      <Part title="Image sources" text="Where satellite images come from. Both archives are open to anybody, without an account.">
        <Sources form={form} />
      </Part>

      <Part title="Storage and background work">
        <Storage form={form} health={health.data} reload={health.reload} />
      </Part>

      <Fold title="All other settings" count={rest.length} open={rest.some((k) => k in errors)}>
        <Rows keys={rest} form={form} />
        <p className="dim small">What you enter on this page is kept in <code>{data.path}</code> and
          wins over config.yaml. Environment variables win over both.</p>
      </Fold>

      {(n > 0 || note || failed) && (
        <div className="savebar" role="status">
          {failed && <ErrorBox error={failed} />}
          {n > 0 ? <>
            <span className="grow">{Object.keys(errors).length
              ? "Not everything was saved. See the notes in red."
              : `${plural(n, "change")} not saved yet`}</span>
            <button type="button" className="btn quiet" onClick={() => { setEdits({}); setErrors({}); }}>
              Discard</button>
            <button type="submit" className="btn primary" disabled={!!busy}>{busy && <Spinner />}Save</button>
          </> : note && <span className="done"><Icon name="check" size={16} />{note}</span>}
        </div>)}
    </form>
  );
}

function Part({ title, text, children }: { title: string; text?: string; children: ReactNode }) {
  return (
    <section className="panel" aria-label={title}>
      <h2>{title}</h2>
      {text && <p className="dim">{text}</p>}
      {children}
    </section>
  );
}

const Rows = ({ keys, form }: { keys: string[]; form: Form }) =>
  <>{keys.filter((k) => form.keys[k]).map((k) => <Row key={k} name={k} form={form} />)}</>;

/** One setting. What kind of control it needs follows from its type. */
function Row({ name, form }: { name: string; form: Form }) {
  const s: Setting = form.keys[name], value = form.value(name), removed = form.removed(name);
  const help = <>{s.help && <Commands text={s.help} />}
    {s.env && <> Set by the environment variable <code>{s.env}</code>, so it cannot be changed
      here.</>}
    {s.secret && s.set && !s.readOnly && <>{" "}
      <button type="button" className="link" onClick={() => form.set(name, removed ? "" : null)}>
        {removed ? "Keep it" : "Remove the saved one"}</button></>}</>;
  if (s.type === "bool")
    return (
      <div className="field">
        <Switch checked={!!value} disabled={s.readOnly} label={s.label}
                onChange={(on) => form.set(name, on)} />
        {form.errors[name] && <p className="error">{form.errors[name]}</p>}
        <p className="help">{help}</p>
      </div>);
  const text = Array.isArray(value) ? value.join("\n") : value == null ? "" : String(value);
  const number = s.type === "int" || s.type === "float";
  const change = (e: { target: { value: string } }) => form.set(name, e.target.value);
  return (
    <Field label={s.label} help={help} error={form.errors[name]}>
      {(ids) => s.choices.length
        ? <select {...ids} value={text} disabled={s.readOnly} onChange={change}>
            {s.choices.map((c) => <option key={c} value={c}>{CHOICE[c] ?? c}</option>)}</select>
        : s.type === "list"
        ? <textarea rows={2} {...ids} value={text} disabled={s.readOnly} onChange={change} />
        : <input {...ids} value={text} disabled={s.readOnly}
                 min={s.minimum ?? undefined} max={s.maximum ?? undefined}
                 type={s.secret ? "password" : number ? "number" : "text"}
                 step={s.type === "float" ? "any" : undefined}
                 autoComplete={s.secret ? "new-password" : "off"}
                 placeholder={removed ? "Will be removed when you save"
                   : s.secret && s.set ? "Saved. Leave empty to keep it" : undefined}
                 onWheel={(e) => { if (number) e.currentTarget.blur(); }} onChange={change} />}
    </Field>
  );
}

const CHOICE: Record<string, string> = {
  low: "Low", medium: "Medium", high: "High", never: "Never, wait until it is confirmed",
};

function ChannelCard({ id, form, state, onTested }: {
  id: string; form: Form; state?: Channel; onTested: () => void;
}) {
  const prefix = `notifications.${id}.`, key = `${prefix}enabled`;
  const on = !!form.value(key);
  const change = (to: boolean) => {
    form.set(key, to);
    if (to && id === "ntfy" && !form.value(TOPIC)) form.set(TOPIC, unguessable());
  };
  const rest = Object.keys(form.keys).filter((k) => k.startsWith(prefix) && k !== key);
  const last = state?.last;
  return (
    <li className={on ? "on" : ""}>
      <div className="row between wrap">
        <Switch checked={on} disabled={form.keys[key].readOnly} onChange={change}
                label={<><strong>{CHANNEL[id]}</strong>
                  <span className="dim block">{form.keys[key].help}</span></>} />
        {state?.enabled && last && <Tag tone={last.error ? "bad" : "good"}
          icon={last.error ? "warning" : "check"} title={moment(last.at)}>
          {last.status === "sent" ? "Last sent" : "Last one failed"} {ago(last.at)}</Tag>}
      </div>
      {form.errors[key] && <p className="error">{form.errors[key]}</p>}
      {on && (
        <div className="inside">
          <Rows keys={rest} form={form} />
          {id === "ntfy" && <Phones topic={String(form.value(TOPIC) ?? "").trim()}
                                    server={String(form.value(`${prefix}server`) ?? "").trim()} />}
          {/* What a test has shown is only true of the settings it was made with. */}
          <TestMessage key={JSON.stringify(rest.map(form.value))} id={id} state={state}
                       ready={!!state?.enabled && !form.changed(prefix)} onTested={onTested} />
        </div>)}
    </li>
  );
}

function TestMessage({ id, state, ready, onTested }: {
  id: string; state?: Channel; ready: boolean; onTested: () => void;
}) {
  const { busy, error, run } = useAction();
  const [sent, setSent] = useState(false);
  const last = state?.last;
  return (
    <>
      {state?.enabled && last?.error && !sent && <ErrorBox error={`${capital(last.error)}.`} />}
      <div className="row wrap">
        <button type="button" className="btn" disabled={!!busy || !ready}
                onClick={() => run("test", async () => {
                  setSent(false);
                  const got = await api.testChannel(id);
                  onTested();
                  if (!got.ok) throw new Error(got.error ?? "It could not be sent.");
                  setSent(true);
                })}>{busy && <Spinner />}Send test message</button>
        {!ready ? <span className="dim">Save first, then test.</span>
          : sent && <span className="done" role="status"><Icon name="check" size={16} />
              Sent. Check that it arrived.</span>}
      </div>
      {error && <ErrorBox error={error} />}
    </>
  );
}

const TOPIC = "notifications.ntfy.topic";

/** Whoever knows a topic can read along, so chance picks it. No letters that look alike:
 *  somebody has to type it into a phone. */
const unguessable = () => "snitch-" + [...crypto.getRandomValues(new Uint8Array(16))]
  .map((n) => "abcdefghjkmnpqrstuvwxyz23456789"[n % 31]).join("");

/** What to do on each phone. It goes by what the form says, saved or not. */
function Phones({ topic, server }: { topic: string; server: string }) {
  const [, scheme, host] = server.match(/^(https?):\/\/([^/]+)\/*$/) ?? [];
  if (!topic || !host) return null;
  const outside = { target: "_blank", rel: "noopener noreferrer" };
  return (
    <>
      <ol className="steps">
        <li>On each phone, install the app ntfy for{" "}
          <a href="https://play.google.com/store/apps/details?id=io.heckel.ntfy" {...outside}>Android</a>
          {" "}or <a href="https://apps.apple.com/us/app/ntfy/id1625396347" {...outside}>iPhone</a>.</li>
        <li>In the app, press + and enter the topic above.{host !== "ntfy.sh" && <> Choose to use
          another server, <code>{scheme}://{host}</code>.</>} If you are reading this on an Android
          phone, <a href={`ntfy://${host}/${topic}?display=Snitch${
            scheme === "http" ? "&secure=false" : ""}`}>this link</a> does it for you.</li>
        <li>Save here and send a test message.</li>
      </ol>
      {host !== "ntfy.sh" && <p className="dim small">iPhones only hear at once from a server of your
        own if <a href="https://docs.ntfy.sh/config/#ios-instant-notifications" {...outside}>
        <code>upstream-base-url</code> is set</a> on it. Otherwise it can take hours.</p>}
      <p className="dim small">No phone at hand? <a href={`${scheme}://${host}/${topic}`} {...outside}>
        Open the topic in a browser</a> and allow notifications there. If nobody else should have your
        alerts, <a href="https://docs.ntfy.sh/install/" {...outside}>run a server of your own</a>.</p>
    </>
  );
}

function SignOut() {
  const session = useApi(api.session, []);
  const { busy, error, run } = useAction();
  if (!session.data?.password_set || session.data.local) return null;
  return (
    <div className="row"><button type="button" className="btn" disabled={!!busy} onClick={() =>
      run("out", async () => { await api.logout(); location.href = "/"; })}>Sign out</button>
      {error && <ErrorBox error={error} />}</div>
  );
}

function Sources({ form }: { form: Form }) {
  const [asked, setAsked] = useState<Health["adapters"]>();
  const { busy, error, run } = useAction();
  return (
    <>
      {SOURCES.map((id) => {
        const found = asked?.find((a) => a.adapter === id);
        return (
          <div key={id} className="row between wrap source">
            <div className="grow"><Row name={`adapters.${id}.enabled`} form={form} /></div>
            {found && <Tag tone={found.ok ? "good" : "bad"} icon={found.ok ? "check" : "warning"}
                           title={found.error}>{found.ok ? "Answers" : "No answer"}</Tag>}
          </div>);
      })}
      <div className="row"><button type="button" className="btn" disabled={!!busy}
        onClick={() => run("ask", async () => setAsked((await api.health(true)).adapters))}>
        {busy && <Spinner />}See whether they answer</button></div>
      {error && <ErrorBox error={error} />}
    </>
  );
}

function Storage({ form, health, reload }: { form: Form; health?: Health; reload: () => void }) {
  const [found, setFound] = useState<{ count: number; bytes: number }>();
  const [note, setNote] = useState<string>();
  const { busy, error, run, clear } = useAction();
  const allowed = useMemo(() => !!form.keys["storage.gc_enabled"].value, [form.keys]);
  const w = health?.worker;
  return (
    <>
      {health && (
        <Facts items={[
          ["Background worker", w!.ok ? w!.last_seen_at ? `Running, last sign of life ${
            ago(w!.last_seen_at)}` : "Has not been started yet"
            : <span className="bad">{w!.hint && <Commands text={w!.hint} />}</span>],
          ["Pictures and rasters", bytes(health.storage.artifact_bytes)],
          ["Free on the disk", bytes(health.storage.disk_free_bytes)],
        ]} />)}
      <Rows keys={STORAGE} form={form} />
      <div className="row wrap">
        <button type="button" className="btn" disabled={!!busy} onClick={() => run("dry", async () => {
          const got = await api.cleanUp(true);
          if (got.count) setFound(got); else setNote("There is nothing to clean up.");
        })}>{busy === "dry" && <Spinner />}Look for files nothing needs</button>
        {note && <span className="dim" role="status">{note}</span>}
      </div>
      {error && !found && <ErrorBox error={error} />}
      {found && (
        <Confirm title="Clean up" action={allowed ? "Delete them" : undefined} danger
                 busy={busy === "clean"} error={error}
                 onClose={() => { setFound(undefined); clear(); }}
                 onConfirm={async () => {
                   if (await run("clean", async () => {
                     const got = await api.cleanUp(false);
                     setNote(`${plural(got.count, "file")} deleted, ${bytes(got.bytes)} freed.`);
                   })) { setFound(undefined); reload(); }
                 }}>
          <p>{plural(found.count, "file")} of {bytes(found.bytes)} are not used by any site, result
            or alert.</p>
          {!allowed && <p>To delete them, switch on “{form.keys["storage.gc_enabled"].label}” first
            and save.</p>}
        </Confirm>)}
    </>
  );
}
