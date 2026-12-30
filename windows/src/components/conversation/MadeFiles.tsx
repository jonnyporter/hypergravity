import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { openPath, revealPath } from "../../api/native";
import type { IconName } from "../../graphics/iconPaths";
import { count, parseTime } from "../../model/words";
import { openFile, openSide } from "../../state/window";
import type { SessionSummary } from "../../types/hypergravity";
import { HGIcon } from "../Icons";
import { Quiet } from "../mac";
import { bytes } from "../pc/tools/model";
import { under } from "../side/parts";
import { WithMenu } from "./Bubbles";

interface FolderFile {
  name: string;
  path: string;
  is_folder?: boolean;
  size?: number | null;
  changed_at?: number | string | null;
  is_ignored?: boolean;
  is_given?: boolean;
}

type Kind = { icon: IconName; word: string; ends?: string[] };
const KINDS: Kind[] = [
  { icon: "document", word: "Document", ends: ["doc", "docx", "odt", "pages", "rtf", "txt", "md", "markdown", "epub"] },
  { icon: "table", word: "Table", ends: ["xls", "xlsx", "ods", "numbers", "csv", "tsv"] },
  { icon: "slides", word: "Slides", ends: ["ppt", "pptx", "odp", "key"] },
  { icon: "document", word: "PDF", ends: ["pdf"] },
  { icon: "picture", word: "Picture", ends: ["png", "jpg", "jpeg", "gif", "webp", "heic", "tif", "tiff", "bmp", "svg"] },
  { icon: "browser", word: "Web page", ends: ["html", "htm"] },
  { icon: "speak", word: "Audio", ends: ["mp3", "m4a", "wav", "aac", "flac", "aiff", "ogg"] },
  { icon: "play", word: "Video", ends: ["mp4", "mov", "m4v", "webm", "mkv"] },
  { icon: "archive", word: "Archive", ends: ["zip", "tar", "gz", "tgz", "7z", "dmg"] },
];
const FOLDER: Kind = { icon: "folder", word: "Folder" };
const OTHER: Kind = { icon: "file", word: "File" };
/** Folders that programs make for themselves. */
const AIDS = ["node_modules", "__pycache__", "venv", "env"];
const MOST = 4;

const isFolder = (file: FolderFile) => file.is_folder === true;
const kindOf = (file: FolderFile): Kind => (isFolder(file) ? FOLDER : (KINDS.find((one) => one.ends!.includes(file.name.split(".").at(-1)!.toLowerCase())) ?? OTHER));
const timeOf = ({ changed_at: at }: FolderFile): number => (typeof at === "number" ? at : (parseTime(at)?.getTime() ?? 0) / 1000);

/** Whether this conversation has a folder that was made for it. It is still the same one after it became a project. */
function hasOwnFolder({ workspace_path: path, without_project: isWithout }: SessionSummary): boolean {
  const [above, name] = path.split(/[\\/]/).filter(Boolean).slice(-2);
  return above !== "Questions" && (isWithout === true || (["Hypergravity", "Hypergravity Files"].includes(above) && /^\d{4}-\d{2}-\d{2}( |$)/.test(name)));
}

/** The files of a conversation without a project, below its last answer. The newest stand first, and what somebody wants to have before what only helped to make it. */
export function MadeFiles({ session, messages, isWorking }: { session: SessionSummary; messages: number; isWorking: boolean }) {
  const [files, setFiles] = useState<FolderFile[]>([]);
  useEffect(() => {
    if (isWorking || !hasOwnFolder(session)) return;
    let isGone = false;
    // An empty one is not even there.
    api.listFiles({ session: session.id }).then(({ entries }) => !isGone && setFiles(entries as unknown as FolderFile[]), () => !isGone && setFiles([]));
    return () => {
      isGone = true;
    };
  }, [session.workspace_path, messages, isWorking]);

  const begun = session.without_project ? 0 : Math.floor((parseTime(session.created_at)?.getTime() ?? 0) / 1000);
  const made = files
    .filter((one) => !one.is_ignored && !one.is_given && !one.name.startsWith(".") && !AIDS.includes(one.name) && (!timeOf(one) || timeOf(one) >= begun))
    .sort((a, b) => timeOf(b) - timeOf(a) || a.name.localeCompare(b.name));
  const wanted = made.filter((one) => kindOf(one) !== OTHER);
  const shown = (wanted.length ? wanted : made).slice(0, MOST);
  if (!shown.length || isWorking) return null;
  const pathOf = (file: FolderFile) => under(session.workspace_path, file.path);
  return (
    <div className="talk-made">
      <header>
        <h3>Files</h3>
        <Quiet row onClick={() => void revealPath(shown.length === 1 ? pathOf(shown[0]) : session.workspace_path)}>Show in File Explorer</Quiet>
      </header>
      {shown.map((file) => {
        const { icon, word } = kindOf(file);
        return (
          <WithMenu
            key={file.path}
            className="talk-made-file"
            entries={() => [
              { title: "Open in default app", icon: "outside", onChoose: () => void openPath(pathOf(file)) },
              { title: "Show in File Explorer", icon: "folder", onChoose: () => void revealPath(pathOf(file)) },
              { title: "Copy path", icon: "copy", onChoose: () => void navigator.clipboard.writeText(pathOf(file)) },
            ]}
          >
            <button type="button" onClick={() => (isFolder(file) ? openSide("files") : openFile({ path: file.path }))}>
              <HGIcon name={icon} size={18} />
              <span>{file.name}<small>{!isFolder(file) && file.size != null ? `${word}, ${bytes(file.size, 1024)}` : word}</small></span>
            </button>
            {!isFolder(file) && <Quiet tone="accent" row title="Open in default app" aria-label={`Open ${file.name}`} onClick={() => void openPath(pathOf(file))}>Open</Quiet>}
          </WithMenu>
        );
      })}
      {made.length > shown.length && <div className="talk-made-more"><Quiet row onClick={() => openSide("files")}>{count(made.length - shown.length, "more file")}</Quiet></div>}
    </div>
  );
}
