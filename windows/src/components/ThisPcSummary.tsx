import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import type { BlackHoleState } from "../graphics/dynamics";
import { count } from "../model/words";
import { stateOf } from "../model/work";
import { useApp, type AppState } from "../state/app";
import { colors, useColors } from "../state/colors";
import type { ModelInfo, ServerStatus } from "../types/hypergravity";
import { allMemory, gigabytes } from "./composer/lengths";
import { computeMemoryShare, isMostlyOnDisk, LoadingHole, MemoryRing, QuietHole } from "./MemoryRing";
import { placeProblem, percent } from "./pc/models/words";
import { useLoading } from "./pc/models/store";
import type { Catalog, ModelNow, Status } from "./pc/models/wire";

const NO_MODELS: ModelInfo[] = [];

/** What the disk does while the model works. */
function flowOf(model: ModelNow | null | undefined): { state?: BlackHoleState; diskSpeed?: number } {
  if (!model) return {};
  if (model.state === "loading" || model.doing === "preparing") return { state: "loading" };
  if (!model.doing) return {};
  const rate = (model.doing === "reading" ? model.read_per_second : model.write_per_second) ?? 0;
  // Comes close to the speed of a stream, even while a long text is read fast.
  return { state: model.doing === "reading" ? "thinking" : "streaming", diskSpeed: rate > 0 ? 3 + 5.5 * (rate / (rate + 48)) : undefined };
}

/** The black hole with the ring of this PC's memory. */
export function HoleOfThisPc({ size, interactive = false }: { size: number; interactive?: boolean }) {
  const status = useApp((state) => state.status) as Status | null;
  const models = useApp((state) => state.models?.models ?? NO_MODELS);
  const isConnected = useApp((state) => state.isConnected);
  const sessions = useApp((state): BlackHoleState => {
    if (!state.isConnected) return "idle";
    if (state.sessions.some((one) => stateOf(one) === "working")) return "running";
    return state.sessions.some((one) => stateOf(one) === "needs_you") ? "waiting" : "idle";
  });
  const loading = useLoading();
  const { palette } = useColors();
  const share = useMemo(() => computeMemoryShare(status as ServerStatus | null, models), [models, status]);
  const look = { size, kelvin: palette.kelvin, dot: colors().dot, touch: interactive ? ("turnAndRipple" as const) : ("none" as const) };
  if (!isConnected && !status) return <QuietHole size={size} />;
  if (loading) return <LoadingHole {...look} progress={loading.progress} />;
  const flow = isConnected ? flowOf(status?.model) : {};
  return <MemoryRing {...look} share={share} state={flow.state ?? sessions} diskSpeed={flow.diskSpeed} />;
}

export interface PcSentence {
  title: string;
  note: string;
  /** The same without what the title says already, where there is little room. */
  short: string;
}

/** What this PC is ready for, in a few plain words, as `MacSentence` on the Mac. */
export function pcSentence(state: AppState): PcSentence {
  const say = (title: string, note = "", short = note): PcSentence => ({ title, note, short });
  if (!state.isConnected) {
    if (state.connection?.lastError) return say("Not running", state.connection.lastError);
    return say(state.hasLoaded ? "Not running" : "Starting");
  }
  const status = state.status as Status | null;
  const catalog = state.models as Catalog | null;
  const models = catalog?.models ?? [];
  const share = computeMemoryShare(state.status, models);
  const free = share ? `${gigabytes(share.free).replace(/ GB$/, "")} of ${allMemory(share.total)} memory free.` : "";
  if (status?.model?.state === "loading") return say(status.model.display_name, `Loading, ${percent(status.model.progress)}%`);

  const loadedId = status?.loaded_models[0];
  const loaded = models.find((model) => model.loaded) ?? models.find((model) => model.id === loadedId);
  if (loaded || loadedId) {
    const isOnDisk = share !== null && isMostlyOnDisk(share);
    const words = isOnDisk ? "Loaded, mostly moved to disk." : "Loaded.";
    const note = [words, free].filter(Boolean).join(" ");
    return say(loaded?.display_name ?? status?.model?.display_name ?? loadedId!, note, isOnDisk ? note : free || words);
  }

  const agents = state.agents.filter((agent) => agent.state === "ready");
  if (agents.length === 1) return say(`${agents[0].name} ready`, free);
  if (agents.length > 1) return say(`${count(agents.length, "agent")} ready`, free);
  if (catalog && !Object.keys(catalog.engines ?? {}).length && !status?.lm_studio_online) return say("LM Studio isn’t open", "Open it to run models on this computer.");
  const ready = models.filter((model) => model.state === "ready" && model.fits_in_memory).length;
  if (ready > 0) return say(`${count(ready, "model")} ready`, free || "A model loads when you send a message.");
  const place = catalog?.places?.map(placeProblem).find(Boolean);
  return say(place ?? "Not set up yet", free);
}

/** This PC, its model and its memory, and the names of other computers. */
export function PcLines() {
  const state = useApp((now) => now);
  const { title, short } = pcSentence(state);
  const [others, setOthers] = useState("");
  useEffect(() => {
    if (!state.isConnected) return;
    let isOver = false;
    api.listPlaces().then(
      (places) => !isOver && setOthers(places.filter((place) => place.kind !== "local" && place.id !== "local").map((place) => place.name).join(", ")),
      () => undefined
    );
    return () => {
      isOver = true;
    };
  }, [state.isConnected]);
  return (
    <span className="hg-pc-lines">
      <strong>This computer</strong>
      <span>{title}</span>
      {short && <span>{short}</span>}
      {others && <span className="pc-others">{others}</span>}
    </span>
  );
}
