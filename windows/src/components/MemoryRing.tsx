import type { ReactNode } from "react";
import { BlackHole, type BlackHoleProps } from "../graphics/BlackHole";
import type { BlackHoleState } from "../graphics/dynamics";
import { Companion } from "../graphics/world";
import type { V3 } from "../graphics/world";
import type { ModelInfo, ServerStatus } from "../types/hypergravity";
import { allMemory, gigabytes } from "./composer/lengths";
import type { Status } from "./pc/models/wire";
import "../styles/pc.css";

/** How this PC's memory is shared out, in gigabytes. */
export interface MemoryShare {
  total: number;
  /** What the model holds in memory now. */
  model: number;
  /** What it holds besides, moved to disk by the system. No part of `total`. */
  modelOnDisk?: number;
  apps: number;
  free: number;
  /** Off when a model is loaded and nobody knows how large it is. It counts as apps then. */
  isModelKnown: boolean;
}

export function computeMemoryShare(status: ServerStatus | null, models: ModelInfo[]): MemoryShare | null {
  const total = status?.memory_total_gb ?? 0;
  if (!status || total <= 0) return null;
  const free = Math.min(Math.max(status.memory_available_gb ?? 0, 0), total);
  const share = (model: number, modelOnDisk: number, isModelKnown: boolean): MemoryShare => {
    const held = Math.min(Math.max(model, 0), total - free);
    return { total, free, model: held, modelOnDisk, apps: total - free - held, isModelKnown };
  };
  const loaded = models.filter((model) => model.loaded || status.loaded_models?.includes(model.id));
  const size = loaded.reduce((sum, model) => sum + (model.size_bytes || 0) / 1024 ** 3, 0);
  const measured = status.model_memory_gb ?? 0;
  // The system's own figure is the better one. It leaves out models that are read straight from
  // their file, and is far below the file's size then.
  if (measured > 0 && measured >= size * 0.5) {
    const moved = Math.min(Math.max(status.model_moved_out_gb ?? 0, 0), measured);
    return share(measured - moved, moved, true);
  }
  // With a graphics card the model lies in the memory of the card.
  if ((status as Status).hardware?.memory_unified === false) return share(measured, 0, true);
  return share(size, 0, size > 0 || (loaded.length === 0 && !status.loaded_models?.length));
}

/** Enough of it that the first answer takes noticeably longer. */
export function isMostlyOnDisk({ model, modelOnDisk = 0 }: MemoryShare): boolean {
  return modelOnDisk >= 1 && modelOnDisk >= (model + modelOnDisk) * 0.25;
}

function spoken(share: MemoryShare): string {
  return [
    "Memory",
    share.isModelKnown ? `${gigabytes(share.model)} of ${allMemory(share.total)} used by model` : `Model share of ${allMemory(share.total)} unknown`,
    ...(isMostlyOnDisk(share) ? [`${gigabytes(share.modelOnDisk ?? 0)} of the model moved to disk`] : []),
    `${gigabytes(share.apps)} used by apps`,
    `${gigabytes(share.free)} free`,
  ].join(", ");
}

/** Between two parts of the ring. */
const ARC_GAP = 2.2;
/** Between the ring and the picture. */
const HOLE_GAP = 2.5;

function Arc({ size, width, radius = (size - width) / 2, from, to, color }: { size: number; width: number; radius?: number; from: number; to: number; color: string }) {
  const around = 2 * Math.PI * radius;
  return (
    <circle
      cx={size / 2}
      cy={size / 2}
      r={radius}
      stroke={color}
      strokeWidth={width}
      strokeDasharray={`${Math.max(0, to - from) * around} ${around}`}
      strokeDashoffset={-from * around}
      visibility={to > from ? undefined : "hidden"}
    />
  );
}

export interface MemoryRingProps {
  /** `null` while the helper has not said how the memory is used. */
  share: MemoryShare | null;
  state: BlackHoleState;
  kelvin: number;
  dot?: V3;
  /** The ring's outer edge. */
  size: number;
  diskSpeed?: number;
  touch?: BlackHoleProps["touch"];
}

/** The black hole inside the ring of memory: model, apps and free, clockwise from the top. */
export function MemoryRing({ share, state, kelvin, dot, size, diskSpeed, touch = "none" }: MemoryRingProps) {
  const width = size > 200 ? 5 : 3;
  const gap = ARC_GAP / (Math.PI * (size - width));
  const model = share ? share.model / share.total : 0;
  const apps = share ? share.apps / share.total : 0;
  return (
    <div className="pc-memory" style={{ width: size, height: size }} role="img" aria-label={share ? spoken(share) : "Memory"}>
      <BlackHole state={state} size={size - 2 * (width + HOLE_GAP)} framing="ring" kelvin={kelvin} dot={dot} touch={touch} diskSpeed={diskSpeed} />
      <svg width={size} height={size} aria-hidden="true">
        {share ? (
          <>
            <Arc size={size} width={width} from={0} to={model - gap} color="var(--hg-accent)" />
            <Arc size={size} width={width} from={model} to={model + apps - gap} color="var(--hg-dim)" />
            <Arc size={size} width={width} from={model + apps} to={1 - gap} color="var(--hg-rule)" />
          </>
        ) : (
          <Arc size={size} width={width} from={0} to={1} color="var(--hg-rule)" />
        )}
      </svg>
    </div>
  );
}

export interface LoadingHoleProps {
  /** 0...1 */
  progress: number;
  kelvin: number;
  dot?: V3;
  size: number;
  touch?: BlackHoleProps["touch"];
}

const LOADING_RING = 3;
/** Below this an orbit cannot be read, and a ring around the hole says the same. */
const SMALL = 110;

/** The black hole while a model loads. The small body goes round it once, and its way stays lit. */
export function LoadingHole({ progress, kelvin, dot, size, touch = "none" }: LoadingHoleProps) {
  const done = Math.min(Math.max(progress, 0), 1);
  const look = { state: "loading" as const, kelvin, dot, touch };
  let hole: ReactNode;
  if (size >= SMALL) hole = <BlackHole {...look} size={size} framing="open" companion={Companion.loading(done)} light={0.8} />;
  else {
    const reach = size / 2 - LOADING_RING;
    hole = (
      <>
        <span className="pc-memory-dim">
          <BlackHole {...look} size={size - 14} framing="ring" />
        </span>
        <svg width={size} height={size} aria-hidden="true">
          <Arc size={size} width={LOADING_RING} radius={reach} from={0} to={1} color="var(--hg-rule)" />
          <Arc size={size} width={LOADING_RING} radius={reach} from={0} to={done} color="var(--hg-accent)" />
          <circle className="is-body" cx={size / 2 + reach * Math.cos(2 * Math.PI * done)} cy={size / 2 + reach * Math.sin(2 * Math.PI * done)} r={4.5} />
        </svg>
      </>
    );
  }
  return (
    <div className="pc-memory" style={{ width: size, height: size }} role="progressbar" aria-label="Loading" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(done * 100)}>
      {hole}
    </div>
  );
}

/** Stands in for the black hole while this PC is out of reach. */
export function QuietHole({ size }: { size: number }) {
  const dash = (size * 0.93 * Math.PI) / 20;
  return (
    <svg className="pc-quiet-hole" width={size} height={size} role="img" aria-label="No connection">
      <circle cx={size / 2} cy={size / 2} r={size * 0.465} strokeWidth={size * 0.03} strokeDasharray={`${dash * 0.41} ${dash * 0.59}`} />
      <circle className="is-core" cx={size / 2} cy={size / 2} r={size * 0.155 - 0.75} strokeWidth={1.5} />
    </svg>
  );
}
