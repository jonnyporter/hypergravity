import { useEffect, useRef, useState } from "react";
import { openWindow } from "../api/native";
import { nameOf, samePath } from "../model/words";
import { app, useApp } from "../state/app";
import { pickFolder } from "../state/commands";
import { onCommand } from "../state/keymap";
import { preferences } from "../state/preferences";
import { startFolder } from "../state/start";
import { showProject, showRules, type RulesTab } from "../state/window";
import type { ProjectSummary } from "../types/hypergravity";
import { Quiet } from "./mac";
import { newDraft, RuleEditorHead, RuleEditorPage, type RuleDraft } from "./rules/RuleEditorPage";
import { ruleFile, ruleProblem, type RuleDetail, type RuleSummary, type Suggestion, type WaitingItem } from "./rules/model";
import { NightShift } from "./rules/NightShift";
import { RuleDetailHead, RuleDetailPage } from "./rules/RuleDetailPage";
import { RulesListPage } from "./rules/RulesListPage";
import { SuggestionReview } from "./rules/SuggestionReview";
import { decideStep, useRuleDetail, type FreshRule } from "./rules/useRuleDetail";
import { useRules } from "./rules/useRules";
import { Week } from "./rules/Week";
import { TopBar } from "./TopBar";
import "../styles/rules.css";

const TABS: Array<[RulesTab, string]> = [["rules", "Rules"], ["night", "Night shift"], ["week", "Week"]];

/** The project somebody worked in last. */
function newestProject(): string {
  const at = (project: ProjectSummary) => (typeof project.updated_at === "string" ? project.updated_at : "");
  const [last] = [...app.get().projects].sort((a, b) => at(b).localeCompare(at(a)));
  return last?.path ?? startFolder();
}

/**
 * The rules with their night and their week. An open rule and an open editor belong to the rules:
 * they wait there with all that was typed while somebody looks at another tab.
 */
export function RulesView({ tab, rule }: { tab: RulesTab; rule?: string }) {
  const list = useRules();
  const projects = useApp((state) => state.projects);
  const [openID, setOpenID] = useState(rule ?? null);
  const [fresh, setFresh] = useState<FreshRule | null>(null);
  const [draft, setDraft] = useState<RuleDraft | null>(null);
  const [suggestion, setSuggestion] = useState<Suggestion | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isCancelling, setIsCancelling] = useState(false);
  const open = useRuleDetail(openID, fresh);
  const isRules = tab === "rules";

  useEffect(() => {
    if (isRules) setOpenID(rule ?? null);
  }, [isRules, rule]);

  const show = (id: string) => {
    if (!id) return;
    setProblem(null);
    showRules("rules", id);
  };
  const back = () => {
    if (!isRules) return;
    setProblem(null);
    if (draft) {
      if (!draft.isSaving) setDraft(null);
    } else if (openID) {
      showRules("rules");
      void list.load();
    }
  };

  useEffect(() => {
    if (!isRules || (!draft && !openID)) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || document.querySelector("dialog[open], [data-popover]")) return;
      event.preventDefault();
      back();
    };
    // Before the window's own Esc, which closes the panel at the side.
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  });

  const newRule = () => {
    if (draft) return;
    setProblem(null);
    setDraft(newDraft(newestProject()));
  };
  const makeRule = useRef(newRule);
  makeRule.current = newRule;
  useEffect(() => (isRules ? onCommand("newSession", () => makeRule.current()) : undefined), [isRules]);

  const openFile = (of: Pick<RuleDetail | RuleSummary, "filePath" | "projectPath">) => {
    const path = ruleFile(of.filePath, of.projectPath);
    if (!path) return setProblem("Rule file not found.");
    setProblem(null);
    void openWindow("file", { path });
  };
  const review = (item: Suggestion) => {
    if (item.target === "rule") setDraft(newDraft(item.projectPath, item.sentence));
    else setSuggestion(item);
  };
  const cancel = async (item: WaitingItem) => {
    if (isCancelling) return;
    if (!item.stepRunID || !item.payloadHash) return show(item.ruleID);
    setIsCancelling(true);
    setProblem(null);
    try {
      await decideStep(item.ruleID, { id: item.stepRunID, payloadHash: item.payloadHash }, "cancel");
      await list.load();
    } catch (error) {
      setProblem(ruleProblem(error));
    } finally {
      setIsCancelling(false);
    }
  };
  const workIn = (path: string) => setDraft((now) => now && newDraft(path, now.sentence));
  const folders = [...new Map([...preferences().recentFolders, ...projects.map((one) => one.path)].filter(nameOf).map((path) => [samePath(path), path])).values()];

  const editor = isRules ? draft : null;
  const detail = isRules && !draft ? open : null;
  return (
    <div className="hg-column-page">
      <TopBar>
        {editor ? (
          <RuleEditorHead draft={editor} folders={folders} onBack={back} onFolder={workIn} onPick={() => void pickFolder().then((path) => path && workIn(path))} />
        ) : detail ? (
          <RuleDetailHead open={detail} onBack={back} />
        ) : (
          TABS.map(([one, title]) => (
            <Quiet key={one} row tone={one === tab ? "ink" : "dim"} className="rl-tab" aria-current={one === tab ? "page" : undefined} onClick={() => showRules(one, one === "rules" ? (openID ?? undefined) : undefined)}>
              {title}
            </Quiet>
          ))
        )}
      </TopBar>
      {problem && (
        <p className="rl-problem" role="alert">
          {problem}
        </p>
      )}
      <div className="rl-page">
        {editor ? (
          <RuleEditorPage
            key={editor.key}
            draft={editor}
            onChange={(change) => setDraft((now) => (now?.key === editor.key ? change(now) : now))}
            onSaved={(saved) => {
              setFresh(saved);
              setDraft(null);
              show(saved.rule.id);
              void list.load();
            }}
          />
        ) : detail ? (
          <RuleDetailPage key={detail.id} open={detail} onEdit={(one) => setDraft(newDraft(one.projectPath, "", one))} onOpenFile={openFile} onOpenProject={showProject} onDeleted={back} />
        ) : tab === "night" ? (
          <NightShift list={list} />
        ) : tab === "week" ? (
          <Week />
        ) : (
          <RulesListPage
            list={list}
            isBusy={isCancelling}
            onNew={newRule}
            onOpen={show}
            onCancel={(item) => void cancel(item)}
            onReview={review}
            onOpenFile={openFile}
          />
        )}
      </div>
      {suggestion && <SuggestionReview item={suggestion} list={list} onClose={() => setSuggestion(null)} />}
    </div>
  );
}
