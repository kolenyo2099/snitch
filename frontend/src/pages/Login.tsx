import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { ErrorBox, Field, Icon, Spinner } from "../components/ui";
import { useAction } from "../hooks";

/** 401: a password is needed. 403: this visitor cannot get in with one either. */
export type Refusal = { status: 401 | 403; why: string };

export default function Login({ refusal, onIn }: { refusal: Refusal; onIn: () => void }) {
  const [password, setPassword] = useState("");
  const { busy, error, run } = useAction();
  useEffect(() => {
    const before = document.title;
    document.title = "Sign in · Snitch";
    return () => { document.title = before; };
  }, []);
  const enter = async (e: FormEvent) => {
    e.preventDefault();
    if (await run("login", () => api.login(password))) onIn();
  };
  return (
    <main className="login">
      <h1>Snitch</h1>
      {refusal.status === 403
        ? <><p>{refusal.why}</p>
            <button type="button" className="btn" onClick={() => location.reload()}>
              <Icon name="refresh" size={16} />Try again</button></>
        : <form onSubmit={enter}>
            <Field label="Password">{(ids) => (
              <input type="password" autoFocus autoComplete="current-password" required {...ids}
                     value={password} onChange={(e) => setPassword(e.target.value)} />)}</Field>
            {error && <ErrorBox error={error} />}
            <button type="submit" className="btn primary" disabled={!!busy || !password}>
              {busy && <Spinner />}Sign in</button>
          </form>}
    </main>
  );
}
