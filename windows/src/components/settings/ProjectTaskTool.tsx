import { useEffect, useState } from "react";
import { api, openExternalUrl } from "../../api/client";
import { useApp } from "../../state/app";
import { askSure } from "../../state/window";
import { ChoiceRow, MacLabel, Pill, ProblemLine, Quiet, RowText, Rule } from "../mac";
import { confirmed, type SureCall } from "../SureModal";
import { FormSheet, Line } from "./forms";
import { Note, Said, Waits } from "./parts";
import {
  BITBUCKET_WITHOUT, changesOf, changesOrigin, draftOf, isConnected, isPureTracker, keyOf, nameOfTool, ORIGIN_CHANGE, plainAddress, pullRequestAddress, saidBy,
  type Binding, type BindingDraft, type Issue, type IssuePage, type TaskTool,
} from "./taskTools";

interface ProjectTaskToolProps {
  path: string;
  tools: TaskTool[];
  onOriginChange: () => Promise<void>;
}

/** Where the issues of one project come from, and its open issues. */
export function ProjectTaskTool({ path, tools, onOriginChange }: ProjectTaskToolProps) {
  const isInReach = useApp((state) => state.isConnected);
  const [binding, setBinding] = useState<Binding | null>(null);
  const [draft, setDraft] = useState<BindingDraft>(draftOf({}));
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    if (!isInReach) return;
    let isHere = true;
    api.getProject(path).then(
      (found) => {
        if (!isHere) return;
        setBinding(found as Binding);
        setDraft(draftOf(found as Binding));
        setProblem(null);
      },
      (error) => isHere && setProblem(saidBy(error))
    );
    return () => {
      isHere = false;
    };
  }, [path, isInReach]);

  if (!binding) return problem ? <div className="set-tools-problem"><ProblemLine text={problem} onClose={() => setProblem(null)} /></div> : <Said>Checking sign-in status</Said>;

  const effective = binding.tracker_kind || binding.host_kind || null;
  const tool = tools.find(({ id }) => id === effective);
  const hasCredentials = Boolean(binding.tracker_account || tool?.has_token || (tool && isConnected(tool)));
  const losesKey = hasCredentials && changesOrigin(binding.tracker_url, draft.tracker_url);
  const changes = changesOf(draft, binding);
  const hasChanges = typeof changes === "string" || Object.keys(changes).length > 0;
  const change = (patch: Partial<BindingDraft>) => setDraft((now) => ({ ...now, ...patch }));

  const save = async () => {
    if (typeof changes === "string") return;
    setIsSaving(true);
    setProblem(null);
    setNotice(null);
    try {
      const next = (await api.updateProject(path, changes)) as Binding;
      setBinding(next);
      setDraft(draftOf(next));
      setNotice(changes.tracker_kind === null && !next.tracker_kind ? "Project tracker cleared" : "Project tracker saved");
      if (losesKey) await onOriginChange();
    } catch (error) {
      setProblem(saidBy(error));
    }
    setIsSaving(false);
  };
  const askToSave = () => {
    if (typeof changes === "string") return setProblem(changes);
    if (!losesKey) return void save();
    askSure({ title: "Change tracker address?", body: ORIGIN_CHANGE, confirmLabel: "Change address", destructive: true, onConfirm: save });
  };

  return (
    <>
      <div className="set-binding">
        <div className="set-binding-host">
          <RowText title="Git host" note={[binding.host_account, plainAddress(binding.host_url)].filter(Boolean).join(", ")} />
          <span>{nameOfTool(tools, binding.host_kind) || "Not detected"}</span>
        </div>
        <div>
          <MacLabel style={{ paddingBottom: 6 }}>Issue tracker</MacLabel>
          <div role="radiogroup" aria-label="Issue tracker">
            <ChoiceRow title="Same as Git host" isOn={!draft.tracker_kind} rule={false} onChoose={() => change({ tracker_kind: null })} />
            {tools.filter((one) => one.supports_issues).map((one) => (
              <ChoiceRow
                key={one.id}
                title={one.name}
                note={isPureTracker(one) ? "Issues only, pull requests use your Git host" : undefined}
                isOn={draft.tracker_kind === one.id}
                onChoose={() => change({ tracker_kind: one.id })}
              />
            ))}
          </div>
          <Rule />
        </div>
        <Line title="Tracker project or team" placeholder="LIN, PAY, or org/project" value={draft.tracker_project} onChange={(tracker_project) => change({ tracker_project })} mono />
        <Line title="Account (optional)" value={draft.tracker_account} onChange={(tracker_account) => change({ tracker_account })} />
        <Line title="Server address (optional)" placeholder="https://tracker.example.com" value={draft.tracker_url} onChange={(tracker_url) => change({ tracker_url })} mono />
        {losesKey && <Note tone="bad">{ORIGIN_CHANGE}</Note>}
        {problem ? <ProblemLine text={problem} onClose={() => setProblem(null)} /> : notice && <ProblemLine isNote text={notice} onClose={() => setNotice(null)} />}
        <div className="set-tool-acts">
          <Pill small disabled={isSaving || !hasChanges} onClick={askToSave}>{isSaving ? "Saving" : "Save"}</Pill>
          {hasChanges && (
            <Quiet
              disabled={isSaving}
              onClick={() => {
                setDraft(draftOf(binding));
                setProblem(null);
                setNotice(null);
              }}
            >
              Reset
            </Quiet>
          )}
        </div>
      </div>
      <Rule />
      <Issues key={`${effective} ${binding.tracker_project} ${plainAddress(binding.tracker_url)}`} path={path} tracker={effective} tools={tools} />
    </>
  );
}

function Issues({ path, tracker, tools }: { path: string; tracker: string | null; tools: TaskTool[] }) {
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<(IssuePage & { query: string }) | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [linked, setLinked] = useState<string | null>(null);
  const [linking, setLinking] = useState<string | null>(null);

  const load = async (next?: IssuePage & { query: string }) => {
    if (!tracker || isLoading) return;
    setIsLoading(true);
    setProblem(null);
    const words = next ? next.query : query.trim();
    try {
      const page = (await api.listProjectIssues(path, { tracker, q: words, state: "open", page: next ? next.page + 1 : 1 })) as unknown as IssuePage;
      const known = new Set(next?.issues.map(keyOf));
      setFound({ ...page, query: words, issues: [...(next?.issues ?? []), ...page.issues.filter((issue) => !known.has(keyOf(issue)))] });
    } catch (error) {
      setProblem(saidBy(error));
    }
    setIsLoading(false);
  };
  const isOff = found?.issues_enabled === false;
  const shownBy = found?.tracker ?? tracker;

  return (
    <section className="set-issues">
      <div className="set-issues-head">
        <MacLabel trailing={nameOfTool(tools, tracker)}>Issues</MacLabel>
        {tracker && <Quiet tone="accent" disabled={isLoading} onClick={() => void load()}>{isLoading ? "Checking issues" : "Load issues"}</Quiet>}
      </div>
      {!tracker ? (
        <Note>Choose a tracker or Git host to load issues.</Note>
      ) : (
        <>
          <input
            className="set-field"
            type="text"
            autoComplete="off"
            spellCheck={false}
            placeholder="Search issues"
            aria-label="Search issues"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => event.key === "Enter" && !event.nativeEvent.isComposing && void load()}
          />
          {isOff && <Note>{shownBy === "bitbucket" ? BITBUCKET_WITHOUT : "Issues aren’t available for this project."}</Note>}
          {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
          {linked && <ProblemLine isNote text={`Linked pull request to ${linked}`} onClose={() => setLinked(null)} />}
          {isLoading && !found?.issues.length && (
            <div className="set-tools-wait is-small" role="status">
              <Waits />
              Checking issues
            </div>
          )}
          {!isLoading && found?.issues.length === 0 && !isOff && <Note>No open issues</Note>}
          {found && found.issues.length > 0 && (
            <>
              <div>
                {found.issues.map((issue) => (
                  <IssueRow key={keyOf(issue)} issue={issue} isBusy={linking !== null} onLink={() => setLinking(keyOf(issue))} />
                ))}
                <Rule />
              </div>
              {found.has_more && <Quiet tone="accent" disabled={isLoading} onClick={() => void load(found)}>Show more</Quiet>}
            </>
          )}
        </>
      )}
      {linking && (
        <LinkSheet
          path={path}
          issue={linking}
          tracker={shownBy}
          name={nameOfTool(tools, shownBy)}
          onLinked={(url) => {
            setFound((now) => now && { ...now, issues: now.issues.map((one) => (keyOf(one) === linking ? { ...one, linked_pr_url: url } : one)) });
            setLinked(linking);
          }}
          onClose={() => setLinking(null)}
        />
      )}
    </section>
  );
}

function IssueRow({ issue, isBusy, onLink }: { issue: Issue; isBusy: boolean; onLink: () => void }) {
  const link = issue.linked_pr_url?.startsWith("https://") ? issue.linked_pr_url : null;
  return (
    <div className="set-issue">
      <div className="set-issue-line">
        <p>
          <code>{keyOf(issue)}</code>
          <span title={issue.title}>{issue.title}</span>
        </p>
        <Pill small disabled={isBusy} aria-label={`Link pull request to issue, ${keyOf(issue)}`} onClick={onLink}>Link pull request to issue</Pill>
      </div>
      {issue.tainted !== false && <Note tone="dim">This session read outside text. Commands and sends ask first.</Note>}
      {link && <Quiet tone="accent" className="set-issue-link" title={link} onClick={() => void openExternalUrl(link)}><span>{link}</span></Quiet>}
    </div>
  );
}

interface LinkSheetProps {
  path: string;
  issue: string;
  tracker: string | null;
  name: string;
  onLinked: (url: string) => void;
  onClose: () => void;
}

function LinkSheet({ path, issue, tracker, name, onLinked, onClose }: LinkSheetProps) {
  const [address, setAddress] = useState("");
  const pr_url = pullRequestAddress(address);
  return (
    <FormSheet
      title={`Link pull request to ${issue} on ${name}?`}
      note="Nothing is sent until you confirm."
      width={480}
      save="Link pull request"
      saving="Saving"
      onClose={onClose}
      onSave={async () => {
        if (!pr_url) return "Enter an HTTPS pull request address without a password.";
        const body = { path, pr_url, tracker };
        const check: SureCall = { method: "POST", path: `/api/project/issues/${encodeURIComponent(issue)}/link-pr`, body };
        const answer = await confirmed({ title: `Link pull request to ${issue}?`, confirmLabel: "Link pull request", check }, (code) => api.linkIssuePr(issue, body, code));
        if (!answer) return "";
        if (answer.linked !== true) return "Couldn’t link pull request to this issue.";
        onLinked(plainAddress(answer.url as string) ?? pr_url);
      }}
    >
      <Line title="Pull request address" placeholder="https://github.com/org/project/pull/42" value={address} onChange={setAddress} mono isFirst />
      {pr_url && <p className="set-tool-code is-whole">{pr_url}</p>}
    </FormSheet>
  );
}
