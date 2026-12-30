import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import { useApp, wordsOf } from "../../state/app";
import { clips as clipStore, draftOf, pictures as pictureStore, putClipOf, putDraftOf, putPicturesOf, putWindowsOf, useDrafts, windows as windowStore, type CapturedWindow } from "../../state/drafts";
import { letGiven, takeGiven } from "../../state/given";
import { onCommand } from "../../state/keymap";
import { usePreferences } from "../../state/preferences";
import { useWaiting } from "../../state/outbox";
import { isTonight, modeFields, modeOf, queueTonight, workerParts } from "../../state/start";
import { isSingle, showThisPc, useWindow, win } from "../../state/window";
import type { SandboxPolicy, SessionSummary, WorkStep } from "../../types/hypergravity";
import { toggleAloud } from "../conversation/aloud";
import { changeSession, makeProject } from "../conversation/changes";
import { runStepOf } from "../conversation/carryOut";
import type { Live, LiveState, MessageExtra } from "../conversation/live";
import { filledOf, nextPrompt } from "../conversation/row";
import type { Standing } from "../conversation/standing";
import { QuoteLinks } from "../conversation/Transcript";
import { Menu, Pill } from "../mac";
import { AppsSwitch } from "./AppsSwitch";
import { hearsSound, readWorker } from "./choices";
import { comingNext } from "./coming";
import { editDraft, PromptHistory, readDraft, saidIn } from "./draft";
import { needsTask } from "./helpers";
import { KeyNotice, useKeyWatch } from "./KeyNotice";
import { putPinsOf, usePins } from "../side/previewPinStore";
import { MessageBox } from "./MessageBox";
import { ModeChoice } from "./ModeChoice";
import { useProjectWords } from "./ProjectWords";
import { ReferenceList, SnippetSheet } from "./ReferenceList";
import { ContextMeter } from "./ContextMeter";
import { SendButton } from "./SendButton";
import { SessionFolder } from "./SessionFolder";
import { commandsOf, runSlash } from "./slash";
import { ClipRow, VoiceButton, VoiceLine, useVoice } from "./Voice";
import { WorkerChoice } from "./WorkerChoice";

const STOP: WorkStep = { do: "stop", title: "Stop" };

/** The message box of a session, with what belongs right above and below it. */
export function SessionBox({ session, live, state, now, above, isGitRepo, onSide, onRace, onShow }: {
  session: SessionSummary;
  live: Live;
  state: LiveState;
  now: Standing;
  /** Stands between the row and the box, such as a value that is asked for. */
  above?: ReactNode;
  isGitRepo: boolean;
  onSide: (question: string) => void;
  onRace: () => void;
  onShow: (messageId: string) => void;
}) {
  const { agents, models, status } = useApp((all) => all);
  const { suggestNextMessage } = usePreferences();
  const id = session.id;
  const text = useDrafts()[id]?.text ?? "";
  const pictures = pictureStore.use((all) => all[id]) ?? NONE;
  const windows = windowStore.use((all) => all[id]) ?? NO_WINDOWS;
  const pins = usePins(id);
  const setText = useCallback((next: string) => putDraftOf(id, next), [id]);
  const keys = useKeyWatch(text);
  const clip = clipStore.use((all) => all[id]) ?? null;
  // Both are named, since the agent may not be on this computer.
  const worker = session.agent_id && session.agent_id !== "local" ? `${session.agent_id}::${session.model_id || "default"}` : session.model_id || "default";
  const read = readWorker(worker, agents);
  const hears = hearsSound(read, agents, models?.models ?? []);
  const voice = useVoice(text, setText, { clip, onClip: (next) => putClipOf(id, next), hears, names: () => api.getSessionDictionary(id) });
  const history = useRef(new PromptHistory());
  const [isSending, setIsSending] = useState(false);
  const [ignored, setIgnored] = useState<string | null>(null);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const [saves, setSaves] = useState(false);

  // Words that were put here from somewhere else, such as a file or the terminal.
  const put = useWindow((all) => all.draft);
  useEffect(() => {
    if (put === null) return;
    win.set({ draft: null });
    putDraftOf(id, editDraft(text, ({ prompt }) => ({ prompt: prompt ? `${prompt}\n\n${put}` : put })));
  }, [put, id]);

  const isWaiting = Boolean(now.approval || now.question);
  const isConnected = state.connection === "connected";
  // Nothing goes past what waits already.
  const hasWaiting = useWaiting(id).length > 0;
  const isFromPhone = session.agent_id === "phone";
  const hasBypass = Boolean(status?.bypass_modes);
  const hasDraft = text.trim() !== "" || pictures.length > 0 || pins.length > 0 || windows.length > 0 || clip !== null;
  const isSteering = now.isWorking && hasDraft && isConnected && !hasWaiting;
  const stops = !hasDraft && now.row?.next?.do === "stop";
  const projectWords = useProjectWords(session, text, () => setText(""));
  const canSend = hasDraft && !isFromPhone && !isSending && !voice.isBusy && (!clip || hears) && !needsTask(readDraft(text).prompt);

  const send = async (isNow: boolean, isSure = false) => {
    if (!canSend) return;
    const { given, prompt } = readDraft(text);
    if (isTonight(prompt)) {
      if (await queueTonight(session.copy_of ?? session.workspace_path, prompt.trim().replace(/^\/tonight\s+/i, ""))) setText("");
      return;
    }
    const isCommand = runSlash(saidIn(text), hasBypass, {
      onSide,
      onStop: () => void runStepOf(session, live, STOP, now.work),
      onRead: () => {
        const answer = state.messages.findLast((one) => one.role === "assistant" && one.content.trim());
        if (answer) toggleAloud(id, answer.content);
      },
      onMode: (mode) => mode !== modeOf(session) && void changeSession(session, modeFields(mode)),
    });
    // Documents stay in the box, as pictures do.
    if (isCommand) return setText(editDraft(text, () => ({ prompt: "", files: [] })));
    if (projectWords.take(saidIn(text))) return;
    if (!isSure && !keys.maySend(text)) return;
    setIsSending(true);
    try {
      const keep = () => live.keepIfOffline(text, pictures, windows.length > 0 || pins.length > 0 || clip !== null || isNow);
      let kept = await keep();
      let files: MessageExtra[] = [];
      if (kept === null && given.length) {
        // They can take a while. If the connection is gone by then, the message waits.
        let problem: unknown = null;
        try {
          files = await takeGiven(given);
        } catch (error) {
          problem = error;
        }
        kept = await keep();
        if (kept === null && problem) throw problem;
      }
      const attachments = [...windows.map(({ id: _, ...window }) => window), ...files];
      const isSent = kept ?? (await live.send({ content: saidIn(text), images: pictures, attachments, pins, audio: clip, isNow }));
      if (!isSent) return;
      // One that waits needs them still.
      if (kept === null) given.forEach((file) => letGiven(file, true));
      setText(history.current.afterSend(draftOf(id), text));
      if (latest.current.pictures === pictures) putPicturesOf(id, NONE);
      if (latest.current.windows === windows) putWindowsOf(id, NO_WINDOWS);
      if (latest.current.pins === pins) putPinsOf(id, []);
      if (latest.current.clip === clip) putClipOf(id, null);
    } catch (error) {
      live.set({ problem: wordsOf(error) });
    } finally {
      setIsSending(false);
    }
  };
  const latest = useRef({ text, pictures, windows, pins, clip, send });
  latest.current = { text, pictures, windows, pins, clip, send };
  useEffect(() => {
    const all = [onCommand("send", () => void latest.current.send(false)), onCommand("steerNow", () => void latest.current.send(true))];
    return () => all.forEach((end) => end());
  }, []);

  const last = state.messages.at(-1);
  const suggestion = suggestNextMessage && !hasDraft && last && ignored !== last.id && !now.isWorking && !isWaiting ? nextPrompt(state.messages, now.plan, now.work) : null;
  const isGoing = Boolean(state.firstWords?.isOnItsWay);
  const model = models?.models.find((one) => one.id === session.model_id);
  const change = (patch: Parameters<typeof changeSession>[1]) => void changeSession(session, patch);
  const said = saidIn(text).trim();
  return (
    <>
      {above}
      <KeyNotice text={text} onText={setText} keys={keys} target={{ session: id }} onSend={() => void send(false, true)} />
      <div className="talk-refs"><ReferenceList session={session} live={live} state={state} text={text} commands={commandsOf(hasBypass)} onText={setText} />{projectWords.list}</div>
      <QuoteLinks text={text} onShow={onShow} />
      <div
        onContextMenu={(event) => {
          if (!said || window.getSelection()?.toString()) return;
          event.preventDefault();
          setMenu({ x: event.clientX, y: event.clientY });
        }}
      >
        <MessageBox
          prompt={now.isWorking && !isWaiting ? "Queue or steer while working" : "Message the agent"}
          text={isGoing ? "" : text}
          onText={setText}
          pictures={isGoing ? NONE : pictures}
          onPictures={(next) => putPicturesOf(id, next)}
          windows={isGoing ? NO_WINDOWS : windows}
          pins={isGoing ? [] : pins}
          onPins={(next) => putPinsOf(id, next)}
          onWindows={(next) => putWindowsOf(id, next)}
          folder={session.workspace_path}
          copyOf={session.copy_of}
          seesPictures={!model || model.is_vision !== false}
          suggestion={suggestion}
          onDismissSuggestion={() => setIgnored(last?.id ?? null)}
          recall={(isOlder, isAtStart) => {
            const earlier = state.messages.filter((one) => (one.role === "user" || one.role === "steer") && one.content.trim() && !one.asked).map((one) => one.content);
            const found = history.current.move(isOlder, isAtStart, text, earlier);
            if (found !== null) setText(found);
            return found !== null;
          }}
          allowsHelpers={!now.isWorking && !session.helper_of && !isFromPhone}
          note={isFromPhone ? "Copied from your iPhone. Choose an agent to continue here." : null}
          lead={read ? { agent: read.agent, model: read.model, effort: session.reasoning_effort, canEdit: session.agent_mode !== "ask" && session.agent_mode !== "plan" } : null}
          coming={now.isWorking ? null : comingNext(session)}
          clip={!isGoing && <ClipRow voice={voice} />}
          microphone={<VoiceButton voice={voice} disabled={isFromPhone} />}
          voice={<VoiceLine voice={voice} />}
          choices={
            <>
              <ModeChoice
                mode={modeOf(session)}
                agent={agents.find((one) => one.id === (session.agent_id || "local"))}
                approvesFiles={Boolean(session.auto_approve)}
                sandbox={(session.sandbox_policy as SandboxPolicy | undefined) ?? "workspace"}
                apps={(close) => <AppsSwitch live={live} state={state} close={close} />}
                onMode={(mode) => mode !== modeOf(session) && change(modeFields(mode))}
                onApprovesFiles={(auto_approve) => change({ auto_approve })}
                onSandbox={(sandbox_policy) => change({ sandbox_policy })}
              />
              {/* Two answers need the room while it works, and nothing else can change then. */}
              {!isSteering && (
                <>
                  <WorkerChoice
                    worker={worker}
                    effort={session.reasoning_effort}
                    context={session.context_length}
                    isFast={Boolean(session.fast)}
                    isWorking={now.isWorking}
                    onChange={(patch) => change({
                      ...(patch.worker !== undefined && workerParts(patch.worker, agents)),
                      ...(patch.effort !== undefined && { reasoning_effort: patch.effort }),
                      ...(patch.context !== undefined && { context_length: patch.context }),
                      ...(patch.isFast !== undefined && { fast: patch.isFast }),
                    })}
                    onOpenModels={isSingle() ? undefined : () => showThisPc()}
                    onCleanHandOver={(next) => {
                      const { agent_id, model_id } = workerParts(next, agents);
                      void runStepOf(session, live, { do: "clean_switch", agent: agent_id, model: model_id }, now.work);
                    }}
                    onStartRace={isGitRepo ? onRace : undefined}
                    onClosed={() => win.set(({ focus }) => ({ focus: focus + 1 }))}
                  />
                  <SessionFolder session={session} onProject={() => void makeProject(id)} onChange={(workspace_path) => change({ workspace_path })} />
                </>
              )}
            </>
          }
          actions={
            <>
              {isConnected && (!session.agent_id || session.agent_id === "local") && (
                <ContextMeter key={JSON.stringify([id, session.model_id, session.context_length])}
                  id={id} working={now.isWorking} messages={state.messages.length} />
              )}
              {isSteering && <Pill disabled={!canSend} onClick={() => void send(true)}>Steer now</Pill>}
              <SendButton
                label={stops ? "Stop current action" : isSteering ? "Queue" : isTonight(text) ? "Queue for tonight" : "Send"}
                isStop={stops}
                isTonight={!stops && isTonight(text)}
                filled={!stops && !filledOf(now.row)}
                disabled={stops ? !now.isInReach || now.isSending : !canSend}
                onTonight={!stops && canSend && !pictures.length && !pins.length && !windows.length && !clip ? () => void queueTonight(session.copy_of ?? session.workspace_path, readDraft(text).prompt).then((isThere) => isThere && setText("")) : undefined}
                onClick={() => (stops ? void runStepOf(session, live, STOP, now.work) : void send(false))}
              />
            </>
          }
          onSend={() => (stops ? undefined : void send(false))}
          onSteer={() => void send(true)}
        />
      </div>
      <Menu at={menu} entries={[{ title: "Save as snippet", icon: "bookmark", onChoose: () => setSaves(true) }]} onClose={() => setMenu(null)} />
      {saves && <SnippetSheet text={said} onClose={() => setSaves(false)} />}
      {isSteering && <p className="talk-hint">Enter queues this. “Steer now” interrupts the agent.</p>}
    </>
  );
}

const NONE: string[] = [];
const NO_WINDOWS: CapturedWindow[] = [];
