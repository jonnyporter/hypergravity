import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { wordsOf } from "../../state/app";
import type { PreviewInfo, ProofSummary } from "../../types/hypergravity";
import { HGIconButton, HGMark } from "../Icons";
import { Chevron, MenuButton, Pill, ProblemLine, Quiet, Rule } from "../mac";
import type { PanelProps } from "./context";
import { useReloads } from "./previewChanges";
import { PreviewReloads } from "./previewReloads";
import { hasProof, ProofPage } from "./Proof";
import { Places, Preview as Words } from "./words";

type Size = "window" | "tablet" | "phone";
const SIZES: Array<{ id: Size; title: string }> = [
  { id: "window", title: Words.window },
  { id: "tablet", title: Words.tablet },
  { id: "phone", title: Words.phone },
];
const SCREENS = { window: null, tablet: { width: 768, height: 1024 }, phone: { width: 390, height: 844 } };

const ZOOMS = [75, 100, 125, 150];

/** The address, if an app of this project answers there. Nothing else opens here. */
function placeOf(raw: string, ports: number[]): string | null {
  const text = raw.trim();
  try {
    const url = new URL(text.includes("://") ? text : `http://${text}`);
    const isHere = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
    const isPlain = url.protocol === "http:" && !url.username && !url.password;
    return isPlain && isHere && ports.includes(Number(url.port || 80)) ? url.href : null;
  } catch {
    return null;
  }
}

/** The running app of the project as a frame in the page of the app, where the system has no browser for it. */
export function PreviewFrame({ session, live, work, isQuiet }: PanelProps) {
  const [info, setInfo] = useState<PreviewInfo | null>(null);
  const [isLooking, setLooking] = useState(true);
  const [problem, setProblem] = useState<string | null>(null);
  const [address, setAddress] = useState("");
  const [visited, setVisited] = useState<{ all: string[]; at: number }>({ all: [], at: -1 });
  const [turn, setTurn] = useState(0);
  const [size, setSize] = useState<Size>("window");
  const [zoom, setZoom] = useState(100);
  const [reloadsItself, setReloadsItself] = useState(true);
  const [proof, setProof] = useState<ProofSummary | null>(null);
  const [showsProof, setShowsProof] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  const url = visited.all[visited.at];

  const open = (raw: string, ports = info?.project_ports ?? []) => {
    if (!raw.trim()) return;
    const place = placeOf(raw, ports);
    if (!place) return setProblem(Words.portRefused);
    setProblem(null);
    setAddress(place);
    setVisited(({ all, at }) => ({ all: [...all.slice(0, at + 1), place], at: at + 1 }));
  };
  const go = (by: number) => {
    setProblem(null);
    setAddress(visited.all[visited.at + by]);
    setVisited(({ all, at }) => ({ all, at: at + by }));
  };
  const reload = () => {
    setProblem(null);
    if (url) setTurn((now) => now + 1);
    else open(address);
  };

  useEffect(() => {
    let isOver = false;
    api
      .getPreview(session.id)
      .then((found) => {
        if (isOver) return;
        setInfo(found);
        if (found.url) open(found.url, found.project_ports);
      })
      .catch((error) => !isOver && setProblem(wordsOf(error)))
      .finally(() => !isOver && setLooking(false));
    api.getProof(session.id).then((found) => !isOver && setProof(found), () => undefined);
    return () => {
      isOver = true;
    };
  }, [session.id]);

  const [reloads] = useState(() => new PreviewReloads(() => setTurn((now) => now + 1)));
  useReloads(reloads, session.id, live.messages, Boolean(url) && reloadsItself);

  const facts = { proof, status: work?.proof, checks: work?.checks };
  const seesProof = hasProof(facts) && <Quiet onClick={() => setShowsProof(true)}>{Words.proof}</Quiet>;
  const source = work?.outside_read?.[0];

  return (
    <div className="side-app">
      {showsProof && (
        <>
          <div className="side-app-back">
            <Quiet icon="back" row onClick={() => setShowsProof(false)}>{Words.title}</Quiet>
          </div>
          <Rule />
          <ProofPage {...facts} isQuiet={isQuiet} />
        </>
      )}
      <div className="side-app-page" hidden={showsProof}>
        <form
          className="side-app-address"
          onSubmit={(event) => {
            event.preventDefault();
            open(address);
          }}
        >
          <HGIconButton icon="back" label={Words.back} disabled={visited.at < 1} onClick={() => go(-1)} />
          <HGIconButton icon="forward" label={Words.forward} disabled={visited.at >= visited.all.length - 1} onClick={() => go(1)} />
          <HGIconButton icon="refresh" label={Words.reload} onClick={reload} />
          <input
            ref={field}
            value={address}
            placeholder={Words.enterAddress}
            aria-label={Words.enterAddress}
            title={address || undefined}
            spellCheck={false}
            autoComplete="off"
            onChange={(event) => setAddress(event.target.value)}
          />
          <MenuButton
            label={Places.moreActions}
            entries={[{ title: Words.autoReload, icon: "refresh", isOn: reloadsItself, onChoose: () => setReloadsItself((now) => !now) }]}
          />
        </form>
        <Rule />
        {url && (
          <>
            <div className="side-app-tools">
              <div role="group" aria-label={Words.sizeLabel}>
                {SIZES.map(({ id, title }) => (
                  <Quiet key={id} tone={size === id ? "ink" : "muted"} aria-pressed={size === id} onClick={() => setSize(id)}>
                    {title}
                  </Quiet>
                ))}
              </div>
              <MenuButton label={Words.zoomLabel} entries={ZOOMS.map((stop) => ({ title: `${stop}%`, isOn: stop === zoom, onChoose: () => setZoom(stop) }))}>
                <span className="side-app-zoom">{zoom}%</span>
                <Chevron to="down" width={6} />
              </MenuButton>
              {seesProof}
            </div>
            <Rule />
          </>
        )}
        {problem && (
          <>
            <div className="side-app-problem">
              <ProblemLine text={problem} onClose={() => setProblem(null)} />
            </div>
            <Rule />
          </>
        )}
        {url ? (
          <Surface key={turn} url={url} size={size} zoom={zoom / 100} />
        ) : isLooking ? (
          <p className="side-app-empty side-app-looking">
            <HGMark kind="working" size={16} />
            {Words.looking}
          </p>
        ) : (
          <div className="side-app-empty">
            <p>{Words.empty}</p>
            <div>
              <Pill small onClick={() => field.current?.focus()}>{Words.enterAddress}</Pill>
              {seesProof}
            </div>
          </div>
        )}
        {url && (
          <>
            <Rule />
            <p className="side-app-status">
              <span>{Words.runningOn(Number(new URL(url).port || 80))}</span>
              {source && <span title={source}>{Words.afterReading(source)}</span>}
            </p>
          </>
        )}
      </div>
    </div>
  );
}

/** The page itself. A tablet or a phone keeps its size and gets smaller as a whole. */
function Surface({ url, size, zoom }: { url: string; size: Size; zoom: number }) {
  const box = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState({ width: 1, height: 1 });
  useLayoutEffect(() => {
    const measure = () => setRoom({ width: Math.max(1, box.current!.clientWidth), height: Math.max(1, box.current!.clientHeight) });
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(box.current!);
    return () => watch.disconnect();
  }, []);
  const target = SCREENS[size] ?? room;
  const scale = Math.min(1, room.width / target.width, room.height / target.height);
  return (
    <div ref={box} className="side-app-surface">
      <div className={size === "window" ? undefined : "has-edge"} style={{ width: Math.round(target.width * scale), height: Math.round(target.height * scale) }}>
        <iframe
          src={url}
          title={Words.title}
          sandbox="allow-scripts allow-same-origin allow-forms"
          referrerPolicy="no-referrer"
          style={{ width: target.width / zoom, height: target.height / zoom, transform: `scale(${scale * zoom})` }}
        />
      </div>
    </div>
  );
}
