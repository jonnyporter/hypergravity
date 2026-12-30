import { convertFileSrc } from "@tauri-apps/api/core";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import { isTauriRuntime } from "../api/connection";
import { windowPlace } from "../api/native";
import { HGIconButton, HGMark } from "../components/Icons";
import { ProblemLine, Quiet } from "../components/mac";
import { useOwnWindow } from "../components/side/ownWindow";
import { Docs, Files, PullRequest, Screen } from "../components/side/words";
import { TopBar } from "../components/TopBar";
import { useApp, wordsOf } from "../state/app";
import { CaptionButtons } from "./WindowFrame";
import "../styles/side.css";

/** What somebody sees who gets the file. Letters and digits of any language stay. */
function fileName(title: string): string {
  let name = "";
  for (const part of title.split(/[^\p{L}\p{N}]+/u).filter(Boolean)) {
    if (name.length + part.length >= 60) break;
    name += (name && "-") + part;
  }
  return `${name || "changes"}.html`;
}

function save(html: string, title: string): void {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([html], { type: "text/html" }));
  link.download = fileName(title);
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}

/**
 * Everything a session changed as one page to walk through, beside the conversation. The helper writes it as
 * one file that loads nothing from outside, and it is shown apart from the app, at an address of its own.
 */
export default function RequestWindow() {
  useOwnWindow();
  const { id = "" } = windowPlace();
  const session = useApp((state) => state.sessions.find((one) => one.id === id));
  const number = session?.work?.request?.number;
  const title = number !== undefined ? PullRequest.tab(number) : (session?.title ?? "");
  const [page, setPage] = useState<{ html: string; turn: number } | null>(null);
  const [isDrawn, setDrawn] = useState(false);
  const [isLoading, setLoading] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const isBusy = useRef(false);

  const load = useCallback(async () => {
    if (isBusy.current) return;
    isBusy.current = true;
    setLoading(true);
    try {
      const html = await api.getSessionPage(id);
      setDrawn(false);
      setPage((now) => ({ html, turn: (now?.turn ?? 0) + 1 }));
      setProblem(null);
    } catch (error) {
      const isMissing = error instanceof ApiError && error.status === 404 && /^not found$/i.test(error.detail);
      setProblem(isMissing ? PullRequest.noDetails : wordsOf(error));
    }
    isBusy.current = false;
    setLoading(false);
  }, [id]);
  useEffect(() => void load(), [load]);
  useEffect(() => void (document.title = title), [title]);
  useEffect(() => {
    if (!page || isDrawn) return;
    const late = setTimeout(() => setProblem(Docs.previewNotShown), 30_000);
    return () => clearTimeout(late);
  }, [page, isDrawn]);

  return (
    <main className="hg-window side-window">
      <TopBar>
        <h1 className="side-window-title" data-tauri-drag-region>{title}</h1>
        <HGIconButton icon="refresh" label={Screen.labelReload} disabled={isLoading} onClick={() => void load()} />
        {page && <HGIconButton icon="download" label={Files.save} onClick={() => save(page.html, title)} />}
      </TopBar>
      {problem && (
        <div className="side-window-problem">
          <ProblemLine text={problem} />
          <Quiet row tone="accent" disabled={isLoading} onClick={() => void load()}>{Files.tryAgain}</Quiet>
        </div>
      )}
      <div className="side-window-page">
        {page && (
          <iframe
            key={page.turn}
            title={title}
            {...(isTauriRuntime()
              ? { sandbox: "allow-scripts allow-same-origin allow-popups", src: `${convertFileSrc(id, "hg-page")}?${page.turn}` }
              : { sandbox: "allow-scripts allow-popups", srcDoc: page.html })}
            className={isDrawn ? undefined : "is-hidden"}
            onLoad={() => setDrawn(true)}
          />
        )}
        {!problem && !isDrawn && (
          <p className="side-waiting">
            <HGMark kind="working" size={16} />
            {Docs.loadingPreview}
          </p>
        )}
      </div>
      <CaptionButtons />
    </main>
  );
}
