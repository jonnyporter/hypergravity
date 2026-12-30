import { useState } from "react";
import { api } from "../../api/client";
import { Pill, Quiet, Sheet } from "../mac";
import { saveText } from "./helper";
import { lastStartsHere, Note, Waits } from "./parts";

/** Only known fields, so that new ones of the helper cannot enter a saved report by surprise. */
const FIELDS: Record<string, string[] | null> = {
  checks: ["part", "result"],
  errors: ["kind", "status", "utc"],
  helper: null,
  macos: null,
  memory: ["total_gib", "used_gib", "utc"],
  programs: ["cpu", "memory_bytes", "pid", "seconds", "tool"],
  python: null,
  utc: null,
};

function reportText(answer: Record<string, unknown>): string {
  const kept = Object.entries(FIELDS).flatMap(([name, parts]) => {
    const value = answer[name];
    if (value === undefined || value === null) return [];
    if (!parts || !Array.isArray(value)) return [[name, value]];
    return [[name, value.map((row: Record<string, unknown>) => Object.fromEntries(parts.filter((part) => row[part] != null).map((part) => [part, row[part]])))]];
  });
  return JSON.stringify(Object.fromEntries(kept), null, 2);
}

/** Shows what a report for support holds before it is saved. Nothing is sent. */
export function SupportReportButton({ isQuiet = false }: { isQuiet?: boolean }) {
  const [report, setReport] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [hasFailed, setHasFailed] = useState(false);
  const load = async () => {
    setHasFailed(false);
    setIsLoading(true);
    try {
      setReport(reportText(await api.getDiagnostics()));
    } catch {
      setHasFailed(true);
    } finally {
      setIsLoading(false);
    }
  };
  const save = async () => {
    try {
      if (await saveText("Diagnostics.json", report!)) setReport(null);
    } catch {
      setHasFailed(true);
    }
  };
  const Opener = isQuiet ? Quiet : Pill;
  return (
    <>
      <div className="set-report">
        <Opener disabled={isLoading} onClick={() => void load()}>Preview diagnostic report</Opener>
        {isLoading && <Waits />}
      </div>
      {hasFailed && report === null && <Note>Couldn’t prepare or save the report.</Note>}
      <Sheet open={report !== null} onClose={() => setReport(null)} width={540} padding={16} label="Preview diagnostic report">
        <div className="set-report-sheet">
          <p>Only the data below will be saved. Nothing is sent.</p>
          <pre>{report}</pre>
          {hasFailed && <p>Couldn’t prepare or save the report.</p>}
          <footer ref={lastStartsHere}>
            <button type="button" className="set-gray" onClick={() => setReport(null)}>Cancel</button>
            <button type="button" className="set-gray" onClick={() => void save()}>Save</button>
          </footer>
        </div>
      </Sheet>
    </>
  );
}
