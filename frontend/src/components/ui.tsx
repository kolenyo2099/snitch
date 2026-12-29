import {
  useEffect, useId, useRef, useState, type ReactNode,
} from "react";
import { Link } from "react-router";
import { server, type ApiError } from "../api";
import { moment } from "../format";
import { useServer } from "../hooks";
import type { Level } from "../types";

// --- icons -------------------------------------------------------------------------

const PATHS = {
  check: "M5 12.5l4.5 4.5L19 7.5",
  cross: "M6.5 6.5l11 11M17.5 6.5l-11 11",
  question: "M9 9.2a3 3 0 1 1 4.5 2.6c-1 .6-1.5 1.2-1.5 2.4M12 17.6v.01",
  warning: "M12 4L2.8 20h18.4L12 4zM12 10v4.5M12 17.3v.01",
  info: "M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18zM12 11v5.5M12 7.7v.01",
  eye: "M2.5 12S6 5.5 12 5.5S21.5 12 21.5 12S18 18.5 12 18.5S2.5 12 2.5 12z"
    + "M12 9.2a2.8 2.8 0 1 0 0 5.6a2.8 2.8 0 0 0 0-5.6z",
  hidden: "M4 4l16 16M9.9 5.7A9 9 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a16 16 0 0 1-3 3.7"
    + "M6.2 7.7A15.500 15.500 0 0 0 2.500 12s3.500 6.500 9.500 6.500a9 9 0 0 0 4.100-1",
  clock: "M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18zM12 7.500V12l3.200 2",
  pause: "M9 6v12M15 6v12",
  play: "M8 5.500v13l10.500-6.500z",
  refresh: "M19.500 12a7.500 7.500 0 1 1-2.200-5.300M19.500 3.500v4h-4",
  download: "M12 4v11M7.500 11l4.500 4.500l4.500-4.500M5 19.500h14",
  upload: "M12 15.500v-11M7.500 9L12 4.500L16.500 9M5 19.500h14",
  trash: "M5 7h14M9.500 7V4.500h5V7M7 7l1 12.500h8L17 7",
  plus: "M12 5v14M5 12h14",
  left: "M14.500 6l-6 6l6 6",
  right: "M9.500 6l6 6l-6 6",
  external: "M14 4.500h5.500V10M19 5l-8.500 8.500M17 13.500V19H5V7h5.500",
  copy: "M9 9h10.500v10.500H9zM15 9V4.500H4.500V15H9",
  search: "M10.500 4a6.500 6.500 0 1 0 0 13a6.500 6.500 0 0 0 0-13zM15.300 15.300L20 20",
  bell: "M6 16.500V11a6 6 0 0 1 12 0v5.500l1.500 2h-15zM10 21h4",
  pin: "M12 21s-6.500-6.200-6.500-11a6.500 6.500 0 1 1 13 0c0 4.800-6.500 11-6.500 11z"
    + "M12 7.700a2.300 2.300 0 1 0 0 4.600a2.300 2.300 0 0 0 0-4.600z",
  sliders: "M4 7.500h8.500M17.500 7.500H20M4 16.500h2.500M11.500 16.500H20"
    + "M15 5a2.500 2.500 0 1 0 0 5a2.500 2.500 0 0 0 0-5zM9 14a2.500 2.500 0 1 0 0 5a2.500 2.500 0 0 0 0-5z",
  image: "M4 5h16v14H4zM4.500 17l4.500-4.500l3.500 3l3-2.500l4 3.500M9 8.500v.01",
  compare: "M12 3.500v17M8.500 8L4.500 12l4 4M15.500 8l4 4l-4 4",
  undo: "M8 5L4 9l4 4M4 9h9.500a5.500 5.500 0 0 1 0 11H9",
  circle: "M12 4a8 8 0 1 0 0 16a8 8 0 0 0 0-16z",
  note: "M5 19.500V16L16 5l3.500 3.500l-11 11H5zM13.500 7.500L17 11",
} as const;
export type IconName = keyof typeof PATHS;

export function Icon({ name, size = 18 }: { name: IconName; size?: number }) {
  return (
    <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none"
         stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round"
         aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  );
}

// --- states ---------------------------------------------------------------------------

export type Tone = "good" | "warn" | "bad" | "info" | "quiet";

const LEVEL: Record<Level, [IconName, Tone]> = {
  watching: ["eye", "good"], learning: ["clock", "info"], attention: ["warning", "bad"],
  blind: ["hidden", "warn"], paused: ["pause", "quiet"], setup: ["circle", "quiet"],
};

/** Whether a site is being watched. Always an icon and words, never a colour alone. */
export function State({ level, title }: { level: Level; title: string }) {
  const [icon, tone] = LEVEL[level];
  return <span className={`state ${tone}`}><Icon name={icon} size={17} />{title}</span>;
}

export function Tag({ tone = "quiet", icon, children, title }: {
  tone?: Tone; icon?: IconName; children: ReactNode; title?: string;
}) {
  return (
    <span className={`tag ${tone}`} title={title}>
      {icon && <Icon name={icon} size={14} />}{children}
    </span>
  );
}

// --- messages ---------------------------------------------------------------------------

export function Notice({ tone = "info", icon, title, children, action }: {
  tone?: Tone; icon?: IconName; title?: ReactNode; children?: ReactNode; action?: ReactNode;
}) {
  const shown = icon ?? (tone === "good" ? "check" : tone === "bad" || tone === "warn"
    ? "warning" : "info");
  return (
    <div className={`notice ${tone}`} role={tone === "bad" ? "alert" : undefined}>
      <Icon name={shown} size={20} />
      <div className="grow">{title && <strong>{title}</strong>}{children}</div>
      {action}
    </div>
  );
}

/** What went wrong, and a way on. Only a server that does not answer is called that. */
export function ErrorBox({ error, retry }: { error: ApiError | string; retry?: () => void }) {
  // That nobody answers is said once, at the top of every page (see Away).
  if (typeof error !== "string" && error.status === 0) return null;
  return (
    <Notice tone="bad"
            action={retry && <button type="button" className="btn" onClick={retry}>Try again</button>}>
      <p>{typeof error === "string" ? error : error.message}</p>
    </Notice>
  );
}

/** The one thing worse than an alarm: a page that still looks fine while nobody is there. */
export function Away({ retry }: { retry: () => void }) {
  if (useServer()) return null;
  return (
    <Notice tone="bad" title="Snitch is not answering"
            action={<button type="button" className="btn" onClick={retry}>Try again</button>}>
      <p>Is the server running? It last answered on {moment(server.heardAt())}, and nothing here is
        newer than that. This page tries again by itself.</p>
    </Notice>
  );
}

export function Loading({ what = "Loading" }: { what?: string }) {
  return <p className="loading" role="status"><Spinner /> {what}…</p>;
}

export const Spinner = () => <span className="spinner" aria-hidden="true" />;

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="empty"><h2>{title}</h2>{children}</div>;
}

// --- controls -----------------------------------------------------------------------------

export function Segmented<T extends string>({ label, value, options, onChange }: {
  label: string; value: T; options: { value: T; label: ReactNode }[];
  onChange: (value: T) => void;
}) {
  const name = useId();
  return (
    <fieldset className="segmented">
      <legend className="sr-only">{label}</legend>
      {options.map((o) => (
        <label key={o.value} className={o.value === value ? "on" : ""}>
          <input type="radio" name={name} checked={o.value === value}
                 onChange={() => onChange(o.value)} />
          {o.label}
        </label>
      ))}
    </fieldset>
  );
}

/** A labelled control. ``children`` gets the ids that tie label, help and error to it. */
export function Field({ label, help, error, hint, children }: {
  label: ReactNode; help?: ReactNode; error?: string; hint?: ReactNode;
  children: (ids: { id: string; "aria-describedby"?: string; "aria-invalid"?: true }) => ReactNode;
}) {
  const id = useId();
  const described = [help && `${id}-help`, error && `${id}-error`].filter(Boolean).join(" ");
  return (
    <div className={`field${error ? " wrong" : ""}`}>
      <label htmlFor={id}>{label}{hint && <span className="hint">{hint}</span>}</label>
      {children({ id, "aria-describedby": described || undefined,
                  "aria-invalid": error ? true : undefined })}
      {error && <p className="error" id={`${id}-error`}>{error}</p>}
      {help && <div className="help" id={`${id}-help`}>{help}</div>}
    </div>
  );
}

export function Switch({ checked, onChange, label, disabled }: {
  checked: boolean; onChange: (on: boolean) => void; label: ReactNode; disabled?: boolean;
}) {
  return (
    <label className={`switch${disabled ? " disabled" : ""}`}>
      <input type="checkbox" role="switch" checked={checked} disabled={disabled}
             onChange={(e) => onChange(e.target.checked)} />
      <span className="track" aria-hidden="true" />
      <span>{label}</span>
    </label>
  );
}

export function Fold({ title, children, open, count }: {
  title: ReactNode; open?: boolean; count?: number;
  /** As a function: made only once somebody opens the fold, for what is long. */
  children: ReactNode | (() => ReactNode);
}) {
  const [seen, setSeen] = useState(!!open);
  return (
    <details className="fold" open={open} onToggle={(e) => { if (e.currentTarget.open) setSeen(true); }}>
      <summary><Icon name="right" size={16} />{title}
        {count !== undefined && <span className="count">{count}</span>}</summary>
      <div className="inside">{typeof children !== "function" ? children : seen && children()}</div>
    </details>
  );
}

/** A window on top of the page. The browser keeps the focus inside and closes it on Esc. */
export function Dialog({ title, onClose, children, actions, wide }: {
  title: string; onClose: () => void; children: ReactNode; actions?: ReactNode; wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const d = ref.current!;
    if (!d.open) d.showModal();
    return () => d.close();
  }, []);
  return (
    <dialog ref={ref} className={wide ? "wide" : ""} aria-labelledby={id}
            onCancel={(e) => { e.preventDefault(); onClose(); }}
            onMouseDown={(e) => { if (e.target === ref.current) onClose(); }}>
      <div className="sheet">
        <header>
          <h2 id={id}>{title}</h2>
          <button type="button" className="btn icon-only quiet" aria-label="Close" onClick={onClose}>
            <Icon name="cross" />
          </button>
        </header>
        <div className="body">{children}</div>
        {actions && <footer>{actions}</footer>}
      </div>
    </dialog>
  );
}

/** Asks before something that cannot be undone, with the action named on the button.
    Without an action there is nothing to decide, only something to read. */
export function Confirm({ title, action, danger, busy, error, onConfirm, onClose, children }: {
  title: string; action?: string; danger?: boolean; busy?: boolean; error?: string;
  onConfirm: () => void; onClose: () => void; children: ReactNode;
}) {
  return (
    <Dialog title={title} onClose={onClose} actions={<>
      <button type="button" className="btn" onClick={onClose}>{action ? "Cancel" : "Close"}</button>
      {action && <button type="button" className={`btn ${danger ? "danger" : "primary"}`}
                         disabled={busy} onClick={onConfirm}>{busy && <Spinner />}{action}</button>}
    </>}>
      {children}
      {error && <ErrorBox error={error} />}
    </Dialog>
  );
}

export function CopyButton({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState(false);
  useEffect(() => {
    if (!done) return;
    const t = window.setTimeout(() => setDone(false), 1800);
    return () => window.clearTimeout(t);
  }, [done]);
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); }
    catch {                                 // no clipboard outside https and localhost
      const area = document.createElement("textarea");
      area.value = text;
      document.body.append(area);
      area.select();
      document.execCommand("copy");
      area.remove();
    }
    setDone(true);
  };
  return (
    <button type="button" className="btn quiet small" onClick={copy} aria-label={label}>
      <Icon name={done ? "check" : "copy"} size={15} />
      <span aria-live="polite">{done ? "Copied" : "Copy"}</span>
    </button>
  );
}

export function Back({ to, children }: { to: string; children: ReactNode }) {
  return <Link className="back" to={to}><Icon name="left" size={16} />{children}</Link>;
}

/** Name and value pairs. Empty ones are left out. */
export function Facts({ items }: { items: [ReactNode, ReactNode][] }) {
  return (
    <dl className="facts">
      {items.filter(([, v]) => v !== null && v !== undefined && v !== "" && v !== false)
        .map(([k, v], i) => <div key={i}><dt>{k}</dt><dd>{v}</dd></div>)}
    </dl>
  );
}

/** Left and right arrow keys, unless somebody is typing or on a control that uses them. */
export function useArrows(go: (step: -1 | 1) => void) {
  const latest = useRef(go); latest.current = go;
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const step = e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0;
      const at = e.target as HTMLElement;
      if (!step || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey
          || /^(INPUT|SELECT|TEXTAREA)$/.test(at.tagName) || at.closest(".map, .plot, .scroll, dialog")
          || at.getAttribute("role") === "slider") return;
      e.preventDefault();
      latest.current(step);
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, []);
}
