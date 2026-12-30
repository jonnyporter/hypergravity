import { lazy, Suspense, useEffect, type ComponentType } from "react";
import { windowPlace, type WindowKind } from "../api/native";
import { followColors } from "../state/colors";
import { showOnly } from "../state/window";

const place = windowPlace();
document.documentElement.dataset.window = place.kind;
if (place.kind === "session" && place.id) showOnly(place.id, place.message);

const main = () => import("./MainWindow").then(({ MainWindow }) => ({ default: MainWindow }));

/** Every window of the app loads the same page and then only its own part of it. */
const WINDOWS: Record<WindowKind, () => Promise<{ default: ComponentType }>> = {
  main,
  session: main,
  settings: () => import("./SettingsWindow"),
  about: () => import("./AboutWindow"),
  pair: () => import("./PairWindow"),
  welcome: () => import("./WelcomeWindow"),
  slingshot: () => import("./SlingshotPanel"),
  quick: () => import("./QuickPanel"),
  tray: () => import("./TrayPanel"),
  file: () => import("./FileWindow"),
  request: () => import("./RequestWindow"),
};

const Window = lazy(WINDOWS[place.kind]);

export function Root() {
  useEffect(followColors, []);
  return (
    <Suspense fallback={null}>
      <Window />
    </Suspense>
  );
}
