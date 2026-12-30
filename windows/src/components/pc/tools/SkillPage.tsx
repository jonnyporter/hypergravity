import { useEffect, useState } from "react";
import { count, number } from "../../../model/words";
import { showThisPc } from "../../../state/window";
import { MacLabel, Pill, ProblemLine, Quiet, Rule, Segments, SwitchRow } from "../../mac";
import { TopBar } from "../../TopBar";
import { BackLink, PcColumn } from "../parts";
import { foldersOf, sameForm, scopeChanges, scopeForm, type ScopeForm } from "./forms";
import { CUE_WORDS, bytes, shortPath, sourceWords, type Skill } from "./model";
import { LOOKING, NoteBox, PageMessage, PathLine, ProjectField, SCOPES, useDetail } from "./parts";
import { UPDATE, dismissSkillProblem, loadSkill, revealSkill, skillOf, tools, updateSkill, useTools, useToolsPage } from "./store";

const back = () => showThisPc("tools");

export function SkillPage({ id }: { id: string }) {
  return <OneSkill key={id} id={id} />;
}

function OneSkill({ id }: { id: string }) {
  useToolsPage();
  useDetail(() => void loadSkill(id), back);
  const skill = useTools((state) => skillOf(state, id));
  const problem = useTools((state) => state.skillProblems[id]);
  const isMissing = useTools((state) => state.missing[`skill:${id}`] === true);
  const isBusy = useTools((state) => state.saving[`skill:${id}`] === true);
  const isSupported = useTools((state) => state.isSupported);
  const isReachable = useTools((state) => state.isReachable);
  const [form, setForm] = useState<ScopeForm | null>(null);
  const [synced, setSynced] = useState<ScopeForm | null>(null);
  const hasEdits = form !== null && synced !== null && !sameForm(form, synced);
  const isOff = !isReachable || isBusy;

  const sync = (from: Skill) => {
    const next = scopeForm(from);
    setForm(next);
    setSynced(next);
  };
  useEffect(() => {
    if (skill && !hasEdits) sync(skill);
  }, [skill]);

  if (!skill || !isSupported || isMissing) {
    return (
      <div className="hg-column-page">
        <TopBar><BackLink title="Tools" onClick={back} /></TopBar>
        {!isSupported ? <PageMessage>{UPDATE}</PageMessage>
          : isMissing ? <PageMessage>This skill is no longer available.</PageMessage>
          : problem ? <PageMessage>{problem}</PageMessage>
          : <PageMessage isLooking>{LOOKING}</PageMessage>}
      </div>
    );
  }

  const shown = form ?? scopeForm(skill);
  const canSave = shown.scope !== "project" || foldersOf(shown).length > 0;
  const save = async () => {
    const patch = scopeChanges(shown, skill);
    const isDone = !patch || (await updateSkill(id, patch)).isDone;
    const now = skillOf(tools.get(), id);
    if (isDone && now) sync(now);
  };
  const files = [skill.fileCount === null ? "" : count(skill.fileCount, "file"), skill.sizeBytes === null ? "" : bytes(skill.sizeBytes, 1000)].filter(Boolean).join(", ");

  return (
    <div className="hg-column-page">
      <TopBar>
        <BackLink title="Tools" onClick={back} />
        <span className="pt-bar-title" data-tauri-drag-region />
        {isReachable && hasEdits && <Pill filled disabled={isBusy || !canSave} onClick={() => void save()}>Save</Pill>}
      </TopBar>
      <PcColumn width={640} className={`pt-detail ${isReachable ? "" : "pt-cached"}`}>
        <header className="pt-head">
          <h1 className="mac-title">{skill.name}</h1>
          {skill.description && <p className="pt-status">{skill.description}</p>}
          <div className="pt-place">
            <PathLine text={`${sourceWords(skill)}, ${shortPath(skill.path)}`} />
            {isReachable && skill.path && <Quiet row tone="accent" onClick={() => void revealSkill(skill)}>Reveal in File Explorer</Quiet>}
          </div>
          {skill.isShadowed && <NoteBox>Hidden by a project skill with the same name.</NoteBox>}
          {skill.hasUnseen && <NoteBox isBad>This skill contains invisible characters. Review before enabling.</NoteBox>}
          {problem && <ProblemLine text={problem} onClose={() => dismissSkillProblem(id)} />}
        </header>

        <div>
          <SwitchRow title="Enable" isOn={skill.enabled} disabled={isOff} onChange={(enabled) => void updateSkill(id, { enabled })} />
          <SwitchRow title="Hide" isOn={skill.isHidden} disabled={isOff} onChange={(is_hidden) => void updateSkill(id, { is_hidden })} />
          <Rule />
        </div>

        <section className="pt-choice is-wide">
          <MacLabel>Scope</MacLabel>
          <Segments label="Scope" height={30} disabled={isOff} options={SCOPES} value={shown.scope} onChange={(scope) => setForm({ ...shown, scope })} />
          {shown.scope === "project" && <ProjectField isLabeled={false} form={shown} disabled={isOff} onChange={(project) => setForm({ ...shown, project })} />}
        </section>

        <Capabilities skill={skill} files={files} />

        {skill.body && (
          <section className="pt-block is-tight">
            <MacLabel>SKILL.md</MacLabel>
            <pre className="pt-code" tabIndex={0} aria-label="SKILL.md">{skill.body}</pre>
          </section>
        )}
      </PcColumn>
    </div>
  );
}

function Capabilities({ skill, files }: { skill: Skill; files: string }) {
  const { cues, allowedTools, scripts } = skill;
  if (!cues.length && !allowedTools.length && !scripts.length && !files) return <div className="pt-gap" />;
  return (
    <section className="pt-block is-wide">
      {cues.length > 0 && (
        <div className="pt-facts">
          <MacLabel>Capabilities</MacLabel>
          {cues.map((one) => <p key={one}>{CUE_WORDS[one]}</p>)}
        </div>
      )}
      {allowedTools.length > 0 && (
        <div className="pt-facts">
          <MacLabel>Allowed tools</MacLabel>
          <p className="pt-mono is-whole">{allowedTools.join(", ")}</p>
        </div>
      )}
      {scripts.length > 0 && (
        <div className="pt-facts">
          <MacLabel trailing={number(scripts.length)}>Scripts</MacLabel>
          {scripts.map((one) => <p key={one} className="pt-mono is-whole">{one}</p>)}
        </div>
      )}
      {files && <p className="pt-note is-dim">{files}</p>}
    </section>
  );
}
