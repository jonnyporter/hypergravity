import { useEffect, useMemo, useRef } from "react";
import type { ChatMessage } from "../../types/hypergravity";
import { isLook } from "../conversation/stepWords";
import { changesOf } from "./changesWork";
import { useSaves } from "./openFiles";
import type { PreviewReloads } from "./previewReloads";

/** An agent that looks at the preview changes no file, and would lose the page it just looked at. */
const mayChange = (name: string): boolean => !isLook(name) && !name.startsWith("browser_");

/** Loads the page again shortly after an agent changed a file, and later after the person did. */
export function useReloads(reloads: PreviewReloads, sessionId: string, messages: ChatMessage[], isOn: boolean): void {
  const writes = useMemo(
    () => messages.slice(-4).reduce((sum, message) => sum + (message.tool_calls ?? []).filter((call) => call.status === "completed" && mayChange(call.name)).length, 0),
    [messages],
  );
  const saves = useSaves({ session: sessionId });
  const files = changesOf(sessionId);
  const tree = files.use((state) => state.changes?.tree);
  const isReading = files.use((state) => state.isLoading);
  const heard = useRef({ writes, saves });
  const known = useRef(tree);
  /** A change that is dealt with and that the files haven't been read after. */
  const isKnown = useRef(false);

  useEffect(() => {
    reloads.turn(isOn);
    return () => reloads.cancel();
  }, [reloads, isOn]);
  useEffect(() => {
    const before = heard.current;
    heard.current = { writes, saves };
    if (writes > before.writes) reloads.noteChange("agent");
    if (saves > before.saves) reloads.noteChange("person");
    isKnown.current ||= writes > before.writes || saves > before.saves;
  }, [reloads, writes, saves]);
  // What the files tell later on is only news if nobody said it before.
  useEffect(() => {
    if (isReading) return;
    if (known.current && tree && tree !== known.current && !isKnown.current) reloads.noteChange("agent");
    known.current = tree;
    isKnown.current = false;
  }, [reloads, tree, isReading]);
}
