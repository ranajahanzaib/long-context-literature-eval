"use client";

import { useEffect, useState } from "react";

type Result<T> = { url: string; data?: T; error?: string };

export function useResource<T>(path: string | null) {
  const [result, setResult] = useState<Result<T> | null>(null);
  const url = path ? "/api/research/" + path : null;
  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    fetch(url, { signal: controller.signal, cache: "no-store" })
      .then(async (response) => {
        if (response.status === 401) window.dispatchEvent(new Event("research-session-expired"));
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Request failed");
        if (!controller.signal.aborted) setResult({ url, data: data as T });
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) setResult({ url, error: error instanceof Error ? error.message : "Request failed" });
      });
    return () => controller.abort();
  }, [url]);
  const current = result?.url === url ? result : null;
  return { data: current?.data, error: current?.error, loading: Boolean(url && !current) };
}
