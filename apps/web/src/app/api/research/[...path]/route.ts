import { allowedPath, jsonError, sameOrigin, sessionToken, upstream } from "@/lib/research-server";

type Context = { params: Promise<{ path: string[] }> };

async function forward(request: Request, context: Context) {
  const { path } = await context.params;
  if (!allowedPath(path, request.method)) return jsonError("Resource not found", 404);
  if (request.method === "POST" && !sameOrigin(request)) return jsonError("Invalid origin", 403);
  const token = await sessionToken();
  if (!token) return jsonError("Sign in to access research records", 401);
  const query = new URLSearchParams();
  for (const key of ["q", "split", "limit", "offset", "kind", "book_id"]) {
    const value = new URL(request.url).searchParams.get(key);
    if (value !== null) query.set(key, value);
  }
  let body: string | undefined;
  if (request.method === "POST") {
    body = await request.text();
    if (body.length > 65536) return jsonError("Request too large", 413);
  }
  try {
    const response = await upstream(path.join("/") + (query.size ? "?" + query.toString() : ""), token, {
      method: request.method, body, headers: body ? { "Content-Type": "application/json" } : {},
    });
    const headers = new Headers({ "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
    const disposition = response.headers.get("content-disposition");
    if (disposition && path[0] === "exports") headers.set("Content-Disposition", disposition);
    return new Response(response.body, { status: response.status, headers });
  } catch { return jsonError("Research API unavailable", 503); }
}

export const GET = forward;
export const POST = forward;
