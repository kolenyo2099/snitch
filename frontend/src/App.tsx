import { Component, useCallback, useEffect, useMemo, useRef, useState, type ReactNode }
  from "react";
import { Link, Navigate, NavLink, Route, Routes, useLocation, useNavigationType }
  from "react-router";
import { api, onRefused } from "./api";
import { Away, Icon } from "./components/ui";
import { SignedIn, useApi, useServer, useTitle, Waiting } from "./hooks";
import EventPage from "./pages/EventPage";
import Events from "./pages/Events";
import ImagePage from "./pages/ImagePage";
import Login, { type Refusal } from "./pages/Login";
import NewSite from "./pages/NewSite";
import Overview from "./pages/Overview";
import Settings from "./pages/Settings";
import Site from "./pages/Site";

export default function App() {
  const [refusal, setRefusal] = useState<Refusal>();
  const [signedIn, setSignedIn] = useState(0);
  useEffect(() => { onRefused((status, why) => setRefusal({ status, why })); }, []);
  const enter = () => { setRefusal(undefined); setSignedIn((n) => n + 1); };
  // The page waits underneath. A session that ends must not take along what somebody has drawn
  // and typed since.
  return (
    <SignedIn.Provider value={signedIn}>
      {refusal && <Login refusal={refusal} onIn={enter} />}
      <div hidden={!!refusal}><Inside /></div>
    </SignedIn.Provider>
  );
}

function Inside() {
  const waiting = useApi(() => api.events({ review: "waiting", limit: 1 }), [],
                         useServer() ? 30 : 5);
  const count = waiting.data?.total;
  const recount = useCallback(() => { void waiting.reload(); }, [waiting.reload]);
  const value = useMemo(() => ({ count, recount }), [count, recount]);
  // The tabs of a site are one page, so that moving between them loads nothing twice.
  const page = useLocation().pathname.split("/").slice(0, 3).join("/");
  useArrival(page);
  return (
    <Waiting.Provider value={value}>
      <a className="skip" href="#main">Skip to the content</a>
      <header className="mast">
        <div className="bar">
          <Link className="wordmark" to="/" aria-label="Snitch, overview"><Mark />Snitch</Link>
          <nav aria-label="Main">
            <NavLink to="/" end>Overview</NavLink>
            <NavLink to="/events">Events{!!count && <b title="to review">{count}</b>}</NavLink>
            <NavLink to="/settings">Settings</NavLink>
          </nav>
          <Link className="btn primary new" to="/new" aria-label="New site">
            <Icon name="plus" /><span>New site</span></Link>
        </div>
      </header>
      <main id="main" tabIndex={-1}>
        <Away retry={recount} />
        <Boundary key={page}>
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/events" element={<Events />} />
            <Route path="/projects" element={<Navigate to="/" replace />} />
            <Route path="/projects/:uuid/:tab?" element={<Site />} />
            <Route path="/alerts/:uuid" element={<EventPage />} />
            <Route path="/runs/:uuid" element={<ImagePage />} />
            <Route path="/new" element={<NewSite />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="*" element={<Lost />} />
          </Routes>
        </Boundary>
      </main>
    </Waiting.Provider>
  );
}

/** A new page starts at its top, for the eye and for a screen reader. Going back, and moving
 *  between the tabs of one site, leaves the page where it was. */
function useArrival(page: string) {
  const how = useNavigationType();
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    if (how === "POP") return;
    window.scrollTo(0, 0);
    document.getElementById("main")?.focus({ preventScroll: true });
  }, [page]);
}

const Mark = () => (
  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <rect x="3" y="3" width="18" height="18" rx="3" stroke="currentColor" strokeWidth="1.8"
          strokeDasharray="4.5 3" />
    <circle cx="12" cy="12" r="3.6" fill="currentColor" />
  </svg>
);

function Lost() {
  useTitle("Not found");
  return (
    <div className="empty">
      <h1>There is no such page</h1>
      <p>The link may be from an older version of Snitch, or the site was deleted.</p>
      <p><Link className="btn" to="/">Go to the overview</Link></p>
    </div>
  );
}

/** One broken page must not take the others with it. Moving on clears it. */
class Boundary extends Component<{ children: ReactNode }, { error?: Error }> {
  state: { error?: Error } = {};
  static getDerivedStateFromError(error: Error) { return { error }; }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="empty">
        <h1>This page has a fault</h1>
        <p>The monitoring itself goes on. What went wrong: <code>{this.state.error.message}</code></p>
        <p><button type="button" className="btn" onClick={() => location.reload()}>Load the page again</button></p>
      </div>
    );
  }
}
