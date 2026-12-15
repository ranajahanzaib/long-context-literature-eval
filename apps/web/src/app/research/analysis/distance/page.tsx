import { Suspense } from "react";
import { ResearchWorkspace } from "@/components/research-workspace";

export default function Page() {
  return <Suspense fallback={<p role="status">Loading analysis…</p>}>
    <ResearchWorkspace section="analysis" analysisView="distance" />
  </Suspense>;
}
