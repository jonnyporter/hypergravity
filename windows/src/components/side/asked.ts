import { useCallback, useEffect, useSyncExternalStore } from "react";
import { api } from "../../api/client";
import type { Work } from "../../types/hypergravity";
import type { AskedAnswer } from "../conversation/AskedLine";
import { liveOf } from "../conversation/live";

/** Whether finished work has what was asked for, and who would read it. The session keeps it, and hears how a check goes on. */
export function useAsked(sessionId: string, work: Work | null): { asked: AskedAnswer | null; check: () => Promise<void> } {
  const live = liveOf(sessionId);
  const asked = useSyncExternalStore(live.subscribe, () => live.get().asked);
  const tree = JSON.stringify([work?.changes, work?.why]);
  useEffect(() => {
    let isOld = false;
    api.getSessionAsked(sessionId).then((answer) => !isOld && live.set({ asked: answer as AskedAnswer })).catch(() => {});
    return () => {
      isOld = true;
    };
  }, [live, sessionId, tree]);
  const check = useCallback(async () => {
    try {
      live.set({ asked: (await api.checkSessionAsked(sessionId)) as AskedAnswer });
    } catch {
      // The row above the message box says why.
    }
  }, [live, sessionId]);
  return { asked, check };
}
