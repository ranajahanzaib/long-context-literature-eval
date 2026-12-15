import { ResearchShell } from "@/components/research-shell";
import "./research.css";

export default function ResearchLayout({ children }: { children: React.ReactNode }) {
  return <ResearchShell>{children}</ResearchShell>;
}
