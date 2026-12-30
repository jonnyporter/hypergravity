import { useEffect, type ReactNode } from "react";
import { openTerminalAt, revealPath } from "../../api/native";
import { count, nameOf, shortTime } from "../../model/words";
import { isInCopy } from "../../model/sessions";
import { useApp } from "../../state/app";
import { showSession } from "../../state/window";
import type { SessionSummary } from "../../types/hypergravity";
import type { StatusMarkKind } from "../Icons";
import { Pill, Rule } from "../mac";
import { shortPath } from "../pc/tools/model";
import { readySessions, type Commit, type LostLines, type Piece, type PieceDetail } from "./model";
import { act } from "./outside";
import { Counts, Note, PanelPage, Problem, SectionLabel, Waiting, WorkHead, WorkLine } from "./parts";
import type { ProjectWork } from "./work";

type Standing = "lost" | "landed" | "unclear" | "working" | "committed" | null;

/** The piece itself knows more than the list, which may be older. */
function standingOf(piece: Piece | undefined, detail: PieceDetail | null): Standing {
  if (!detail) return piece?.stage ?? null;
  if (detail.lost.length > 0 || detail.state === "lost") return "lost";
  if (detail.state === "arrived") return "landed";
  if (detail.state === "unclear") return "unclear";
  if (detail.state === "nothing") return null;
  return piece?.stage === "working" ? "working" : "committed";
}

const stageLine = (standing: Exclude<Standing, null>, target: string) =>
  (
    ({
      lost: ["failed", "Missing lines"],
      landed: ["arrived", `In ${target}`],
      unclear: ["unfinished", "Unclear"],
      working: ["working", "Working"],
      committed: ["ready", "Committed"],
    }) satisfies Record<string, [StatusMarkKind, string]>
  )[standing];

function Fact({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="project-fact">
      <dt>{title}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function PathList({ files }: { files: string[] }) {
  return (
    <>
      <ul className="project-paths">
        {files.map((one) => (
          <li key={one}>{one}</li>
        ))}
      </ul>
      {files.length > 0 && <Rule />}
    </>
  );
}

function Clash({ title, files, isMain }: { title: string; files: string[]; isMain: boolean }) {
  const what = files.length === 1 ? files[0] : count(files.length, "file");
  return (
    <section>
      <h2 className={isMain ? "is-bad" : ""}>{files.length === 0 ? `Clashes with ${title}` : `Clashes with ${title}: ${what}`}</h2>
      <PathList files={files} />
    </section>
  );
}

function whyLost({ isBack, lostIn, lines, moreLines }: LostLines): string | null {
  if (!lostIn) return !isBack ? null : lines.length + moreLines === 1 ? "This session removed this line, but it’s back." : "This session removed these lines, but they’re back.";
  const by = [lostIn.author && `by ${lostIn.author}`, shortTime(lostIn.at)].filter(Boolean).join(", ");
  return `${isBack ? "Added back" : "Removed"} in “${lostIn.title}”${by && `, ${by}`}`;
}

function Lost({ lost }: { lost: LostLines }) {
  const why = whyLost(lost);
  const place = lost.line === null ? lost.path : `${lost.path}, line ${lost.line}`;
  return (
    <div className="project-lost">
      <h3 title={place}>
        <bdi>{place}</bdi>
      </h3>
      <div className={lost.isBack ? "is-added" : "is-removed"} tabIndex={0}>
        <div>
          {lost.lines.map((text, index) => (
            <div key={index}>
              <span>{lost.line === null ? "" : lost.line + index}</span>
              <span aria-hidden="true">{lost.isBack ? "+" : "-"}</span>
              <code>{text}</code>
            </div>
          ))}
        </div>
      </div>
      {lost.moreLines > 0 && <Note>and {count(lost.moreLines, "more line")}</Note>}
      {why && <Note>{why}</Note>}
    </div>
  );
}

function CommitRow({ commit }: { commit: Commit }) {
  const { id, title, author, at, added, removed } = commit;
  return (
    <WorkLine
      title={title}
      note={[id.slice(0, 7), author, shortTime(at)].filter(Boolean).join(", ")}
      trailing={added > 0 || removed > 0 ? <Counts added={added} removed={removed} /> : null}
    />
  );
}

/** One piece of work: how it stands, what clashes, what is missing and its commits. From `ProjectPieceView.swift`. */
export function PieceView({ work, id, isQuiet, isReadOnly }: { work: ProjectWork; id: string; isQuiet: boolean; isReadOnly: boolean }) {
  const state = work.use((now) => now);
  const sessions = useApp((now) => now.sessions);
  useEffect(() => {
    if (!isReadOnly) void work.loadPiece(id);
  }, [id, isReadOnly, work]);

  const isCurrent = state.piece === id;
  const detail = isCurrent ? state.detail : null;
  const problem = isCurrent ? state.pieceProblem : null;
  const isLoading = !isCurrent || state.isLoadingPiece;
  const piece = state.picture?.pieces.find((one) => one.id === id);
  const target = state.picture?.target ?? "main";
  const session: SessionSummary | undefined = sessions.find((one) => one.id === piece?.session);

  const branch = detail?.branch ?? piece?.branch ?? null;
  const folder = detail?.folder ?? piece?.folder ?? null;
  const standing = standingOf(piece, detail);
  const [mark, stage] = standing ? stageLine(standing, target) : [];
  const landedAt = shortTime(detail?.landedBy?.at || piece?.landedAt);
  const openFiles = detail?.openFiles ?? piece?.openFiles ?? 0;
  const isCopy = session ? isInCopy(session) : null;
  const canRemove = piece?.kind === "folder" && standing === "landed" && piece.liesAround && piece.session !== null && isCopy !== false;
  const hasOwnCopy = (piece?.kind === "folder" && isCopy !== false) || (isCopy === true && !["stash", "saved", "dropped"].includes(piece?.kind ?? ""));
  const behind = (standing === "working" || standing === "committed" || standing === null) && hasOwnCopy ? (detail?.behind ?? 0) : 0;
  const mainClash = detail?.clash ?? piece?.mainClash ?? [];
  const peer = piece?.clash && (piece.clash.title || piece.clash.files.length > 0) ? piece.clash : null;
  const lost = detail?.lost ?? [];
  const commits = detail?.commits ?? [];
  const isLostUnknown = standing === "lost" && detail !== null && lost.length === 0;
  const hasChanges = detail !== null && (detail.added > 0 || detail.removed > 0);
  const isEmpty = detail !== null && commits.length === 0 && lost.length === 0 && !isLostUnknown && mainClash.length === 0 && !peer && !hasChanges;
  const isIncomplete = !(detail?.isComplete ?? piece?.isComplete ?? true);
  const hasFacts = Boolean(branch || folder || landedAt || openFiles > 0 || canRemove || hasChanges);

  const opened = piece?.session ?? null;
  const isMerging = state.landing.size > 0;
  const canMerge = session !== undefined && readySessions([session], session.copy_of ?? session.workspace_path).length > 0;
  const isRemoving = opened !== null && state.removingCopies.has(opened);
  const problems = [problem, ...state.landingFailures.map((one) => `${one.title}: ${one.line}`), state.problem !== problem ? state.problem : null].filter((one): one is string => Boolean(one));
  const showsRemove = canRemove && !isLoading;

  const openQuietly = opened && (
    <button type="button" className="project-quiet" onClick={() => showSession(opened)}>
      Open session
    </button>
  );
  const removeWords = isRemoving ? "Removing" : "Remove copy";
  const removeQuietly = showsRemove && (
    <button type="button" className="project-quiet" disabled={isRemoving || isReadOnly} onClick={() => void work.removeCopy(opened!)}>
      {removeWords}
    </button>
  );
  let buttons: ReactNode = null;
  if (problem) {
    buttons = (
      <>
        <Pill disabled={isLoading || isReadOnly} onClick={() => void work.loadPiece(id)}>
          Try again
        </Pill>
        {openQuietly}
      </>
    );
  } else if (canMerge) {
    buttons = (
      <>
        <Pill filled={!isQuiet} disabled={isMerging || isReadOnly} onClick={() => void work.mergeSession(session)}>
          {isMerging ? "Merging" : `Merge into ${target}`}
        </Pill>
        {openQuietly}
        {removeQuietly}
      </>
    );
  } else if (opened) {
    buttons = (
      <>
        <Pill onClick={() => showSession(opened)}>Open session</Pill>
        {removeQuietly}
      </>
    );
  }

  return (
    <PanelPage
      foot={
        (problems.length > 0 || buttons) && (
          <>
            {problems.map((one) => (
              <Problem key={one} text={one} />
            ))}
            {buttons && <div className="project-buttons">{buttons}</div>}
          </>
        )
      }
    >
      <WorkHead title={piece?.title || branch || (folder && nameOf(folder)) || id} note={piece?.note} />
      {mark && stage && (
        <div className="project-stage">
          <WorkLine mark={mark} title={stage} />
        </div>
      )}
      {isIncomplete && (
        <div style={{ paddingTop: 6 }}>
          <Note>Scan was incomplete. Some commits or lines may be missing.</Note>
        </div>
      )}
      {isLoading && (
        <div style={{ paddingTop: 20 }}>
          <Waiting text="Loading details" />
        </div>
      )}
      {behind > 0 && (
        <div style={{ paddingTop: 12 }}>
          <Note>
            {target} has {count(behind, "new commit")}. When you merge into {target}, {behind === 1 ? "that commit is" : "those commits are"} merged into this copy first.
          </Note>
        </div>
      )}
      {hasFacts && (
        <dl className="project-facts">
          {branch && <Fact title="Branch">{branch}</Fact>}
          {folder && <Fact title="Folder">{shortPath(folder)}</Fact>}
          {landedAt && <Fact title="Merged">{landedAt}</Fact>}
          {openFiles > 0 && <Fact title="Uncommitted">{count(openFiles, "file")}</Fact>}
          {canRemove && <Fact title="Remaining">Session copy on disk, nothing missing</Fact>}
          {hasChanges && (
            <Fact title="Changes">
              <Counts added={detail.added} removed={detail.removed} />
            </Fact>
          )}
          <Rule />
        </dl>
      )}
      {folder && (
        <div className="project-folder-actions">
          <button type="button" className="project-quiet" onClick={() => act(revealPath(folder))}>
            Show in File Explorer
          </button>
          <button type="button" className="project-quiet" onClick={() => act(openTerminalAt(folder))}>
            Open Terminal
          </button>
        </div>
      )}
      {(mainClash.length > 0 || peer) && (
        <div className="project-clashes">
          {mainClash.length > 0 && <Clash title={target} files={mainClash} isMain />}
          {peer && <Clash title={peer.title || "Other changes"} files={peer.files} isMain={false} />}
        </div>
      )}
      {(lost.length > 0 || isLostUnknown) && (
        <section className="project-losses">
          <SectionLabel>Missing lines</SectionLabel>
          {lost.map((one, index) => (
            <Lost key={index} lost={one} />
          ))}
          {isLostUnknown && <p className="project-said">Couldn’t tell which lines are missing.</p>}
        </section>
      )}
      {commits.length > 0 && (
        <section className="project-commits">
          <SectionLabel>Commits</SectionLabel>
          <div className="project-rows">
            {commits.map((one) => (
              <CommitRow key={one.id} commit={one} />
            ))}
          </div>
          <Rule />
        </section>
      )}
      {!isLoading && !problem && isEmpty && <p className="project-said has-room">No commits yet.</p>}
    </PanelPage>
  );
}
