import { useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { sendEvent } from "../../api/native";
import { app, useApp, wordsOf } from "../../state/app";
import { bindings, COMMAND_GROUPS, defaultBinding, isChanged, loadKeymap, parseKeys, pressedKeys, showKeys, useKeymap, type AppCommand, type KeyBinding, type KeyContext } from "../../state/keymap";
import { usePreferences } from "../../state/preferences";
import { askSure } from "../../state/window";
import { ChoiceMark, MacLabel, MenuButton, Pill, ProblemLine, Quiet, RowText } from "../mac";
import { clashWords, COMMAND_WORDS, CONTEXT_WORDS, noteOf } from "./commandWords";
import { saveText } from "./helper";
import { Said } from "./parts";

const SAVE_FAILED = "Couldn’t save keybindings.json. Your previous shortcuts are still in use.";
const IMPORT_FAILED = "Couldn’t import that file. Your current shortcuts are unchanged.";

const hasSameKeys = (one: KeyBinding, other: KeyBinding) =>
  one.key === other.key && one.modifiers.length === other.modifiers.length && one.modifiers.every((each) => other.modifiers.includes(each));
const isSame = (one: KeyBinding, other: KeyBinding) => hasSameKeys(one, other) && one.when === other.when;
const overlaps = (one: KeyContext, other: KeyContext) => one === other || one === "everywhere" || other === "everywhere";
const bindingOf = (command: AppCommand) => bindings().find((one) => one.command === command)!;
const overrides = () => bindings().filter((one) => isChanged(one.command));

/** Every command that hears the same keys. A key alone is only for some places, which the helper checks. */
function clashesOf(binding: KeyBinding): KeyBinding[] {
  if (!binding.key || (!binding.modifiers.length && binding.when === "everywhere")) return [];
  return bindings().filter((one) => one.command !== binding.command && hasSameKeys(one, binding) && overlaps(one.when, binding.when));
}

async function save(changed: unknown): Promise<void> {
  await api.updateKeys({ version: 1, bindings: changed });
  await loadKeymap();
  void sendEvent("hg-keymap-changed");
}

/** The helper names the keys of a Mac in two of its sentences. */
function saidBy(error: unknown): string {
  const text = wordsOf(error);
  if (!app.get().isConnected || text.startsWith("[")) return SAVE_FAILED;
  return text.replace("belongs to macOS", "is reserved").replace("Command, Option, or Control", "Ctrl or Alt");
}

export function KeyboardTab() {
  const all = useKeymap();
  const isConnected = useApp((state) => state.isConnected);
  const { slingshotEnabled, slingshotShortcut, quickQuestionEnabled, quickQuestionShortcut } = usePreferences();
  const [filter, setFilter] = useState("");
  const [editing, setEditing] = useState<AppCommand | null>(null);
  const [path, setPath] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const file = useRef<HTMLInputElement>(null);

  useEffect(() => {
    void api.getKeys().then(
      ({ path, error }) => {
        setPath(String(path ?? ""));
        if (error) setProblem(String(error));
      },
      () => undefined
    );
  }, [isConnected]);

  const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
  const isFound = (...texts: (string | undefined)[]) => {
    const text = texts.join(" ").toLowerCase();
    return words.every((word) => text.includes(word));
  };
  const groups = COMMAND_GROUPS.map(({ title, commands }) => ({
    title,
    found: (commands as readonly AppCommand[])
      .map((command) => all.find((one) => one.command === command)!)
      .filter((one) => isFound(...COMMAND_WORDS[one.command], one.command, showKeys(one) || "Not set", CONTEXT_WORDS[one.when])),
  })).filter(({ found }) => found.length > 0);
  const fixed = [
    ["Open sessions 1 to 9", "Ctrl+1 to Ctrl+9"],
    ["Undo last list change", "Ctrl+Z"],
    ["New line", "Shift+Enter"],
    ["Close panel", "Esc"],
    ["Changes · Find", "Ctrl+F"],
    ["Changes · Mark reviewed", "F"],
    ["Next change", "J / ]"],
    ["Previous change", "K / ["],
    ...(slingshotEnabled ? [["Slingshot", showKeys(parseKeys(slingshotShortcut))]] : []),
    ...(quickQuestionEnabled ? [["Quick question", showKeys(parseKeys(quickQuestionShortcut))]] : []),
  ].filter((row) => isFound(...row));

  const exportKeys = async () => {
    try {
      if (await saveText("keybindings.json", `${JSON.stringify({ version: 1, bindings: overrides() }, null, 2)}\n`)) setProblem(null);
    } catch {
      setProblem(SAVE_FAILED);
    }
  };
  const importKeys = async (chosen: File) => {
    try {
      const { version, bindings: changed } = JSON.parse(await chosen.text()) as { version: unknown; bindings: unknown };
      if (version !== 1 || !Array.isArray(changed)) throw new SyntaxError();
      await save(changed);
      setEditing(null);
      setProblem(null);
    } catch (error) {
      setProblem(error instanceof SyntaxError || error instanceof TypeError ? IMPORT_FAILED : saidBy(error));
    }
  };
  const resetAll = () =>
    askSure({
      title: "Reset all shortcuts to defaults?",
      body: "Clears custom bindings in keybindings.json. You can export a copy first.",
      confirmLabel: "Reset",
      destructive: true,
      onConfirm: async () => {
        setEditing(null);
        setProblem(null);
        try {
          await save([]);
        } catch {
          setProblem(SAVE_FAILED);
        }
      },
    });

  return (
    <>
      <div className="set-keys-head">
        <input className="set-field" type="text" autoComplete="off" spellCheck={false} placeholder="Filter commands" aria-label="Filter commands" value={filter} onChange={(event) => setFilter(event.target.value)} />
        <MenuButton
          label="More"
          entries={[
            { title: "Export", icon: "share", onChoose: () => void exportKeys() },
            { title: "Import", icon: "download", onChoose: () => file.current?.click() },
            "line",
            { title: "Reset all shortcuts", icon: "undo", disabled: overrides().length === 0, onChoose: resetAll },
          ]}
        />
        <input
          ref={file}
          type="file"
          accept=".json,application/json"
          hidden
          onChange={({ currentTarget }) => {
            const chosen = currentTarget.files?.[0];
            currentTarget.value = "";
            if (chosen) void importKeys(chosen);
          }}
        />
      </div>
      {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
      {groups.length === 0 && fixed.length === 0 && <Said>No matching commands</Said>}
      <div className="set-keys">
        {groups.map(({ title, found }) => (
          <section key={title}>
            <MacLabel style={{ paddingBottom: 6 }}>{title}</MacLabel>
            {found.map((binding) => (
              <CommandRow
                key={binding.command}
                binding={binding}
                isEditing={editing === binding.command}
                onEdit={(isOpen) => {
                  setEditing(isOpen ? binding.command : null);
                  if (isOpen) setProblem(null);
                }}
                onProblem={setProblem}
              />
            ))}
          </section>
        ))}
        {fixed.length > 0 && (
          <section>
            <MacLabel style={{ paddingBottom: 6 }}>Fixed</MacLabel>
            {fixed.map(([title, keys]) => (
              <p key={title} className="set-key-fixed">
                <span>{title}</span>
                <kbd>{keys}</kbd>
              </p>
            ))}
          </section>
        )}
      </div>
      {path && <p className="set-key-file" title={path}>File: {path}</p>}
    </>
  );
}

interface CommandRowProps {
  binding: KeyBinding;
  isEditing: boolean;
  onEdit: (isOpen: boolean) => void;
  onProblem: (problem: string) => void;
}

function CommandRow({ binding, isEditing, onEdit, onProblem }: CommandRowProps) {
  const { command } = binding;
  const [title] = COMMAND_WORDS[command];
  const isCustom = !isSame(binding, defaultBinding(command));
  const [when, setWhen] = useState<KeyContext>(binding.when);
  const [clash, setClash] = useState<{ wanted: KeyBinding; others: KeyBinding[] } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isListening, setIsListening] = useState(false);

  const edit = (isOpen: boolean) => {
    setWhen(bindingOf(command).when);
    setClash(null);
    setProblem(null);
    setIsListening(false);
    onEdit(isOpen);
  };

  const change = async (wanted: KeyBinding, replaces = false) => {
    setIsListening(false);
    const others = clashesOf(wanted);
    if (others.length > 0 && !replaces) {
      onEdit(true);
      setWhen(wanted.when);
      setProblem(null);
      setClash({ wanted, others });
      return;
    }
    const changed = new Map(overrides().map((one) => [one.command, one]));
    for (const one of [...others.map((other): KeyBinding => ({ ...other, key: null, modifiers: [] })), wanted]) {
      if (isSame(one, defaultBinding(one.command))) changed.delete(one.command);
      else changed.set(one.command, one);
    }
    try {
      await save([...changed.values()]);
      edit(false);
    } catch (error) {
      setClash(null);
      if (isEditing) setProblem(saidBy(error));
      else onProblem(saidBy(error));
    }
  };

  const latest = useRef({ change, when });
  latest.current = { change, when };
  useEffect(() => {
    if (!isListening) return;
    const stop = () => setIsListening(false);
    const onKeyDown = (event: KeyboardEvent) => {
      event.preventDefault();
      event.stopPropagation();
      if (event.key === "Escape") return stop();
      const pressed = pressedKeys(event);
      if (pressed) void latest.current.change({ command, ...pressed, when: latest.current.when });
    };
    window.addEventListener("keydown", onKeyDown, true);
    window.addEventListener("blur", stop);
    return () => {
      window.removeEventListener("keydown", onKeyDown, true);
      window.removeEventListener("blur", stop);
    };
  }, [isListening, command]);

  const keys = showKeys(binding);
  const shown = isListening || !keys ? "Press shortcut" : keys;
  return (
    <div className="set-key">
      <div className="set-key-line">
        <RowText title={title} note={noteOf(command)} strong={isCustom} />
        <kbd className={keys ? (isCustom ? "is-custom" : undefined) : "is-unset"}>{keys || "Not set"}</kbd>
        {binding.when !== "everywhere" && <span className="set-key-when">{CONTEXT_WORDS[binding.when]}</span>}
        <Quiet tone={isEditing ? undefined : "accent"} aria-label={`${isEditing ? "Cancel" : "Change"}, ${title}`} aria-expanded={isEditing} onClick={() => edit(!isEditing)}>
          {isEditing ? "Cancel" : "Change"}
        </Quiet>
        {isCustom && <Quiet aria-label={`Reset, ${title}`} onClick={() => void change(defaultBinding(command))}>Reset</Quiet>}
      </div>
      {isEditing && (
        <div className="set-key-editor">
          <MacLabel>When</MacLabel>
          <div className="set-key-whens" role="group" aria-label="When">
            {(Object.keys(CONTEXT_WORDS) as KeyContext[]).map((context) => (
              <button
                key={context}
                type="button"
                aria-pressed={when === context}
                onClick={() => {
                  setWhen(context);
                  setClash(null);
                  setProblem(null);
                }}
              >
                <ChoiceMark isOn={when === context} size={12} />
                {CONTEXT_WORDS[context]}
              </button>
            ))}
          </div>
          <div className="set-key-acts">
            <Pill
              small
              aria-label={`${title}, ${isListening || keys ? shown : "Not set"}`}
              onClick={() => {
                setClash(null);
                setProblem(null);
                setIsListening(!isListening);
              }}
            >
              {shown}
            </Pill>
            {when !== binding.when && binding.key && <Pill small onClick={() => void change({ ...binding, when })}>Save</Pill>}
            <Quiet onClick={() => void change({ command, key: null, modifiers: [], when })}>Clear</Quiet>
          </div>
          {clash && (
            <div className="set-key-clash" role="alert">
              <p>{clashWords(clash.others)}</p>
              <div className="set-key-acts">
                <Pill small onClick={() => void change(clash.wanted, true)}>Replace</Pill>
                <Quiet
                  onClick={() => {
                    setClash(null);
                    setWhen(binding.when);
                  }}
                >
                  Cancel
                </Quiet>
              </div>
            </div>
          )}
          {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
        </div>
      )}
    </div>
  );
}
