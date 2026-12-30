import { Fragment, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import { number } from "../../model/words";
import { useApp } from "../../state/app";
import { showSession } from "../../state/window";
import { Quiet, Rule } from "../mac";
import { confirmed } from "../SureModal";
import { readWeek, readWeekItems, type Week as Report, type WeekItem, type WeekLine } from "./weekReport";

const MOST_ROWS = 20;

/** What the last seven days brought, and the sessions behind each number. */
export function Week() {
  const isConnected = useApp((state) => state.isConnected);
  const [report, setReport] = useState<Report | null>(null);
  const [metric, setMetric] = useState<string | null>(null);
  const [items, setItems] = useState<WeekItem[]>([]);
  const [showsAll, setShowsAll] = useState(false);
  const [isBusy, setIsBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [isAllowed, setIsAllowed] = useState(false);
  const busy = useRef(false);

  const perform = useCallback(async (work: () => Promise<void>) => {
    if (busy.current) return;
    busy.current = true;
    setIsBusy(true);
    setProblem(null);
    try {
      await work();
    } catch (error) {
      setProblem(error instanceof Error && error.message ? error.message : "Couldn’t load this week. Try again.");
    }
    busy.current = false;
    setIsBusy(false);
  }, []);

  const load = useCallback(
    (key: string | null) => {
      setMetric(key);
      void perform(async () => {
        if (key) setItems(readWeekItems(await api.getWeekItems(key)));
        else setReport(readWeek(await api.getWeekReport()));
      });
    },
    [perform]
  );

  useEffect(() => {
    if (isConnected) load(null);
  }, [isConnected, load]);

  const allow = ({ command, project }: { command: string; project: string }) => {
    const patch = { add_always_allowed: [command] };
    void perform(async () => {
      const saved = await confirmed({ title: "Always allow?", confirmLabel: "Always allow", check: { method: "PATCH", path: `/api/project?path=${encodeURIComponent(project)}`, body: patch } }, (code) => api.updateProject(project, patch, code));
      if (saved) setIsAllowed(true);
    });
  };

  const shown = <T,>(all: T[]) => (showsAll ? all : all.slice(0, MOST_ROWS));
  const more = (all: unknown[]) => all.length > MOST_ROWS && <Quiet className="nw-link" onClick={() => setShowsAll(!showsAll)}>{showsAll ? "Show fewer" : `Show all ${number(all.length)}`}</Quiet>;
  const lines = (all: WeekLine[]) =>
    all.map((line, index) => (
      <Quiet key={`${line.metric} ${index}`} className="nw-link" onClick={() => load(line.metric)}>
        <span>{marked(line.text)}</span>
      </Quiet>
    ));

  return (
    <div className="rl-scroll">
      <div className="nw-column" aria-busy={isBusy} inert={isBusy && report !== null}>
        {problem ? (
          <>
            <p className="nw-bad" role="alert">
              {problem}
            </p>
            <Quiet onClick={() => load(metric)}>Try again</Quiet>
          </>
        ) : (
          isBusy && <p>{metric ? "Loading sessions" : "Counting this week"}</p>
        )}
        {metric ? (
          <>
            <Quiet onClick={() => load(null)}>Week</Quiet>
            {shown(items).map((item) => (
              <button key={item.id} type="button" className="nw-row" disabled={item.isDeleted || !item.sessionID} onClick={() => item.sessionID && showSession(item.sessionID)}>
                <span className="nw-two" title={item.title}>
                  {item.title}
                </span>
                {item.detail && <span className="is-note">{item.detail}</span>}
              </button>
            ))}
            {!isBusy && !problem && items.length === 0 && <p>No finished work in the last 7 days.</p>}
            {more(items)}
          </>
        ) : report?.isEmpty ? (
          <p>No finished work in the last 7 days.</p>
        ) : (
          report && (
            <>
              <h3 className="nw-strong">In main</h3>
              {lines([report.inMain])}
              <Rule />
              <h3 className="nw-strong">Waiting</h3>
              {lines(report.waiting)}
              {report.allowable && !isAllowed && (
                <>
                  <p className="nw-mono">
                    {report.allowable.project}
                    <br />
                    {report.allowable.command}
                  </p>
                  <Quiet className="nw-link" onClick={() => report.allowable && allow(report.allowable)}>
                    Always here
                  </Quiet>
                </>
              )}
              {(report.caught.length > 0 || report.guards.length > 0) && (
                <>
                  <Rule />
                  <h3 className="nw-strong">Caught by checks</h3>
                  {lines(shown(report.caught))}
                  {lines(report.guards)}
                  {more(report.caught)}
                </>
              )}
              {report.rework.length > 0 && (
                <>
                  <Rule />
                  <h3 className="nw-strong">Rework by agent</h3>
                  {lines(shown(report.rework))}
                  {more(report.rework)}
                </>
              )}
              {report.spent.length > 0 && (
                <>
                  <Rule />
                  <h3 className="nw-strong">Spent</h3>
                  {lines(shown(report.spent))}
                  {more(report.spent)}
                </>
              )}
            </>
          )
        )}
      </div>
    </div>
  );
}

/** Words between two backticks are code. A mark without a second one is only a character. */
function marked(line: string): ReactNode {
  const parts = line.split("`");
  if (parts.length < 3 || parts.length % 2 === 0) return line;
  return parts.map((part, index) => <Fragment key={index}>{index % 2 ? <code>{part}</code> : part}</Fragment>);
}
