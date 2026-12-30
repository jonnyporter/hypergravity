import { HGIconButton } from "../Icons";
import { Quiet, Rule } from "../mac";
import { names } from "./parts";
import { EMPTY, hiddenOlder, isError, isFailure, seen } from "./previewEntries";
import type { PreviewWork } from "./previewWork";
import { Preview as Words } from "./words";

const TABS = [
  { id: "console", title: Words.console },
  { id: "network", title: Words.network },
] as const;

/** What the page wrote and what it loaded, below the page. */
export function PreviewInspector({ work }: { work: PreviewWork }) {
  const { inspector, console, network } = work.use((state) => state);
  if (!inspector) return null;
  const entries = inspector === "console" ? console : network;
  return (
    <>
      <Rule />
      <div className="preview-bar is-inspector">
        <div role="group" aria-label={Words.title}>
          {TABS.map(({ id, title }) => (
            <Quiet key={id} className="preview-word" tone={inspector === id ? "ink" : "muted"} aria-pressed={inspector === id} onClick={() => work.set({ inspector: id })}>{title}</Quiet>
          ))}
        </div>
        <span className="preview-room" />
        {hiddenOlder<unknown>(entries) > 0 && (
          <Quiet className="preview-word" onClick={() => work.set({ [inspector]: { ...entries, showsOlder: !entries.showsOlder } })}>
            {entries.showsOlder ? Words.showRecent : Words.showOlder}
          </Quiet>
        )}
        <Quiet className="preview-word" onClick={() => work.set({ [inspector]: EMPTY })}>{Words.clear}</Quiet>
        <HGIconButton icon="close" label={Words.close} onClick={() => work.set({ inspector: null })} />
      </div>
      <Rule />
      <ul className="preview-entries" tabIndex={0} aria-label={inspector === "console" ? Words.console : Words.network}>
        {inspector === "console"
          ? seen(console).map((one) => <li key={one.id} className={names("is-text", isError(one) && "is-bad")}><span>[{one.level}] {one.text}</span></li>)
          : seen(network).map((one) => {
              const start = `${one.method} ${one.status ?? one.error ?? ""} `;
              return (
                <li key={one.id} className={names(isFailure(one) && "is-bad")} title={one.url}>
                  <span>{start}{one.url.slice(0, -16)}</span>
                  <span>{one.url.slice(-16)}</span>
                </li>
              );
            })}
      </ul>
    </>
  );
}
