import { useState } from "react";
import { count } from "../../model/words";
import { Field, ProblemLine, Quiet, RowText, Segments } from "../mac";
import { Marked } from "../SessionRow";
import { safeUrl, type MergeState, type MergeWork } from "./mergeWork";
import { HOSTS, type Host, type PullRequest } from "./model";
import { openUrl } from "./outside";
import { SectionLabel, Waiting } from "./parts";
import { SavedViews, VIEWS } from "./SavedViews";

/** Where to sign in, or null if that is done. */
export function signInNote(host: Host | null): string | null {
  if (!host?.kind || host.signedIn) return null;
  const known = HOSTS[host.kind];
  if (host.kind === "bitbucket") return "Add your Bitbucket Cloud key in Task tools on your computer.";
  return `Not signed in to ${known?.name ?? host.kind}. Run \`${host.cli ?? known?.cli ?? host.kind} auth login\` in Terminal.`;
}

export function summaryOf(request: PullRequest): string {
  const state = request.state.trim().toLowerCase();
  if (state === "merged") return "Merged";
  if (state === "closed") return "Closed";
  if (state !== "open") return "Waiting";
  const waitsFor = request.waitsFor?.trim().toLowerCase() || null;
  const parts = [
    (request.isDraft || waitsFor === "draft") && "Draft",
    request.failed > 0 && `${count(request.failed, "check")} failed`,
    waitsFor === "clash" && "Has clash",
    waitsFor === "changes" && "Changes requested",
    request.unresolved > 0 && count(request.unresolved, "unresolved comment"),
  ].filter(Boolean);
  if (parts.length > 0) return parts.join(", ");
  if (!waitsFor) return "Ready to merge";
  return { checks: "Checks running", review: "Needs review" }[waitsFor] ?? "Waiting";
}

const matches = ({ title, author, number }: PullRequest, words: string) => [title, author, String(number)].some((one) => one.toLowerCase().includes(words));

export function Requests({ state, work, host, isReadOnly }: { state: MergeState; work: MergeWork; host: Host | null; isReadOnly: boolean }) {
  const [filter, setFilter] = useState("");
  const { requests, failedRequest, failedView } = state;
  const saved = state.picture?.savedViews;
  const note = signInNote(host);
  const failedUrl = safeUrl(failedRequest?.url);
  const words = filter.trim().toLowerCase();
  const isLocked = isReadOnly || state.isLoadingRequests;
  return (
    <section className="project-list">
      <div className="project-list-head">
        <SectionLabel>Pull requests</SectionLabel>
        <div className="project-views">
          <Segments label="Pull requests" options={VIEWS} value={state.view} disabled={isReadOnly} onChange={(view) => void work.loadRequests(view)} />
        </div>
      </div>
      {saved && (
        <div className="project-saved">
          <Field value={filter} placeholder="Filter loaded requests" aria-label="Filter loaded requests" onChange={(event) => setFilter(event.target.value)} />
          <SavedViews
            saved={saved}
            scope={state.view}
            query={filter}
            onEdit={(rules) => void work.updateRules(rules)}
            onChoose={(query, view) => {
              setFilter(query);
              if (view) void work.loadRequests(view);
            }}
          />
        </div>
      )}
      {note && (
        <p className="project-note">
          <Marked text={note} />
        </p>
      )}
      {state.requestsProblem && (
        <div className="project-reasons">
          <ProblemLine text={state.requestsProblem} onClose={work.dismissRequestsProblem} />
          <div className="project-buttons">
            {!failedRequest && (
              <Quiet tone="accent" disabled={isLocked} onClick={() => void work.loadRequests(failedView ?? state.view)}>
                Try again
              </Quiet>
            )}
            {failedUrl && (
              <Quiet tone="accent" icon="outside" onClick={() => openUrl(failedUrl)}>
                Open on {HOSTS[host?.kind ?? "github"]?.name ?? "GitHub"}
              </Quiet>
            )}
          </div>
        </div>
      )}
      {state.isLoadingRequests && requests.length === 0 ? (
        <div className="project-list-wait">
          <Waiting size={12} text="Checking pull requests" />
        </div>
      ) : requests.length === 0 ? (
        <p className="project-list-empty">No open pull requests</p>
      ) : (
        <div className="project-list-rows">
          {requests
            .filter((one) => !words || matches(one, words))
            .map((one) => (
              <button key={one.number} type="button" disabled={isReadOnly || state.isOpening} onClick={() => void work.openRequest(one)}>
                <RowText title={`PR ${one.number} ${one.title}`} note={summaryOf(one)} />
              </button>
            ))}
          {state.hasMoreRequests && (
            <Quiet disabled={isLocked} onClick={() => void work.loadRequests(state.view, state.requestsPage + 1)}>
              Show more
            </Quiet>
          )}
        </div>
      )}
    </section>
  );
}
