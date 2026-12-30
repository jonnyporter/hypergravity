import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { api, pickFolder } from "../api/client";
import { getOpenAtLogin, openWindow, setOpenAtLogin } from "../api/native";
import { BlackHole } from "../graphics/BlackHole";
import { HoleBehind, HoleLeaving, type LeavingWay } from "../graphics/HoleBehind";
import { StartPlaces } from "../graphics/layout";
import { number } from "../model/words";
import { app, useApp, wordsOf } from "../state/app";
import { useColors } from "../state/colors";
import { draftOf, projectDraft, putDraftOf, useDrafts, type CapturedWindow } from "../state/drafts";
import { parseKeys, showKeys } from "../state/keymap";
import { setPreferences, usePreferences } from "../state/preferences";
import { cancelQueued, chooseMode, dropChangedQueue, isTonight, isWithoutProject, queueTonight, resumeQueued, sendFromStart, start, startPlace, suggestedWorker, workIn, type QueuedStart } from "../state/start";
import { showSession, showThisPc, useWindow, win } from "../state/window";
import type { WorkspaceStartersResponse } from "../types/hypergravity";
import { CloudPage } from "./side/CloudPage";
import { names } from "./side/parts";
import { CloudChip, CloudNotice } from "./composer/CloudChoice";
import { canSendToCloud, CloudWords } from "./composer/cloudProject";
import { cloudStart } from "./composer/cloudStart";
import { comingFirst } from "./composer/coming";
import { KeyNotice, useKeyWatch } from "./composer/KeyNotice";
import { FolderChoice } from "./composer/FolderChoice";
import { HelperCard, ModelNotice, useHelperProblem } from "./composer/HelperState";
import { MessageBox } from "./composer/MessageBox";
import { isStill } from "./conversation/following";
import { ModeChoice } from "./composer/ModeChoice";
import { SendButton } from "./composer/SendButton";
import { ClipRow, VoiceButton, VoiceLine, useVoice } from "./composer/Voice";
import { WaysToStart } from "./composer/WaysToStart";
import { WorkerChoice } from "./composer/WorkerChoice";
import { hearsSound, readWorker } from "./composer/choices";
import { editDraft, readDraft } from "./composer/draft";
import { needsTask } from "./composer/helpers";
import { mayFill, startPoints, type StartPoint } from "./composer/startPoints";
import { PointsToStart } from "./composer/PointsToStart";
import { OwnMessage } from "./conversation/Bubbles";
import { HGIcon, HGIconButton } from "./Icons";
import { Pill, ProblemLine, Quiet } from "./mac";
import { QuietHole } from "./MemoryRing";
import "../styles/composer.css";

/** The page before the first word: the black hole, the box in the middle, and what helps to begin. */
export function HomeStage() {
  const state = useApp((now) => now);
  const chosen = start.use((now) => now);
  useWindow((now) => now.folder);
  const { slingshotEnabled } = usePreferences();
  const drafts = useDrafts();
  const { palette, dot } = useColors();
  const folder = startPlace();
  const key = projectDraft(folder);
  const text = drafts[key]?.text ?? "";
  const setText = useCallback((next: string) => putDraftOf(key, next), [key]);
  // Without its words nothing of the link is left.
  useEffect(() => {
    if (!text && chosen.prepared) start.set({ prepared: null });
  }, [text, chosen.prepared]);
  useEffect(dropChangedQueue, [text, folder, chosen]);
  const keys = useKeyWatch(text);

  const cloud = cloudStart.use((now) => now);
  const inCloud = cloud.isChosen;
  useEffect(() => cloudStart.watch(folder), [folder, state.isConnected]);

  const [found, setFound] = useState<WorkspaceStartersResponse | null>(null);
  useEffect(() => {
    setFound(null);
    if (!folder || isWithoutProject(folder) || !state.isConnected) return;
    let isGone = false;
    void api.getWorkspaceStarters(folder).then((answer) => !isGone && setFound({ ...answer, path: folder })).catch(() => {});
    return () => { isGone = true; };
  }, [folder, state.isConnected]);

  const worker = chosen.worker || suggestedWorker();
  const read = useMemo(() => readWorker(worker, state.agents), [worker, state.agents]);
  const agent = state.agents.find((one) => one.id === read?.agent);
  const isNobody = !worker && state.hasLoaded && !state.agents.some((one) => one.state === "checking");
  const helper = useHelperProblem();
  const isDownloading = worker.startsWith("download:");
  const points = startPoints(folder, found, state.sessions);
  const prompt = readDraft(text).prompt;
  const model = state.models?.models.find((one) => one.id === read?.model);
  const hears = !inCloud && !isDownloading && hearsSound(read, state.agents, state.models?.models ?? []);
  const voice = useVoice(text, setText, {
    clip: chosen.clip,
    onClip: (clip) => start.set({ clip }),
    hears,
    names: async () => (folder && !isWithoutProject(folder) ? api.getProjectDictionary(folder) : {}),
  });

  // Where everything stands. The box gives way below for what is taller than a few lines.
  const stage = useRef<HTMLDivElement>(null);
  const boxed = useRef<HTMLDivElement>(null);
  const below = useRef<HTMLDivElement>(null);
  const hole = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ room: 0, box: StartPlaces.oneLine, below: 0 });
  useLayoutEffect(() => {
    const look = () => setSize({ room: stage.current?.clientHeight ?? 0, box: boxed.current?.offsetHeight ?? StartPlaces.oneLine, below: (below.current?.offsetHeight ?? 0) + StartPlaces.bottom });
    look();
    const watch = new ResizeObserver(look);
    for (const one of [stage, boxed, below]) if (one.current) watch.observe(one.current);
    return () => watch.disconnect();
  }, []);
  const places = StartPlaces.calculate(size.room, size.box, size.below);
  const [isGrowing, setIsGrowing] = useState(false);
  const grown = `${isNobody} ${Boolean(helper)} ${Boolean(chosen.queued)}`;
  const before = useRef(grown);
  useEffect(() => {
    if (before.current === grown) return;
    before.current = grown;
    setIsGrowing(true);
    const timer = window.setTimeout(() => setIsGrowing(false), 260);
    return () => window.clearTimeout(timer);
  }, [grown]);

  const [way, setWay] = useState<LeavingWay>();
  const leave = (): LeavingWay => {
    HoleLeaving.from = hole.current?.getBoundingClientRect();
    const begun = HoleLeaving.begin();
    setWay(begun);
    return begun;
  };
  const isTonightText = !inCloud && isTonight(prompt);
  const hasExtras = chosen.pictures.length > 0 || chosen.windows.length > 0 || chosen.clip !== null;
  const canStart = !voice.isBusy && (inCloud ? canSendToCloud(cloud, text) : !needsTask(prompt) && (text.trim() !== "" || hasExtras) && (!chosen.clip || hears));
  const send = (isSure = false) => {
    if (!canStart || (!isSure && !keys.maySend(text))) return;
    if (!inCloud) return void sendFromStart(leave);
    cloudStart.send(text, { hasExtras, isStill: () => draftOf(key) === text, clear: () => draftOf(key) === text && setText("") });
  };
  const canQueue = !inCloud && Boolean(folder) && !isWithoutProject(folder) && text.trim() !== "" && !hasExtras;
  const tonight = () => void queueTonight(folder, prompt).then((isThere) => isThere && setText(""));

  const beginAt = async (point: StartPoint) => {
    if ("open" in point.does) return showSession(point.does.open);
    let into = key;
    if ("writeInFolder" in point.does) {
      const picked = await pickFolder().catch((error) => { app.set({ problem: wordsOf(error) }); return null; });
      if (!picked) return;
      workIn(picked);
      into = projectDraft(picked);
    }
    const words = "write" in point.does ? point.does.write : point.does.writeInFolder;
    putDraftOf(into, editDraft(text, () => ({ prompt: words })));
    win.set(({ focus }) => ({ focus: focus + 1 }));
  };

  const isHeld = chosen.isStarting || cloud.isBusy;
  useEffect(() => {
    if (!isHeld) win.set(({ focus }) => ({ focus: focus + 1 }));
  }, [isHeld]);

  const top = chosen.isStarting ? Math.max(0, size.room - size.box - StartPlaces.bottom) : places.box;
  return (
    <div ref={stage} className={names("start", chosen.isStarting && "is-moving", isGrowing && "is-growing")} data-takes-files>
      <div ref={hole} className={names("start-hole", helper && "is-quiet", !isStill() && "is-arriving")} style={{ top: places.holeTop, width: places.hole, height: places.hole }} aria-hidden="true">
        {size.room > 0 && helper && <QuietHole size={places.hole * 0.6} />}
        {size.room > 0 && !helper && (
          <BlackHole state="opening" size={places.hole} framing="open" hasSky touch="turnAndRipple" kelvin={palette.kelvin} dot={dot} onPhase={(phase) => { HoleLeaving.phase = phase; }} />
        )}
      </div>
      {chosen.isStarting && way && <HoleBehind way={way} leaves isRead={false} />}
      {chosen.isStarting && (
        <div className="start-said">
          <OwnMessage content={text} pictures={chosen.pictures} attachments={chosen.windows} clips={chosen.clip ? [chosen.clip] : []} />
        </div>
      )}
      <div ref={boxed} className="start-box" style={{ top }} inert={isHeld}>
        <MessageBox
          prompt="What do you want to work on?"
          text={chosen.isStarting ? "" : text}
          onText={setText}
          pictures={chosen.isStarting ? [] : chosen.pictures}
          onPictures={(pictures) => start.set({ pictures })}
          windows={chosen.isStarting ? NO_WINDOWS : chosen.windows}
          onWindows={(windows) => start.set({ windows })}
          clip={!chosen.isStarting && <ClipRow voice={voice} />}
          folder={folder}
          textOnly={inCloud ? CloudWords.textOnly : null}
          seesPictures={!model || model.is_vision !== false}
          onFolder={workIn}
          lead={read ? { agent: read.agent, model: read.model, effort: chosen.effort, canEdit: chosen.mode !== "ask" && chosen.mode !== "plan" && !isWithoutProject(folder) } : null}
          coming={chosen.isStarting || inCloud ? null : comingFirst(chosen, worker, folder, chosen.readyId)}
          microphone={<VoiceButton voice={voice} hasModes={!inCloud} />}
          voice={<VoiceLine voice={voice} />}
          choices={
            <>
              {!inCloud && (
                <ModeChoice
                  mode={chosen.mode}
                  agent={agent}
                  approvesFiles={chosen.approvesAll}
                  sandbox={chosen.sandbox}
                  onMode={chooseMode}
                  onApprovesFiles={(approvesAll) => start.set({ approvesAll })}
                  onSandbox={(sandbox) => start.set({ sandbox })}
                />
              )}
              {!inCloud && !isNobody && (
                <WorkerChoice
                  worker={worker}
                  effort={chosen.effort}
                  context={chosen.context}
                  isFast={chosen.isFast}
                  takesDownloads
                  onChange={(patch) => start.set(patch)}
                  onOpenModels={() => showThisPc()}
                  onClosed={() => win.set(({ focus }) => ({ focus: focus + 1 }))}
                />
              )}
              <FolderChoice folder={folder} hasGit={!inCloud && found?.has_git === true} ownCopy={!inCloud && chosen.ownCopy} onOwnCopy={(ownCopy) => start.set({ ownCopy })} onChoose={workIn} />
              <CloudChip />
            </>
          }
          actions={
            <SendButton
              label={inCloud ? CloudWords.start : chosen.isStarting ? "Starting" : isTonightText ? "Queue for tonight" : isNobody || isDownloading ? "Start when ready" : "Start"}
              isTonight={isTonightText}
              filled={inCloud || (!isNobody && !helper)}
              disabled={!canStart || chosen.isStarting}
              onTonight={canQueue && !isTonightText ? tonight : undefined}
              onClick={() => send()}
            />
          }
          onSend={() => send()}
        />
        <CloudNotice />
      </div>
      <div className="start-below" style={{ top: places.box + size.box + StartPlaces.gap }} aria-hidden={chosen.isStarting}>
        <div ref={below}>
          <Said folder={folder} isLocal={!read || read.agent === "local"} text={text} onText={setText} keys={keys} onSend={() => send(true)} />
          {helper ? (
            <HelperCard {...helper} />
          ) : isNobody ? (
            <WaysToStart />
          ) : (
            <>
              {slingshotEnabled && <SlingshotPill />}
              <PointsToStart points={points} isAway={!mayFill(prompt, points)} onBegin={beginAt} />
              <ImportLink isAway={!mayFill(prompt, points)} />
              <ReachHint />
            </>
          )}
        </div>
      </div>
      {cloud.opened && <CloudPage folder={folder} item={cloud.opened} onClose={() => cloudStart.set({ opened: null })} />}
    </div>
  );
}

const NO_WINDOWS: CapturedWindow[] = [];

/** What has to be known about what stands in the box, right below it. */
function Said({ folder, isLocal, text, onText, keys, onSend }: { folder: string; isLocal: boolean; text: string; onText: (text: string) => void; keys: ReturnType<typeof useKeyWatch>; onSend: () => void }) {
  const problem = useApp((state) => state.problem);
  const { queued, prepared } = start.use((state) => state);
  return (
    <div className="start-notes">
      {prepared && (
        <div className="start-prepared" role="status">
          <span>{prepared}</span>
          <Quiet
            tone="accent"
            row
            onClick={() => {
              cancelQueued();
              onText("");
            }}
          >
            Clear
          </Quiet>
        </div>
      )}
      {problem && <ProblemLine text={problem} onClose={() => app.set({ problem: null })} />}
      {queued && (
        <div className="start-queued" role="status">
          <span>{waitsFor(queued)}</span>
          {queued.isPaused && <Pill onClick={() => void resumeQueued()}>Resume</Pill>}
          <Quiet onClick={cancelQueued}>Don’t start</Quiet>
        </div>
      )}
      <KeyNotice text={text} onText={onText} keys={keys} target={{ project: folder }} onSend={onSend} />
      {isLocal && <ModelNotice />}
    </div>
  );
}

function waitsFor({ download, name, isPaused }: QueuedStart): string {
  if (!download) return "Starting when a plan or a model is ready";
  return isPaused ? `Waiting for ${name ?? "the model"} download to resume` : `Starting when ${name ?? "the model"} is ready`;
}

function SlingshotPill() {
  const { slingshotShortcut } = usePreferences();
  return (
    <button type="button" className="start-sling" onClick={() => void openWindow("slingshot")}>
      <HGIcon name="sling" size={16} color="var(--hg-accent-text)" />
      Slingshot
      <small>Take over my computer</small>
      {slingshotShortcut && <small>{showKeys(parseKeys(slingshotShortcut))}</small>}
    </button>
  );
}

/** What has been said elsewhere. */
function ImportLink({ isAway }: { isAway: boolean }) {
  const isConnected = useApp((state) => state.isConnected);
  const [total, setTotal] = useState<number | null>(null);
  useEffect(() => {
    if (isConnected) void api.listImports({ limit: 1 }).then((found) => setTotal(found.total ?? 0)).catch(() => {});
  }, [isConnected]);
  if (total === null) return null;
  return (
    <button type="button" className={`start-link${isAway ? " is-away" : ""}`} inert={isAway} onClick={() => win.set({ isImporting: true })}>
      Continue from another tool{total > 0 ? ` ${number(total)}` : ""}
    </button>
  );
}

/** Only for somebody with a paired phone, until Hypergravity opens by itself. */
function ReachHint() {
  const hasPhone = useApp((state) => state.devices.some((one) => !one.revoked_at));
  const { hidesReachHint } = usePreferences();
  const [login, setLogin] = useState<{ isOn: boolean; isBlocked: boolean } | null>(null);
  const isNeeded = hasPhone && !hidesReachHint;
  useEffect(() => {
    if (!isNeeded) return;
    const look = () => void getOpenAtLogin().then(setLogin).catch(() => {});
    look();
    window.addEventListener("focus", look);
    return () => window.removeEventListener("focus", look);
  }, [isNeeded]);
  if (!isNeeded || !login || login.isOn) return null;
  return (
    <div className="start-hint">
      <span>Your phone can reach this computer only while Hypergravity is open.</span>
      {!login.isBlocked && <Pill small onClick={() => void setOpenAtLogin(true).then(setLogin).catch((error) => app.set({ problem: wordsOf(error) }))}>Open at login</Pill>}
      <HGIconButton icon="close" size={16} label="Dismiss" onClick={() => setPreferences({ hidesReachHint: true })} />
    </div>
  );
}
