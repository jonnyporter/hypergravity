import { stopApps, useActiveApps } from "../state/activeApps";
import { Pill } from "./mac";
import "../styles/conversation.css";

/** While agents work in other apps: which ones, and the way to stop them. */
export function ComputerStopBar() {
  const names = useActiveApps().map((one) => one.name || "Work in other apps");
  if (!names.length) return null;
  return (
    <div className="talk-stop-bar">
      <span title={names.join(", ")}>{names.join(", ")}</span>
      <Pill icon="stop" onClick={() => void stopApps()}>{names.length > 1 ? "Stop all" : "Stop"}</Pill>
    </div>
  );
}
