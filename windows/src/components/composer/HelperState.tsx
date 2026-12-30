import { useEffect, useState } from "react";
import { api, openExternalUrl } from "../../api/client";
import { refresh, retryConnection, useApp, wordsOf } from "../../state/app";
import { Pill } from "../mac";
import { readModelSettings, useModels } from "../pc/models/store";
import "../../styles/start.css";

/** The helper is not there, and why. `null` while everything is as it should be, or will be in a moment. */
export function useHelperProblem(): { title: string; text: string; canRetry: boolean } | null {
  const { isConnected, connection, stops } = useApp((state) => state);
  if (isConnected || !connection) return null;
  if (!connection.online) return { title: "Hypergravity didn’t start", text: connection.lastError ?? "", canRetry: true };
  // One stumble is over before anyone has read about it.
  return stops > 1 ? { title: "Hypergravity keeps stopping", text: `The background service stopped ${stops} times and restarted each time.`, canRetry: false } : null;
}

export function HelperCard({ title, text, canRetry }: { title: string; text: string; canRetry: boolean }) {
  return (
    <section className="start-helper" role="alert">
      <h2 className="mac-title">{title}</h2>
      {text && <p>{text}</p>}
      {canRetry && <Pill filled onClick={() => void retryConnection()}>Try again</Pill>}
    </section>
  );
}

const DOWNLOAD_PAGE = "https://lmstudio.ai/download";
const isHere = (host: string): boolean => /^(localhost|127(\.\d+){3}|\[::1\])$/.test(host);

/** One line when LM Studio should run the models and can’t, and the button that helps. */
export function ModelNotice() {
  const isConnected = useApp((state) => state.isConnected);
  const isOnline = useApp((state) => state.status?.lm_studio_online);
  const { usesLmStudio, settings, rows, hasLoaded } = useModels();
  const [host, setHost] = useState("");
  const [isMissing, setIsMissing] = useState(false);
  const [isStarting, setIsStarting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    if (isConnected && !settings) void readModelSettings();
  }, [isConnected, settings]);
  const isAway = isConnected && hasLoaded && usesLmStudio && isOnline === false;
  useEffect(() => {
    if (isAway) void api.getSettings().then(({ lm_studio_url }) => setHost(new URL(lm_studio_url).hostname)).catch(() => {});
  }, [isAway]);

  if (!isConnected || !hasLoaded || !usesLmStudio || isOnline === undefined) return null;
  if (isOnline) return rows.length ? null : <div className="start-model"><span>No models on this computer yet. Download one in LM Studio.</span></div>;
  const isFar = host !== "" && !isHere(host);
  const start = async () => {
    if (isMissing) return openExternalUrl(DOWNLOAD_PAGE);
    setIsStarting(true);
    setProblem(null);
    try {
      const { status } = await api.startLmStudio();
      setIsMissing(status === "missing");
      if (status === "failed") setProblem("Couldn’t start LM Studio. Open it yourself, then start its server.");
      await refresh();
    } catch (error) {
      setProblem(wordsOf(error));
    }
    setIsStarting(false);
  };
  return (
    <div className="start-model" role="status">
      <span>
        {problem ?? (isFar ? `LM Studio on ${host} isn’t responding. Check its address in Settings.` : `LM Studio isn’t ${isMissing ? "installed" : "running"}. Hypergravity uses it to run models on this computer.`)}
      </span>
      {!isFar && <Pill disabled={isStarting} onClick={() => void start()}>{isStarting ? "Starting" : isMissing ? "Get LM Studio" : "Start LM Studio"}</Pill>}
    </div>
  );
}
