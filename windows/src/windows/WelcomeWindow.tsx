import { useEffect, useState } from "react";
import { closeThisWindow, getOpenAtLogin, openWindow, setOpenAtLogin } from "../api/native";
import { Pill, ProblemLine, Rule, SwitchRow } from "../components/mac";
import { WELCOMED_STORAGE_KEY } from "../components/WelcomeModal";
import { BlackHole } from "../graphics/BlackHole";
import { startApp, useApp, wordsOf } from "../state/app";
import { useColors } from "../state/colors";
import { preferences, setPreferences } from "../state/preferences";
import { useFittingWindow, useWindowKeys } from "./smallWindow";
import { FixedWindow } from "./WindowFrame";
import "../styles/settings.css";

/**
 * Shown once, before anything else: what the PC does, what the phone does, and what makes the two
 * find each other. Nothing here is taken before one of the buttons is clicked.
 */
export default function WelcomeWindow() {
  useEffect(startApp, []);
  const hasPhone = useApp((state) => state.devices.length > 0);
  const { palette, dot } = useColors();
  // On from the beginning, as it is what most people need. It takes effect with the button.
  const [opensAtLogin, setOpensAtLogin] = useState(true);
  const [stayInTray, setStayInTray] = useState(() => preferences().stayInTray);
  const [problem, setProblem] = useState<string | null>(null);
  const page = useFittingWindow(920);

  const finish = async (pairs: boolean) => {
    setPreferences({ stayInTray });
    try {
      const { isOn, isBlocked } = await getOpenAtLogin();
      if (opensAtLogin !== isOn && !isBlocked) await setOpenAtLogin(opensAtLogin);
    } catch (error) {
      // Said once. The second click goes on without it.
      if (!problem) return setProblem(wordsOf(error));
    }
    window.localStorage.setItem(WELCOMED_STORAGE_KEY, "1");
    if (pairs) await openWindow("pair");
    await closeThisWindow();
  };
  useWindowKeys({ onEnter: () => void finish(!hasPhone) });

  return (
    <FixedWindow>
      <div ref={page} className="welcome">
        <div className="welcome-hole">
          <BlackHole state="opening" size={520} framing="open" touch="turnAndRipple" kelvin={palette.kelvin} dot={dot} />
        </div>
        <div className="welcome-orbit" aria-hidden="true">
          <div>
            <i />
          </div>
        </div>
        <section className="welcome-words">
          <h1>Work from your phone</h1>
          <p>This computer runs the sessions. From your phone, start work, follow progress, and approve changes. Your phone can connect only while Hypergravity is open on this computer.</p>
          <SwitchRow title="Open at login" note="Ready for your phone once you log in." isOn={opensAtLogin} onChange={setOpensAtLogin} />
          <SwitchRow title="Stay in system tray" note="Keeps working in the system tray for your phone when the window closes." isOn={stayInTray} onChange={setStayInTray} />
          <Rule />
          {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
          <div className="welcome-acts">
            <Pill filled onClick={() => void finish(!hasPhone)}>{hasPhone ? "Done" : "Pair your phone"}</Pill>
            <Pill onClick={() => void finish(hasPhone)}>{hasPhone ? "Pair another phone" : "Later"}</Pill>
          </div>
          <small>You can change both in Settings.</small>
        </section>
      </div>
    </FixedWindow>
  );
}
