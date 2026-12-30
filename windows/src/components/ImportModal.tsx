import { useState, type KeyboardEvent } from "react";
import { count, number, shortTime } from "../model/words";
import { win } from "../state/window";
import { HGIcon, HGIconButton } from "./Icons";
import { Chevron, ChoiceMark, Menu, Pill, ProblemLine, Quiet, Rule, Switch } from "./mac";
import { footerNote, messagesOf, NO_SUMMARY, sourceName, sourceProblem, SOURCES, wayOf, type Conversation } from "./search/imports";
import { FoundList, Overlay } from "./search/Overlay";
import { canCopy, useImports, type Imports } from "./search/useImports";

const TITLE = "Continue from another tool";
const NOTE = "External passwords, keys, and settings aren’t opened. Project .env values are read only in memory to hide matching secrets.";
const close = () => win.set({ isImporting: false });

/** Finds conversations of other tools on this computer and goes on with one of them here. */
export function ImportModal() {
  const imports = useImports();
  const { page, isScanning, isBusy, problem, selected, dismissed, hasBeenScanned, isSearching, query } = imports;
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const isEmpty = page.items.length === 0;
  const saysProblem = problem !== null && !(isEmpty && !isScanning);
  const placeholder = page.total > 0 ? `Search ${count(page.total, "conversation")}` : "Search conversations";
  const chosenSource = imports.source ? sourceName(imports.source) : "All sources";

  const onKeyDown = (event: KeyboardEvent) => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (!step || menu || event.nativeEvent.isComposing) return;
    event.preventDefault();
    imports.move(step);
  };

  return (
    <Overlay label={TITLE} width={760} isSheet onClose={close}>
      <div className="im-page" onKeyDown={onKeyDown}>
        <header className="im-head">
          <Quiet row className="im-back" onClick={close}>
            <HGIcon name="back" size={16} />
            Back
          </Quiet>
          <h2>{TITLE}</h2>
          {isScanning ? (
            <Quiet row onClick={imports.cancelScan}>
              Cancel
            </Quiet>
          ) : (
            hasBeenScanned && (
              <Quiet row disabled={isBusy} onClick={imports.scan}>
                Scan again
              </Quiet>
            )
          )}
        </header>
        <Rule />
        <div className="im-search">
          <input
            type="text"
            autoComplete="off"
            spellCheck={false}
            placeholder={placeholder}
            aria-label={placeholder}
            value={query}
            onChange={({ target }) => imports.setQuery(target.value)}
            onKeyDown={(event) => event.key === "Enter" && !event.nativeEvent.isComposing && void imports.read()}
          />
          {isSearching && imports.hasLoaded && <span role="status">Loading</span>}
          {query && <HGIconButton icon="close" label="Clear" size={14} boxSize={20} onClick={() => imports.setQuery("")} />}
          <Quiet
            row
            className="im-source"
            aria-label={chosenSource}
            aria-haspopup="menu"
            aria-expanded={menu !== null}
            onClick={({ currentTarget }) => {
              const { left, bottom } = currentTarget.getBoundingClientRect();
              setMenu({ x: left, y: bottom + 6 });
            }}
          >
            {chosenSource}
            <Chevron to="down" width={7} />
          </Quiet>
          <Menu
            at={menu}
            onClose={() => setMenu(null)}
            entries={[{ title: "All sources", onChoose: () => imports.setSource(null) }, "line", ...SOURCES.map(([id, title]) => ({ title, onChoose: () => imports.setSource(id) }))]}
          />
        </div>
        <Rule />
        <div className="im-content">
          <div className="im-said">
            <p>{NOTE}</p>
            {isScanning && (
              <div className="im-scan" role="status">
                <Turning />
                Scanning this computer
                {page.total > 0 && <span>{number(page.total)}</span>}
              </div>
            )}
            {saysProblem && <ProblemLine text={problem} onClose={imports.dismissProblem} />}
            {page.sources
              .filter(({ id, error }) => error && !dismissed.includes(id))
              .map((one) => (
                <ProblemLine key={one.id} text={sourceProblem(one)} onClose={() => imports.dismissSource(one.id)} />
              ))}
          </div>
          {isEmpty ? <Nothing imports={imports} /> : <Conversations imports={imports} />}
        </div>
        <Rule />
        <footer className="im-foot">
          {selected && <Chosen item={selected} imports={imports} />}
          <div className="im-buttons">
            <Quiet row disabled={!hasBeenScanned || isScanning || isBusy} onClick={() => void imports.clear()}>
              Clear list
            </Quiet>
            {selected && (
              <Pill filled disabled={isBusy} onClick={() => void imports.goOn(selected)}>
                {imports.gone === selected.id && selected.summary ? "Start with summary" : selected.session ? "Open session" : "Continue session"}
              </Pill>
            )}
          </div>
        </footer>
      </div>
    </Overlay>
  );
}

const Turning = () => <span className="im-turning" aria-hidden="true" />;

/** What stands in place of the list. */
function Nothing({ imports }: { imports: Imports }) {
  const { problem, isScanning, isSearching, isFiltered, hasBeenScanned } = imports;
  if (isScanning) return null;
  if (problem) {
    return (
      <div className="im-nothing" role="alert">
        <p className="is-bad">{problem}</p>
        <Pill filled onClick={() => void imports.read()}>
          Try again
        </Pill>
      </div>
    );
  }
  if (isSearching) {
    return (
      <div className="im-nothing is-row" role="status">
        <Turning />
        <p>Loading</p>
      </div>
    );
  }
  if (isFiltered) return <div className="im-nothing">No matching conversations</div>;
  return (
    <div className="im-nothing">
      <p>{hasBeenScanned ? "No matching conversations" : "Nothing scanned yet. Hypergravity only looks in other tools when you ask."}</p>
      <Pill filled onClick={imports.scan}>
        {hasBeenScanned ? "Scan again" : "Scan this computer"}
      </Pill>
    </div>
  );
}

function Conversations({ imports }: { imports: Imports }) {
  const { groups, selected, hasMore, isLoadingMore } = imports;
  return (
    <>
      <FoundList id="imports" label="Conversations" chosen={selected?.id ?? null}>
        {groups.map(({ key, name, project, items }) => (
          <section key={key} className="im-group" role="group" aria-label={name}>
            <h3>
              <span title={project}>{name}</span>
              <span>{count(items.length, "item")}</span>
            </h3>
            {items.map((item) => (
              <button key={item.id} type="button" role="option" aria-selected={item === selected} className="im-row" onClick={() => imports.select(item.id)}>
                <ChoiceMark isOn={item === selected} size={14} />
                <span className="im-texts">
                  <span className="im-line">
                    <span className="im-title" title={item.title}>
                      {item.title}
                    </span>
                    {item.updatedAt && <time>{shortTime(item.updatedAt)}</time>}
                    <span className="im-count">{messagesOf(item)}</span>
                  </span>
                  <span className="im-way">
                    {sourceName(item.source)}, {wayOf(item)}
                  </span>
                </span>
              </button>
            ))}
          </section>
        ))}
      </FoundList>
      {hasMore && (
        <Quiet row tone="accent" className="im-more" disabled={isLoadingMore} onClick={() => void imports.more()}>
          Show more
        </Quiet>
      )}
    </>
  );
}

function Chosen({ item, imports }: { item: Conversation; imports: Imports }) {
  const { gone, inCopy } = imports;
  const isGone = gone === item.id;
  const mayCopy = canCopy(item, gone);
  return (
    <>
      <p className="im-selected">
        Selected: {item.title}, {messagesOf(item)}, {sourceName(item.source)}
      </p>
      <p className="im-note">{isGone && !item.summary ? NO_SUMMARY : footerNote(isGone ? { ...item, isNative: false, session: null } : item, mayCopy && inCopy)}</p>
      {mayCopy && (
        <label className="im-copy">
          Work in a separate copy
          <Switch label="Work in a separate copy" isOn={inCopy} onChange={imports.setInCopy} />
        </label>
      )}
    </>
  );
}
