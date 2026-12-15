import { cookies } from "next/headers";

export const sessionCookie = "literature_session";
const idPattern = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;

export function upstreamURL(path: string) {
  const base = new URL(process.env.LITERATURE_API_URL || "http://127.0.0.1:8080");
  if (base.protocol !== "http:" || !["127.0.0.1", "localhost", "[::1]"].includes(base.hostname) || base.username || base.password || base.pathname !== "/" || base.search || base.hash) {
    throw new Error("The research API must be a loopback origin");
  }
  return new URL("/api/v1/" + path, base);
}

export function allowedPath(parts: string[], method: string) {
  if (!parts.every((part) => idPattern.test(part))) return false;
  const [resource, , action] = parts;
  if (method === "POST") return parts.length === 1 && resource === "experiments";
  if (method !== "GET") return false;
  if (resource === "corpus") return parts.length <= 2 || (parts.length === 3 && action === "segments");
  if (resource === "evidence") return parts.length === 3;
  if (resource === "benchmarks") return parts.length <= 2 || (action === "questions" && (parts.length === 3 || parts.length === 4));
  if (resource === "experiments" || resource === "analysis") return parts.length <= 2;
  return resource === "exports" && parts.length === 3 && ["corpus", "benchmarks", "experiments", "analysis"].includes(parts[1]);
}

export async function sessionToken() {
  return (await cookies()).get(sessionCookie)?.value;
}

export function sameOrigin(request: Request) {
  const origin = request.headers.get("origin");
  if (!origin) return false;
  try {
    const supplied = new URL(origin);
    const target = new URL(request.url);
    const host = request.headers.get("host") || target.host;
    return supplied.protocol === target.protocol && supplied.host === host;
  }
  catch { return false; }
}

export async function upstream(path: string, token: string, options: RequestInit = {}) {
  const headers = new Headers(options.headers);
  headers.set("Authorization", "Bearer " + token);
  return fetch(upstreamURL(path), {
    ...options, headers, cache: "no-store", redirect: "error",
    signal: AbortSignal.timeout(15000),
  });
}

export function jsonError(error: string, status: number) {
  return Response.json({ error }, { status, headers: { "Cache-Control": "no-store" } });
}
