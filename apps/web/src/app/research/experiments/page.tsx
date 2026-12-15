import { Suspense } from "react";
import { ResearchWorkspace } from "@/components/research-workspace";

export default function Page() {
  return <Suspense fallback={<p role="status">Loading workspace…</p>}>
    <ResearchWorkspace section="experiments" />
  </Suspense>;
}
