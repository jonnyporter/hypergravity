import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { openSystemSettings } from "../../api/native";
import { useApp } from "../../state/app";
import { setPreferences, usePreferences } from "../../state/preferences";
import { HGIcon } from "../Icons";
import { useLogin } from "./GeneralTab";
import { Note } from "./parts";

function useMicrophone(): [PermissionState | null, () => void] {
  const [state, setState] = useState<PermissionState | null>(null);
  useEffect(() => {
    let status: PermissionStatus | undefined;
    const read = () => status && setState(status.state);
    void navigator.permissions?.query({ name: "microphone" as PermissionName }).then(
      (found) => {
        status = found;
        read();
        found.addEventListener("change", read);
      },
      () => setState("prompt")
    );
    window.addEventListener("focus", read);
    return () => {
      status?.removeEventListener("change", read);
      window.removeEventListener("focus", read);
    };
  }, []);
  const ask = () =>
    void navigator.mediaDevices.getUserMedia({ audio: true }).then(
      (sound) => {
        sound.getTracks().forEach((track) => track.stop());
        setState("granted");
      },
      () => setState("denied")
    );
  return [state, ask];
}

function Access({ title, isGiven = false, action, onAct }: { title: string; isGiven?: boolean; action: string; onAct: () => void }) {
  return (
    <div className="set-access">
      <span>{title}</span>
      {isGiven ? (
        <HGIcon name="check" size={18} color="var(--hg-accent)" label="Allowed" />
      ) : (
        <button type="button" className={action === "Turn off" ? "is-quiet" : ""} aria-label={action === "Allow" ? `Allow ${title}` : `${action}, ${title}`} onClick={onAct}>
          {action}
        </button>
      )}
    </div>
  );
}

/** What Windows and the person still have to allow. Windows does not ask about folders or other apps. */
export function PermissionsTab() {
  const { awakeForPhone } = usePreferences();
  const login = useLogin();
  const [microphone, askForMicrophone] = useMicrophone();
  const isConnected = useApp((state) => state.isConnected);
  const opensAtLogin = login.isOn && !login.isBlocked;

  // A paired phone shows what this PC still needs.
  useEffect(() => {
    if (isConnected) void api.updatePermissions({ login: opensAtLogin, awake: awakeForPhone }).catch(() => {});
  }, [awakeForPhone, isConnected, opensAtLogin]);

  return (
    <>
      <Access
        title="Open at login"
        isGiven={opensAtLogin}
        action={login.isBlocked ? "Open Settings" : "Turn on"}
        onAct={() => (login.isBlocked ? void openSystemSettings("startup") : void login.change(true))}
      />
      {login.problem && <Note tone="bad">{login.problem}</Note>}
      <Access title="Stay awake on power" action={awakeForPhone ? "Turn off" : "Keep awake"} onAct={() => setPreferences({ awakeForPhone: !awakeForPhone })} />
      <Access title="Notifications" action="Open Settings" onAct={() => void openSystemSettings("notifications")} />
      <Access
        title="Microphone"
        isGiven={microphone === "granted"}
        action={microphone === "denied" ? "Open Settings" : "Allow"}
        onAct={() => (microphone === "denied" ? void openSystemSettings("microphone") : askForMicrophone())}
      />
      <Note style={{ marginTop: 6 }}>Staying awake counts while a phone is paired and this computer is plugged in, even if the screen goes dark.</Note>
    </>
  );
}
