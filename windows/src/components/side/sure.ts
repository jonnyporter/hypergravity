import { askSure } from "../../state/window";
import { sureFromApiError } from "../SureModal";

/**
 * Does something that the helper may want confirmed first, with the facts it names. The answer is
 * undefined if the person said no.
 */
export async function act<T>(question: { title: string; confirmLabel: string; destructive?: boolean }, run: (code?: string) => Promise<T>): Promise<T | undefined> {
  try {
    return await run("");
  } catch (error) {
    return new Promise((resolve, reject) => {
      const request = sureFromApiError(error, question, async (code) => resolve(await run(code)));
      if (request) askSure({ ...request, onCancel: () => resolve(undefined) });
      else reject(error);
    });
  }
}
