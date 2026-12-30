import { useEffect, useMemo, useState } from "react";
import { useApp } from "../../state/app";
import { gigabytes } from "../composer/lengths";
import { Pill } from "../mac";
import { computeMemoryShare, isMostlyOnDisk, type MemoryShare } from "../MemoryRing";
import { HoleOfThisPc } from "../ThisPcSummary";
import { cancelLoading, run, store, useLoading } from "./models/store";
import { memoryNote, nowLine, percent } from "./models/words";
import type { Hardware, Status } from "./models/wire";

const BACKENDS: Record<string, string> = { cuda: "CUDA", rocm: "ROCm", vulkan: "Vulkan", directml: "DirectML", metal: "Metal" };
const bare = (amount: number) => gigabytes(amount).replace(/ GB$/, "");

function hardwareLine(hardware: Hardware | null | undefined): string {
  if (!hardware) return "";
  const { gpu_name, gpu_backend, gpu_memory_total_gb: total, gpu_memory_available_gb: free } = hardware;
  const backend = BACKENDS[gpu_backend?.trim().toLowerCase() ?? ""];
  const hasOwnMemory = !hardware.memory_unified && (total ?? 0) >= 2;
  return [
    gpu_name && (backend ? `${gpu_name} (${backend})` : gpu_name),
    hasOwnMemory && (free == null ? `${gigabytes(total!)} VRAM` : `${bare(free)} of ${gigabytes(total!)} VRAM free`),
    [hardware.cpu, hardware.os_name].filter(Boolean).join(", "),
  ]
    .filter(Boolean)
    .join(" · ");
}

/** What is unusual about the memory, or nothing. */
function memoryLine(status: Status | null, share: MemoryShare): string | null {
  const { model, modelOnDisk = 0 } = share;
  if (isMostlyOnDisk(share)) return `The model is loaded, but the system moved ${bare(modelOnDisk)} of its ${gigabytes(model + modelOnDisk)} to disk while unused. The first reply takes longer.`;
  const swap = status?.swap_used_gb ?? 0;
  return swap >= 1 ? `Low memory. The system moved ${gigabytes(swap)} to disk.` : null;
}

function NowLine({ status }: { status: Status | null }) {
  const [at, setAt] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setAt(new Date()), 30_000);
    return () => window.clearInterval(timer);
  }, []);
  const line = nowLine(status?.model, status?.last_model, at);
  return (
    line && (
      <p className="pc-now">
        {line.name && <strong>{line.name}. </strong>}
        {line.detail}
      </p>
    )
  );
}

/** The black hole of this PC with its ring of memory, and below it how the memory is used and what the model does. */
export function Hero() {
  const status = useApp((state) => state.status) as Status | null;
  const catalog = useApp((state) => state.models);
  const loading = useLoading();
  const isCancelling = store.use((state) => state.isCancelling);
  const loaded = status?.model?.state === "loaded" ? status.model : null;
  const busy = store.use((state) => loaded != null && state.busy.has(loaded.model_id));
  const share = useMemo(() => computeMemoryShare(status as Parameters<typeof computeMemoryShare>[0], catalog?.models ?? []), [catalog, status]);
  const hardware = hardwareLine(status?.hardware);
  const memory = share && memoryLine(status, share);
  return (
    <section className="pc-hero" aria-label="This computer">
      <HoleOfThisPc size={250} interactive />
      {loading ? (
        <div className="pc-loading">
          <h2 className="mac-title">Loading {loading.name}</h2>
          <p>{loading.progress > 0 ? `${percent(loading.progress)}%` : "Preparing"}</p>
          <Pill disabled={isCancelling} onClick={() => void cancelLoading()}>Cancel</Pill>
        </div>
      ) : (
        <>
          {share && (
            <div className="pc-memory-words">
              <dl aria-hidden="true">
                <div className="is-model" title={memoryNote(status?.model) ?? undefined}>
                  <dt>Model</dt>
                  <dd>{share.isModelKnown ? gigabytes(share.model) : "?"}</dd>
                </div>
                <div className="is-apps">
                  <dt>Apps</dt>
                  <dd>{gigabytes(share.apps)}</dd>
                </div>
                <div>
                  <dt>Free</dt>
                  <dd>{gigabytes(share.free)}</dd>
                </div>
              </dl>
              {hardware && <p className="is-hardware">{hardware}</p>}
              {memory && <p>{memory}</p>}
            </div>
          )}
          <NowLine status={status} />
          {loaded && (
            <Pill disabled={busy || !!loaded.doing} onClick={() => void run({ do: "unload", id: loaded.model_id })}>Unload</Pill>
          )}
        </>
      )}
    </section>
  );
}
