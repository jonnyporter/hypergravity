import { useMemo, useState, type KeyboardEvent } from "react";
import { goTo, openWindow } from "../api/native";
import { lineOf, listSessions } from "../model/sessions";
import { markOf } from "../model/work";
import { nameOf } from "../model/words";
import { refresh, useApp } from "../state/app";
import { openSession, pickFolder } from "../state/commands";
import { runCommand, useKeymap, type AppCommand } from "../state/keymap";
import { usePreferences } from "../state/preferences";
import { isSingle, showProject, showSession, useWindow, win } from "../state/window";
import type { ProjectSummary } from "../types/hypergravity";
import { spokenMarkKind, StatusMark } from "./Icons";
import { MacLabel, MenuButton, Rule } from "./mac";
import { shortPath } from "./pc/tools/model";
import { commandHits } from "./search/commands";
import { knownSessions, projectHits, snippetOf, type SessionHit } from "./search/hits";
import { FoundList, Overlay } from "./search/Overlay";
import { quickActions, runQuickAction } from "./search/quickActions";
import { useSessionSearch } from "./search/useSessionSearch";
import { Marked, ProjectIcon, SessionTime } from "./SessionRow";

const LIST = "search-hits";
const PLACEHOLDER = "Search sessions, branches, messages";
const close = () => win.set({ isSearching: false });

const openProject = (path: string) => {
  close();
  if (isSingle()) void goTo({ to: "project", path });
  else showProject(path);
};

/** Finds projects, sessions with the words in them, and everything that can be done from here. */
export function SearchModal() {
  const state = useApp((now) => now);
  const now = useWindow((one) => one);
  const { listOrder } = usePreferences();
  useKeymap();
  const [query, setQuery] = useState("");
  const [chosenID, setChosenID] = useState<string | null>(null);

  const { sessions, projects, details, archivedCount } = state;
  const list = useMemo(() => listSessions(sessions, listOrder, projects), [listOrder, projects, sessions]);
  const known = useMemo(() => knownSessions(state, listOrder), [details, listOrder, projects, sessions]);
  const search = useSessionSearch(query, known);
  const session = openSession();

  const openHit = ({ session, match }: SessionHit, isAlone: boolean) => {
    close();
    const message = match?.in === "message" && match.message ? { message: match.message } : {};
    if (isAlone) void openWindow("session", { id: session.id, ...message });
    else if (isSingle()) void goTo({ to: "session", id: session.id });
    else showSession(session.id, message);
  };
  const run = (command: AppCommand, reason: string | null) => {
    if (reason) return;
    close();
    if (command !== "search") runCommand(command);
  };

  const found = {
    projects: projectHits(projects, query).map((project) => ({ id: `project:${project.path}`, project, open: () => openProject(project.path) })),
    sessions: search.hits.map((hit) => ({ id: `session:${hit.session.id}`, hit, open: (isAlone: boolean) => openHit(hit, isAlone) })),
    actions: quickActions(session, state, query).map((action) => ({
      id: `action:${action.id}`,
      action,
      open: () => {
        close();
        if (session) void runQuickAction(session, action);
      },
    })),
    commands: commandHits({ state, now, list, session }, query).map((one) => ({ ...one, id: `command:${one.command}`, open: () => run(one.command, one.reason) })),
  };
  const hits = [...found.projects, ...found.sessions, ...found.actions, ...found.commands];
  const chosen = Math.max(hits.findIndex((hit) => hit.id === chosenID), 0);
  const activeID = hits[chosen]?.id ?? null;

  const hasNothing = sessions.length === 0 && projects.length === 0 && archivedCount === 0;
  const empty = search.isSearching || (search.problem && !hasNothing) ? null : hasNothing ? "No sessions yet." : "No matching sessions";
  const notice = search.isIndexing ? "Indexing older messages. More results appear shortly." : null;

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return;
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (step) setChosenID(hits[Math.min(Math.max(chosen + step, 0), hits.length - 1)]?.id ?? null);
    else if (event.key === "Enter" && !event.shiftKey && !event.altKey) hits[chosen]?.open(event.ctrlKey);
    else return;
    event.preventDefault();
  };
  const row = ({ id, open }: { id: string; open: (isAlone: boolean) => void }) => ({
    id: `${LIST}:${id}`,
    type: "button" as const,
    role: "option",
    tabIndex: -1,
    "aria-selected": id === activeID,
    onClick: () => open(false),
  });

  return (
    <Overlay label={PLACEHOLDER} width={560} onClose={close}>
      <div className="sr-field">
        <input
          type="text"
          autoComplete="off"
          spellCheck={false}
          placeholder={PLACEHOLDER}
          aria-label={PLACEHOLDER}
          role="combobox"
          aria-expanded={hits.length > 0}
          aria-controls={LIST}
          aria-activedescendant={activeID ? `${LIST}:${activeID}` : undefined}
          value={query}
          onChange={({ target }) => {
            setQuery(target.value);
            setChosenID(null);
          }}
          onKeyDown={onKeyDown}
        />
        {search.showsSearching && <span role="status">Loading</span>}
      </div>
      <Rule />
      {(search.problem || notice) && (
        <>
          <p className={search.problem ? "sr-said is-bad" : "sr-said"} role={search.problem ? "alert" : "status"}>
            {search.problem ?? notice}
          </p>
          <Rule />
        </>
      )}
      {hits.length > 0 ? (
        <FoundList id={LIST} label={PLACEHOLDER} chosen={activeID}>
          {found.projects.length > 0 && (
            <div className="sr-part" role="group" aria-label="Projects">
              <MacLabel>Projects</MacLabel>
              {found.projects.map(({ project, ...hit }) =>
                project.missing ? (
                  <MissingProject key={hit.id} project={project} isChosen={hit.id === activeID} id={`${LIST}:${hit.id}`} />
                ) : (
                  <button key={hit.id} {...row(hit)} className="sr-project" title={shortPath(project.path)}>
                    <ProjectIcon path={project.path} name={project.name} />
                    <span className="sr-texts">
                      <span className="sr-title">{project.name || nameOf(project.path)}</span>
                      <span className="sr-note">{shortPath(project.path)}</span>
                    </span>
                  </button>
                )
              )}
            </div>
          )}
          {found.sessions.length > 0 && (
            <div className="sr-part" role="group" aria-label="Sessions">
              {found.projects.length > 0 && <MacLabel>Sessions</MacLabel>}
              {found.sessions.map(({ hit, ...one }) => (
                <SessionFound key={one.id} hit={hit} row={row(one)} />
              ))}
              {search.hasMore && <p className="sr-more">Not all matches are shown. Keep typing to narrow results.</p>}
            </div>
          )}
          {found.actions.length > 0 && (
            <div className="sr-part" role="group" aria-label="More">
              <MacLabel>More</MacLabel>
              {found.actions.map(({ action, ...hit }) => (
                <button key={hit.id} {...row(hit)} className="sr-command">
                  <span className="sr-texts">
                    <span className="sr-title">{action.title}</span>
                  </span>
                </button>
              ))}
            </div>
          )}
          {found.commands.length > 0 && (
            <div className="sr-part" role="group" aria-label="Commands">
              <MacLabel>Commands</MacLabel>
              {found.commands.map(({ title, keys, where, reason, ...hit }) => (
                <button key={hit.id} {...row(hit)} className="sr-command" aria-disabled={reason !== null}>
                  <span className="sr-texts">
                    <span className="sr-title">{title}</span>
                    {reason && <span className="sr-reason">{reason}</span>}
                  </span>
                  {where && <span className="sr-reason">{where}</span>}
                  {keys && <kbd>{keys}</kbd>}
                </button>
              ))}
            </div>
          )}
        </FoundList>
      ) : (
        empty && <p className="sr-quiet">{empty}</p>
      )}
    </Overlay>
  );
}

function SessionFound({ hit, row }: { hit: SessionHit; row: object }) {
  const { session } = hit;
  const snippet = snippetOf(hit);
  const line = lineOf(session);
  const kind = markOf(session);
  const said = snippet ? [snippet.label, `${snippet.before}${snippet.found}${snippet.after}`].filter(Boolean).join(", ") : [line.reason.replaceAll("`", ""), line.folder].filter(Boolean).join(", ");
  return (
    <button
      {...row}
      className="sr-session"
      title={said ? `${session.title}\n${said}` : session.title}
      aria-label={[session.title, session.archived_at && "Archived", spokenMarkKind(kind), said].filter(Boolean).join(", ")}
    >
      <StatusMark kind={kind} size={13} />
      <span className="sr-texts">
        <span className="sr-head">
          <span className="sr-title">{session.title}</span>
          {session.archived_at && <span className="sr-archived">Archived</span>}
          <SessionTime session={session} />
        </span>
        {snippet ? (
          <span className={snippet.isCode ? "sr-snippet is-code" : "sr-snippet"}>
            {snippet.label && <span className="sr-label">{snippet.label}</span>}
            <span>
              {snippet.before}
              {snippet.found && <mark>{snippet.found}</mark>}
              {snippet.after}
            </span>
          </span>
        ) : (
          <span className="sr-line-of">
            <span>
              <Marked text={line.reason} />
            </span>
            {line.folder && <i>, {line.folder}</i>}
          </span>
        )}
      </span>
    </button>
  );
}

/** Its folder was moved or deleted. It can be found again. */
function MissingProject({ project, isChosen, id }: { project: ProjectSummary; isChosen: boolean; id: string }) {
  const name = project.name || nameOf(project.path);
  return (
    <div id={id} className="sr-missing" role="option" aria-selected={isChosen} aria-label={`${name}, Folder not found`}>
      <span className="sr-title">{name}</span>
      <MenuButton
        label={`${name}, Folder not found`}
        entries={[
          { title: "Find folder", onChoose: () => void pickFolder().then((folder) => folder && openProject(folder)) },
          { title: "Check again", onChoose: () => void refresh() },
        ]}
      >
        <span className="is-bad">Folder not found</span>
      </MenuButton>
    </div>
  );
}
