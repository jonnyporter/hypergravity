import { createContext } from "react";

/** What the parts of a conversation can ask of the session around them. */
export interface Around {
  sessionId: string;
  /** Off while the PC does not answer, so that nothing old looks as if it were happening now. */
  isInReach: boolean;
  /** Undo for a step that emptied a file. */
  putBack?: (callId: string) => void;
  /** Opens the session of an agent that this one has asked. */
  openAsked?: (sessionId: string) => void;
  openAgents?: (callId: string | null) => void;
}

export const AroundContext = createContext<Around>({ sessionId: "", isInReach: true });
