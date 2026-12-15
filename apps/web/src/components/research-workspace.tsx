"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent, type ReactNode } from "react";
import { useResource } from "@/lib/use-resource";
import type { Book, Page, Question, Release, Report, Run, RunArtifact, Section, Segment, Summary } from "@/lib/research-types";

type Selection = Partial<Record<"book" | "segment" | "release" | "question" | "run", string | null>>;
type MakeLink = (section: Section, changes?: Selection) => string;
type AnalysisView = "tasks" | "distance";

const titles: Record<Section, [string, string]> = {
  corpus: ["Corpus explorer", "Browse processed books and their source-linked segments."],
  benchmarks: ["Benchmark releases", "Inspect approved questions and follow their evidence to the source."],
  evidence: ["Source evidence", "Inspect a passage verified against the local source text."],
  experiments: ["Experiments", "Inspect stored runs or prepare a new experiment request."],
  analysis: ["Research analysis", "Explore recorded scores and uncertainty from stored reports."],
};

function Notice({ error, loading }: { error?: string; loading?: boolean }) {
  if (loading) return <p className="workspace-notice" role="status">Loading records…</p>;
  if (error) return <p className="workspace-notice" role="alert">{error}</p>;
  return null;
}

function Export({ resource, id }: { resource: string; id: string }) {
  return <a className="workspace-button secondary" href={"/api/research/exports/" + resource + "/" + encodeURIComponent(id)} download>Download JSON ↓</a>;
}

function Paged<T>({ endpoint, filters = {}, render, empty = "No records are available." }: {
  endpoint: string; filters?: Record<string, string>; render: (item: T) => ReactNode; empty?: string;
}) {
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const params = new URLSearchParams({ ...filters, limit: "20", offset: String(offset) });
  if (query) params.set("q", query);
  const result = useResource<Page<T>>(endpoint + "?" + params.toString());
  function submit(event: FormEvent) { event.preventDefault(); setOffset(0); setQuery(search.trim()); }
  return <div className="record-list">
    <form className="record-search" onSubmit={submit}>
      <label className="sr-only" htmlFor={"search-" + endpoint}>Search records</label>
      <input id={"search-" + endpoint} value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search records" />
      <button className="workspace-button secondary">Search</button>
    </form>
    <Notice loading={result.loading} error={result.error} />
    {result.data && <>
      {result.data.items.length ? <ul>{result.data.items.map((item, i) => <li key={i}>{render(item)}</li>)}</ul> : <p className="workspace-notice">{empty}</p>}
      <div className="pagination">
        <span>{result.data.total ? `${offset + 1}–${Math.min(offset + 20, result.data.total)} of ${result.data.total}` : "0 records"}</span>
        <button className="workspace-button secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 20))}>Previous</button>
        <button className="workspace-button secondary" disabled={offset + 20 >= result.data.total} onClick={() => setOffset(offset + 20)}>Next</button>
      </div>
    </>}
  </div>;
}

function SelectionLink({ href, title, detail, active }: { href: string; title: string; detail?: string; active?: boolean }) {
  return <Link className={"record-link " + (active ? "active" : "")} href={href} aria-current={active ? "true" : undefined}>
    <strong>{title}</strong>{detail && <span>{detail}</span>}<b aria-hidden="true">↗</b>
  </Link>;
}

function Corpus({ selection, link }: { selection: Selection; link: MakeLink }) {
  const book = selection.book;
  const detail = useResource<Book>(book ? "corpus/" + book : null);
  return <div className="workspace-grid">
    <section className="workspace-panel"><h2>Books</h2>
      <Paged<Book> endpoint="corpus" render={(b) => <SelectionLink title={b.book_id} detail={b.split + " · " + b.segment_count + " segments"}
        active={b.book_id === book} href={link("corpus", { book: b.book_id, segment: null, question: null })} />} />
    </section>
    <section className="workspace-panel"><h2>Book segments</h2>
      {!book && <p className="workspace-notice">Select a book to browse its segments.</p>}
      <Notice loading={detail.loading} error={detail.error} />
      {detail.data && book && <>
        <p className="record-meta">{detail.data.split} · {detail.data.source_bytes.toLocaleString()} bytes</p>
        <Export resource="corpus" id={book} />
        <Paged<Segment> key={book} endpoint={"corpus/" + book + "/segments"} filters={{ kind: "paragraph" }}
          render={(s) => <SelectionLink title={s.id} detail={`Bytes ${s.source_byte_start}–${s.source_byte_end}`}
            active={s.id === selection.segment} href={link("evidence", { book, segment: s.id })} />} />
      </>}
    </section>
  </div>;
}

function Benchmarks({ selection, link }: { selection: Selection; link: MakeLink }) {
  const release = selection.release;
  const question = selection.question;
  const detail = useResource<Question>(release && question ? `benchmarks/${release}/questions/${question}` : null);
  return <div className="workspace-grid">
    <section className="workspace-panel"><h2>Frozen releases</h2>
      <Paged<Release> endpoint="benchmarks" render={(r) => <SelectionLink title={r.release_id} detail={r.question_count + " questions"}
        active={r.release_id === release} href={link("benchmarks", { release: r.release_id, question: null })} />} />
    </section>
    <section className="workspace-panel"><h2>Questions</h2>
      {!release && <p className="workspace-notice">Select a release to inspect its questions.</p>}
      {release && <>
        <Export resource="benchmarks" id={release} />
        <Paged<Question> key={release} endpoint={`benchmarks/${release}/questions`}
          render={(q) => <SelectionLink title={q.question} detail={q.task_category + " · " + q.split}
            active={q.question_id === question} href={link("benchmarks", { question: q.question_id, book: q.book_id, segment: null })} />} />
      </>}
      <Notice loading={detail.loading} error={detail.error} />
      {detail.data && <div className="detail-block">
        <h3>{detail.data.question}</h3><p>Reference answer · {detail.data.reference_answer}</p>
        <h4>Evidence groups</h4>
        {detail.data.evidence.length ? detail.data.evidence.map((e, i) => <p key={i}>
          <Link className="inline-link" href={link("evidence", { book: detail.data!.book_id, segment: e.segment_id })}>
            {e.group_id} · {e.segment_id} ↗
          </Link>
        </p>) : <p>No supporting evidence required.</p>}
      </div>}
    </section>
  </div>;
}

function EvidenceView({ selection, link }: { selection: Selection; link: MakeLink }) {
  const { book, segment } = selection;
  const result = useResource<Segment>(book && segment ? `evidence/${book}/${segment}` : null);
  return <section className="workspace-panel">
    <h2>Passage inspection</h2>
    {!book || !segment ? <p className="workspace-notice">Choose a segment from the corpus or a benchmark question to inspect source evidence. <Link className="inline-link" href={link("corpus")}>Browse corpus →</Link></p> : <>
      <Notice loading={result.loading} error={result.error} />
      {result.data && <div className="detail-block">
        <div className="record-meta">{result.data.kind} · Book {result.data.book_id} · Bytes {result.data.source_byte_start}–{result.data.source_byte_end}</div>
        <blockquote className="source-passage">{result.data.text}</blockquote>
        <p className="record-meta">SHA-256 {result.data.text_sha256}</p>
        <Link className="workspace-button secondary" href={link("corpus")}>Browse book</Link>
        {result.data.parent_id && <Link className="workspace-button secondary" href={link("evidence", { segment: result.data.parent_id })}>Parent segment</Link>}
      </div>}
    </>}
  </section>;
}

function CreateExperiment({ selection, link, onCreated }: { selection: Selection; link: MakeLink; onCreated: () => void }) {
  const router = useRouter();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setMessage(""); setBusy(true);
    try {
      const config = JSON.parse(String(fields.get("config")));
      if (!config || Array.isArray(config) || typeof config !== "object") throw new Error("Configuration must be a JSON object.");
      const body = {
        run_id: fields.get("run"), dataset_revision: fields.get("revision"),
        benchmark_release: fields.get("release"), model_id: fields.get("model"),
        phase: fields.get("phase"), split: fields.get("split"), execution_config: config,
        comparison_releases: String(fields.get("comparisons") || "").split(",").map((v) => v.trim()).filter(Boolean),
      };
      const response = await fetch("/api/research/experiments", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(response.status === 403 ? "Administrator access is required." : data.error || "Request failed");
      setMessage("Planned request created.");
      onCreated();
      router.push(link("experiments", { run: String(body.run_id) }));
    } catch (e) { setMessage(e instanceof Error ? e.message : "Request failed"); }
    finally { setBusy(false); }
  }
  return <form className="workspace-form" onSubmit={submit}>
    <label>Run ID<input name="run" required pattern="[A-Za-z0-9][A-Za-z0-9_-]{0,127}" /></label>
    <label>Dataset revision<input name="revision" required /></label>
    <label>Model revision<input name="model" required /></label>
    <label>Release ID<input name="release" defaultValue={selection.release || ""} required /></label>
    <label>Phase<select name="phase" defaultValue="development"><option value="development">Development</option><option value="final">Final</option></select></label>
    <label>Split<select name="split" defaultValue="validation"><option value="train">Train</option><option value="validation">Validation</option><option value="test">Test</option></select></label>
    <label>Comparison release IDs<input name="comparisons" placeholder="Comma-separated for final runs" /></label>
    <label>Execution configuration (JSON)<textarea name="config" required defaultValue={'{"context_strategy":"lexical"}'} /></label>
    <button className="workspace-button" disabled={busy}>Create planned request</button>
    {message && <p role="status">{message}</p>}
    <p className="record-meta">Creation saves a request for an operator. It does not start execution.</p>
  </form>;
}

function Experiments({ selection, link }: { selection: Selection; link: MakeLink }) {
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState(false);
  const detail = useResource<RunArtifact>(selection.run ? "experiments/" + selection.run : null);
  return <div className="workspace-grid">
    <section className="workspace-panel"><h2>Runs and requests</h2>
      <Paged<Run> key={selection.run || "runs"} endpoint="experiments" render={(r) => <SelectionLink title={r.id}
        detail={r.manifest.model_id + " · " + (r.state || r.manifest.split)} active={selection.run === r.id}
        href={link("experiments", { run: r.id })} />} />
      <button className="workspace-button" onClick={() => setCreating(!creating)}>{creating ? "Cancel creation" : "New experiment"}</button>
    </section>
    <section className="workspace-panel"><h2>{creating ? "Create experiment" : "Run details"}</h2>
      {created && <p role="status">Planned request created.</p>}
      {creating ? <CreateExperiment selection={selection} link={link} onCreated={() => { setCreating(false); setCreated(true); }} /> : <>
        {!selection.run && <p className="workspace-notice">Select a run or create a planned request.</p>}
        <Notice loading={detail.loading} error={detail.error} />
        {detail.data && selection.run && <div className="detail-block">
          <h3>{detail.data.manifest.run_id}</h3>
          <p>{detail.data.state || "Stored run"} · {detail.data.manifest.split}</p>
          <p>Model · {detail.data.manifest.model_id}</p>
          <p>Dataset · {detail.data.manifest.dataset_revision}</p>
          <Link className="inline-link" href={link("benchmarks", { release: detail.data.manifest.benchmark_release, question: null })}>Open benchmark ↗</Link>
          <div className="detail-actions"><Link className="workspace-button secondary" href={link("analysis")}>View analysis</Link>
            <Export resource="experiments" id={selection.run} /></div>
        </div>}
      </>}
    </section>
  </div>;
}

function Breakdown({ title, values, selected, onSelect }: {
  title: string; values: Record<string, Summary>; selected?: string; onSelect?: (key: string) => void;
}) {
  return <section className="workspace-panel"><h2>{title}</h2>
    {Object.entries(values).map(([label, value]) => <div className="chart-row" key={label}>
      <div>{onSelect ? <button className="chart-select" aria-pressed={selected === label} onClick={() => onSelect(label)}>{label.replaceAll("_", " ")}</button> :
        <span>{label.replaceAll("_", " ")}</span>}<strong>{(value.primary.mean * 100).toFixed(1)}%</strong></div>
      <div className="chart-track" role="img" aria-label={label + " mean " + value.primary.mean.toFixed(3)}>
        <span style={{ width: Math.max(0, Math.min(100, value.primary.mean * 100)) + "%" }} />
      </div>
      <small>{value.total} items{value.primary.lower != null && value.primary.upper != null
        ? ` · ${(value.primary.confidence * 100).toFixed(0)}% interval ${(value.primary.lower * 100).toFixed(1)}–${(value.primary.upper * 100).toFixed(1)}%`
        : " · interval unavailable"}</small>
    </div>)}
    {!Object.keys(values).length && <p className="workspace-notice">No breakdown records.</p>}
  </section>;
}

function Analysis({ selection, link, view }: { selection: Selection; link: MakeLink; view?: AnalysisView }) {
  const result = useResource<Report>(selection.run ? "analysis/" + selection.run : null);
  const [itemOffset, setItemOffset] = useState(0);
  const [bucket, setBucket] = useState("");
  const report = result.data;
  const items = report?.items.filter((item) => !bucket || (view === "tasks" ? item.task : item.distance_band) === bucket) || [];
  const viewLink = (next?: AnalysisView) => link("analysis").replace("/research/analysis", "/research/analysis" + (next ? "/" + next : ""));
  return <>
    <div className="workspace-grid">
      <section className="workspace-panel"><h2>Reports</h2>
        <Paged<Run> endpoint="analysis" render={(r) => <SelectionLink title={r.id} detail={r.manifest.model_id + " · " + r.manifest.split}
          active={selection.run === r.id} href={link("analysis", { run: r.id }).replace("/research/analysis", "/research/analysis" + (view ? "/" + view : ""))} />} />
      </section>
      <section className="workspace-panel"><h2>Report summary</h2>
        {!selection.run && <p className="workspace-notice">Select a stored report to view its measurements.</p>}
        <Notice loading={result.loading} error={result.error} />
        {report && selection.run && <div className="detail-block">
          <div className="metric-value">{(report.overall.primary.mean * 100).toFixed(1)}%</div>
          <p>Primary mean · {report.overall.completed} of {report.overall.total} completed</p>
          <p className="record-meta">{report.overall.primary.lower == null || report.overall.primary.upper == null
            ? "Confidence interval unavailable"
            : `${(report.overall.primary.confidence * 100).toFixed(0)}% interval · ${(report.overall.primary.lower * 100).toFixed(1)}–${(report.overall.primary.upper * 100).toFixed(1)}%`}</p>
          <div className="interval-track" role="img" aria-label={"Primary mean " + report.overall.primary.mean.toFixed(3)}>
            {report.overall.primary.lower != null && report.overall.primary.upper != null &&
              <span style={{ left: report.overall.primary.lower * 100 + "%", width: (report.overall.primary.upper - report.overall.primary.lower) * 100 + "%" }} />}
            <i style={{ left: report.overall.primary.mean * 100 + "%" }} />
          </div>
          {report.manifest.run_kind !== "measured" && <p className="workspace-notice">Run type: {report.manifest.run_kind || "unknown"}</p>}
          <Export resource="analysis" id={selection.run} />
          <div className="detail-actions">
            <Link className="workspace-button secondary" href={viewLink()}>Overview</Link>
            <Link className="workspace-button secondary" href={viewLink("tasks")}>Task analysis</Link>
            <Link className="workspace-button secondary" href={viewLink("distance")}>Distance analysis</Link>
          </div>
          {report.warnings.map((warning) => <p className="record-meta" key={warning}>{warning}</p>)}
        </div>}
      </section>
    </div>
    {report && <>
      <div className="workspace-grid breakdown-grid">
        {view !== "distance" && <Breakdown title="Score by task" values={report.by_task}
          selected={bucket} onSelect={view === "tasks" ? (key) => { setBucket(bucket === key ? "" : key); setItemOffset(0); } : undefined} />}
        {view !== "tasks" && <Breakdown title="Score by distance" values={report.by_distance}
          selected={bucket} onSelect={view === "distance" ? (key) => { setBucket(bucket === key ? "" : key); setItemOffset(0); } : undefined} />}
      </div>
      <section className="workspace-panel detail-block"><h2>Item scores{bucket ? " · " + bucket.replaceAll("_", " ") : ""}</h2>
        <ul className="score-list">{items.slice(itemOffset, itemOffset + 20).map((item) => <li key={item.question_id}>
          <Link className="inline-link" href={link("benchmarks", { release: report.manifest.benchmark_release, question: item.question_id, book: item.book_id, segment: null })}>
            {item.question_id} ↗
          </Link> · {item.task} · {item.status} · {(item.primary * 100).toFixed(1)}%
        </li>)}</ul>
        <div className="pagination">
          <button className="workspace-button secondary" disabled={!itemOffset} onClick={() => setItemOffset(Math.max(0, itemOffset - 20))}>Previous</button>
          <button className="workspace-button secondary" disabled={itemOffset + 20 >= items.length} onClick={() => setItemOffset(itemOffset + 20)}>Next</button>
        </div>
      </section>
    </>}
  </>;
}

export function ResearchWorkspace({ section, analysisView }: { section: Section; analysisView?: AnalysisView }) {
  const params = useSearchParams();
  const selection: Selection = {};
  for (const key of ["book", "segment", "release", "question", "run"] as const) {
    const value = params.get(key);
    selection[key] = value && /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(value) ? value : null;
  }
  const link: MakeLink = (target, changes = {}) => {
    const next = new URLSearchParams();
    for (const [key, value] of Object.entries({ ...selection, ...changes })) if (value) next.set(key, value);
    return "/research/" + target + (next.size ? "?" + next.toString() : "");
  };
  return <main className="research-content">
    <div className="section-kicker">RESEARCH WORKSPACE</div>
    <h1 className="workspace-title">{titles[section][0]}</h1>
    <p className="workspace-intro">{titles[section][1]}</p>
    {(selection.book || selection.release || selection.run) && <div className="selection-bar" aria-label="Linked selection">
      <span>Selected</span>
      {selection.book && <Link href={link("corpus")}>Book {selection.book}</Link>}
      {selection.segment && <Link href={link("evidence")}>Segment {selection.segment}</Link>}
      {selection.release && <Link href={link("benchmarks")}>Release {selection.release}</Link>}
      {selection.run && <Link href={link("experiments")}>Run {selection.run}</Link>}
      <Link href={"/research/" + section}>Clear</Link>
    </div>}
    {section === "corpus" && <Corpus selection={selection} link={link} />}
    {section === "benchmarks" && <Benchmarks selection={selection} link={link} />}
    {section === "evidence" && <EvidenceView selection={selection} link={link} />}
    {section === "experiments" && <Experiments selection={selection} link={link} />}
    {section === "analysis" && <Analysis key={(selection.run || "none") + (analysisView || "")} selection={selection} link={link} view={analysisView} />}
  </main>;
}
