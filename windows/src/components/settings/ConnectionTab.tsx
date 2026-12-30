import { useState } from "react";
import { api } from "../../api/client";
import { openWindow } from "../../api/native";
import { shortTime } from "../../model/words";
import { useApp, wordsOf } from "../../state/app";
import { Pill, ProblemLine, Quiet, RowText, SwitchRow } from "../mac";
import { confirmed } from "../SureModal";
import { changeSettings, forgetSettingsProblem, useEvery, useSettings } from "./helper";
import { Heading, HelperNotice, Note } from "./parts";
import { SupportReportButton } from "./SupportReport";
import { routeLabel, type PlaceDevice } from "./wire";

function HelperRow() {
  const connection = useApp((state) => state.connection);
  const isConnected = useApp((state) => state.isConnected);
  const { settings } = useSettings();
  if (!isConnected && connection?.lastError) return <HelperNotice text={connection.lastError} />;
  if (!isConnected || !settings) return <RowText title="Starting" note="One moment" />;
  if (connection?.managedByApp) return <RowText title="Running in this app" note={`Port ${settings.port}. Stops when you quit.`} />;
  return (
    <RowText
      title="Running outside this app"
      note={`Hypergravity ${settings.version} was already running on port ${settings.port}, possibly from a terminal. This app uses it and leaves it running when you quit.`}
    />
  );
}

/** A switch says that the relay is wanted, and this whether it is there. */
function RelayLine({ isThere, onLook }: { isThere: boolean; onLook: () => void }) {
  const [looks, setLooks] = useState(0);
  useEvery(isThere || looks > 4 ? null : 2000, () => {
    if (looks > 0) onLook();
    setLooks(looks + 1);
  });
  return <Note style={{ paddingBottom: 10 }}>{isThere ? "Relay connected." : looks > 4 ? "Relay isn’t responding. Hypergravity retries automatically." : "Connecting to the relay"}</Note>;
}

interface PhoneProps {
  phone: PlaceDevice;
  isOff: boolean;
  onRemove: () => void;
  onTerminal: (isAllowed: boolean) => void;
}

function PhoneRow({ phone, isOff, onRemove, onTerminal }: PhoneProps) {
  const isAllowed = phone.allow_terminal === true;
  const mayAllow = phone.rights === "all";
  const seen = shortTime(phone.last_seen);
  return (
    <section className="set-phone">
      <div className="set-phone-head">
        <RowText strong title={phone.name} note={phone.connected ? routeLabel(phone.route ?? "") : seen ? `Last seen ${seen}` : "Not connected"} />
        <Quiet disabled={isOff} aria-label={`Remove device, ${phone.name}`} onClick={onRemove}>Remove device</Quiet>
      </div>
      <SwitchRow
        rule={false}
        title="Allow terminal"
        note={isAllowed || mayAllow ? "Gives this phone full shell access on your computer. Turn off anytime to disconnect." : "Requires full access on this phone."}
        isOn={isAllowed}
        disabled={isOff || !(isAllowed || mayAllow)}
        onChange={onTerminal}
      />
    </section>
  );
}

/** How this PC runs Hypergravity, and the phones that reach it. */
export function ConnectionTab() {
  const isConnected = useApp((state) => state.isConnected);
  const { settings, problem: settingsProblem, reload } = useSettings();
  const [phones, setPhones] = useState<PlaceDevice[]>([]);
  const [isBusy, setIsBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const load = async () => {
    try {
      const { devices } = await api.getDevicesInfo();
      setPhones((devices as PlaceDevice[]).filter(({ kind }) => !kind || kind === "phone"));
    } catch {
      // It is asked again in a moment.
    }
  };
  useEvery(isConnected ? 5000 : null, load);
  const change = async (call: () => Promise<unknown>) => {
    setIsBusy(true);
    setProblem(null);
    try {
      await call();
    } catch (error) {
      setProblem(wordsOf(error));
    }
    await load();
    setIsBusy(false);
  };
  const at = (phone: PlaceDevice) => `/api/devices/${encodeURIComponent(phone.id)}`;
  const remove = (phone: PlaceDevice) =>
    change(() => confirmed({ title: `Remove ${phone.name}?`, confirmLabel: "Remove device", check: { method: "DELETE", path: at(phone) } }, (code) => api.revokeDevice(phone.id, code)));
  const allowTerminal = (phone: PlaceDevice, allow_terminal: boolean) =>
    change(() =>
      confirmed({ title: `Change access for ${phone.name}?`, confirmLabel: "Change access", check: { method: "PATCH", path: at(phone), body: { allow_terminal } } }, (code) =>
        api.updateDevice(phone.id, { allow_terminal }, code)
      )
    );
  const disconnectAll = () =>
    change(() => confirmed({ title: "Disconnect all devices?", confirmLabel: "Replace key", check: { method: "POST", path: "/api/pairing/rotate" } }, (code) => api.rotatePairing(code)));
  const isOff = isBusy || !isConnected;

  return (
    <>
      <HelperRow />
      <Heading>Phones</Heading>
      {settings && (
        <>
          <SwitchRow
            title="Reach this computer from anywhere"
            note="Uses an end-to-end encrypted relay that only forwards sealed messages and can’t read them. When off, paired devices connect only on the same network."
            isOn={settings.relay_enabled}
            onChange={(relay_enabled) => void changeSettings({ relay_enabled })}
          />
          {settings.relay_enabled && <RelayLine isThere={settings.relay_connected} onLook={() => void reload()} />}
        </>
      )}
      {isConnected && <div style={{ paddingBlock: 12 }}><SupportReportButton /></div>}
      <div className="set-phones">
        <div className="set-phones-head">
          <RowText title={phones.some(({ connected }) => connected) ? "Phone connected" : "No phone connected"} />
          <Pill small onClick={() => void openWindow("pair")}>Pair a device</Pill>
        </div>
        {phones.map((phone) => (
          <PhoneRow
            key={phone.id}
            phone={phone}
            isOff={isOff}
            onRemove={() => void remove(phone)}
            onTerminal={(isAllowed) => void allowTerminal(phone, isAllowed)}
          />
        ))}
      </div>
      {phones.length > 1 && (
        <div style={{ paddingTop: 10 }}>
          <Quiet row disabled={isOff} onClick={() => void disconnectAll()}>Disconnect all devices</Quiet>
        </div>
      )}
      {(problem ?? settingsProblem) && (
        <div style={{ paddingTop: 16 }}>
          <ProblemLine text={(problem ?? settingsProblem)!} onClose={() => (setProblem(null), forgetSettingsProblem())} />
        </div>
      )}
    </>
  );
}
