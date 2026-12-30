import { useEffect, useRef, useState } from "react";
import { useApp } from "../../../state/app";
import { HGIconButton } from "../../Icons";
import { Field, MacLabel, Pill, ProblemLine, Quiet, Sheet, SwitchRow } from "../../mac";
import type { Agent } from "../../settings/wire";
import { flip, saveSettings, store, useWorkers, type SettingsPatch } from "./store";
import { LOCAL, type Guards, type WorkerSettings } from "./wire";
import { guardsLine, workerName } from "./words";

/** What happens by itself when a limit is reached or low. */
export function Switches() {
  const { workers, isSaving, settingsProblem } = useWorkers();
  const isConnected = useApp((state) => state.isConnected);
  if (!workers) return null;
  const { hand_over_auto, suggest_local_when_low } = workers.settings;
  const isOff = isSaving || !isConnected;
  return (
    <section>
      <div className="pc-list">
        <SwitchRow title="Hand over automatically when a limit is reached" isOn={hand_over_auto} disabled={isOff} onChange={(isOn) => void flip({ hand_over_auto: isOn })} />
        <SwitchRow title="Suggest a model on this computer when a limit is low" isOn={suggest_local_when_low} disabled={isOff} onChange={(isOn) => void flip({ suggest_local_when_low: isOn })} />
      </div>
      {settingsProblem && (
        <div className="pc-below">
          <ProblemLine text={settingsProblem} onClose={() => store.set({ settingsProblem: null })} />
        </div>
      )}
    </section>
  );
}

export function GuardsSection() {
  const { workers } = useWorkers();
  const isConnected = useApp((state) => state.isConnected);
  const [isOpen, setIsOpen] = useState(false);
  if (!workers) return null;
  return (
    <section>
      <header className="pc-head">
        <MacLabel>Stop guards</MacLabel>
        <HGIconButton icon="settings" label="Settings" size={16} disabled={!isConnected} onClick={() => setIsOpen(true)} />
      </header>
      <p className="pc-said is-note">{guardsLine(workers.settings.guards)}</p>
      {isOpen && <GuardsSheet settings={workers.settings} known={[...workers.agents.map((agent) => agent.id), LOCAL]} onClose={() => setIsOpen(false)} />}
    </section>
  );
}

const FIELDS: Array<{ key: keyof Guards; label: string; from: number; to: number; error: string; isWhole: boolean }> = [
  { key: "same_error_limit", label: "Same error count before telling the model (2 to 20)", from: 2, to: 20, error: "Enter 2 to 20.", isWhole: true },
  { key: "emptied_min_lines", label: "Emptied file, minimum lines (20 to 5,000)", from: 20, to: 5000, error: "Enter 20 to 5,000.", isWhole: true },
  { key: "emptied_min_bytes", label: "Emptied file, minimum bytes (512 to 1,048,576)", from: 512, to: 1_048_576, error: "Enter 512 to 1,048,576.", isWhole: true },
  { key: "min_free_disk_gb", label: "Minimum free disk space, GB (0.5 to 50)", from: 0.5, to: 50, error: "Enter 0.5 to 50.", isWhole: false },
];

const isGood = (field: (typeof FIELDS)[number], text: string): boolean => {
  if (!(field.isWhole ? /^\d+$/ : /^(\d+\.?\d*|\.\d+)$/).test(text.trim())) return false;
  const value = Number(text);
  return value >= field.from && value <= field.to;
};

const isSame = (one: unknown, two: unknown) => JSON.stringify(one) === JSON.stringify(two);
const unique = (ids: string[]) => [...new Set(ids.map((id) => id.trim()).filter(Boolean))];

/** When a guard steps in, and who takes over from whom. */
function GuardsSheet({ settings, known, onClose }: { settings: WorkerSettings; known: string[]; onClose: () => void }) {
  const agents = useApp((state) => state.agents) as unknown as Agent[];
  const [texts, setTexts] = useState(() => Object.fromEntries(FIELDS.map(({ key }) => [key, String(settings.guards[key])])) as Record<keyof Guards, string>);
  const [order, setOrder] = useState(() => unique(settings.fallback_order));
  /** Those that somebody took out stand last. */
  const [taken, setTaken] = useState<string[]>([]);
  const [problem, setProblem] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const first = useRef<HTMLInputElement>(null);
  // The dialog would give the focus to the list that scrolls.
  useEffect(() => first.current?.focus(), []);
  const others = unique([...known.filter((id) => !taken.includes(id)), ...taken]).filter((id) => !order.includes(id));

  const isValid = FIELDS.every((field) => isGood(field, texts[field.key]));
  const guards = Object.fromEntries(FIELDS.map(({ key }) => [key, Number(texts[key])])) as unknown as Guards;
  const patch: SettingsPatch = {
    ...(FIELDS.some(({ key }) => guards[key] !== settings.guards[key]) ? { guards } : {}),
    ...(isSame(order, settings.fallback_order) ? {} : { fallback_order: order }),
  };
  const canSave = !isSaving && isValid && Object.keys(patch).length > 0;

  const move = (index: number, by: number) =>
    setOrder((now) => {
      const next = now.filter((_, at) => at !== index);
      next.splice(index + by, 0, now[index]);
      return next;
    });
  const save = async () => {
    setIsSaving(true);
    setProblem(null);
    const why = await saveSettings(patch);
    setIsSaving(false);
    if (why === null) onClose();
    else setProblem(why || null);
  };

  return (
    <Sheet open onClose={onClose} width={480} padding={26} label="Stop guards">
      <form
        className="pc-guards"
        onSubmit={(event) => {
          event.preventDefault();
          if (canSave) void save();
        }}
      >
        <h2 className="mac-title">Stop guards</h2>
        <div className="pc-guards-scroll">
          {FIELDS.map((field, index) => {
            const isBad = !isGood(field, texts[field.key]);
            return (
              <label key={field.key}>
                {field.label}
                <Field mono inputRef={index === 0 ? first : undefined} inputMode="decimal" aria-invalid={isBad} value={texts[field.key]} onChange={(event) => setTexts((now) => ({ ...now, [field.key]: event.target.value }))} />
                {isBad && <span role="alert">{field.error}</span>}
              </label>
            );
          })}
          {order.length + others.length > 0 && (
            <>
              <MacLabel style={{ paddingTop: 8 }}>Handover order</MacLabel>
              {order.length > 0 && (
                <ol>
                  {order.map((id, index) => (
                    <li key={id}>
                      <span>{workerName(id, agents)}</span>
                      <HGIconButton icon="up" label="Up" size={16} disabled={index === 0} onClick={() => move(index, -1)} />
                      <HGIconButton icon="down" label="Down" size={16} disabled={index === order.length - 1} onClick={() => move(index, 1)} />
                      <HGIconButton icon="close" label="Remove" size={16} onClick={() => (setOrder(order.filter((one) => one !== id)), setTaken([...taken.filter((one) => one !== id), id]))} />
                    </li>
                  ))}
                </ol>
              )}
              {others.length > 0 && (
                <>
                  <p>Not in handover order</p>
                  <ul>
                    {others.map((id) => (
                      <li key={id} className="is-out">
                        <span>{workerName(id, agents)}</span>
                        <Quiet tone="accent" aria-label={`Add ${workerName(id, agents)}`} onClick={() => setOrder([...order, id])}>Add</Quiet>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </>
          )}
        </div>
        {problem && (
          <div className="pc-below">
            <ProblemLine text={problem} onClose={() => setProblem(null)} />
          </div>
        )}
        <footer>
          <Pill onClick={onClose}>Cancel</Pill>
          <Pill filled type="submit" disabled={!canSave}>{isSaving ? "Saving" : "Save"}</Pill>
        </footer>
      </form>
    </Sheet>
  );
}
