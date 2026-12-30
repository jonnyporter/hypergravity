import { useEffect, useRef, useState } from "react";
import { questionOf } from "../../model/computer";
import { win } from "../../state/window";
import type { ApprovalRequest } from "../../types/hypergravity";

/** Long enough to notice that something moved under the pointer, too short to wait for. */
const DELAY = 600;

/** Off in the moment in which something new appears, so that a click meant for something else does not allow it. */
export function useArmed(id: string): boolean {
  const [armed, setArmed] = useState<string | null>(null);
  useEffect(() => {
    const timer = window.setTimeout(() => setArmed(id), DELAY);
    return () => window.clearTimeout(timer);
  }, [id]);
  return armed === id;
}

export const isFileChange = (approval: ApprovalRequest): boolean => approval.tool_name === "edit_file" || approval.tool_name === "write_file";

const opened = new Set<string>();

/** A change to a file opens by itself, once. Commands wait in the conversation. What was answered goes away. */
export function useWaiting(approval: ApprovalRequest | undefined): void {
  const last = useRef<string>(undefined);
  useEffect(() => {
    const before = last.current;
    last.current = approval?.id;
    const open = win.get().approval;
    if (open && (approval ? open !== approval.id : before)) win.set({ approval: null });
    if (approval && isFileChange(approval) && !opened.has(approval.id)) {
      opened.add(approval.id);
      win.set({ approval: approval.id });
    }
  }, [approval?.id]);
}

/** A newer question about the same step takes the place of the one that is open. */
export function useNewerQuestion(shown: ApprovalRequest | undefined, pending: ApprovalRequest[]): void {
  const last = useRef(shown);
  useEffect(() => {
    const old = last.current;
    const newer = old && !shown ? pending.findLast((one) => one.tool_call_id === old.tool_call_id && questionOf(one)) : undefined;
    if (newer) win.set({ approval: newer.id });
    last.current = shown ?? newer;
  }, [shown, pending]);
}
