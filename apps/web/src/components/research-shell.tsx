"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent, type ReactNode } from "react";

const sections = [
  ["corpus", "Corpus"], ["benchmarks", "Benchmarks"], ["evidence", "Evidence"],
  ["experiments", "Experiments"], ["analysis", "Analysis"],
];

function WorkspaceNav() {
  const pathname = usePathname();
  const params = useSearchParams();
  const selection = new URLSearchParams();
  for (const key of ["book", "segment", "release", "question", "run"]) {
    const value = params.get(key);
    if (value) selection.set(key, value);
  }
  return <nav aria-label="Research workspace">
    {sections.map(([id, label], i) => <Link key={id}
      href={"/research/" + id + (selection.size ? "?" + selection.toString() : "")}
      aria-current={pathname === "/research/" + id || pathname.startsWith("/research/" + id + "/") ? "page" : undefined}
      className={"nav-item " + (pathname === "/research/" + id || pathname.startsWith("/research/" + id + "/") ? "selected" : "")}>
      <span className="nav-index">0{i + 1}</span>{label}
    </Link>)}
  </nav>;
}

export function ResearchShell({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<"checking" | "signed-in" | "signed-out">("checking");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    fetch("/api/session", { cache: "no-store" })
      .then((r) => r.json())
      .then((data) => { if (active) setSession(data.authenticated ? "signed-in" : "signed-out"); })
      .catch(() => { if (active) setSession("signed-out"); });
    const expired = () => { setSession("signed-out"); setError("Your session has expired. Sign in again."); };
    window.addEventListener("research-session-expired", expired);
    return () => { active = false; window.removeEventListener("research-session-expired", expired); };
  }, []);
  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const token = new FormData(form).get("token");
    setBusy(true); setError("");
    try {
      const response = await fetch("/api/session", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Sign in failed");
      form.reset(); setSession("signed-in");
    } catch (e) { setError(e instanceof Error ? e.message : "Sign in failed"); }
    finally { setBusy(false); }
  }
  async function signOut() {
    setBusy(true); setError("");
    try {
      const response = await fetch("/api/session", { method: "DELETE" });
      if (!response.ok) throw new Error("Sign out failed");
      setSession("signed-out");
    } catch (e) { setError(e instanceof Error ? e.message : "Sign out failed"); }
    finally { setBusy(false); }
  }
  return <div className="shell research-shell">
    <aside className="rail">
      <Link className="brand" href="/" aria-label="Long Context home">
        <span className="brand-mark">L<span>.</span></span><span>LONG<br />CONTEXT</span>
      </Link>
      <div className="rail-label">RESEARCH</div>
      <Suspense fallback={<nav aria-label="Research workspace" />}><WorkspaceNav /></Suspense>
      <div className="rail-bottom"><span className="status-dot" />LOCAL WORKSPACE</div>
    </aside>
    <div className="workspace">
      <header className="topbar">
        <div className="crumb"><Link href="/">OVERVIEW</Link><b>/</b>Research workspace</div>
        {session === "signed-in" && <button className="workspace-button" disabled={busy} onClick={signOut}>Sign out</button>}
      </header>
      {session === "checking" ? <div className="research-content" role="status">Checking session…</div> :
        session === "signed-out" ? <div className="research-content">
          <div className="section-kicker">RESEARCH ACCESS</div>
          <h1 className="workspace-title">Sign in to the workspace.</h1>
          <p>Use a local research API credential to access available records.</p>
          <form className="workspace-form" onSubmit={signIn}>
            <label>Access token<input name="token" type="password" required autoComplete="current-password" /></label>
            <button className="workspace-button" disabled={busy}>Sign in</button>
            {error && <p role="alert">{error}</p>}
          </form>
        </div> : <>{error && <p role="alert">{error}</p>}{children}</>}
    </div>
  </div>;
}
