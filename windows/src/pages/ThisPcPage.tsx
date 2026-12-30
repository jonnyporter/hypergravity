import { ThisPcView } from "../components/ThisPcView";
import { GetModelPage } from "../components/pc/models/GetModelPage";
import { ModelPage } from "../components/pc/models/ModelPage";
import { ToolServerPage } from "../components/pc/tools/ToolServerPage";
import { SkillPage } from "../components/pc/tools/SkillPage";
import { ToolsPage } from "../components/pc/tools/ToolsPage";
import type { PcPage } from "../state/window";

const after = (page: PcPage, kind: string) => (page.startsWith(`${kind}:`) ? page.slice(kind.length + 1) : null);

/** This PC, or one of the pages below it. */
export function ThisPcPage({ page }: { page: PcPage }) {
  const model = after(page, "model");
  const server = after(page, "server");
  const skill = after(page, "skill");
  if (model) return <ModelPage key={model} id={model} />;
  if (server) return <ToolServerPage key={server} id={server} />;
  if (skill) return <SkillPage key={skill} id={skill} />;
  if (page === "tools") return <ToolsPage />;
  return page === "get-model" ? <GetModelPage /> : <ThisPcView />;
}
