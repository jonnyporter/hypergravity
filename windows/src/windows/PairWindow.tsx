import QRCode from "qrcode";
import { useEffect, useMemo, useState } from "react";
import { closeThisWindow, copySecret } from "../api/native";
import { StatusMark } from "../components/Icons";
import { Chevron, Menu, Pill, Quiet, RowText } from "../components/mac";
import { LoginRow } from "../components/settings/GeneralTab";
import { useSettings } from "../components/settings/helper";
import { RIGHTS, routeLabel } from "../components/settings/wire";
import { BlackHole } from "../graphics/BlackHole";
import { Companion } from "../graphics/world";
import { startApp, useApp, wordsOf } from "../state/app";
import { useColors } from "../state/colors";
import type { DeviceRights } from "../types/hypergravity";
import { usePairing } from "./pairing";
import { useFittingWindow, useWindowKeys } from "./smallWindow";
import { FixedWindow } from "./WindowFrame";
import "../styles/settings.css";

const KEEP_PRIVATE = "Anyone with this QR code can access this computer’s sessions, so keep it private.";

/** The code a phone scans, drawn by the app itself. */
export default function PairWindow() {
  useEffect(startApp, []);
  const isConnected = useApp((state) => state.isConnected);
  const hasDevices = useApp((state) => state.devices.length > 0);
  const isRelayed = useApp((state) => state.status?.wormhole_connected === true);
  const { settings } = useSettings();
  const { palette, dot } = useColors();
  const pairing = usePairing();
  const { kind, rights, link, arrived } = pairing;
  const [copied, setCopied] = useState(false);
  const [copyProblem, setCopyProblem] = useState<string | null>(null);
  const problem = pairing.problem ?? copyProblem;
  const page = useFittingWindow(880, 460);

  const close = () => void pairing.end().then(closeThisWindow);
  useWindowKeys({ onEscape: close, onEnter: arrived ? close : undefined, onClose: close });
  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 2000);
    return () => window.clearTimeout(timer);
  }, [copied]);

  const isPhone = kind === "phone";
  const showsCode = !arrived && isPhone;
  const right = RIGHTS.find(({ value }) => value === rights)!;
  const access = isPhone ? "Access for this iPhone" : "Computer access";
  const note = !isPhone
    ? "Paste this private link in Places on the other computer. Choose Everything to lend your models."
    : pairing.hadBefore
      ? `The connection to your iPhone is encrypted now. Update Hypergravity on your iPhone, then scan this QR code to pair again. ${KEEP_PRIVATE}`
      : `Open Hypergravity on your iPhone and scan this QR code. ${KEEP_PRIVATE}`;
  const copy = async () => {
    if (!link) return;
    try {
      await copySecret(link);
      pairing.tookLink();
      setCopied(true);
      setCopyProblem(null);
    } catch (error) {
      setCopyProblem(wordsOf(error));
    }
  };

  return (
    <FixedWindow>
      <div ref={page} className="pair">
        <div className="pair-hole">
          <BlackHole
            state={arrived ? "running" : "opening"} size={560} framing="open" touch="turn" kelvin={palette.kelvin} dot={dot}
            companion={showsCode ? Companion.aroundCard : Companion.standard} light={showsCode ? 0.4 : 1} edge={0.8}
          />
        </div>
        <div className="pair-code">
          {showsCode && (link ? <Code link={link} /> : !problem && <p>{isConnected ? "Creating QR code" : "Starting"}</p>)}
        </div>
        <section className="pair-words">
          <h1>{arrived ? (isPhone ? "Phone connected" : "Computer connected") : isPhone ? "Scan with your iPhone" : "Pair a computer"}</h1>
          {arrived ? (
            <>
              <div className="pair-here">
                <div className="pair-row">
                  <RowText strong title={arrived.name} note={routeLabel(arrived.route ?? "")} />
                  <StatusMark kind="arrived" />
                </div>
                <div className="pair-row">
                  <RowText title={access} note={right.note} />
                  <span>{right.title}</span>
                </div>
                {pairing.offersLogin && <LoginRow />}
              </div>
              <div className="pair-acts">
                <Pill filled onClick={close}>Done</Pill>
                <Quiet row onClick={pairing.pairAnother}>{isPhone ? "Pair another phone" : "Pair another"}</Quiet>
              </div>
            </>
          ) : (
            <>
              <p className="pair-note">{note}</p>
              <div className="pair-row">
                <RowText title={access} note={right.note} />
                <RightsChoice label={access} rights={rights} onChoose={pairing.allow} />
              </div>
              <div className="pair-row is-waiting">
                <div>
                  <RowText title={isPhone ? "Waiting for a phone" : "Waiting for the computer"} note={settings?.relay_connected || isRelayed ? "On the same Wi-Fi, or via relay" : "On the same Wi-Fi"} />
                  {isPhone && !hasDevices && navigator.userAgent.includes("Windows") && (
                    <p className="pair-hint">Windows may ask to allow network access so your iPhone can connect on Wi-Fi.</p>
                  )}
                </div>
                <StatusMark kind="working" />
              </div>
              {problem && <p className="pair-problem" role="alert">{problem}</p>}
              <div className="pair-acts">
                <Pill filled={!isPhone} icon={copied ? "check" : "copy"} disabled={!link} onClick={() => void copy()}>{copied ? "Copied" : "Copy pairing link"}</Pill>
                <Quiet row onClick={() => pairing.pair(isPhone ? "mac" : "phone")}>{isPhone ? "Pair a computer" : "Pair an iPhone"}</Quiet>
              </div>
            </>
          )}
        </section>
      </div>
    </FixedWindow>
  );
}

/** The squares, drawn sharp at any size. Runs of dark ones are one piece, so no hairline shows between them. */
function Code({ link }: { link: string }) {
  const { size, path } = useMemo(() => {
    const { size, data } = QRCode.create(link, { errorCorrectionLevel: "M" }).modules;
    let path = "";
    for (let y = 0; y < size; y += 1) {
      for (let x = 0; x < size; x += 1) {
        const start = x;
        while (x < size && data[y * size + x]) x += 1;
        if (x > start) path += `M${start} ${y}h${x - start}v1H${start}z`;
      }
    }
    return { size, path };
  }, [link]);
  return (
    <svg role="img" aria-label="Pairing code" viewBox={`0 0 ${size} ${size}`} shapeRendering="crispEdges">
      <path d={path} />
    </svg>
  );
}

function RightsChoice({ label, rights, onChoose }: { label: string; rights: DeviceRights; onChoose: (rights: DeviceRights) => void }) {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const title = RIGHTS.find(({ value }) => value === rights)?.title;
  return (
    <>
      <Pill
        small
        aria-haspopup="menu"
        aria-expanded={at !== null}
        aria-label={`${label}, ${title}`}
        onClick={(event) => {
          const { left, bottom } = event.currentTarget.getBoundingClientRect();
          setAt({ x: left, y: bottom + 4 });
        }}
      >
        {title}
        <Chevron to="down" width={7} />
      </Pill>
      <Menu at={at} entries={RIGHTS.map((one) => ({ title: one.title, isOn: one.value === rights, onChoose: () => onChoose(one.value) }))} onClose={() => setAt(null)} />
    </>
  );
}
