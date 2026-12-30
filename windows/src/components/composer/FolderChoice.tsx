import { useEffect, useMemo, useRef, useState } from "react";
import { api, pickFolder } from "../../api/client";
import { count, nameOf } from "../../model/words";
import { app, useApp, wordsOf } from "../../state/app";
import { usePreferences } from "../../state/preferences";
import { WITHOUT_PROJECT, isWithoutProject, reposIn, start } from "../../state/start";
import { askSure } from "../../state/window";
import { ChoiceRow, MacLabel, MenuButton, Quiet, Rule, SwitchRow } from "../mac";
import { shortPath } from "../pc/tools/model";
import { readRepos, type Repo } from "../project/model";
import { bytes } from "./GivenRow";
import { ChoiceButton } from "./ModeChoice";
import { TurningArc } from "./ModelChooser";

/** The folder for a session that is not there yet. */
export function FolderChoice({ folder, hasGit, ownCopy, onOwnCopy, onChoose }: {
  folder: string;
  hasGit: boolean;
  ownCopy: boolean;
  onOwnCopy: (isOn: boolean) => void;
  onChoose: (folder: string) => void;
}) {
  const { recentFolders } = usePreferences();
  const sessions = useApp((state) => state.sessions);
  const canHaveNone = useApp((state) => state.status?.work_without_project) ?? false;
  const [suggested, setSuggested] = useState<string[]>([]);
  useEffect(() => {
    void api.getSuggestedWorkspaces().then(({ folders }) => setSuggested(folders.map((one) => one.path))).catch(() => {});
  }, []);
  const folders = useMemo(() => {
    const own = [...sessions].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).filter((one) => !one.without_project).map((one) => one.copy_of ?? one.workspace_path);
    return [...new Set([...recentFolders, ...own, ...suggested])].filter((one) => one && !isWithoutProject(one)).slice(0, 200);
  }, [recentFolders, sessions, suggested]);
  const hasNone = isWithoutProject(folder);
  const title = !folder ? "Choose folder" : hasNone ? "No folder" : `${nameOf(folder)}${ownCopy ? ", copy" : ""}`;
  return (
    <ChoiceButton title={title} label="Folder">
      {(close) => {
        const take = (path: string) => {
          onChoose(path);
          close();
        };
        return (
          <div className="pick-folders">
            <MacLabel>Folder on this computer</MacLabel>
            {folders.length > 0 && (
              <>
                <div role="radiogroup" aria-label="Folder on this computer" className="pick-folder-list">
                  {folders.map((path, index) => (
                    <ChoiceRow key={path} title={nameOf(path)} note={shortPath(path)} isOn={path === folder} rule={index > 0} onChoose={() => take(path)} />
                  ))}
                </div>
                <Rule />
              </>
            )}
            {canHaveNone && (
              <ChoiceRow
                title="No folder"
                note="Files go to a new folder inside Hypergravity in your home folder."
                isOn={hasNone}
                rule={false}
                onChoose={() => take(WITHOUT_PROJECT)}
              />
            )}
            <Quiet onClick={() => {
              close();
              void pickFolder().then((path) => path && onChoose(path)).catch((error) => app.set({ problem: wordsOf(error) }));
            }}>
              Choose another folder
            </Quiet>
            <Rule />
            <CloneChoice onChoose={take} />
            {hasGit && !hasNone && (
              <>
                <RepositoriesChoice folder={folder} />
                <SwitchRow
                  title="Work in a separate copy"
                  note="Uses a separate folder and Git branch. Your files stay untouched until you merge."
                  isOn={ownCopy}
                  rule={false}
                  onChange={onOwnCopy}
                />
              </>
            )}
          </div>
        );
      }}
    </ChoiceButton>
  );
}

/** In which repositories of the folder the session works, where it has several. */
function RepositoriesChoice({ folder }: { folder: string }) {
  const [found, setFound] = useState<Repo[]>([]);
  start.use((state) => state.repos);
  useEffect(() => {
    let isOver = false;
    setFound([]);
    void api.getProject(folder).then((raw) => !isOver && setFound((readRepos(raw) ?? []).filter((one) => one.included))).catch(() => {});
    return () => { isOver = true; };
  }, [folder]);
  const ids = found.filter((one) => !one.readOnly && (one.kind === "git" || one.kind === "submodule")).map((one) => one.id);
  if (found.length < 2 || !ids.length) return null;
  const chosen = ids.filter((id) => (reposIn(folder) ?? ids).includes(id));
  const entries = found.filter((one) => ids.includes(one.id)).map(({ id, title }) => {
    const isOn = chosen.includes(id);
    return {
      title, isOn, disabled: isOn && chosen.length === 1,
      onChoose: () => start.set({ repos: { folder, ids: ids.filter((one) => (one === id ? !isOn : chosen.includes(one))) } }),
    };
  });
  const words = count(chosen.length, "repository", "repositories");
  return <MenuButton label={words} entries={entries}>{words}</MenuButton>;
}

type ClonePlan = { address: string; path: string; size?: number | null };

/** A project that is not on this PC yet. What would be fetched and where to is asked first. */
function CloneChoice({ onChoose }: { onChoose: (path: string) => void }) {
  const [isOpen, setIsOpen] = useState(false);
  const [address, setAddress] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [running, setRunning] = useState<string | null>(null);
  const latest = useRef(running);
  latest.current = running;
  const stop = () => {
    if (latest.current) void api.cloneProject({ id: latest.current, operation: "stop", address: "", parent: "" }).catch(() => {});
    setRunning(null);
  };
  useEffect(() => stop, []);

  const run = async (operation: "preview" | "fetch", from: string, parent: string) => {
    const id = crypto.randomUUID();
    setRunning(id);
    setProblem(null);
    try {
      const plan = (await api.cloneProject({ id, operation, address: from, parent })) as unknown as ClonePlan | null;
      return latest.current === id ? plan : null;
    } catch (error) {
      if (latest.current === id) setProblem(wordsOf(error));
      return null;
    } finally {
      setRunning(null);
    }
  };
  const fetchProject = async () => {
    if (!address.trim() || running) return;
    const plan = await run("preview", address.trim(), app.get().status?.default_workspace ?? "");
    if (!plan) return;
    askSure({
      title: "Fetch this project?",
      body: [plan.address, shortPath(plan.path), plan.size ? bytes(plan.size) : null].filter(Boolean).join("\n"),
      undoNote: "You can delete the new folder in File Explorer.",
      confirmLabel: "Fetch project",
      reversible: true,
      onConfirm: async () => {
        const done = await run("fetch", plan.address, plan.path.replace(/[\\/][^\\/]+$/, ""));
        if (done) onChoose(done.path);
      },
    });
  };
  return (
    <div className="pick-clone">
      {running ? (
        <span><TurningArc size={14} width={2} /><Quiet onClick={stop}>Stop</Quiet></span>
      ) : isOpen ? (
        <>
          <input
            autoFocus
            value={address}
            placeholder="Git address or owner/name"
            aria-label="Git address or owner/name"
            spellCheck={false}
            onChange={(event) => setAddress(event.target.value)}
            onKeyDown={(event) => event.key === "Enter" && void fetchProject()}
          />
          <Quiet disabled={!address.trim()} onClick={() => void fetchProject()}>Fetch project</Quiet>
        </>
      ) : (
        <Quiet onClick={() => setIsOpen(true)}>From a Git address</Quiet>
      )}
      {problem && <p>{problem}</p>}
    </div>
  );
}
