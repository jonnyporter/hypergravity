import { useEffect, useState } from "react";
import { openExternalUrl } from "../api/client";
import { isTauriRuntime } from "../api/connection";
import { day, download, due, latest, newer, offer, releases } from "../model/releases";
import { setPreferences, usePreferences } from "../state/preferences";
import { VERSION } from "../state/version";
import { Pill, Quiet, Row, SwitchRow } from "./mac";
import { Heading } from "./settings/parts";

declare const __HG_LINUX__: boolean;
const os = __HG_LINUX__ ? "linux" : "windows";
const key = "hypergravity.release.v1." + VERSION;
type Result = { checked: number; version: string | null; later: number };

function read(): Result {
  try {
    const r = JSON.parse(localStorage.getItem(key) ?? "null");
    if (Number.isFinite(r?.checked)) return {
      checked: r.checked, version: newer(r.version, VERSION) ? r.version : null,
      later: Number.isFinite(r.later) ? r.later : 0,
    };
  } catch { /* Storage can be unavailable. */ }
  return { checked: 0, version: null, later: 0 };
}

export function DesktopUpdates({ sidebar = false }: { sidebar?: boolean }) {
  const { checkReleases } = usePreferences();
  const [result, setResult] = useState(read);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [now, setNow] = useState(Date.now);
  function save(r: Result) {
    setResult(r);
    try { localStorage.setItem(key, JSON.stringify(r)); } catch { /* Only for this window. */ }
  }
  async function check() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(latest, { credentials: "omit", cache: "no-store", redirect: "error",
        referrerPolicy: "no-referrer", signal: AbortSignal.timeout(12000) });
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (typeof data?.tag_name !== "string" || !Array.isArray(data.assets)) throw new Error();
      const version = offer(data, VERSION, os);
      const old = read();
      save({ checked: Date.now(), version, later: old.version === version ? old.later : 0 });
    } catch {
      setError("Couldn’t reach GitHub. Try again later.");
    } finally { setBusy(false); }
  }
  useEffect(() => {
    const sync = (event: StorageEvent) => { if (event.key === key) { setResult(read()); setError(""); } };
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);
  useEffect(() => {
    if (!sidebar) return;
    const tick = () => {
      const time = Date.now();
      setNow(time);
      if (!checkReleases || !isTauriRuntime() || !due(result.checked, time)) return;
      try {
        if (!due(Number(localStorage.getItem(key + ".attempt")), time)) return;
        localStorage.setItem(key + ".attempt", String(time));
      } catch { return; }
      void check();
    };
    const start = window.setTimeout(tick, 1500);
    const timer = window.setInterval(tick, 60_000);
    return () => { clearTimeout(start); clearInterval(timer); };
  }, [sidebar, result.checked, checkReleases]);
  const version = result.version;
  const open = (url: string) => void openExternalUrl(url).catch(() => setError("Couldn’t open your browser."));
  if (sidebar) {
    if (!version || !checkReleases || result.later > now) return null;
    return <div role="status" style={{padding: "10px 16px", borderTop: "1px solid var(--hg-rule)", fontSize: 13}}>
      <div>{error || "Hypergravity " + version + " is available"}</div>
      <div style={{display:"flex", flexWrap:"wrap", gap:12, marginTop:6}}>
        <Quiet tone="accent" onClick={() => open(download(version, os))}>Download update</Quiet>
        <Quiet onClick={() => save({ ...result, later: Date.now() + day })}>Remind me later</Quiet>
      </div>
    </div>;
  }
  return <>
    <Heading>Updates</Heading>
    <SwitchRow title="Check for updates automatically" note="Checks GitHub daily. Downloads only when you choose."
      isOn={checkReleases} onChange={value => setPreferences({ checkReleases: value })} />
    <Row title={"Hypergravity " + VERSION} note={busy ? "Checking GitHub…" : error || (version ?
      "Version " + version + " is available. Install the download manually." :
      result.checked ? "No newer download found at the last check." : "Check GitHub for a newer version.")}>
      <Pill small disabled={busy} onClick={() => void check()}>Check now</Pill>
    </Row>
    {version && <Row title="Download options" note={<Quiet tone="accent" onClick={() => open(releases + "/tag/" + version)}>Release notes and other formats</Quiet>}>
      <Pill small onClick={() => open(download(version, os))}>Download update</Pill>
    </Row>}
  </>;
}
