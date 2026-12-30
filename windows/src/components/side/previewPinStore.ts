import { Store } from "../../state/store";
import type { MessagePin } from "../../types/hypergravity";

/** Elements that somebody pointed at in Preview. They go along with the next message of the session. */
export const MOST_PINS = 8;

const NONE: MessagePin[] = [];
const pins = new Store<Record<string, MessagePin[]>>({});

export const pinsOf = (sessionId: string): MessagePin[] => pins.get()[sessionId] ?? NONE;
export const usePins = (sessionId: string): MessagePin[] => pins.use((all) => all[sessionId]) ?? NONE;
export const putPinsOf = (sessionId: string, next: MessagePin[]): void => pins.set({ [sessionId]: next });
