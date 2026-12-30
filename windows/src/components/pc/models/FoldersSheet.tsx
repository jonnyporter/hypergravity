import { useEffect, useState } from "react";
import { api, pickFolder } from "../../../api/client";
import { count, nameOf, samePath } from "../../../model/words";
import { app, wordsOf } from "../../../state/app";
import { Pill, ProblemLine, Quiet, Sheet } from "../../mac";
import { confirmed } from "../../SureModal";
import { readModelSettings, useModels } from "./store";
import { placeProblem } from "./words";

const readAgain = async (): Promise<void> => app.set({ models: await api.getModels(true) });

/** Where the helper looks for models. A folder that somebody added can go again. */
export function FoldersSheet({ onClose }: { onClose: () => void }) {
  const { places, settings, isLooking, hasLoaded } = useModels();
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const chosen = settings?.folder;
  const canForget = ({ path, kind }: (typeof places)[number]) => kind === "added" && settings !== null && !(chosen && samePath(chosen) === samePath(path));

  useEffect(() => {
    if (!settings) void readModelSettings();
  }, []);
  // A drive may be back, or a folder may be open by now.
  const isWaiting = places.some((place) => place.state !== "there");
  useEffect(() => {
    if (!isWaiting) return;
    const look = () => void readAgain().catch(() => undefined);
    window.addEventListener("focus", look);
    return () => window.removeEventListener("focus", look);
  }, [isWaiting]);

  const attempt = async (work: () => Promise<unknown>) => {
    setProblem(null);
    try {
      await work();
    } catch (error) {
      setProblem(wordsOf(error) || null);
    }
  };
  const add = () =>
    attempt(async () => {
      const path = await pickFolder();
      if (!path) return;
      await api.addModelPlace(path);
      await readAgain();
    });
  const forget = (path: string) =>
    attempt(async () => {
      setBusy(path);
      try {
        const check = { method: "DELETE", path: "/api/models/places", body: { path } } as const;
        await confirmed({ title: "Forget this folder?", confirmLabel: "Remove folder", check }, (code) => api.removeModelPlace(path, code));
        await readAgain();
      } finally {
        setBusy(null);
      }
    });

  return (
    <Sheet open onClose={onClose} width={500} padding={26} label="Model folders">
      <div className="pc-folders">
        <h2 className="mac-title">Model folders</h2>
        <div className="pc-folders-list">
          {!places.length && <p>{isLooking || !hasLoaded ? "Looking for models" : "No model folders found yet."}</p>}
          {places.map((place) => {
            const name = place.name.trim() || nameOf(place.path);
            const why = placeProblem(place);
            return (
              <div key={place.path}>
                <div>
                  <span>
                    <strong>{name}</strong>
                    {(place.state === "there" || place.models > 0) && <small>{place.models ? count(place.models, "model") : "No models"}</small>}
                  </span>
                  <code>{place.path}</code>
                  {why && <small>{why}</small>}
                </div>
                {canForget(place) && (
                  <Quiet row tone="accent" disabled={busy === place.path} aria-label={`Forget ${name}`} onClick={() => void forget(place.path)}>Forget</Quiet>
                )}
              </div>
            );
          })}
          {places.some(canForget) && <p className="is-note">Forgetting a folder stops Hypergravity from looking there. Its files stay on disk.</p>}
        </div>
        {problem && (
          <div className="pc-below">
            <ProblemLine text={problem} onClose={() => setProblem(null)} />
          </div>
        )}
        <footer>
          <Pill onClick={onClose}>Done</Pill>
          <Pill filled onClick={() => void add()}>Add folder</Pill>
        </footer>
      </div>
    </Sheet>
  );
}
