import { describe, expect, it, vi, afterEach } from "vitest";
import { allowedPath, sameOrigin, upstreamURL } from "./research-server";

vi.mock("next/headers", () => ({ cookies: vi.fn() }));
afterEach(() => vi.unstubAllEnvs());

describe("research proxy boundaries", () => {
  it("allows only known routes and validates path segments", () => {
    expect(allowedPath(["benchmarks", "release-1", "questions", "q-1"], "GET")).toBe(true);
    expect(allowedPath(["experiments"], "POST")).toBe(true);
    expect(allowedPath(["corpus", ".."], "GET")).toBe(false);
    expect(allowedPath(["exports", "status", "x"], "GET")).toBe(false);
    expect(allowedPath(["corpus"], "POST")).toBe(false);
  });
  it("requires matching origins for mutations", () => {
    expect(sameOrigin(new Request("http://localhost:3000/api/session", { headers: { origin: "http://localhost:3000" } }))).toBe(true);
    expect(sameOrigin(new Request("http://localhost:3000/api/session", {
      headers: { origin: "http://127.0.0.1:3000", host: "127.0.0.1:3000" },
    }))).toBe(true);
    expect(sameOrigin(new Request("http://localhost:3000/api/session", { headers: { origin: "http://other.example" } }))).toBe(false);
    expect(sameOrigin(new Request("http://localhost:3000/api/session"))).toBe(false);
  });
  it("limits upstream credentials to loopback", () => {
    vi.stubEnv("LITERATURE_API_URL", "http://127.0.0.1:8080");
    expect(upstreamURL("corpus").href).toBe("http://127.0.0.1:8080/api/v1/corpus");
    vi.stubEnv("LITERATURE_API_URL", "https://example.com");
    expect(() => upstreamURL("corpus")).toThrow();
  });
});
