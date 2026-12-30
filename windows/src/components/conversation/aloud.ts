import { liveSentences } from "../../model/speechScript";
import { PageVoice } from "../../state/reader";
import { Store } from "../../state/store";

const voice = new PageVoice();
const aloud = new Store<{ session: string | null; problem: { session: string; text: string } | null }>({ session: null, problem: null });
let turn = 0;

export const useAloud = () => aloud.use((state) => state);
export const putAwayAloud = (): void => aloud.set({ problem: null });

/** Reads an answer aloud, or stops where this session is being read already. */
export function toggleAloud(session: string, text: string): void {
  const isReading = aloud.get().session === session;
  const mine = (turn += 1);
  voice.stop();
  aloud.set({ session: null, problem: null });
  if (isReading) return;
  const sentences = liveSentences(text, true);
  if (!sentences.length) return aloud.set({ problem: { session, text: "Nothing to read aloud yet." } });
  aloud.set({ session });
  const say = (index: number): void => {
    if (index >= sentences.length) return aloud.set({ session: null });
    const isSaid = voice.say(sentences[index], (isDone) => {
      if (mine !== turn) return;
      if (isDone) say(index + 1);
      else fail();
    });
    if (!isSaid) fail();
  };
  const fail = () => aloud.set({ session: null, problem: { session, text: "No system voice is available to read this aloud." } });
  say(0);
}
