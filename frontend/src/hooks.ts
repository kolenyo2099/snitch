import {
  createContext, useCallback, useContext, useEffect, useRef, useState, useSyncExternalStore,
} from "react";
import { ApiError, server } from "./api";

/** How many events wait for a verdict, for the top of every page, and how to count again. */
export const Waiting = createContext<{ count: number | undefined; recount: () => void }>(
  { count: undefined, recount: () => {} });

/** Counts how often somebody has signed in since the page was opened. */
export const SignedIn = createContext(0);

/** Loads, reloads and keeps up to date.
 *
 *  - What is on screen stays there while new data comes in, and when it fails to come in. The page
 *    has to show ``error`` then: old good news is no news.
 *  - But the answer to one question (``deps``) never stands in for the answer to another.
 *  - ``every`` asks again after so many seconds, but only while somebody is looking. A tab
 *    that comes back to the front asks at once.
 *  - An answer that is the same as before changes nothing, so maps and forms keep still.
 *  - What failed because nobody answered is asked for again as soon as somebody does, and what was
 *    refused as soon as somebody has signed in.
 *  - Answers that arrive out of order, or after the page is gone, are dropped. */
export function useApi<T>(load: () => Promise<T>, deps: unknown[] = [], every?: number) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<ApiError>();
  const [loading, setLoading] = useState(true);
  const latest = useRef(load); latest.current = load;
  const turn = useRef(0);
  const text = useRef("");
  const question = useRef(0), answered = useRef(0);

  const put = useCallback((value: T) => {
    turn.current++;                       // whatever is still on its way is older than this
    answered.current = question.current;
    text.current = JSON.stringify(value);
    setData(value);
    setError(undefined);
    setLoading(false);
  }, []);

  const reload = useCallback(async () => {
    const mine = ++turn.current;
    try {
      const value = await latest.current();
      if (mine !== turn.current) return;
      const now = JSON.stringify(value);
      answered.current = question.current;
      if (now !== text.current) { text.current = now; setData(value); }
      setError(undefined);
    } catch (e) {
      if (mine !== turn.current) return;
      if (answered.current !== question.current) { text.current = ""; setData(undefined); }
      setError(e instanceof ApiError ? e : new ApiError(String((e as Error).message), -1));
    } finally {
      if (mine === turn.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    question.current++;
    setLoading(true);
    void reload();
    return () => { turn.current++; };
  }, deps);

  useEffect(() => {
    if (!every) return;
    let timer = 0, over = false;
    const wait = () => {
      window.clearTimeout(timer);         // there is never more than one
      if (!over && document.visibilityState === "visible")
        timer = window.setTimeout(ask, every * 1000);
    };
    const ask = () => { void reload().then(wait); };
    const look = () => { if (document.visibilityState === "visible") ask(); else wait(); };
    wait();
    document.addEventListener("visibilitychange", look);
    return () => {
      over = true;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", look);
    };
  }, [every, reload]);

  const there = useServer(), missed = error?.status === 0;
  useEffect(() => { if (there && missed) void reload(); }, [there, missed, reload]);
  const signedIn = useContext(SignedIn);
  useEffect(() => {
    if (!signedIn || !error?.told) return;
    setError(undefined);
    void reload();
  }, [signedIn]);

  return { data, error, loading, reload, put };
}

/** Whether the server answers, as far as the latest request could tell. */
export const useServer = () => useSyncExternalStore(server.watch, server.there);

/** Something a person asked for: whether it is under way, and what went wrong. */
export function useAction() {
  const [busy, setBusy] = useState<string>();
  const [error, setError] = useState<string>();
  const there = useRef(true);
  useEffect(() => { there.current = true; return () => { there.current = false; }; }, []);
  const run = useCallback(async (what: string, action: () => Promise<unknown>) => {
    setBusy(what); setError(undefined);
    try { await action(); return true; }
    catch (e) {
      if (there.current && !(e instanceof ApiError && e.told)) setError((e as Error).message);
      return false;
    } finally { if (there.current) setBusy(undefined); }
  }, []);
  return { busy, error, run, clear: () => setError(undefined) };
}

/** The name of the page, with what is waiting in front: a tab left open tells that too. */
export function useTitle(title: string | undefined) {
  const { count } = useContext(Waiting);
  useEffect(() => {
    document.title = `${count ? `(${count}) ` : ""}${title ? `${title} · ` : ""}Snitch`;
  }, [title, count]);
}

/** Whether a media query holds, now and after the window changed. */
export function useMedia(query: string): boolean {
  const [holds, setHolds] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const media = window.matchMedia(query);
    const read = () => setHolds(media.matches);
    media.addEventListener("change", read);
    read();
    return () => media.removeEventListener("change", read);
  }, [query]);
  return holds;
}

/** A small choice this browser remembers. */
export function useRemembered(key: string, first: string): [string, (v: string) => void] {
  const [value, setValue] = useState(() => {
    try { return localStorage.getItem(`snitch.${key}`) ?? first; } catch { return first; }
  });
  return [value, (v) => {
    setValue(v);
    try { localStorage.setItem(`snitch.${key}`, v); } catch { /* private window */ }
  }];
}

/** Width of an element, for charts that draw at real size. */
export function useWidth<E extends HTMLElement>() {
  const ref = useRef<E>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!ref.current) return;
    const watch = new ResizeObserver(([e]) => setWidth(Math.floor(e.contentRect.width)));
    watch.observe(ref.current);
    return () => watch.disconnect();
  }, []);
  return [ref, width] as const;
}
