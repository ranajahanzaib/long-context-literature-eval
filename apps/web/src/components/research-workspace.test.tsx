import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ResearchWorkspace } from "./research-workspace";

const navigation = vi.hoisted(() => ({
  query: "",
  push: vi.fn(),
}));
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(navigation.query),
  useRouter: () => ({ push: navigation.push }),
}));
const manifest = { run_id: "run-1", model_id: "model-1", benchmark_release: "release-1", split: "validation", run_kind: "measured" };
function response(data: unknown, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => data } as Response;
}
function page(items: unknown[]) { return { items, total: items.length, limit: 20, offset: 0 }; }

beforeEach(() => { navigation.query = ""; navigation.push.mockReset(); });

describe("research workspace", () => {
  it("links selected question evidence to its source", async () => {
    navigation.query = "release=release-1&question=q-1&book=book-1";
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.includes("questions/q-1")) return response({
        question_id: "q-1", book_id: "book-1", question: "Who carried the key?",
        reference_answer: "Mara", evidence: [{ segment_id: "seg-1", group_id: "group-1" }],
      });
      if (url.includes("/questions?")) return response(page([]));
      return response(page([{ release_id: "release-1", question_count: 1 }]));
    }));
    render(<ResearchWorkspace section="benchmarks" />);
    const evidence = await screen.findByRole("link", { name: /group-1 · seg-1/ });
    expect(evidence).toHaveAttribute("href", expect.stringContaining("/research/evidence?"));
    expect(evidence).toHaveAttribute("href", expect.stringContaining("segment=seg-1"));
  });

  it("renders report measurements and links items back to questions", async () => {
    navigation.query = "run=run-1";
    const summary = { total: 2, completed: 2, primary: { mean: .75, lower: .5, upper: 1, confidence: .95 } };
    vi.stubGlobal("fetch", vi.fn(async (url: string) => url.includes("analysis/run-1")
      ? response({ manifest, overall: summary, by_task: { single_fact: summary }, by_distance: {},
        warnings: [], items: [{ question_id: "q-1", book_id: "book-1", task: "single_fact", status: "completed", primary: 1 }] })
      : response(page([{ id: "run-1", manifest }]))));
    render(<ResearchWorkspace section="analysis" />);
    expect(await screen.findAllByText("75.0%")).toHaveLength(2);
    expect(screen.getByText(/95% interval ·/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /q-1/ })).toHaveAttribute("href", expect.stringContaining("release=release-1"));
  });

  it("submits a planned request and reports authorization errors", async () => {
    const fetcher = vi.fn(async (_url: string, options?: RequestInit) => options?.method === "POST"
      ? response({ error: "denied" }, 403) : response(page([])));
    vi.stubGlobal("fetch", fetcher);
    render(<ResearchWorkspace section="experiments" />);
    fireEvent.click(screen.getByRole("button", { name: "New experiment" }));
    fireEvent.change(screen.getByLabelText("Run ID"), { target: { value: "run-1" } });
    fireEvent.change(screen.getByLabelText("Dataset revision"), { target: { value: "rev" } });
    fireEvent.change(screen.getByLabelText("Model revision"), { target: { value: "model" } });
    fireEvent.change(screen.getByLabelText("Release ID"), { target: { value: "release-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Create planned request" }));
    expect(await screen.findByText("Administrator access is required.")).toBeInTheDocument();
    const post = fetcher.mock.calls.find(([, options]) => options?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({ run_id: "run-1", split: "validation" });
  });

  it("filters linked item scores by the selected analysis breakdown", async () => {
    navigation.query = "run=run-1";
    const summary = { total: 1, completed: 1, primary: { mean: 1, lower: null, upper: null, confidence: .95 } };
    vi.stubGlobal("fetch", vi.fn(async (url: string) => url.includes("analysis/run-1")
      ? response({ manifest, overall: summary, by_task: { single_fact: summary, abstention: summary },
        by_distance: {}, warnings: [], items: [
          { question_id: "q-1", book_id: "book-1", task: "single_fact", distance_band: "short", status: "completed", primary: 1 },
          { question_id: "q-2", book_id: "book-2", task: "abstention", distance_band: "short", status: "completed", primary: 1 },
        ] }) : response(page([]))));
    render(<ResearchWorkspace section="analysis" analysisView="tasks" />);
    await screen.findByRole("button", { name: "single fact" });
    fireEvent.click(screen.getByRole("button", { name: "single fact" }));
    expect(screen.getByRole("link", { name: /q-1/ })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /q-2/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "single fact" }));
    expect(screen.getByRole("link", { name: /q-2/ })).toBeInTheDocument();
  });

  it("shows an empty state without inventing records", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => response(page([]))));
    render(<ResearchWorkspace section="corpus" />);
    await waitFor(() => expect(screen.getByText("No records are available.")).toBeInTheDocument());
  });
});
