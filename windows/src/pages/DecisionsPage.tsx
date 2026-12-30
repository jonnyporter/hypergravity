import { DecisionsView } from "../components/DecisionsView";

export function DecisionsPage({ sessions }: { sessions?: string[] }) {
  return <DecisionsView key={sessions?.join("\n") ?? "all"} sessions={sessions} />;
}
