import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { openWindow } from "../../api/native";
import { wordsOf } from "../../state/app";
import type { ComputerAbout, ComputerState } from "../../types/hypergravity";
import type { Live, LiveState } from "../conversation/live";
import { Quiet, RowText, SwitchRow } from "../mac";
import { act } from "../side/sure";

const BEFORE = "The agent can list apps. In apps you allow, it can read and use windows, and see images of them.";

/** Whether this session may work in other apps. A yes is asked for once more, with what it means. */
export function AppsSwitch({ live, state, close }: { live: Live; state: LiveState; close: () => void }) {
  const [about, setAbout] = useState<ComputerAbout | null>(null);
  useEffect(() => {
    let isGone = false;
    void live.lookAtComputer();
    void api.getComputer().then((found) => !isGone && setAbout(found)).catch(() => {});
    return () => { isGone = true; };
  }, [live]);
  const { computer } = state;
  if (!about) return null;
  if (!about.is_there) return <section><RowText title="Work in other apps" note={about.text} /></section>;
  if (!computer) return null;
  const missing = about.permissions.find((one) => one.is_needed && !one.is_given);
  const turn = async (isOn: boolean) => {
    if (isOn) close();
    try {
      const next = await act({ title: "Allow app use?", confirmLabel: "Allow app use" }, (code) => api.updateSessionComputer(live.id, isOn, code));
      if (next) live.set({ computer: next as ComputerState });
    } catch (error) {
      live.set({ problem: wordsOf(error) });
    }
  };
  const note = missing ? `${computer.is_on ? "" : `${BEFORE} `}${missing.text}` : computer.is_on ? "The agent can work in your apps." : about.is_on ? "The agent can’t see or use your apps." : BEFORE;
  return (
    <section>
      <SwitchRow title="Work in other apps" note={note} rule={false} isOn={computer.is_on} onChange={(isOn) => void turn(isOn)} />
      {missing && (
        <Quiet onClick={() => {
          close();
          void openWindow("settings", { path: "computer" });
        }}>
          Set up
        </Quiet>
      )}
    </section>
  );
}
