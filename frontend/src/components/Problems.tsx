import { Link } from "react-router";
import { api } from "../api";
import { useAction } from "../hooks";
import { dates, relative } from "../format";
import type { Problem } from "../types";
import { ErrorBox, Icon, Spinner } from "./ui";

/** What is wrong and what to do about it. Those that could hide a change stand out and stay
 *  until they are over. Those that need nothing done take one quiet line. */
export function Problems({ items, onChange, withSite }: {
  items: Problem[]; onChange: () => void; withSite?: boolean;
}) {
  const { busy, error, run } = useAction();
  return (
    <>
      <ul className="problems">
        {items.map((p) => {
          const key = p.ids.join();
          const minor = !p.blocking && p.severity === "info";
          return (
            <li key={key} className={p.blocking ? "blocking" : minor ? "minor" : ""}>
              <Icon name={p.blocking ? "warning" : "info"} size={minor ? 16 : 20} />
              <div className="grow">
                <h3>{p.title}{withSite && p.site
                  && <> · <Link to={`/projects/${p.site.uuid}`}>{p.site.name}</Link></>}</h3>
                <p>{dates(p.message)}</p>
                {p.remedy && <p className="remedy"><Commands text={p.remedy} /></p>}
                {!minor && <p className="small dim">Started {relative(p.since)}</p>}
              </div>
              {!p.blocking && (
                <button type="button" className="btn quiet small" disabled={busy === key}
                        aria-label={`Dismiss: ${p.title}`}
                        onClick={() => run(key, async () => { await api.dismiss(p.ids); onChange(); })}>
                  {busy === key && <Spinner />}Dismiss</button>)}
            </li>
          );
        })}
      </ul>
      {error && <ErrorBox error={error} />}
    </>
  );
}

/** Text with `commands` set apart. */
export function Commands({ text }: { text: string }) {
  return <>{dates(text).split("`").map((part, i) => i % 2 ? <code key={i}>{part}</code> : part)}</>;
}
