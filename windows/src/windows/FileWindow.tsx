import { useEffect, useMemo, useState } from "react";
import { APP_EVENTS, onEvent, windowPlace } from "../api/native";
import { FilePage } from "../components/side/FilePage";
import { fileOf } from "../components/side/openFiles";
import { useOwnWindow } from "../components/side/ownWindow";
import { SureModal } from "../components/SureModal";
import { useApp } from "../state/app";
import { useWindow, win } from "../state/window";
import { CaptionButtons } from "./WindowFrame";

const folderOf = (path: string) => path.replace(/[\\/][^\\/]*$/, "");
const isWhole = (path: string) => /^([a-z]:)?[\\/]/i.test(path);

/** One file in a window of its own. */
export default function FileWindow() {
  useOwnWindow();
  const { id, path = "", line } = useMemo(windowPlace, []);
  const session = useApp((state) => state.sessions.find((one) => one.id === id));
  const isKnown = useApp((state) => state.isConnected || state.sessions.length > 0);
  if (!path || (id && !session && !isKnown)) return null;
  const folder = session?.workspace_path ?? folderOf(path);
  // A file of no session is named by its whole path, and its folder stands for the project.
  const inside = isWhole(path) ? path.slice(folder.length + 1).replace(/\\/g, "/") : path;
  return <OpenFile place={session ? { session: session.id } : { project: folder }} folder={folder} path={inside} line={line} />;
}

function OpenFile({ place, folder, path, line }: { place: { session?: string; project?: string }; folder: string; path: string; line?: number }) {
  const [isAsText, setAsText] = useState(false);
  const work = fileOf(place, path, isAsText);
  const sure = useWindow((state) => state.sure);
  const name = work.use((state) => state.path).split("/").pop()!;
  useEffect(() => {
    // Without a line the cursor goes to where it was.
    fileOf(place, path).set({ target: line ? { line } : {} });
    return onEvent<number>(APP_EVENTS.fileLine, (to) => fileOf(place, path).set({ target: { line: to } }));
  }, []);
  useEffect(() => {
    document.title = name;
  }, [name]);
  return (
    <main className="hg-window side-window">
      <FilePage
        key={String(isAsText)}
        work={work}
        place={place}
        folder={folder}
        onBack={isAsText ? () => setAsText(false) : undefined}
        onText={(to) => {
          if (to) fileOf(place, path, true).set({ target: { line: to } });
          setAsText(true);
        }}
        onTableText={() => setAsText(true)}
      />
      <CaptionButtons />
      <SureModal request={sure} onClose={() => win.set({ sure: null })} />
    </main>
  );
}
