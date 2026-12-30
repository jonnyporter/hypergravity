import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { count } from "../../model/words";
import { wordsOf } from "../../state/app";
import { Chevron, Field, Pill, ProblemLine, Rule, SwitchRow } from "../mac";
import { readRepos, type Repo } from "./model";
import { Note, Problem } from "./parts";
import { isMissingRoute } from "./work";

const SHOWN_FIRST = 20;

const isGit = (repo: Repo) => repo.kind === "git" || repo.kind === "submodule";

function metaOf(repo: Repo): string {
  return [
    repo.relPath !== repo.name && repo.relPath,
    repo.kind === "plain" ? "Plain folder" : repo.kind === "submodule" && "Submodule",
    repo.readOnly ? "Read only" : isGit(repo) && !repo.hasRemote && "No remote",
  ]
    .filter(Boolean)
    .join(", ");
}

function mistakeIn(repos: Repo[]): string | null {
  for (const one of repos) {
    if (!one.included || one.readOnly || one.kind !== "submodule") continue;
    if (!one.target.trim()) return `${one.title} needs a target branch.`;
    const parent = repos.find((other) => other.id === one.parent);
    if (parent && !parent.included) return `${one.title} can’t be included without ${parent.title}.`;
  }
  return null;
}

const choiceOf = (repo: Repo) => ({
  id: repo.id,
  rel_path: repo.relPath,
  included: repo.included,
  read_only: repo.readOnly,
  target: isGit(repo) && !repo.readOnly && repo.target.trim() ? repo.target.trim() : null,
});

/** Which repositories in the folder of the project its sessions work on. Shown where there are several. */
export function Repositories({ path, isReadOnly, onSaved }: { path: string; isReadOnly: boolean; onSaved: () => void }) {
  const [saved, setSaved] = useState<Repo[] | null>(null);
  const [repos, setRepos] = useState<Repo[]>([]);
  const [isOpen, setIsOpen] = useState(true);
  const [showsAll, setShowsAll] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [isKept, setIsKept] = useState(false);

  const put = useCallback((raw: Record<string, unknown>) => {
    const next = readRepos(raw);
    setSaved(next);
    setRepos(next ?? []);
  }, []);
  useEffect(() => {
    if (isReadOnly) return;
    let isOver = false;
    // The page itself says what is wrong with the project.
    api.getProject(path).then((raw) => !isOver && put(raw), () => {});
    return () => {
      isOver = true;
    };
  }, [isReadOnly, path, put]);

  if (!saved || saved.length < 2) return null;
  const mistake = mistakeIn(repos);
  const isChanged = repos.some((one, index) => {
    const before = saved[index];
    return one.included !== before.included || one.readOnly !== before.readOnly || one.target.trim() !== before.target.trim();
  });
  const change = (id: string, part: Partial<Repo>) => {
    setRepos(repos.map((one) => (one.id === id ? { ...one, ...part } : one)));
    setIsKept(false);
  };
  const save = async () => {
    setIsSaving(true);
    setProblem(null);
    setIsKept(false);
    try {
      put(await api.updateProject(path, { repos: repos.map(choiceOf) }));
      setIsKept(true);
      onSaved();
    } catch (error) {
      if (isMissingRoute(error)) setSaved(null);
      else setProblem(wordsOf(error));
    } finally {
      setIsSaving(false);
    }
  };
  const folds = repos.length > SHOWN_FIRST;
  const total = count(repos.length, "repository", "repositories");
  return (
    <section className="project-repos">
      <button type="button" className="project-repos-head" aria-expanded={isOpen} onClick={() => setIsOpen(!isOpen)}>
        <Chevron to={isOpen ? "down" : "forward"} width={isOpen ? 9 : 4.5} />
        <strong>Repositories</strong>
        <span>{total}</span>
      </button>
      {isOpen && (
        <>
          <Note>{total} found in this folder. Choose which ones sessions copy.</Note>
          <div className="project-repos-list">
            {(folds && !showsAll ? repos.slice(0, SHOWN_FIRST) : repos).map((one) => (
              <div key={one.id} className="project-repo">
                <SwitchRow
                  rule={false}
                  title={
                    <strong title={one.relPath}>
                      <span className="project-unseen">Include in sessions, </span>
                      {one.title}
                    </strong>
                  }
                  note={metaOf(one)}
                  isOn={one.included}
                  disabled={isReadOnly}
                  onChange={(included) => change(one.id, { included })}
                />
                {one.included && (
                  <div>
                    <SwitchRow rule={false} title="Read only, never copy or merge" isOn={one.readOnly} disabled={isReadOnly} onChange={(readOnly) => change(one.id, { readOnly })} />
                    {isGit(one) && !one.readOnly && (
                      <label>
                        <span>Target branch</span>
                        <Field mono value={one.target} placeholder="main" disabled={isReadOnly} onChange={(event) => change(one.id, { target: event.target.value })} />
                      </label>
                    )}
                  </div>
                )}
              </div>
            ))}
            {folds && (
              <button type="button" className="project-quiet is-fold has-line" onClick={() => setShowsAll(!showsAll)}>
                {showsAll ? "Show fewer" : `Show all ${repos.length}`}
              </button>
            )}
          </div>
          {mistake ? <Problem text={mistake} /> : problem ? <ProblemLine text={problem} onClose={() => setProblem(null)} /> : isKept && <Note>Repositories saved</Note>}
          <div>
            <Pill small disabled={isReadOnly || isSaving || !isChanged || mistake !== null} onClick={() => void save()}>
              {isSaving ? "Saving" : "Save repositories"}
            </Pill>
          </div>
        </>
      )}
      <Rule />
    </section>
  );
}
