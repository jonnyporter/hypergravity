import { useEffect, useRef, useState } from "react";
import { onCommand } from "../../../state/keymap";
import { showThisPc } from "../../../state/window";
import { HGIconButton, StatusMark } from "../../Icons";
import { Chevron, MacLabel, Pill, ProblemLine, Quiet, Rule, SwitchRow } from "../../mac";
import { TopBar } from "../../TopBar";
import { BackLink, PcColumn } from "../parts";
import { AddServerSheet } from "./AddServerSheet";
import {
  MOST_ROWS, domainsLine, findServers, findSkills, foldersLine, isMuted, markOf, offersRetry, providerWords, readWeb,
  serverLine, serversSummary, shortPath, skillLine, skillsSummary, type Server, type Skill, type Web,
} from "./model";
import { LOOKING, PageMessage, PathLine, TurningArc, chooseFolder, useKeys } from "./parts";
import {
  AWAY, UPDATE, addFolder, list, removeFolder, retryServer, serverOf, skillOf, toggleWeb, tools, tryAgain, updateServer, updateSkill, useTools, useToolsPage, type Item,
} from "./store";
import { WebSheet } from "./WebSheet";

const rowId = (item: Item): string => `pt-${item}`;
const NO_WEB = readWeb(null);

export function ToolsPage() {
  useToolsPage();
  const { snapshot, isSupported, isReachable, hasLoaded, problem } = useTools((state) => state);
  const { query, showsAllServers, showsAllSkills, selected } = list.use((state) => state);
  const [web, setWeb] = useState<Web | null>(null);
  const [isAdding, setIsAdding] = useState(false);
  const page = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);

  const servers = snapshot?.servers ?? [];
  const skills = snapshot?.skills ?? [];
  const isSearching = query.trim() !== "";
  const foundServers = findServers(servers, query);
  const foundSkills = findSkills(skills, query);
  const shownServers = isSearching || showsAllServers ? foundServers : foundServers.slice(0, MOST_ROWS);
  const shownSkills = isSearching || showsAllSkills ? foundSkills : foundSkills.slice(0, MOST_ROWS);
  const isLooking = isReachable && (!hasLoaded || snapshot?.isLooking === true);
  const canAdd = isSupported && isReachable;
  const isEmptyPage = !isSupported || (!isReachable && !snapshot);

  useEffect(() => page.current?.focus({ preventScroll: true }), []);
  useEffect(() => {
    if (canAdd) return onCommand("newSession", () => setIsAdding(true));
  }, [canAdd]);

  useKeys((event) => {
    if (isEmptyPage) return;
    const isInSearch = document.activeElement === search.current;
    if (event.key.toLowerCase() === "f" && event.ctrlKey && !event.altKey && !event.shiftKey && !event.metaKey) {
      event.preventDefault();
      search.current?.focus();
    } else if (event.key === "Escape" && isInSearch) {
      event.preventDefault();
      page.current?.focus({ preventScroll: true });
    }
    if (isInSearch || event.ctrlKey || event.altKey || event.metaKey) return;
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    const items: Item[] = [...shownServers.map((one): Item => `server:${one.id}`), ...shownSkills.map((one): Item => `skill:${one.id}`)];
    if (step && items.length) {
      event.preventDefault();
      const now = selected ? items.indexOf(selected) : -1;
      const next = items[now < 0 ? (step > 0 ? 0 : items.length - 1) : Math.min(Math.max(now + step, 0), items.length - 1)];
      list.set({ selected: next });
      document.getElementById(rowId(next))?.focus();
      return;
    }
    // A button that has the focus acts by itself, except that Space turns a row on or off.
    const from = event.target as HTMLElement;
    if (!selected || (from.closest("button") && from.id !== rowId(selected))) return;
    if (event.key === "Enter") {
      event.preventDefault();
      showThisPc(selected);
    } else if (event.key === " " && isReachable) {
      event.preventDefault();
      const id = selected.slice(selected.indexOf(":") + 1);
      const isServer = selected.startsWith("server:");
      const one = (isServer ? serverOf : skillOf)(tools.get(), id);
      if (one) void (isServer ? updateServer : updateSkill)(id, { enabled: !one.enabled });
    }
  });

  return (
    <div ref={page} className="hg-column-page pt-page" tabIndex={-1}>
      <TopBar>
        <BackLink title="This computer" onClick={() => showThisPc()} />
        <h1 className="pt-bar-title" data-tauri-drag-region>Tools</h1>
        {isSupported &&
          (isReachable ? (
            <Pill filled={hasLoaded} onClick={() => setIsAdding(true)}>Add server</Pill>
          ) : (
            <Pill filled onClick={() => void tryAgain()}>Try again</Pill>
          ))}
      </TopBar>
      {isEmptyPage ? (
        <PageMessage>{isSupported ? AWAY : UPDATE}</PageMessage>
      ) : (
        <PcColumn width={640}>
          {isLooking && (
            <p className="pt-looking pt-banner" role="status">
              <TurningArc size={14} />
              {LOOKING}
            </p>
          )}
          {problem && <div className="pt-banner"><ProblemLine text={problem} onClose={() => tools.set({ problem: null })} /></div>}
          <div className="pt-search">
            <input
              ref={search}
              type="text"
              autoComplete="off"
              spellCheck={false}
              aria-label="Search servers and skills"
              placeholder="Search servers and skills"
              value={query}
              onChange={(event) => list.set({ query: event.target.value })}
            />
            {query && (
              <HGIconButton
                icon="close"
                label="Clear"
                size={16}
                onClick={() => {
                  list.set({ query: "" });
                  search.current?.focus();
                }}
              />
            )}
          </div>
          <div className={!isReachable && (servers.length || skills.length) ? "pt-cached" : undefined}>
            <WebSection web={snapshot?.web ?? null} onOpen={setWeb} />
            <section className="pt-section">
              <MacLabel style={{ paddingBottom: 6 }} trailing={serversSummary(servers)}>MCP servers</MacLabel>
              <Rows
                found={foundServers.length}
                shown={shownServers.length}
                empty={sectionWords(servers.length, isSearching, isReachable, isLooking) ?? "No MCP servers added yet"}
                isExpanded={showsAllServers}
                onExpand={isSearching ? undefined : () => list.set({ showsAllServers: !showsAllServers })}
              >
                {shownServers.map((one) => <ServerRow key={one.id} server={one} isSelected={selected === `server:${one.id}`} />)}
              </Rows>
            </section>
            <section>
              <MacLabel style={{ paddingBottom: 6 }} trailing={skillsSummary(skills)}>Skills</MacLabel>
              <Rows
                found={foundSkills.length}
                shown={shownSkills.length}
                empty={sectionWords(skills.length, isSearching, isReachable, isLooking) ?? "No skills found. Add a folder or place a SKILL.md in a project."}
                isExpanded={showsAllSkills}
                onExpand={isSearching ? undefined : () => list.set({ showsAllSkills: !showsAllSkills })}
              >
                {shownSkills.map((one) => <SkillRow key={one.id} skill={one} isSelected={selected === `skill:${one.id}`} />)}
              </Rows>
              <Folders />
            </section>
          </div>
        </PcColumn>
      )}
      {web && <WebSheet web={web} onClose={() => setWeb(null)} />}
      {isAdding && (
        <AddServerSheet
          onClose={() => setIsAdding(false)}
          onAdded={(id) => {
            setIsAdding(false);
            showThisPc(`server:${id}`);
          }}
        />
      )}
    </div>
  );
}

/** Why there are no rows, or null when there really is nothing. */
function sectionWords(all: number, isSearching: boolean, isReachable: boolean, isLooking: boolean): string | null {
  if (all > 0 && isSearching) return "No matching servers or skills";
  if (!isReachable) return AWAY;
  return isLooking ? LOOKING : null;
}

function WebSection({ web, onOpen }: { web: Web | null; onOpen: (web: Web) => void }) {
  const isReachable = useTools((state) => state.isReachable);
  const isSaving = useTools((state) => state.isSavingWeb);
  const isDisabled = !web || !isReachable || isSaving;
  const shown = web ?? NO_WEB;
  const row = (title: string, value: string, action: string) => (
    <div className="pt-setting">
      <span>{title}</span>
      <span title={value}>{value}</span>
      <Quiet row tone="accent" aria-label={`${action} ${title.toLowerCase()}`} disabled={isDisabled} onClick={() => web && onOpen(web)}>{action}</Quiet>
    </div>
  );
  return (
    <section className="pt-section">
      <MacLabel style={{ paddingBottom: 6 }}>Web</MacLabel>
      <SwitchRow
        title="Web search and reading"
        note="Off until turned on. Models on this computer send only your search words or exact URLs. Ask mode stays read-only."
        isOn={shown.enabled}
        disabled={isDisabled}
        onChange={(isOn) => void toggleWeb(isOn)}
      />
      {row("Provider", providerWords(shown), "Change")}
      {row("Allowed domains", domainsLine(shown), "Edit")}
      <Rule />
    </section>
  );
}

function Rows({ found, shown, empty, isExpanded, onExpand, children }: { found: number; shown: number; empty: string; isExpanded: boolean; onExpand?: () => void; children: React.ReactNode }) {
  if (!shown) return <p className="pt-empty">{empty}</p>;
  return (
    <>
      {children}
      <Rule />
      {onExpand && found > MOST_ROWS && (
        <Quiet row tone="accent" className="pt-expand" aria-expanded={isExpanded} onClick={onExpand}>
          {isExpanded ? "Show fewer" : `Show all ${found.toLocaleString("en-US")}`}
        </Quiet>
      )}
    </>
  );
}

function ServerRow({ server, isSelected }: { server: Server; isSelected: boolean }) {
  const item: Item = `server:${server.id}`;
  const isReachable = useTools((state) => state.isReachable);
  const isSaving = useTools((state) => state.saving[item] === true);
  const mark = markOf(server);
  return (
    <div className={`pt-row ${isSelected ? "is-selected" : ""}`}>
      <div className="pt-row-line">
        <button id={rowId(item)} type="button" aria-current={isSelected || undefined} onFocus={() => list.set({ selected: item })} onClick={() => showThisPc(item)}>
          <span className="pt-row-mark">{mark && <StatusMark kind={mark} size={12} />}</span>
          <span className="pt-row-text">
            <span>{server.name}</span>
            <span>{serverLine(server)}</span>
          </span>
          <Chevron width={5} />
        </button>
        {offersRetry(server) && isReachable && (
          <Quiet row tone="accent" aria-label={`Retry ${server.name}`} disabled={isSaving} onClick={() => void retryServer(server.id)}>Retry</Quiet>
        )}
      </div>
      {server.lastError && <p className="pt-row-problem">{server.lastError}</p>}
    </div>
  );
}

function SkillRow({ skill, isSelected }: { skill: Skill; isSelected: boolean }) {
  const item: Item = `skill:${skill.id}`;
  return (
    <div className={`pt-row ${isSelected ? "is-selected" : ""} ${isMuted(skill) ? "is-muted" : ""}`}>
      <div className="pt-row-line">
        <button id={rowId(item)} type="button" aria-current={isSelected || undefined} onFocus={() => list.set({ selected: item })} onClick={() => showThisPc(item)}>
          <span className="pt-row-text">
            <span>{skill.name}</span>
            <span>{skillLine(skill)}</span>
          </span>
          <Chevron width={5} />
        </button>
      </div>
    </div>
  );
}

function Folders() {
  const folders = useTools((state) => state.snapshot?.folders);
  const { isReachable, isAddingFolder, removingFolders } = useTools((state) => state);
  const line = foldersLine(folders ?? []);
  if (!line && !isReachable) return null;
  return (
    <div className="pt-folders-foot">
      <div>
        <p>{line}</p>
        {isReachable && (
          <Quiet tone="accent" disabled={isAddingFolder} onClick={() => void chooseFolder((path) => void addFolder(path))}>Add folder</Quiet>
        )}
      </div>
      {isReachable &&
        folders?.filter((one) => one.isAdded).map(({ path }) => (
          <div key={path}>
            <PathLine text={shortPath(path)} />
            <Quiet className="pt-forget" aria-label={`Forget ${path}`} disabled={removingFolders[path]} onClick={() => void removeFolder(path)}>Forget</Quiet>
          </div>
        ))}
    </div>
  );
}
