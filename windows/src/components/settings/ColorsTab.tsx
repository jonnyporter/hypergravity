import { useEffect, useRef, useState } from "react";
import { setAppIcon } from "../../api/client";
import { colors, resetColors, setColors, useColors } from "../../state/colors";
import {
  ACCENT_PRESETS,
  BACKGROUND_PRESETS,
  DEFAULT_COLOR_SETTINGS,
  computePalette,
  holeTemperatureLabel,
  type AccentPreset,
  type ChangedLinesPreset,
  type ColorSettings,
} from "../../theme/colorStore";
import { HGIcon } from "../Icons";
import { ChoiceMark, Pill, Quiet, RowText } from "../mac";
import { MemoryRing } from "../MemoryRing";
import { colorsOfTheme, type EditorColors } from "./editorTheme";
import { Note } from "./parts";

type Chosen = ColorSettings & EditorColors;

const ICONS = [
  { id: "original", name: "Original", picture: "/app-icons/AppIcon-Dark.png" },
  { id: "lens", name: "Lens", picture: "/app-icons/AppIconLens-Dark.png" },
  { id: "waves", name: "Waves", picture: "/app-icons/AppIconWaves-Dark.png" },
] as const;
const ICON_KEY = "hypergravity.app-icon.v1";
const keptIcon = () => ICONS.find((one) => one.id === window.localStorage.getItem(ICON_KEY))?.id ?? "original";

/** As on the Mac. "Paper" stays where somebody has it. */
const BACKGROUNDS = BACKGROUND_PRESETS.filter((one) => one.id !== "paper");
const LINES: Array<{ id: ChangedLinesPreset; note?: string }> = [
  { id: "greenAndRed" },
  { id: "blueAndOrange", note: "Easier for red-green color blindness" },
  { id: "app" },
  { id: "own" },
];

const accentName = (id: AccentPreset) => ACCENT_PRESETS.find((one) => one.id === id)?.name ?? "Custom";

/** Four real lines, so that both kinds and the text around them can be judged. */
const SAMPLE = [
  { number: 64, text: "def parse_row(row, name):" },
  { number: 65, sign: "-", text: '  day = row["date"]' },
  { number: 65, sign: "+", text: '  day = row.get("date")' },
  { number: 66, sign: "+", text: "  if not day:" },
];

function Preview() {
  const { palette, dot } = useColors();
  return (
    <div className="set-preview" role="img" aria-label="Color preview" inert>
      <div>
        <MemoryRing share={{ total: 4, model: 2, apps: 1, free: 1, isModelKnown: true }} state="idle" kelvin={palette.kelvin} dot={dot} size={92} />
        <Pill filled>Allow</Pill>
        <Pill>Deny</Pill>
      </div>
      <pre>
        {SAMPLE.map(({ number, sign = "", text }, index) => (
          <span key={index} className={sign === "+" ? "is-added" : sign === "-" ? "is-removed" : ""}>
            <i>{number}</i>
            <b>{sign}</b>
            {text}
          </span>
        ))}
      </pre>
    </div>
  );
}

function AppIcons() {
  const [chosen, setChosen] = useState<string>(keptIcon);
  const [hasFailed, setHasFailed] = useState(false);
  const choose = async (id: (typeof ICONS)[number]["id"]) => {
    setHasFailed(false);
    if (id === chosen) return;
    try {
      await setAppIcon(id);
      window.localStorage.setItem(ICON_KEY, id);
      setChosen(id);
    } catch {
      setHasFailed(true);
    }
  };
  return (
    <section>
      <h3>App icon</h3>
      <div className="set-icons" role="radiogroup" aria-label="App icon">
        {ICONS.map(({ id, name, picture }) => (
          <button key={id} type="button" role="radio" aria-checked={id === chosen} onClick={() => void choose(id)}>
            <span>
              <img src={picture} alt="" />
              {id === chosen && (
                <i>
                  <HGIcon name="check" size={16} color="var(--hg-on-accent)" />
                </i>
              )}
            </span>
            {name}
          </button>
        ))}
      </div>
      {hasFailed && <Note>Couldn’t change the app icon.</Note>}
    </section>
  );
}

/** A round sample of a color. Without one it shows a plus. */
function Swatch({ name, color, isOutlined, isOn, onChoose }: { name: string; color?: string; isOutlined?: boolean; isOn: boolean; onChoose: () => void }) {
  return (
    <button type="button" role="radio" aria-checked={isOn} aria-label={name} title={name} className="set-swatch" onClick={onChoose}>
      <span className={isOutlined || !color ? "is-outlined" : ""} style={{ background: color }}>
        {!color && <HGIcon name="new" size={18} color="var(--hg-ink)" />}
      </span>
    </button>
  );
}

function OwnColor({ title, value, onChange }: { title: string; value: string; onChange: (hex: string) => void }) {
  return (
    <label className="set-own-color">
      <span>{title}</span>
      <input type="color" value={value} onChange={(event) => onChange(event.target.value)} />
    </label>
  );
}

function LineDots({ id, settings }: { id: ChangedLinesPreset; settings: ColorSettings }) {
  if (id === "own" && settings.changedLines !== "own") return <HGIcon name="new" size={18} color="var(--hg-ink)" />;
  const { added, removed } = computePalette({ ...settings, changedLines: id });
  return (
    <span className="set-dots" aria-hidden="true">
      <i style={{ background: added.sign }} />
      <i style={{ background: removed.sign }} />
    </span>
  );
}

function EditorThemeButton() {
  const file = useRef<HTMLInputElement>(null);
  const [hasFailed, setHasFailed] = useState(false);
  const read = async (chosen: File) => {
    try {
      setColors(await colorsOfTheme(chosen, colors().settings));
      setHasFailed(false);
    } catch {
      setHasFailed(true);
    }
  };
  return (
    <>
      <button type="button" className="set-gray" onClick={() => file.current?.click()}>Use VS Code theme colors</button>
      <input
        ref={file}
        type="file"
        hidden
        accept=".json,.jsonc,.txt"
        onChange={(event) => {
          const chosen = event.target.files?.[0];
          event.target.value = "";
          if (chosen) void read(chosen);
        }}
      />
      {hasFailed && <Note tone="bad" style={{ paddingTop: 6 }}>Choose a VS Code color theme file up to 2 MB.</Note>}
    </>
  );
}

/** Accent, background, black hole and changed lines. Every choice takes effect at once, everywhere in the app. */
export function ColorsTab() {
  const { settings: plain, palette } = useColors();
  const settings: Chosen = plain;
  const change = (patch: Partial<Chosen>) => setColors(patch);
  const hole = holeTemperatureLabel(settings.holeBlueness);
  const [holdsWarmth, setHoldsWarmth] = useState<number | null>(null);
  const isAdjusted =
    (settings.accent === "own" && palette.accentText !== settings.ownAccentHex) ||
    (settings.changedLines === "own" && (palette.added.sign !== settings.ownAddedHex || palette.removed.sign !== settings.ownRemovedHex)) ||
    Boolean(settings.editorForeground && settings.editorForeground !== palette.ink);
  const isOriginal = (Object.keys({ ...DEFAULT_COLOR_SETTINGS, ...settings }) as Array<keyof Chosen>).every(
    (key) => (settings[key] ?? null) === ((DEFAULT_COLOR_SETTINGS as Chosen)[key] ?? null)
  );
  const nameOfLines: Record<ChangedLinesPreset, string> = {
    greenAndRed: "Green and red",
    blueAndOrange: "Blue and orange",
    app: `${settings.accent === "own" ? "Custom accent" : accentName(settings.accent)} and ${palette.badName}`,
    own: "Custom",
  };

  // Escape while the knob is held puts back what was there.
  useEffect(() => {
    if (holdsWarmth === null) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.stopPropagation();
      setColors({ holeBlueness: holdsWarmth });
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [holdsWarmth]);

  return (
    <div className="set-colors">
      <Preview />
      <div>
        <AppIcons />

        <section>
          <h3>
            Accent<small>{accentName(settings.accent)}</small>
          </h3>
          <div className="set-swatches is-accents" role="radiogroup" aria-label="Accent">
            {ACCENT_PRESETS.map(({ id, name, hex }) => (
              <Swatch key={id} name={name} color={hex} isOn={settings.accent === id} onChoose={() => change({ accent: id })} />
            ))}
            <Swatch name="Custom" color={settings.accent === "own" ? settings.ownAccentHex : undefined} isOn={settings.accent === "own"} onChoose={() => change({ accent: "own" })} />
          </div>
          {settings.accent === "own" && <OwnColor title="Custom accent" value={settings.ownAccentHex} onChange={(ownAccentHex) => change({ ownAccentHex })} />}
        </section>

        <section className="set-background">
          <h3>
            Background<small>{settings.editorBackground ? "VS Code" : BACKGROUND_PRESETS.find((one) => one.id === settings.background)?.name}</small>
          </h3>
          <div className="set-swatches" role="radiogroup" aria-label="Background">
            {BACKGROUNDS.map(({ id, name, hex }) => (
              <Swatch
                key={id}
                name={name}
                color={hex}
                isOutlined
                isOn={!settings.editorBackground && settings.background === id}
                onChoose={() => change({ background: id, editorBackground: undefined, editorForeground: undefined })}
              />
            ))}
          </div>
        </section>

        <section className="set-hole">
          <h3>
            Black hole<small>{hole}</small>
          </h3>
          <input
            type="range"
            min={0}
            max={1}
            step={0.01}
            value={settings.holeBlueness}
            aria-label="Black hole color"
            aria-valuetext={hole}
            onPointerDown={() => setHoldsWarmth(settings.holeBlueness)}
            onPointerUp={() => setHoldsWarmth(null)}
            // The warm end is easy to come back to.
            onChange={(event) => change({ holeBlueness: event.target.valueAsNumber < 0.02 ? 0 : event.target.valueAsNumber })}
            onKeyDown={(event) => {
              const step = { ArrowLeft: -0.1, ArrowDown: -0.1, ArrowRight: 0.1, ArrowUp: 0.1 }[event.key];
              if (!step) return;
              event.preventDefault();
              change({ holeBlueness: Math.min(1, Math.max(0, Math.round((settings.holeBlueness + step) * 10) / 10)) });
            }}
          />
        </section>

        <EditorThemeButton />

        <section className="set-lines" role="radiogroup" aria-label="Changed lines">
          <h3>Changed lines</h3>
          {LINES.map(({ id, note }) => (
            <button key={id} type="button" role="radio" aria-checked={settings.changedLines === id} onClick={() => change({ changedLines: id })}>
              <ChoiceMark isOn={settings.changedLines === id} size={18} />
              <RowText title={nameOfLines[id]} note={note} />
              <LineDots id={id} settings={settings} />
            </button>
          ))}
          {settings.changedLines === "own" && (
            <>
              <OwnColor title="Added lines" value={settings.ownAddedHex} onChange={(ownAddedHex) => change({ ownAddedHex })} />
              <OwnColor title="Removed lines" value={settings.ownRemovedHex} onChange={(ownRemovedHex) => change({ ownRemovedHex })} />
            </>
          )}
        </section>
        {isAdjusted && <p className="set-contrast">Low contrast. Text uses a more readable shade. Your chosen colors are saved.</p>}
        <div className="set-reset">
          <Quiet disabled={isOriginal} onClick={resetColors}>Reset colors</Quiet>
        </div>
      </div>
    </div>
  );
}
