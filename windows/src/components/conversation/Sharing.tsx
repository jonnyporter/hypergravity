import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { app, refresh, useApp, wordsOf } from "../../state/app";
import { showSession } from "../../state/window";
import type { PlaceInfo, SessionSummary } from "../../types/hypergravity";
import { MenuButton, Pill, ProblemLine, Rule, Segments, Sheet, type MenuEntry } from "../mac";
import { copy } from "../side/parts";
import type { Live, LiveState } from "./live";
import "../../styles/conversation.css";

const PRIVACY = "Shows this session and its changes only. Never keys, other sessions, or files outside it.";

/** Where this session can go, and who can look at it. */
export function PlacesMenu({ session }: { session: SessionSummary }) {
  const isConnected = useApp((state) => state.isConnected);
  const [places, setPlaces] = useState<PlaceInfo[] | null>(null);
  const [canShare, setCanShare] = useState(false);
  const [isSharing, setIsSharing] = useState(false);
  const [hasMoved, setHasMoved] = useState(false);
  const [isMoving, setIsMoving] = useState(false);
  useEffect(() => {
    if (!isConnected) return;
    let isGone = false;
    void api.listPlaces().then((found) => !isGone && setPlaces(found), () => !isGone && setPlaces(null));
    void api.listGuests().then(() => !isGone && setCanShare(true), () => !isGone && setCanShare(false));
    return () => { isGone = true; };
  }, [isConnected]);
  if (!places?.length && !canShare) return null;

  const move = (run: () => Promise<void>) => {
    if (isMoving) return;
    setIsMoving(true);
    void run().catch((error) => app.set({ problem: wordsOf(error) })).finally(() => {
      setIsMoving(false);
      void refresh();
    });
  };
  const moveTo = (place: PlaceInfo) => move(async () => {
    const moved = await api.moveSession(session.id, { place_id: place.id, confirm: true });
    const missing = (moved.missing_env_keys as string[] | undefined) ?? [];
    setHasMoved(true);
    if (missing.length) app.set({ problem: `Missing environment keys on ${place.name}. Add them there: ${missing.join(", ")}` });
  });
  const forkHere = () => move(async () => {
    const made = await api.reclaimSession(session.id, { fork: true });
    const id = (made.new_session_id ?? made.session_id) as string | undefined;
    if (id) showSession(id);
  });
  const entries: MenuEntry[] = canShare ? [{ title: "Share", icon: "share", onChoose: () => setIsSharing(true) }] : [];
  if (hasMoved || session.move?.move_state === "committed") entries.push({ title: "Fork here", icon: "branch", onChoose: forkHere });
  else if (places?.length) {
    entries.push({
      title: "Move to place", icon: "pc", disabled: session.is_active, onChoose: () => {},
      entries: places.map((place) => ({ title: place.name, disabled: place.online === false || place.helper_installed === false, onChoose: () => moveTo(place) })),
    });
  }
  return (
    <>
      <MenuButton icon="share" label={places?.length ? "Places" : "Share"} entries={isMoving || !isConnected ? entries.map((one) => (one === "line" ? one : { ...one, disabled: true })) : entries} />
      <Sheet open={isSharing} onClose={() => setIsSharing(false)} width={420} padding={25} label="Create guest link"><GuestLink session={session} onClose={() => setIsSharing(false)} /></Sheet>
    </>
  );
}

function GuestLink({ session, onClose }: { session: SessionSummary; onClose: () => void }) {
  const [time, setTime] = useState<"day" | "week">("day");
  const [made, setMade] = useState<{ id: string; link: string } | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const act = async () => {
    setIsBusy(true);
    setProblem(null);
    try {
      if (made) {
        await api.revokeGuest(made.id);
        setMade(null);
      } else setMade((await api.createGuest(session.id, time)) as { id: string; link: string });
    } catch (error) {
      setProblem(wordsOf(error));
    } finally {
      setIsBusy(false);
    }
  };
  return (
    <div className="talk-sheet">
      <header>
        <h2>{made ? "Guest link created" : "Create guest link"}</h2>
        <p>{session.title}</p>
      </header>
      <p>{PRIVACY}</p>
      {made ? (
        <>
          <code className="talk-sheet-link">{made.link}</code>
          <Pill icon="copy" onClick={() => copy(made.link)}>Copy link</Pill>
        </>
      ) : (
        <Segments label="Share" height={44} options={[{ value: "day", title: "1 day" }, { value: "week", title: "7 days" }]} value={time} onChange={setTime} />
      )}
      {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
      <footer>
        <Pill onClick={onClose}>Close</Pill>
        <Pill filled={!made} disabled={isBusy} onClick={() => void act()}>{made ? "Revoke" : "Create link"}</Pill>
      </footer>
    </div>
  );
}

/** What a guest proposes to say. It stands above the message box until someone decides. */
export function GuestReplies({ live, state }: { live: Live; state: LiveState }) {
  const isConnected = useApp((now) => now.isConnected);
  const [isBusy, setIsBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const suggestion = state.suggestions[0];
  if (!suggestion) return null;
  const decide = async (action: "accept" | "dismiss") => {
    setIsBusy(true);
    setProblem(null);
    try {
      await api.reviewGuestSuggestion(live.id, suggestion.id, action);
      live.takeSuggestion({ ...suggestion, status: action === "accept" ? "accepted" : "dismissed" });
    } catch (error) {
      setProblem(wordsOf(error));
    } finally {
      setIsBusy(false);
    }
  };
  return (
    <section className="talk-guest" aria-label="Suggested message">
      <Rule />
      <small>{suggestion.label || "Guest"} suggested a message. Nothing runs until you accept.</small>
      <p>{suggestion.text}</p>
      {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
      <div>
        <Pill disabled={isBusy || !isConnected} onClick={() => void decide("accept")}>Accept</Pill>
        <Pill disabled={isBusy || !isConnected} onClick={() => void decide("dismiss")}>Dismiss</Pill>
      </div>
    </section>
  );
}
