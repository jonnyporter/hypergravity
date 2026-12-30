import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "../../api/client";
import { useApp, wordsOf } from "../../state/app";
import { useKeyWatch } from "../composer/KeyNotice";
import { SendButton } from "../composer/SendButton";
import { OwnMessage } from "../conversation/Bubbles";
import { HGIcon, HGIconButton, HGMark } from "../Icons";
import { Pill, Quiet, Sheet } from "../mac";
import { openUrl } from "../project/outside";
import { bringHome, choiceOf, labelOf, lookAt, pageOf, type CloudBranch, type CloudReceipt } from "./cloud";
import { Changes, Cloud, Screen, Sure } from "./words";
import "../../styles/side.css";

/** What was said to a session in Claude’s cloud, and the way to bring its work to this PC. */
export function CloudPage({ folder, item, onClose }: { folder: string; item: CloudReceipt; onClose: () => void }) {
  const isConnected = useApp((now) => now.isConnected);
  const [now, setNow] = useState(item);
  const [draft, setDraft] = useState("");
  const [branch, setBranch] = useState("");
  const [isOther, setIsOther] = useState(false);
  const [chosen, setChosen] = useState<CloudBranch | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const [isLooking, setIsLooking] = useState(false);
  const [isMissing, setIsMissing] = useState(false);
  const keys = useKeyWatch(draft);
  const talk = useRef<HTMLDivElement>(null);
  // What was asked before the person did something says nothing about after.
  const turn = useRef(0);
  const looks = useRef(false);

  const look = useCallback(async () => {
    if (looks.current) return;
    looks.current = true;
    setIsLooking(true);
    const asked = turn.current;
    try {
      const all = await lookAt(folder);
      if (asked === turn.current) {
        const latest = all?.find((one) => one.id === item.id);
        setIsMissing(all !== undefined && !latest);
        if (latest) setNow(latest);
        setProblem((old) => (old === Cloud.offline ? null : old));
      }
    } catch {
      if (asked === turn.current) setProblem((old) => old ?? Cloud.offline);
    }
    looks.current = false;
    setIsLooking(false);
  }, [folder, item.id]);

  useEffect(() => {
    if (!isConnected || isBusy) return;
    const lookIfSeen = () => {
      if (!document.hidden) void look();
    };
    lookIfSeen();
    const timer = window.setInterval(lookIfSeen, 60_000);
    document.addEventListener("visibilitychange", lookIfSeen);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", lookIfSeen);
    };
  }, [isConnected, isBusy, look]);

  useEffect(() => {
    talk.current!.scrollTop = talk.current!.scrollHeight;
  }, [now.messages.length]);

  const run = async (work: () => Promise<void>, wrong: (error: unknown) => string) => {
    turn.current += 1;
    setIsBusy(true);
    setProblem(null);
    try {
      await work();
    } catch (error) {
      setProblem(wrong(error));
    }
    setIsBusy(false);
  };
  const bring = (name: string, commit?: string) =>
    void run(async () => {
      await bringHome(item.id, name, commit);
      onClose();
    }, () => Cloud.failed);
  const send = () => {
    if (isBusy || !draft.trim() || !keys.maySend(draft)) return;
    void run(async () => {
      setNow((await api.sendCloud(item.id, draft)) as unknown as CloudReceipt);
      setDraft("");
    }, (error) => (error instanceof ApiError && error.status === 409 ? wordsOf(error) : Cloud.delivery));
  };

  const page = pageOf(now);
  const found = now.candidates ?? [];
  const choice = choiceOf(now, chosen);
  const canAct = isConnected && !isMissing && !isBusy;
  return (
    <Sheet open onClose={() => !isBusy && onClose()} width={590} padding={20} label={Cloud.cloud}>
      <div className="side-cloud">
        <header>
          <HGIcon name="cloud" size={16} />
          <h2>{Cloud.cloud}</h2>
          {isBusy || isLooking ? <HGMark kind="working" size={16} /> : isConnected && <HGIconButton icon="refresh" label={Screen.labelLookAgain} onClick={() => void look()} />}
          <HGIconButton icon="close" label={Changes.close} disabled={isBusy} onClick={onClose} />
        </header>
        <div ref={talk} className="side-cloud-talk">
          {now.messages.map((message, index) => (
            <OwnMessage key={index} content={message} />
          ))}
          {(!isConnected || isMissing) && <p>{isConnected ? Cloud.unavailable : Screen.labelNotConnected}</p>}
          <section className="side-cloud-card">
            <button type="button" className="side-cloud-web" onClick={() => openUrl(page ?? "https://claude.ai/code")}>
              {Cloud.web}
              <HGIcon name="outside" size={16} />
            </button>
            <p>{page ? Cloud.progress : Cloud.uncertain}</p>
            {now.local ? (
              <>
                <p>{Cloud.home}</p>
                <Pill filled disabled={!canAct} onClick={() => bring("")}>{Cloud.opened}</Pill>
              </>
            ) : (
              <>
                <p>{found.length ? Cloud.choose : now.candidates ? Cloud.none : Cloud.unknown}</p>
                {found.map((one) => (
                  <Quiet
                    key={one.name}
                    row
                    tone="ink"
                    aria-pressed={!isOther && one === choice}
                    disabled={isBusy}
                    onClick={() => {
                      setChosen(one);
                      setIsOther(false);
                    }}
                  >
                    <HGIcon name="branch" size={16} />
                    <span className="side-cloud-branch">{labelOf(one)}</span>
                    {!isOther && one === choice && <HGIcon name="check" size={16} color="var(--hg-accent-text)" />}
                  </Quiet>
                ))}
                <Quiet row disabled={!canAct} onClick={() => setIsOther(!isOther)}>{isOther ? Sure.cancel : Cloud.another}</Quiet>
                {isOther ? (
                  <>
                    <input autoFocus aria-label={Cloud.branch} placeholder={Cloud.branch} spellCheck={false} disabled={isBusy} value={branch} onChange={(event) => setBranch(event.target.value)} />
                    <Pill filled disabled={!canAct || !branch.trim()} onClick={() => bring(branch.trim())}>{Cloud.bring}</Pill>
                  </>
                ) : (
                  found.length > 0 && <Pill filled disabled={!canAct || !choice} onClick={() => bring(choice!.name, choice!.commit)}>{Cloud.bring}</Pill>
                )}
              </>
            )}
          </section>
        </div>
        {keys.found && (
          <p role="status">
            {keys.hasStopped ? `Not sent yet. Key: ${keys.found.value.slice(0, 4)}…` : `${keys.found.value.slice(0, 4)}… looks like a key.`}{" "}
            <Quiet tone="accent" onClick={keys.leave}>Keep as is</Quiet>
          </p>
        )}
        {problem && <p role="alert">{problem}</p>}
        {page && isConnected && !isMissing && (
          <div className="side-cloud-box">
            <textarea
              rows={1}
              aria-label={Cloud.follow}
              placeholder={Cloud.follow}
              disabled={isBusy}
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key !== "Enter" || !event.ctrlKey || event.nativeEvent.isComposing) return;
                event.preventDefault();
                event.stopPropagation();
                send();
              }}
            />
            <SendButton label={Cloud.follow} filled={!found.length && !now.local} disabled={isBusy || !draft.trim()} onClick={send} />
          </div>
        )}
      </div>
    </Sheet>
  );
}
