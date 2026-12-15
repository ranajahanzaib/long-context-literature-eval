export type Section = "corpus" | "benchmarks" | "experiments" | "analysis" | "evidence";
export type Page<T> = { items: T[]; total: number; limit: number; offset: number };
export type Book = { book_id: string; split: string; source_sha256: string; source_bytes: number; segment_count: number };
export type Segment = {
  id: string; book_id: string; parent_id?: string | null; kind: string;
  source_byte_start: number; source_byte_end: number; text_sha256: string; text?: string;
};
export type Evidence = { segment_id: string; group_id: string; source_byte_start: number; source_byte_end: number };
export type Question = {
  question_id: string; book_id: string; split: string; task_category: string;
  question: string; reference_answer: string; validation_status: string; evidence: Evidence[];
};
export type Release = { release_id: string; question_count: number };
export type Manifest = {
  run_id: string; dataset_revision: string; benchmark_release: string; model_id: string;
  split: string; phase: string; run_kind?: string; execution_config: Record<string, unknown>;
};
export type Run = { id: string; manifest: Manifest; state?: string };
export type RunArtifact = { manifest: Manifest; state?: string; created_at?: string; items?: unknown[] };
export type Summary = {
  completed: number; failed: number; missing: number; total: number;
  primary: { mean: number; lower: number | null; upper: number | null; confidence: number; books: number };
};
export type ItemScore = { question_id: string; book_id: string; task: string; distance_band: string; status: string; primary: number };
export type Report = {
  manifest: Manifest; overall: Summary; by_task: Record<string, Summary>;
  by_distance: Record<string, Summary>; items: ItemScore[]; warnings: string[];
};
