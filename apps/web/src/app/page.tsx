"use client";

import { useEffect, useState } from "react";
import Link from "next/link";

type CorpusStatus = {
  source_acquired: boolean;
  processed_books: number;
  approved_questions: number;
  measured_runs: number;
};

const nav = ["Overview", "Corpus", "Method", "Build status"];
const methods = [
  [
    "01",
    "Where does the evidence live?",
    "Measure source span, query position, token distance, byte distance, and normalized position separately.",
  ],
  [
    "02",
    "What must the model connect?",
    "Record evidence groups and reasoning hops, from a single detail to a callback across distant chapters.",
  ],
  [
    "03",
    "Can the answer be checked?",
    "Keep every answer attached to source offsets so reviewers can return to the exact passage.",
  ],
];

export default function Home() {
  const [active, setActive] = useState("Overview");
  const [corpusStatus, setCorpusStatus] = useState<CorpusStatus | null>(null);
  const [statusUnavailable, setStatusUnavailable] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/status", { cache: "no-store", signal: controller.signal })
      .then((response) => {
        if (!response.ok) throw new Error("Local corpus status is unavailable");
        return response.json() as Promise<CorpusStatus>;
      })
      .then(setCorpusStatus)
      .catch(() => {
        if (!controller.signal.aborted) setStatusUnavailable(true);
      });
    return () => controller.abort();
  }, []);
  const jump = (name: string) => {
    setActive(name);
    document
      .getElementById(name.toLowerCase().replaceAll(" ", "-"))
      ?.scrollIntoView({ behavior: "smooth" });
  };
  return (
    <main className="shell">
      <aside className="rail">
        <a className="brand" href="#overview" aria-label="Long Context home">
          <span className="brand-mark">
            L<span>.</span>
          </span>
          <span>
            LONG
            <br />
            CONTEXT
          </span>
        </a>
        <div className="rail-label">RESEARCH</div>
        <nav aria-label="Research sections">
          {nav.map((item, i) => (
            <button
              key={item}
              className={`nav-item ${active === item ? "selected" : ""}`}
              onClick={() => jump(item)}
            >
              <span className="nav-index">0{i + 1}</span>
              {item}
            </button>
          ))}
        </nav>
        <div className="rail-bottom">
          <span className="status-dot" />
          LOCAL WORKSPACE<span className="rail-version">v0.1</span>
        </div>
      </aside>

      <div className="workspace">
        <header className="topbar">
          <div className="crumb">
            <span>OBSERVATORY</span>
            <b>/</b>Research overview
          </div>
          <div className="topbar-right">
            <Link className="workspace-entry" href="/research">Research workspace ↗</Link>
            <span className="dataset-chip">
              <i />
              {corpusStatus
                ? corpusStatus.processed_books > 0
                  ? `PG-19 · ${corpusStatus.processed_books} BOOKS PROCESSED`
                  : corpusStatus.source_acquired
                    ? "PG-19 · SOURCE ACQUIRED"
                    : "PG-19 · SOURCE NOT ACQUIRED"
                : statusUnavailable
                  ? "PG-19 · LOCAL API OFFLINE"
                  : "PG-19 · CHECKING LOCAL DATA"}
            </span>
            <span className="avatar">LC</span>
          </div>
        </header>

        <section className="hero" id="overview">
          <div className="hero-copy">
            <div className="eyebrow">
              <span className="eyebrow-line" />A RESEARCH INSTRUMENT FOR LONG
              NARRATIVES
            </div>
            <h1>
              Understanding
              <br />
              that <em>holds</em> across
              <br />
              the whole story.
            </h1>
            <p className="hero-sub">
              Study how language models retrieve, connect, and substantiate
              information distributed across long literary works.
            </p>
            <div className="hero-actions">
              <Link className="primary-button" href="/research/corpus">
                Explore the corpus <span>↗</span>
              </Link>
              <button className="text-button" onClick={() => jump("Method")}>
                Read the methodology <span>↓</span>
              </button>
            </div>
          </div>
          <div
            className="hero-art"
            aria-label="Schematic illustration of two distant evidence passages"
          >
            <div className="art-orbit orbit-one" />
            <div className="art-orbit orbit-two" />
            <div className="art-book">
              <div className="book-spine" />
              <div className="book-cap">SCHEMATIC / 01</div>
              <div className="book-lines">
                <i />
                <i />
                <i />
                <i className="marked" />
                <i />
                <i />
                <i />
                <i />
                <i className="marked" />
                <i />
                <i />
                <i />
                <i />
              </div>
              <div className="book-foot">
                EVIDENCE
                <br />
                IN CONTEXT
              </div>
            </div>
            <span className="art-tag tag-a">PASSAGE · A</span>
            <span className="art-tag tag-b">PASSAGE · B</span>
            <span className="art-dot dot-a" />
            <span className="art-dot dot-b" />
            <span className="art-connector" />
          </div>
          <div className="hero-index">
            01 <span>/</span> 04
          </div>
        </section>

        <section className="facts" id="corpus">
          <div className="section-kicker">
            THE CORPUS <span>01 — SOURCE COLLECTION</span>
          </div>
          <div className="facts-heading">
            <div>
              <h2>A long view of literature.</h2>
              <p>
                PG-19 provides the source books. This project builds the
                evidence-grounded tasks and measurement protocol on top.
              </p>
            </div>
            <a
              href="https://github.com/google-deepmind/pg19"
              target="_blank"
              rel="noreferrer"
            >
              UPSTREAM DATASET ↗
            </a>
          </div>
          <div className="split-grid">
            <article className="split-card">
              <div className="split-top">
                <span>TRAINING</span>
                <span className="split-index">01</span>
              </div>
              <div className="split-number">28,602</div>
              <div className="split-label">books in official partition</div>
              <p>Protocol development</p>
            </article>
            <article className="split-card">
              <div className="split-top">
                <span>VALIDATION</span>
                <span className="split-index">02</span>
              </div>
              <div className="split-number">50</div>
              <div className="split-label">books in official partition</div>
              <p>Configuration selection</p>
            </article>
            <article className="split-card frozen">
              <div className="split-top">
                <span>TEST · FROZEN</span>
                <span className="lock-icon">◈</span>
              </div>
              <div className="split-number">100</div>
              <div className="split-label">books in official partition</div>
              <p>Final evaluation only</p>
            </article>
          </div>
          <div className="source-note">
            <span className="note-mark">i</span>
            <p>
              {corpusStatus ? (
                corpusStatus.processed_books > 0 ? (
                  <>
                    <strong>
                      {corpusStatus.processed_books} PG-19 books are processed
                      locally.
                    </strong>{" "}
                    The counts above describe official partitions.{" "}
                    {corpusStatus.approved_questions} questions are approved and{" "}
                    {corpusStatus.measured_runs} model runs are recorded.
                  </>
                ) : corpusStatus.source_acquired ? (
                  <>
                    <strong>PG-19 source text is acquired locally.</strong>{" "}
                    Processing has not produced any books yet.
                  </>
                ) : (
                  <>
                    <strong>
                      PG-19 source text has not been acquired here.
                    </strong>{" "}
                    The numbers above are upstream partition counts, not local
                    downloads.
                  </>
                )
              ) : statusUnavailable ? (
                <>
                  <strong>Local corpus status is unavailable.</strong> Start the
                  local API with <code>make api</code> to inspect acquired and
                  processed books.
                </>
              ) : (
                <>
                  <strong>Checking local corpus status.</strong> Official PG-19
                  partition counts do not indicate which files are present on
                  this machine.
                </>
              )}
            </p>
            <span className="note-link">PROVENANCE IN README ↗</span>
          </div>
        </section>

        <section className="method" id="method">
          <div className="section-kicker light">
            MEASUREMENT <span>02 — EVIDENCE BEFORE SCORE</span>
          </div>
          <div className="method-heading">
            <h2>
              Distance is not
              <br />
              <em>one number.</em>
            </h2>
            <p>
              Long-range understanding breaks in different ways. Separate the
              measurements, keep the source, and make each result reproducible.
            </p>
          </div>
          <div className="method-grid">
            {methods.map(([n, title, body]) => (
              <article className="method-card" key={n}>
                <span>{n}</span>
                <h3>{title}</h3>
                <p>{body}</p>
                <div className="method-rule" />
              </article>
            ))}
          </div>
          <div className="metric-ribbon">
            <span>EVIDENCE SPAN</span>
            <b>×</b>
            <span>QUERY POSITION</span>
            <b>×</b>
            <span>TOKEN DISTANCE</span>
            <b>×</b>
            <span>REASONING HOPS</span>
            <b>×</b>
            <span>CONTEXT COVERAGE</span>
          </div>
        </section>

        <section className="build" id="build-status">
          <div className="section-kicker">
            IMPLEMENTATION <span>03 — VERIFIED STATE</span>
          </div>
          <div className="build-head">
            <div>
              <h2>From source to study.</h2>
              <p>
                The workspace is being built in auditable stages. No synthetic
                benchmark results are shown as research findings.
              </p>
            </div>
            <span className="build-badge">
              <i /> FOUNDATION IN PROGRESS
            </span>
          </div>
          <div className="pipeline">
            <div className="pipeline-step done">
              <span className="step-mark">✓</span>
              <div>
                <small>01 · PROCESSING CORE</small>
                <strong>Stable segments &amp; source offsets</strong>
                <p>Rust / Rayon · deterministic JSON output</p>
              </div>
            </div>
            <div className="pipeline-step current">
              <span className="step-mark">02</span>
              <div>
                <small>02 · DATA ACQUISITION</small>
                <strong>Selective, resumable PG-19 ingest</strong>
                <p>
                  {corpusStatus
                    ? corpusStatus.processed_books > 0
                      ? `${corpusStatus.processed_books} books processed locally`
                      : corpusStatus.source_acquired
                        ? "source acquired · processing pending"
                        : "source not acquired"
                    : statusUnavailable
                      ? "local API status unavailable"
                      : "checking local corpus status"}
                </p>
              </div>
            </div>
            <div className="pipeline-step">
              <span className="step-mark">03</span>
              <div>
                <small>03 · BENCHMARK</small>
                <strong>Question review &amp; frozen releases</strong>
                <p>
                  {corpusStatus
                    ? `${corpusStatus.approved_questions} approved questions`
                    : statusUnavailable
                      ? "status unavailable"
                      : "checking status"}
                </p>
              </div>
            </div>
            <div className="pipeline-step">
              <span className="step-mark">04</span>
              <div>
                <small>04 · EVALUATION</small>
                <strong>Model runs &amp; statistical reporting</strong>
                <p>
                  {corpusStatus
                    ? `${corpusStatus.measured_runs} measured model runs`
                    : statusUnavailable
                      ? "status unavailable"
                      : "checking status"}
                </p>
              </div>
            </div>
          </div>
          <div className="command-card">
            <div>
              <span>TRY THE DETERMINISTIC PROCESSOR</span>
              <p>Runs on a tiny invented software fixture, not PG-19.</p>
            </div>
            <code>make process-fixture</code>
            <button
              onClick={() =>
                navigator.clipboard?.writeText("make process-fixture")
              }
              aria-label="Copy fixture command"
            >
              COPY
            </button>
          </div>
        </section>

        <footer>
          <a className="footer-brand" href="#overview">
            LONG CONTEXT<span>.</span>
          </a>
          <span>
            Evidence-grounded evaluation of long narrative understanding.
          </span>
          <a
            href="https://github.com/google-deepmind/pg19"
            target="_blank"
            rel="noreferrer"
          >
            PG-19 SOURCE ↗
          </a>
        </footer>
      </div>
    </main>
  );
}
