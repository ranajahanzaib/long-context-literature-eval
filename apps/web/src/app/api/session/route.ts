import { cookies } from "next/headers";
import { jsonError, sameOrigin, sessionCookie, sessionToken, upstream } from "@/lib/research-server";

export async function GET() {
  return Response.json({ authenticated: Boolean(await sessionToken()) }, { headers: { "Cache-Control": "no-store" } });
}

export async function POST(request: Request) {
  if (!sameOrigin(request)) return jsonError("Invalid origin", 403);
  let token: unknown;
  try {
    const text = await request.text();
    if (text.length > 4096) return jsonError("Invalid credentials", 400);
    token = JSON.parse(text).token;
  } catch { return jsonError("Invalid credentials", 400); }
  if (typeof token !== "string" || !token.trim() || /[\r\n]/.test(token) || token.length > 2048) return jsonError("Invalid credentials", 400);
  try {
    const response = await upstream("corpus?limit=1", token);
    if (!response.ok) return jsonError(response.status === 401 ? "Invalid credentials" : "Research API unavailable", response.status === 401 ? 401 : 503);
    (await cookies()).set(sessionCookie, token, {
      httpOnly: true, sameSite: "strict", secure: new URL(request.url).protocol === "https:",
      path: "/", maxAge: 8 * 60 * 60,
    });
    return Response.json({ authenticated: true }, { headers: { "Cache-Control": "no-store" } });
  } catch { return jsonError("Research API unavailable", 503); }
}

export async function DELETE(request: Request) {
  if (!sameOrigin(request)) return jsonError("Invalid origin", 403);
  (await cookies()).delete(sessionCookie);
  return Response.json({ authenticated: false }, { headers: { "Cache-Control": "no-store" } });
}
