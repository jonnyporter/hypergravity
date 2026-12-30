import { useEffect, useState } from "react";
import { HomeStage } from "../components/HomeStage";
import { TopBar } from "../components/TopBar";
import { useHelperProblem } from "../components/composer/HelperState";
import { useApp } from "../state/app";

/** What is being waited for, in the bar of the page until everything is there. */
function OpeningLine() {
  const isConnected = useApp((state) => state.isConnected);
  const hasLoaded = useApp((state) => state.hasLoaded);
  const hasProblem = useHelperProblem() !== null;
  const [isSlow, setIsSlow] = useState(false);
  useEffect(() => {
    setIsSlow(false);
    const timer = window.setTimeout(() => setIsSlow(true), 5000);
    return () => window.clearTimeout(timer);
  }, [isConnected, hasLoaded]);
  if (hasLoaded || hasProblem) return null;
  const words = isConnected
    ? isSlow ? "Waiting for your work to load" : "Loading your work"
    : isSlow ? "Waiting for Hypergravity on this computer to respond" : "Connecting to Hypergravity on this computer";
  return <span className="start-opening" role="status">{words}</span>;
}

export function StartPage() {
  return (
    <div className="hg-column-page">
      <TopBar rule={false}><OpeningLine /></TopBar>
      <div className="start-page"><HomeStage /></div>
    </div>
  );
}
