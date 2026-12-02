export async function GET() {
  try {
    const upstream = await fetch("http://127.0.0.1:8080/api/v1/status", {
      cache: "no-store",
      signal: AbortSignal.timeout(1500),
    });
    if (!upstream.ok) {
      return Response.json(
        { error: "local_status_unavailable" },
        { status: 502 },
      );
    }
    return Response.json(await upstream.json(), {
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return Response.json({ error: "local_api_unavailable" }, { status: 503 });
  }
}
