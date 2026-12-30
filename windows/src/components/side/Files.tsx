import { useEffect, useState } from "react";
import { win, useWindow, type FileSpot } from "../../state/window";
import type { PanelProps } from "./context";
import { FileList } from "./FileList";
import { FilePage } from "./FilePage";
import { fileOf } from "./openFiles";

/** The files of a session: all of them, or the one that is open. */
export function Files({ session }: PanelProps) {
  const spot = useWindow((state) => state.file);
  const place = { session: session.id };
  return spot ? <OpenFile key={spot.path} session={session} spot={spot} /> : <FileList place={place} folder={session.workspace_path} />;
}

function OpenFile({ session, spot }: { session: PanelProps["session"]; spot: FileSpot }) {
  const [isTableText, setTableText] = useState(false);
  const isAsText = spot.asText === true || isTableText;
  const work = fileOf({ session: session.id }, spot.path, isAsText, isTableText);
  const path = work.use((state) => state.path);
  useEffect(() => {
    if (spot.line || spot.word) work.set({ target: { line: spot.line, word: spot.word } });
  }, [spot, work]);
  // It has another name now.
  useEffect(() => {
    if (path !== spot.path) win.set({ file: { ...spot, path } });
  }, [path]);
  return (
    <FilePage
      key={String(isAsText)}
      work={work}
      place={{ session: session.id }}
      folder={session.workspace_path}
      onBack={() => {
        // From the text of a file with keys or of a table back to what was shown, from there to the list.
        if (isTableText) setTableText(false);
        else win.set({ file: spot.asText ? { path: spot.path } : null });
      }}
      onText={(line) => win.set({ file: { path: spot.path, line, asText: true } })}
      onTableText={() => setTableText(true)}
    />
  );
}
