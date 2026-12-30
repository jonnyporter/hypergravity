import { useCallback, useEffect, useRef, useState, type ComponentType } from "react";
import { APP_EVENTS, onEvent, windowPlace } from "../api/native";
import { PageScroll } from "../components/mac";
import { SureModal } from "../components/SureModal";
import { AgentsTab } from "../components/settings/AgentsTab";
import { ColorsTab } from "../components/settings/ColorsTab";
import { ConnectionTab } from "../components/settings/ConnectionTab";
import { GeneralTab } from "../components/settings/GeneralTab";
import { KeyboardTab } from "../components/settings/KeyboardTab";
import { LimitsTab } from "../components/settings/LimitsTab";
import { ModelsSettingsTab } from "../components/settings/ModelsSettingsTab";
import { OtherAppsTab } from "../components/settings/OtherAppsTab";
import { PermissionsTab } from "../components/settings/PermissionsTab";
import { PlacesTab } from "../components/settings/PlacesTab";
import { ThisPcSettingsTab } from "../components/settings/ThisPcSettingsTab";
import { TrackersTab } from "../components/settings/TrackersTab";
import { VoiceTab } from "../components/settings/VoiceTab";
import { startApp } from "../state/app";
import { loadKeymap } from "../state/keymap";
import { VERSION } from "../state/version";
import { useWindow, win } from "../state/window";
import { useWindowKeys } from "./smallWindow";
import { FixedWindow } from "./WindowFrame";
import "../styles/settings.css";

type Page = { id: string; title: string; Page: ComponentType<{ onPage: (id: string) => void }> };

/** `id` is what other windows ask for with `openWindow("settings", { path: id })`. */
const PAGES: Page[] = [
  { id: "general", title: "General", Page: GeneralTab },
  { id: "permissions", title: "Permissions", Page: PermissionsTab },
  { id: "computer", title: "Work in other apps", Page: OtherAppsTab },
  { id: "voice", title: "Voice", Page: VoiceTab },
  { id: "colors", title: "Colors", Page: ColorsTab },
  { id: "limits", title: "Plan limits", Page: LimitsTab },
  { id: "places", title: "Other computers", Page: PlacesTab },
  { id: "this-pc", title: "This computer", Page: ThisPcSettingsTab },
  { id: "models", title: "Models", Page: ModelsSettingsTab },
  { id: "agents", title: "Agents", Page: AgentsTab },
  { id: "connection", title: "Connection", Page: ConnectionTab },
  { id: "keyboard", title: "Keyboard", Page: KeyboardTab },
  { id: "trackers", title: "Task tools", Page: TrackersTab },
];
/** Names from before, which links in other windows may still use. */
const OTHER_NAMES: Record<string, string> = { tools: "computer", computers: "places", thisMac: "this-pc", "this-mac": "this-pc" };
const LAST = "hypergravity.settings-page";

function pageNamed(id: string | null | undefined): string | undefined {
  const name = id ? OTHER_NAMES[id] ?? id : "";
  return PAGES.find((one) => one.id === name)?.id;
}

export default function SettingsWindow() {
  useEffect(startApp, []);
  useWindowKeys();
  useEffect(() => void loadKeymap(), []);
  const [chosen, setChosen] = useState(() => pageNamed(windowPlace().path) ?? pageNamed(window.localStorage.getItem(LAST)) ?? "general");
  const sure = useWindow((state) => state.sure);
  const list = useRef<HTMLElement>(null);

  const show = useCallback((id: string) => {
    const page = pageNamed(id);
    if (!page) return;
    window.localStorage.setItem(LAST, page);
    setChosen(page);
  }, []);
  useEffect(() => onEvent<string>(APP_EVENTS.settingsPage, show), [show]);
  useEffect(() => {
    list.current?.querySelector("[aria-current]")?.scrollIntoView({ block: "nearest" });
  }, [chosen]);

  const { Page, id } = PAGES.find((one) => one.id === chosen)!;
  return (
    <FixedWindow title="Settings">
      <div className="set-window">
        <nav ref={list} aria-label="Settings">
          <div className="set-list">
            {PAGES.map((page) => (
              <button key={page.id} type="button" aria-current={page.id === chosen ? "page" : undefined} onClick={() => show(page.id)}>
                {page.title}
              </button>
            ))}
          </div>
          <p className="set-version">Version {VERSION}</p>
        </nav>
        {id === "colors" ? (
          <Page onPage={show} />
        ) : (
          <PageScroll key={id}>
            <Page onPage={show} />
          </PageScroll>
        )}
      </div>
      <SureModal request={sure} onClose={() => win.set({ sure: null })} />
    </FixedWindow>
  );
}
