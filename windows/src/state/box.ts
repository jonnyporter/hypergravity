import { Store } from "./store";

/** What other parts of the window ask of the message box in front. */
export const box = new Store<{ whoRequest: number }>({ whoRequest: 0 });

/** Opens the chooser of agents and models. */
export const askWho = (): void => box.set((now) => ({ whoRequest: now.whoRequest + 1 }));
