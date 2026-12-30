import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { wordsOf } from "../../state/app";
import { openSide } from "../../state/window";
import { MacLabel, Pill, ProblemLine, Quiet, SwitchRow } from "../mac";
import { bringsBackInto, missingForRequest, placeWords, sentences, unpushedWords, type GitForm, type GitWork } from "./git";
import { GrowingField } from "./parts";
import { Git, PullRequest, Screen } from "./words";

/** A title that was cut says so with dots, a commit should not. */
const firstMessage = (title: string) => title.replace(/^[.… ]+|[.… ]+$/g, "");

/** Under the changes: commit them, push them, ask others to look at them. */
export function GitBox({ git, title, hasChanges, isQuiet, onDone }: {
  git: GitWork;
  title: string;
  hasChanges: boolean;
  isQuiet: boolean;
  /** Something was committed, so the list above is out of date. */
  onDone: () => void;
}) {
  const { facts, step, news, problem, message, form } = git.use((state) => state);
  const [branch, setBranch] = useState("");
  const [heading, setHeading] = useState("");
  const [words, setWords] = useState("");
  const [isDraft, setDraft] = useState(false);
  const [suggested, setSuggested] = useState<GitForm | null>(null);
  const [isDrafting, setDrafting] = useState(false);
  const [canDraft, setCanDraft] = useState(true);
  /** An answer that comes after something else was opened is not used. */
  const drafts = useRef(0);
  const isNeeded = Boolean(
    facts?.is_repo &&
      (hasChanges || unpushedWords(facts) || facts.pull_request || problem || news || bringsBackInto(facts) || (facts.can_open_pull_request && facts.ahead_of_main > 0) || form === "pullRequest")
  );

  useEffect(() => {
    if (hasChanges && !git.get().message) git.set({ message: firstMessage(title) });
  }, [git, hasChanges, title]);
  useEffect(() => {
    drafts.current += 1;
    setDrafting(false);
    setSuggested((now) => (now === form ? now : null));
    if (form === "pullRequest" && facts) setHeading((now) => now || (facts.ahead_of_main === 1 && !hasChanges && facts.last_commit) || title);
  }, [form]);
  if (!facts || !isNeeded) return null;

  const isBusy = step !== null;
  const pill = (isFilled = true) => isFilled && !isQuiet;
  const show = (next: GitForm) => git.set({ form: next });
  const stopDraft = () => {
    drafts.current += 1;
    setDrafting(false);
  };
  const close = () => {
    stopDraft();
    setSuggested(null);
    git.set({ problem: null, form: "commit" });
  };
  const commit = async (push: boolean) => {
    if (!(await git.commit(push))) return;
    setSuggested(null);
    onDone();
  };
  const makeBranch = async () => {
    if (await git.makeBranch(branch)) {
      setSuggested(null);
      if (form === "branch") show("commit");
    }
  };
  const suggest = async (kind: GitForm) => {
    if (isDrafting) return stopDraft();
    const mine = (drafts.current += 1);
    setDrafting(true);
    try {
      const draft = await git.draft(kind === "pullRequest" ? "pull_request" : kind);
      if (mine !== drafts.current) return;
      if (!draft) setCanDraft(false);
      else {
        const text = kind === "commit" && draft.body ? `${draft.title}\n\n${draft.body}` : draft.title;
        if (kind === "commit" && text) git.set({ message: text });
        if (kind === "branch" && text) setBranch(text);
        if (kind === "pullRequest" && text) setHeading(text);
        if (kind === "pullRequest" && draft.body) setWords(draft.body);
        if (text || kind === "pullRequest") setSuggested(kind);
        git.set({ problem: null });
      }
    } catch (error) {
      if (mine === drafts.current) git.set({ problem: wordsOf(error) });
    }
    if (mine === drafts.current) setDrafting(false);
  };

  const suggestion = canDraft && (
    <Quiet tone="accent" disabled={isBusy} onClick={() => void suggest(form)}>
      {isDrafting ? PullRequest.drafting : PullRequest.draftText}
    </Quiet>
  );
  const answers = (yes: string, isReady: boolean, run: () => Promise<void>) => (
    <>
      <Pill filled={pill()} disabled={!isReady || isBusy || isDrafting} onClick={() => void run()}>{yes}</Pill>
      <Pill disabled={isBusy} onClick={close}>{Screen.labelCancel}</Pill>
    </>
  );
  const branchField = <GitField label={Screen.labelNewBranchName} value={branch} onChange={setBranch} />;
  const messageField = <GitField label={Screen.labelCommitMessage} value={message} onChange={(next) => git.set({ message: next })} most={5} />;
  const request = facts.pull_request;
  const into = bringsBackInto(facts);
  const isAhead = unpushedWords(facts) !== null;
  const canOpen = !hasChanges && facts.can_open_pull_request && facts.ahead_of_main > 0;
  const missing = missingForRequest(facts, hasChanges);

  return (
    <section className="side-git" aria-label={Screen.labelCommit}>
      {suggested === form && <p className="side-note is-dim">{PullRequest.draftLabel}</p>}
      {form === "commit" && (
        <>
          {hasChanges && messageField}
          <p className="side-note">{sentences(news, hasChanges ? Screen.labelCommitsAllChangesInThisFolder(facts.branch ? ` to ${facts.branch}` : "") : unpushedWords(facts) ?? placeWords(facts))}</p>
          {hasChanges && (
            <Buttons end={<>{suggestion}<Quiet disabled={isBusy} onClick={() => { setBranch(""); show("branch"); }}>{Screen.labelNewBranch}</Quiet></>}>
              <Pill filled={pill(!facts.remote)} disabled={isBusy || isDrafting || !message.trim()} onClick={() => void commit(false)}>
                {step === "commit" ? Screen.labelCommitting : Screen.labelCommit}
              </Pill>
              {facts.remote && (
                <Pill filled={pill()} disabled={isBusy || isDrafting || !message.trim()} onClick={() => void commit(true)}>{Screen.labelCommitAndPush}</Pill>
              )}
            </Buttons>
          )}
          {(request || canOpen || (!hasChanges && (isAhead || into))) && (
            <Buttons>
              {!hasChanges && isAhead && (
                <Pill filled={pill()} disabled={isBusy} onClick={() => void git.push()}>{step === "push" ? Screen.labelPushing : Screen.labelPush}</Pill>
              )}
              {request ? (
                <Pill disabled={isBusy} onClick={() => openSide("request")}>{PullRequest.tab(request.number)}</Pill>
              ) : (
                canOpen && <Pill filled={pill(!isAhead)} disabled={isBusy} onClick={() => show("pullRequest")}>{Screen.labelOpenPullRequest}</Pill>
              )}
              {!hasChanges && into && (
                <Pill filled={pill(!isAhead && !canOpen)} disabled={isBusy} title={Screen.labelMergesCommitsFromThisCopyIntoThe} onClick={() => void git.bringBack(into)}>
                  {step === "bringBack" ? Screen.labelMerging : Screen.labelMergeInto(into)}
                </Pill>
              )}
            </Buttons>
          )}
        </>
      )}
      {form === "branch" && (
        <>
          {branchField}
          <Buttons end={suggestion}>{answers(step === "branch" ? Screen.labelCreating : Screen.labelCreateBranch, Boolean(branch.trim()), makeBranch)}</Buttons>
        </>
      )}
      {form === "pullRequest" && (
        <>
          {missing && <p className="side-row-note">{missing.words}</p>}
          {missing?.what === "branch" && branchField}
          {missing?.what === "commit" && messageField}
          {!missing && !request && (
            <>
              <GitField label={Screen.labelPullRequestTitle} value={heading} onChange={setHeading} />
              <GitField label={Screen.labelDescription} value={words} onChange={setWords} least={2} most={6} />
              <SwitchRow rule={false} title={Screen.labelOpenAsDraft} note={Screen.labelOthersCanViewItButItCan} isOn={isDraft} onChange={setDraft} />
            </>
          )}
          <Buttons end={!missing && !request && suggestion}>
            {request && <Pill filled={pill()} onClick={() => openSide("request")}>{PullRequest.tab(request.number)}</Pill>}
            {missing?.what === "branch" && answers(step === "branch" ? Screen.labelCreating : Screen.labelCreateBranch, Boolean(branch.trim()), makeBranch)}
            {missing?.what === "commit" && answers(step === "commit" ? Screen.labelCommitting : Screen.labelCommit, Boolean(message.trim()), () => commit(false))}
            {(request || missing?.what === "gitHub" || missing?.what === "commits") && <Quiet onClick={close}>{Git.notNow}</Quiet>}
            {!request && !missing &&
              answers(step === "pullRequest" ? Screen.labelOpening : Screen.labelOpenPullRequest, Boolean(heading.trim()), async () => {
                if (!(await git.openRequest(heading, words, isDraft))) return;
                setHeading("");
                setWords("");
                close();
              })}
          </Buttons>
        </>
      )}
      {problem && <ProblemLine text={problem} onClose={() => git.set({ problem: null })} />}
    </section>
  );
}

function Buttons({ children, end }: { children: ReactNode; end?: ReactNode }) {
  return (
    <div className="side-git-buttons">
      {children}
      {end && <span className="side-end">{end}</span>}
    </div>
  );
}

export function GitField({ label, value, onChange, least = 1, most = 1 }: { label: string; value: string; onChange: (value: string) => void; least?: number; most?: number }) {
  const id = useId();
  return (
    <div className="side-git-field" id={id}>
      <MacLabel>{label}</MacLabel>
      <GrowingField aria-labelledby={id} least={least} most={most} value={value} onChange={(event) => onChange(most > 1 ? event.target.value : event.target.value.replace(/\n/g, " "))} />
    </div>
  );
}
