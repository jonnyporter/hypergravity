import { useEffect, useRef, useState } from "react";
import { api, ApiError, pickFolder } from "../../api/client";
import { count, samePath } from "../../model/words";
import { useApp, wordsOf } from "../../state/app";
import type { ModelSettings } from "../../types/hypergravity";
import { confirmed } from "../SureModal";
import { ChoiceRow, ProblemLine, Quiet, Segments, SwitchRow } from "../mac";
import { changeSettings, isRouteMissing, useEvery, useSettings } from "./helper";
import { Heading, Note, Said } from "./parts";
import { lengthLabel } from "../composer/lengths";
import { WebAccessSwitch } from "../pc/tools/WebAccessSwitch";
import { tools, useTools, useToolsPage } from "../pc/tools/store";

interface Folder {
  path: string;
  name: string;
  /** "added" by the person, "own", or of another "app". */
  kind: string;
  state: string;
  line?: string | null;
  models: number;
}

type Settings = ModelSettings & { folder_for_new?: string };
/** Where on the page something went wrong. */
type Place = "folders" | "folder" | "idle_minutes" | "keep_read_gb" | "default_context_length" | "use_helper_models" | "run_with";

const IDLE = [5, 15, 30, 60];
const KEEP = [0, 4, 8, 16, 32];
const MOST_KEPT = 500;

/** What an older version set holds its place among the choices, so that one is always marked. */
function DefaultContext({ value, onChange }: { value: number; onChange: (tokens: number) => void }) {
  const sizes = [1, 2, 4, 8, 16, 32, 48, 64, 96, 128, 192, 256, 384, 512, 768, 1024];
  const choices = Array.from(new Set([0, value, ...sizes.map((k) => k * 1024)])).sort((a, b) => a - b);
  return (
    <div className="set-context">
      <label>
        Default context window
        <select value={value} onChange={(event) => onChange(Number(event.currentTarget.value))}>
          {choices.map((tokens) => <option value={tokens} key={tokens}>{tokens ? lengthLabel(tokens) : "Automatic"}</option>)}
        </select>
      </label>
      <Note>Automatic uses the model’s limit and available memory. A fixed size may be reduced to fit. Changes apply on the next load.</Note>
    </div>
  );
}

function WebSettings() {
  useToolsPage();
  const ready = useTools((state) => state.isSupported && state.snapshot !== null);
  const problem = useTools((state) => state.problem);
  return (
    <>
      {ready && <WebAccessSwitch />}
      {problem && <ProblemLine text={problem} onClose={() => tools.set({ problem: null })} />}
    </>
  );
}

function idleChoices(minutes: number) {
  const all = minutes > 0 && !IDLE.includes(minutes) ? [...IDLE, minutes].sort((a, b) => a - b) : IDLE;
  return [...all.map((value) => ({ value, title: `${value} min` })), { value: 0, title: "Never" }];
}

/** Reads "16", "16 GB", "0" or "off". */
function readGigabytes(text: string): number | null {
  const plain = text.trim().toLowerCase();
  if (plain === "off" || plain === "none") return 0;
  const digits = plain.replace(/gb$/, "").trim();
  return /^\d+$/.test(digits) ? Math.min(Number(digits), MOST_KEPT) : null;
}

function KeepReadField({ value, onSave }: { value: number; onSave: (gigabytes: number) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const isLeft = useRef(false);
  const save = (text: string) => {
    const next = readGigabytes(text);
    setDraft(null);
    if (next !== null && next !== value) onSave(next);
  };
  return (
    <span className="set-gigabytes">
      <input
        type="text"
        inputMode="numeric"
        autoComplete="off"
        aria-label="Disk space in gigabytes"
        placeholder={String(value)}
        value={draft ?? String(value)}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={(event) => {
          if (!isLeft.current) save(event.target.value);
          isLeft.current = false;
        }}
        onKeyDown={(event) => {
          if (event.key !== "Enter" && event.key !== "Escape") return;
          event.stopPropagation();
          if (event.key === "Enter") save(event.currentTarget.value);
          else setDraft(null);
          isLeft.current = true;
          event.currentTarget.blur();
        }}
      />
      GB
    </span>
  );
}

function LmStudioAddress({ isFirst = false }: { isFirst?: boolean }) {
  const { settings, problem } = useSettings();
  const saved = settings?.lm_studio_url ?? "";
  const [draft, setDraft] = useState<string | null>(null);
  const [wasSent, setWasSent] = useState(false);
  const [hasProblem, setHasProblem] = useState(true);
  if (!settings) return <Said>Loading settings</Said>;
  const text = (draft ?? saved).trim();
  const save = async () => {
    if (!text || text === saved) return setDraft(null);
    setWasSent(true);
    setHasProblem(true);
    await changeSettings({ lm_studio_url: text });
    setDraft(null);
  };
  return (
    <>
      <Heading isFirst={isFirst}>LM Studio address</Heading>
      <div className="set-ruled">
        <Note>LM Studio can also run on another computer on your network.</Note>
        <form
          className="set-address"
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          <input type="text" autoComplete="off" spellCheck={false} aria-label="LM Studio address" value={draft ?? saved} onChange={(event) => setDraft(event.target.value)} onBlur={() => void save()} />
          <Quiet row tone="accent" type="submit" disabled={!text || text === saved}>Save</Quiet>
        </form>
      </div>
      {wasSent && hasProblem && problem && (
        <div className="set-below">
          <ProblemLine text={problem} onClose={() => setHasProblem(false)} />
        </div>
      )}
    </>
  );
}

/** Where models are kept, how long they stay in memory, and what runs them. */
export function ModelsSettingsTab() {
  const isConnected = useApp((state) => state.isConnected);
  const [folders, setFolders] = useState<Folder[] | null>(null);
  const [isLooking, setIsLooking] = useState(false);
  const [settings, setSettings] = useState<Settings | null>(null);
  /** Without an engine of its own this says why the page holds so little. */
  const [whyLittle, setWhyLittle] = useState<string | null>(null);
  const [loadProblem, setLoadProblem] = useState<string | null>(null);
  const [problem, setProblem] = useState<{ at: Place; text: string } | null>(null);
  const [busyPath, setBusyPath] = useState<string | null>(null);

  const loadFolders = async () => {
    try {
      const answer = (await api.getModels()) as unknown as { places?: Folder[]; looking?: boolean };
      setFolders(answer.places ?? []);
      setIsLooking(answer.looking === true);
    } catch {
      // The settings say what is wrong.
    }
  };
  useEffect(() => {
    if (!isConnected) return;
    void loadFolders();
    void api.getModelSettings().then(
      (answer) => (setSettings(answer), setWhyLittle(null), setLoadProblem(null)),
      (error) => {
        if (error instanceof ApiError && error.status === 409) setWhyLittle(wordsOf(error));
        else if (isRouteMissing(error)) setWhyLittle("");
        else setLoadProblem(wordsOf(error));
      }
    );
  }, [isConnected]);
  useEvery(isConnected && whyLittle === null ? (isLooking ? 1000 : 8000) : null, loadFolders);

  const attempt = async (at: Place, work: () => Promise<void>) => {
    setProblem(null);
    try {
      await work();
    } catch (error) {
      setProblem({ at, text: wordsOf(error) });
    }
  };
  const change = (at: Exclude<Place, "folders">, patch: ModelSettings) =>
    attempt(at, async () => {
      const before = settings;
      setSettings((now) => now && { ...now, ...patch });
      try {
        setSettings(await api.updateModelSettings(patch));
        if (at === "folder") await loadFolders();
      } catch (error) {
        setSettings(before);
        throw error;
      }
    });
  const addFolder = () =>
    attempt("folders", async () => {
      const path = await pickFolder();
      if (!path) return;
      await api.addModelPlace(path);
      await loadFolders();
    });
  const forget = (path: string) =>
    attempt("folders", async () => {
      setBusyPath(path);
      try {
        const check = { method: "DELETE", path: "/api/models/places", body: { path } } as const;
        await confirmed({ title: "Forget this folder?", confirmLabel: "Remove folder", check }, (code) => api.removeModelPlace(path, code));
        await loadFolders();
      } finally {
        setBusyPath(null);
      }
    });
  const problemAt = (at: Place) =>
    problem?.at === at && (
      <div className="set-below">
        <ProblemLine text={problem.text} onClose={() => setProblem(null)} />
      </div>
    );

  if (!isConnected) return <Said>Not connected</Said>;
  if (whyLittle !== null)
    return (
      <>
        {whyLittle && <Note style={{ paddingBottom: 16 }}>{whyLittle}</Note>}
        <LmStudioAddress isFirst />
      </>
    );
  if (!settings && !folders) return loadProblem ? <Note tone="bad">{loadProblem}</Note> : <Said>Loading settings</Said>;

  const chosen = settings?.folder?.trim() ?? "";
  const target = settings?.folder_for_new?.trim() || chosen;
  const canForget = (folder: Folder) => folder.kind === "added" && !(chosen && samePath(chosen) === samePath(folder.path));
  const hasLmStudio = settings?.run_with === "lmstudio" || (folders ?? []).some((folder) => folder.kind === "app" && folder.name === "LM Studio");
  const keeps = settings?.keep_read_gb ?? 0;

  return (
    <>
      {loadProblem && <div style={{ paddingBottom: 16 }}><ProblemLine text={loadProblem} onClose={() => setLoadProblem(null)} /></div>}
      {settings?.default_context_length != null && (
        <>
          <DefaultContext
            value={settings.default_context_length}
            onChange={(default_context_length) => void change("default_context_length", { default_context_length })}
          />
          {problemAt("default_context_length")}
        </>
      )}
      <WebSettings />
      <Heading>Folders</Heading>
      {!folders?.length && <div className="set-ruled is-empty">{isLooking || !folders ? "Looking for models" : "No model folders found yet."}</div>}
      {folders?.map((folder) => (
        <div key={folder.path} className="set-folder">
          <div>
            <p>
              <strong>{folder.name || folder.path.split(/[\\/]/).filter(Boolean).at(-1)}</strong>
              {(folder.state === "there" || folder.models > 0) && <small>{folder.models === 0 ? "No models" : count(folder.models, "model")}</small>}
            </p>
            <code>{folder.path}</code>
            {folder.state !== "there" && <Note style={{ paddingTop: 2 }}>{folder.line || (folder.state === "no_access" ? "Windows doesn’t allow access to this folder." : "Drive disconnected")}</Note>}
          </div>
          {canForget(folder) && <Quiet row tone="accent" disabled={busyPath === folder.path} aria-label={`Forget, ${folder.name}`} onClick={() => void forget(folder.path)}>Forget</Quiet>}
        </div>
      ))}
      <div className="set-ruled" style={{ paddingTop: 6 }}>
        <Quiet row tone="accent" onClick={() => void addFolder()}>Add folder</Quiet>
      </div>
      {folders?.some(canForget) && <Note style={{ paddingTop: 4 }}>Forgetting a folder stops Hypergravity from looking there. Its files stay on disk.</Note>}
      {problemAt("folders")}

      {settings && (
        <>
          <Heading>Download folder</Heading>
          <div className="set-folder is-target">
            <code>{target}</code>
            {chosen && <Quiet row tone="accent" onClick={() => void change("folder", { folder: "" })}>Use default</Quiet>}
            <Quiet
              row
              tone="accent"
              onClick={() => void attempt("folder", async () => {
                const path = await pickFolder();
                if (path && path !== chosen) await change("folder", { folder: path });
              })}
            >
              Change
            </Quiet>
          </div>
          {problemAt("folder")}

          <Heading>Unload unused models after</Heading>
          <div className="set-ruled">
            <Note>Frees memory for other apps when no session is using the model.</Note>
            <Segments height={44} label="Unload unused models after" options={idleChoices(settings.idle_minutes ?? 0)} value={settings.idle_minutes ?? 0} onChange={(idle_minutes) => void change("idle_minutes", { idle_minutes })} />
          </div>
          {problemAt("idle_minutes")}

          <Heading trailing={<KeepReadField value={keeps} onSave={(keep_read_gb) => void change("keep_read_gb", { keep_read_gb })} />}>Disk space for what models have read</Heading>
          <div className="set-ruled">
            <Note>Lets a long conversation continue right away after a pause instead of being read again.</Note>
            <Segments
              height={44}
              label="Disk space for what models have read"
              options={KEEP.map((value) => ({ value, title: value === 0 ? "Off" : `${value} GB` }))}
              value={keeps}
              onChange={(keep_read_gb) => void change("keep_read_gb", { keep_read_gb })}
            />
          </div>
          {problemAt("keep_read_gb")}

          <Heading>Helper model</Heading>
          <SwitchRow
            title="Use helper models"
            note="Download and run small helper models alongside compatible models for faster replies. Answers stay the same."
            isOn={settings.use_helper_models === true}
            onChange={(use_helper_models) => void change("use_helper_models", { use_helper_models })}
          />
          {problemAt("use_helper_models")}

          <Heading>Run models with</Heading>
          <div role="radiogroup" aria-label="Run models with">
            <ChoiceRow
              title="Perigee"
              note="Runs models directly in Hypergravity without another app."
              isOn={settings.run_with !== "lmstudio"}
              onChoose={() => settings.run_with === "lmstudio" && void change("run_with", { run_with: "own" })}
            />
            {hasLmStudio && (
              <ChoiceRow
                title="LM Studio"
                note="Uses LM Studio to run models from its folder."
                isOn={settings.run_with === "lmstudio"}
                onChoose={() => settings.run_with !== "lmstudio" && void change("run_with", { run_with: "lmstudio" })}
              />
            )}
          </div>
          {problemAt("run_with")}
          {hasLmStudio && <LmStudioAddress />}
        </>
      )}
    </>
  );
}
