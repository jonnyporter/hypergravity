import { Terminal as Shell, type IBufferLine } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import { useCallback, useEffect, useRef, useState } from "react";
import { ManagedSocket } from "../../api/ws";
import { openFile } from "../../state/window";
import { useDroppedPaths } from "../composer/dropped";
import { quotedPaths } from "../../model/quotedPaths";
import type { TerminalRecord } from "../../types/hypergravity";
import { HGIconButton, HGMark } from "../Icons";
import { Field, Menu, Pill, Sheet } from "../mac";
import { openUrl } from "../project/outside";
import { copyToClipboard } from "../settings/shared";
import { colsIn, rowsIn, titleOf, type TerminalWork } from "./terminalWork";
import { Actions, Files, Screen, Terminal } from "./words";

const FONT = 13;
const CHUNK = 64 * 1024;
const MOST_PASTED = 1024 * 1024;
/** How long what was said before is still read again after the shell has answered. */
const READS_AGAIN = 1000;
/** What a terminal says by itself when it is asked: its kind, its colors, where the cursor stands. */
const REPLY = /^\x1b(\[[?>]?[\d;]*\$?[cnRy]|[P\]])/;

const COLORS = {
  foreground: "#eceae3", cursor: "#eceae3", selectionBackground: "#494993", selectionForeground: "#ffffff",
  black: "#1d1f21", red: "#cc6666", green: "#b5bd68", yellow: "#f0c674", blue: "#81a2be", magenta: "#b294bb", cyan: "#8abeb7", white: "#c5c8c6",
  brightBlack: "#666666", brightRed: "#d54e53", brightGreen: "#b9ca4a", brightYellow: "#e7c547", brightBlue: "#7aa6da", brightMagenta: "#c397d8", brightCyan: "#70c0b1", brightWhite: "#eaeaea",
};

function theme() {
  const paper = getComputedStyle(document.documentElement).getPropertyValue("--hg-bg").trim();
  return { ...COLORS, background: paper, cursorAccent: paper };
}

interface Shown {
  shell: Shell;
  size: (font: number) => void;
  type: (text: string) => void;
}

/** The output of one shell, and what is typed into it. */
export function TerminalCanvas({ work, tab, onState }: { work: TerminalWork; tab: TerminalRecord; onState: (isDisconnected: boolean) => void }) {
  const host = useRef<HTMLDivElement>(null);
  const shown = useRef<Shown | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isEditable, setIsEditable] = useState(false);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const [paste, setPaste] = useState<string | null>(null);
  const [link, setLink] = useState<string | null>(null);
  const [isFinding, setIsFinding] = useState(false);
  const focus = work.store.use((now) => now.focus);
  const id = tab.id;

  const put = useCallback((text: string, isSure = false) => {
    const shell = shown.current?.shell;
    if (!shell || !text || text.length > MOST_PASTED) return;
    // More than one line would run at once, so it is shown first. A program that takes pasted text whole says so.
    if (!isSure && !shell.modes.bracketedPasteMode && /[\r\n]|\x1b\[201~/.test(text)) setPaste(text);
    else shell.paste(text);
  }, []);

  const readClipboard = () => void navigator.clipboard.readText().then((text) => put(text)).catch(() => {});

  const copy = () => {
    void copyToClipboard(shown.current!.shell.getSelection());
    shown.current!.shell.clearSelection();
  };

  useEffect(() => {
    const box = host.current!;
    const isNew = work.started.delete(id);
    work.store.set({ problem: null });
    const shell = new Shell({
      theme: theme(), fontFamily: '"Geist Mono", "Cascadia Mono", Consolas, monospace', fontSize: FONT, fontWeightBold: 600,
      cursorBlink: !matchMedia("(prefers-reduced-motion: reduce)").matches, cursorInactiveStyle: "block",
      altClickMovesCursor: false, drawBoldTextInBrightColors: false, disableStdin: true, screenReaderMode: true, scrollback: 10_000,
      windowsPty: navigator.userAgent.includes("Windows") ? { backend: "conpty", buildNumber: 22631 } : undefined,
      linkHandler: { activate: (event, text) => follow(event, text) },
    });
    let canType = false;
    let quietUntil = 0;

    const follow = (event: MouseEvent, text: string) => {
      const to = event.ctrlKey ? targetOf(text) : null;
      if (typeof to === "string") setLink(to);
      else if (to) openFile(to);
    };
    const send = (bytes: Uint8Array) => {
      for (let start = 0; start < bytes.length; start += CHUNK) {
        socket.sendJson({ type: "input", data: btoa(Array.from(bytes.subarray(start, start + CHUNK), (one) => String.fromCharCode(one)).join("")) });
      }
    };
    const type = (text: string) => canType && send(new TextEncoder().encode(text));
    const tellSize = () => canType && socket.sendJson({ type: "resize", cols: shell.cols, rows: shell.rows });
    const fit = () => {
      const screen = box.querySelector<HTMLElement>(".xterm-screen");
      if (!screen?.offsetWidth || !box.clientWidth) return;
      const cols = colsIn(box.clientWidth, screen.offsetWidth / shell.cols);
      const rows = rowsIn(box.clientHeight, screen.offsetHeight / shell.rows);
      if (cols === shell.cols && rows === shell.rows) return;
      shell.resize(cols, rows);
      tellSize();
    };
    const size = (font: number) => {
      shell.options.fontSize = Math.min(32, Math.max(8, font));
      shell.options.lineHeight = 1;
      const natural = box.querySelector<HTMLElement>(".xterm-screen")!.offsetHeight / shell.rows;
      shell.options.lineHeight = Math.max(1, (Math.ceil(shell.options.fontSize * 1.4) + 0.05) / natural);
      fit();
    };
    const stop = () => {
      canType = false;
      shell.options.disableStdin = true;
      // Output of a shell that has ended gets no cursor, which would say that one can type.
      shell.write("\x1b[?25l");
      setIsEditable(false);
      setIsLoading(false);
    };

    shell.open(box);
    shell.textarea?.setAttribute("aria-label", titleOf(tab));
    shell.registerLinkProvider({
      provideLinks(row, found) {
        const line = shell.buffer.active.getLine(row - 1);
        const words = line ? wordsIn(line, shell.cols).filter((word) => targetOf(word.text)) : [];
        found(words.map(({ text, from, to }) => ({
          text, range: { start: { x: from + 1, y: row }, end: { x: to + 1, y: row } }, decorations: { pointerCursor: false, underline: false }, activate: follow,
        })));
      },
    });
    shell.onData((text) => {
      // Nobody waits any more for what was asked before.
      if (performance.now() < quietUntil && REPLY.test(text)) return;
      type(text);
    });
    shell.onBinary((text) => canType && send(Uint8Array.from(text, (one) => one.charCodeAt(0))));
    shell.onSelectionChange(() => (work.selection = shell.getSelection()));
    shell.attachCustomKeyEventHandler((event) => {
      if (event.type !== "keydown" || !event.ctrlKey || event.altKey || event.metaKey) return true;
      const key = event.key.toLowerCase();
      const does: Record<string, () => void> = {
        ...(shell.hasSelection() ? { c: () => (void copyToClipboard(shell.getSelection()), shell.clearSelection()) } : {}),
        // The shell draws its line again, so both know where the cursor is.
        k: () => (shell.write("\x1b[3J"), type("\f")),
        f: () => setIsFinding(true),
        "=": () => size(shell.options.fontSize! + 1),
        "+": () => size(shell.options.fontSize! + 1),
        "-": () => size(shell.options.fontSize! - 1),
      };
      if (key === "v") return false;
      if (!does[key] || (event.shiftKey && key !== "c" && key !== "+")) return true;
      event.preventDefault();
      event.stopPropagation();
      does[key]();
      return false;
    });
    shown.current = { shell, size, type };
    void document.fonts.load(`${FONT}px "Geist Mono"`).then(() => shown.current?.shell === shell && size(FONT));

    const socket = new ManagedSocket({ kind: "terminal", id }, {
      onMessage: (raw) => {
        const frame = JSON.parse(raw) as { type: string; data?: string; code?: number | null; is_history?: boolean };
        if (frame.type === "output" && frame.data) shell.write(Uint8Array.from(atob(frame.data), (one) => one.charCodeAt(0)));
        else if (frame.type === "ready" && frame.is_history) stop();
        else if (frame.type === "ready") {
          canType = true;
          quietUntil = isNew ? 0 : performance.now() + READS_AGAIN;
          shell.options.disableStdin = false;
          setIsEditable(true);
          setIsLoading(false);
          tellSize();
          shell.focus();
        } else if (frame.type === "exit") {
          socket.close();
          stop();
          work.ended(id, frame.code ?? null);
        }
      },
      onError: (problem) => {
        stop();
        work.store.set({ problem });
      },
      onClose: (_code, reason) => {
        stop();
        if (reason) work.store.set({ problem: reason });
        else onState(true);
      },
    }, false);

    const room = new ResizeObserver(fit);
    room.observe(box);
    const look = new MutationObserver(() => (shell.options.theme = theme()));
    look.observe(document.documentElement, { attributes: true, attributeFilter: ["style", "data-theme"] });
    // The keys of the shell are not the keys of the app. With Ctrl and Shift or Alt they still are.
    const keep = (event: KeyboardEvent) => !event.ctrlKey && !event.metaKey && event.stopPropagation();
    const take = (event: ClipboardEvent) => {
      event.preventDefault();
      event.stopPropagation();
      put(event.clipboardData?.getData("text/plain") ?? "");
    };
    box.addEventListener("keydown", keep);
    box.addEventListener("paste", take, true);
    return () => {
      socket.close();
      room.disconnect();
      look.disconnect();
      box.removeEventListener("keydown", keep);
      box.removeEventListener("paste", take, true);
      shell.dispose();
      shown.current = null;
      work.selection = "";
    };
    // The title may change while the shell goes on.
  }, [id, work, onState, put]);

  useEffect(() => shown.current?.shell.focus(), [focus]);
  useDroppedPaths(host, (paths) => {
    if (!isEditable) return;
    put(quotedPaths(paths, tab.title?.trim() ?? "", navigator.userAgent.includes("Windows")));
    shown.current?.shell.focus();
  });

  return (
    <div className="side-shell">
      <div
        ref={host}
        className="side-shell-screen"
        data-takes-files
        onContextMenu={(event) => {
          event.preventDefault();
          const hasMouse = shown.current?.shell.modes.mouseTrackingMode !== "none" && isEditable && !event.shiftKey;
          if (!hasMouse) setMenu({ x: event.clientX, y: event.clientY });
        }}
      />
      {isLoading && <TerminalWaits words={Terminal.loadingSaved} />}
      {isFinding && <Finding shell={() => shown.current!.shell} onClose={() => (setIsFinding(false), shown.current?.shell.focus())} />}
      <Menu
        at={menu}
        onClose={() => setMenu(null)}
        entries={[
          { title: Files.copy, disabled: !shown.current?.shell.hasSelection(), onChoose: copy },
          { title: Files.paste, disabled: !isEditable, onChoose: readClipboard },
          { title: Files.selectAll, onChoose: () => shown.current?.shell.selectAll() },
        ]}
      />
      <Sheet open={paste !== null} onClose={() => setPaste(null)} label={Files.paste}>
        <pre className="side-shell-paste">{paste}</pre>
        <div className="side-shell-sure">
          <Pill onClick={() => setPaste(null)}>{Files.cancel}</Pill>
          <Pill filled onClick={() => (put(paste!, true), setPaste(null), shown.current?.shell.focus())}>{Files.paste}</Pill>
        </div>
      </Sheet>
      <Sheet open={link !== null} onClose={() => setLink(null)} label={Screen.labelOpenAddress}>
        <h2 className="side-shell-title">{Screen.labelOpenAddress}</h2>
        <p className="side-shell-address">{link}</p>
        <div className="side-shell-sure">
          <Pill onClick={() => setLink(null)}>{Files.cancel}</Pill>
          <Pill filled onClick={() => (openUrl(link!), setLink(null))}>{Actions.open}</Pill>
        </div>
      </Sheet>
    </div>
  );
}

export function TerminalWaits({ words }: { words: string }) {
  return (
    <div className="side-shell-waits" role="status">
      <HGMark kind="working" size={16} spinner />
      {words}
    </div>
  );
}

/** Looks through all the output, from the end up. */
function Finding({ shell, onClose }: { shell: () => Shell; onClose: () => void }) {
  const [query, setQuery] = useState("");
  const [count, setCount] = useState(0);
  const at = useRef({ query: "", index: -1 });

  const next = () => {
    const term = shell();
    const wanted = query.toLowerCase();
    const all: Array<{ row: number; column: number }> = [];
    const lines = term.buffer.active;
    for (let row = 0; wanted && row < lines.length; row++) {
      const text = lines.getLine(row)!.translateToString(true).toLowerCase();
      for (let column = text.indexOf(wanted); column >= 0; column = text.indexOf(wanted, column + wanted.length)) all.push({ row, column });
    }
    setCount(all.length);
    term.clearSelection();
    if (!all.length) return;
    const index = at.current.query === wanted && at.current.index > 0 && at.current.index <= all.length ? at.current.index - 1 : all.length - 1;
    at.current = { query: wanted, index };
    term.select(all[index].column, all[index].row, wanted.length);
    term.scrollToLine(Math.max(0, all[index].row - Math.floor(term.rows / 2)));
  };

  return (
    <form
      className="side-shell-find"
      onSubmit={(event) => {
        event.preventDefault();
        next();
      }}
      onKeyDown={(event) => {
        if (event.key !== "Escape") return;
        event.stopPropagation();
        onClose();
      }}
    >
      <Field autoFocus aria-label={Screen.labelFind} placeholder={Screen.labelFind} value={query} onChange={(event) => setQuery(event.target.value)} />
      <span>{count}</span>
      <HGIconButton icon="close" label={Terminal.close} size={16} onClick={() => (shell().clearSelection(), onClose())} />
    </form>
  );
}

/** A web address, or a file of the session with a line, as programs print them. */
function targetOf(text: string): string | { path: string; line: number } | null {
  if (!text || text.length > 4096 || /[\p{Cc}\p{Cf}\s]/u.test(text)) return null;
  if (/^https?:\/\//i.test(text)) {
    const url = URL.canParse(text) ? new URL(text) : null;
    return url && url.hostname && !url.username && !url.password ? url.href : null;
  }
  const [, path, line] = /^([^:]+):(\d{1,8})$/.exec(text) ?? [];
  const parts = path?.split(/[\\/]/) ?? [""];
  if (!parts[0] || parts[0].startsWith("~") || parts.includes("..") || !Number(line) || Number(line) > 10_000_000) return null;
  return { path: parts.join("/"), line: Number(line) };
}

function wordsIn(line: IBufferLine, cols: number): Array<{ text: string; from: number; to: number }> {
  const words: Array<{ text: string; from: number; to: number }> = [];
  let word: (typeof words)[number] | null = null;
  for (let x = 0; x < cols; x++) {
    const cell = line.getCell(x);
    if (!cell || cell.getWidth() === 0) continue;
    const letter = cell.getChars();
    if (!letter.trim()) word = null;
    else if (word) {
      word.text += letter;
      word.to = x;
    } else words.push((word = { text: letter, from: x, to: x }));
  }
  return words;
}
