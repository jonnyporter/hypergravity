import { useEffect, type ReactNode } from "react";
import { Store } from "../../state/store";
import type { SessionSummary, Work, WorkStep } from "../../types/hypergravity";
import { ProblemLine, SwitchRow } from "../mac";
import { changesOf } from "./changesWork";
import { GitField } from "./GitBox";
import { hasRemote, isMulti, namesOf, reposOf, type Repo } from "./multi";
import { multiOf, needsMerge, needsMessage, pushable, undoPlan, type RepoChanges } from "./multiWork";
import { Problem } from "./parts";
import { SureForm } from "./SureForm";
import { Changes, Multi } from "./words";

export type MultiSheet = "merge" | "push" | "requests" | "undo";

/** What is merged, pushed, opened or taken back, repository by repository, before it happens. */
export function MultiSheets({ sheet, session, work, repos, onClose }: { sheet: MultiSheet | null; session: SessionSummary; work: Work | null; repos: Repo[]; onClose: () => void }) {
  if (sheet === "merge") return <MergeSheet session={session} work={work} onClose={onClose} />;
  if (sheet === "push") return <PushSheet session={session} repos={repos} onClose={onClose} />;
  if (sheet === "requests") return <RequestsSheet session={session} repos={repos} onClose={onClose} />;
  return sheet && work && <UndoSheet session={session} work={work} onClose={onClose} />;
}

export const NONE: RepoChanges[] = [];

const SHEETS: Record<string, MultiSheet> = { land: "merge", push_all: "push", undo_merge: "undo" };
const asked = new Store<{ of: { id: string; sheet: MultiSheet } | null }>({ of: null });

/** A step of the conversation that does something in several repositories. False with only one. */
export function askSeveral(id: string, step: WorkStep, work: Work | null): boolean {
  const sheet = SHEETS[step.do];
  if (!sheet || !isMulti(work)) return false;
  asked.set({ of: { id, sheet } });
  return true;
}

/** Stands in the conversation, so that the question comes without opening the panel. */
export function AskedOfSeveral({ session, work }: { session: SessionSummary; work: Work | null }) {
  const sheet = asked.use(({ of }) => (of?.id === session.id ? of.sheet : null));
  return sheet && <AskedSheet key={sheet} sheet={sheet} session={session} work={work} />;
}

function AskedSheet({ sheet, session, work }: { sheet: MultiSheet; session: SessionSummary; work: Work | null }) {
  const multi = multiOf(session.id);
  const changes = changesOf(session.id);
  const loaded = changes.use((state) => state.changes?.repos) ?? NONE;
  multi.use((state) => state.opened);
  useEffect(() => void changes.load(), [changes]);
  return <MultiSheets sheet={sheet} session={session} work={work} repos={work ? multi.reposFrom(work, loaded) : []} onClose={() => asked.set({ of: null })} />;
}

/** Where the changes of several repositories go. */
export const targetOf = (work: Work | null, repos: RepoChanges[]): string =>
  work?.main?.branch || repos.find((one) => one.target?.trim())?.target || reposOf(work).find((one) => one.main?.branch)?.main?.branch || "main";

function MergeSheet({ session, work, onClose }: { session: SessionSummary; work: Work | null; onClose: () => void }) {
  const multi = multiOf(session.id);
  const { messages, problem } = multi.use((state) => state);
  const changes = changesOf(session.id).use((state) => state);
  const repos = changes.changes?.repos ?? NONE;
  const known = reposOf(work);
  const taking = repos.filter((one) => needsMerge(one, known.find((each) => each.id === one.id)));
  const branch = targetOf(work, taking);
  const names = namesOf(taking);
  const missing = multi.withoutMessage(taking);
  useEffect(() => multi.suggest(repos, session.title), [multi, repos, session.title]);
  return (
    <SureForm
      title={Multi.confirmMergeTitle(taking.length, branch)}
      action={Multi.confirmMergeButton(taking.length)}
      path={`${multi.path}/land`}
      request={multi.landRequest(repos, work?.why)}
      isAllowed={!changes.isLoading && taking.length > 0 && missing.length === 0}
      submit={(code) => multi.land(repos, work?.why, code)}
      onClose={onClose}
    >
      {taking.map((repo) => (
        <div key={repo.id} className="side-form-repo">
          <Line name={names.get(repo.id)!} value={repo.target ?? branch} />
          {needsMessage(repo) ? (
            <GitField label={Multi.commitMessageFor(names.get(repo.id)!)} value={messages[repo.id] ?? ""} onChange={(next) => multi.write(repo.id, next)} most={3} />
          ) : (
            !hasRemote(repo) && <small>{Multi.noRemote}</small>
          )}
        </div>
      ))}
      {!changes.changes ? (
        changes.problem ? <Problem text={changes.problem} /> : <small>{Changes.checking}</small>
      ) : missing.length > 0 ? (
        <Problem text={Multi.mergeMissingMessages(missing.map((one) => names.get(one.id)!))} />
      ) : (
        problem && <Problem text={problem} />
      )}
    </SureForm>
  );
}

function Line({ name, value }: { name: string; value: string }) {
  return (
    <p className="side-form-line">
      <span title={name}>{name}</span>
      <code title={value}>{value}</code>
    </p>
  );
}

function PushSheet({ session, repos, onClose }: { session: SessionSummary; repos: Repo[]; onClose: () => void }) {
  const multi = multiOf(session.id);
  const problem = multi.use((state) => state.problem);
  const names = namesOf(repos);
  const taking = pushable(repos);
  return (
    <SureForm
      title={Multi.confirmPushTitle(taking.length)}
      action={Multi.confirmPushButton(taking.length)}
      path={`${multi.path}/push-all`}
      request={multi.pushRequest(repos)}
      isAllowed={taking.length > 0}
      submit={(code) => multi.push(repos, code)}
      onClose={onClose}
    >
      <Lines>{taking.map((repo) => <Line key={repo.id} name={names.get(repo.id)!} value={repo.remote ?? ""} />)}</Lines>
      {problem && <Problem text={problem} />}
    </SureForm>
  );
}

const Lines = ({ children }: { children: ReactNode }) => <div className="side-form-lines">{children}</div>;

function RequestsSheet({ session, repos, onClose }: { session: SessionSummary; repos: Repo[]; onClose: () => void }) {
  const multi = multiOf(session.id);
  const { drafts, problem, news } = multi.use((state) => state);
  const names = namesOf(repos);
  const taking = multi.requestable(repos);
  const ids = taking.map((one) => one.id).join(" ");
  useEffect(() => multi.suggestRequests(taking, session.title), [multi, ids, session.title]);
  const untitled = taking.find((one) => !drafts[one.id]?.title.trim());
  return (
    <SureForm
      title={Multi.openPullRequestsTitle(taking.length)}
      action={Multi.openPullRequestsButton(taking.length)}
      path={`${multi.path}/pull-requests`}
      request={multi.openRequest(repos)}
      isAllowed={taking.length > 0 && !untitled}
      submit={(code) => multi.open(repos, code)}
      onClose={onClose}
    >
      {taking.map((repo) => {
        const { title = "", body = "", isDraft = false } = drafts[repo.id] ?? {};
        return (
          <div key={repo.id} className="side-form-repo">
            <strong>{names.get(repo.id)}</strong>
            <GitField label={Multi.pullRequestTitle(names.get(repo.id)!)} value={title} onChange={(next) => multi.draft(repo.id, { title: next })} />
            <GitField label={Multi.pullRequestBody} value={body} onChange={(next) => multi.draft(repo.id, { body: next })} least={2} most={4} />
            <SwitchRow title={Multi.openAsDraft} isOn={isDraft} onChange={(isOn) => multi.draft(repo.id, { isDraft: isOn })} />
          </div>
        );
      })}
      {taking.length > 1 && (
        <p className="side-form-related">
          <span>{Multi.relatedPullRequests}</span>
          {taking.map((one) => names.get(one.id)).join(", ")}
        </p>
      )}
      {news?.isProblem && <ProblemLine text={news.text} onClose={() => multi.set({ news: null })} />}
      {untitled ? <Problem text={Multi.blankPullRequestTitle(names.get(untitled.id)!)} /> : problem && <Problem text={problem} />}
    </SureForm>
  );
}

function UndoSheet({ session, work, onClose }: { session: SessionSummary; work: Work; onClose: () => void }) {
  const multi = multiOf(session.id);
  const problem = multi.use((state) => state.problem);
  const { repos, onlySafe, reason } = undoPlan(work);
  const names = namesOf(reposOf(work));
  const wrong = reason ?? problem;
  return (
    <SureForm
      title={onlySafe ? Multi.undoMergeSafeTitle : Multi.undoMergeTitle}
      action={Multi.undoMerge}
      path={`${multi.path}/undo-merge`}
      request={multi.undoRequest(work)}
      isAllowed={!reason}
      submit={(code) => multi.undo(work, code)}
      onClose={onClose}
    >
      <Lines>{repos.map((repo) => <Line key={repo.id} name={names.get(repo.id)!} value={repo.main?.branch ?? "main"} />)}</Lines>
      {wrong && <Problem text={wrong} />}
    </SureForm>
  );
}
