import { RulesView } from "../components/RulesView";
import type { RulesTab } from "../state/window";

export function RulesPage({ tab, rule }: { tab: RulesTab; rule?: string }) {
  return <RulesView tab={tab} rule={rule} />;
}
