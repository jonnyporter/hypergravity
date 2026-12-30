/**
 * Does something again and again while the window is seen. The pause starts when the last round has ended,
 * so a slow answer is never overtaken by the next question. Returns what ends it.
 */
export function again(pause: number, work: () => Promise<unknown>, isSeen = () => document.visibilityState === "visible"): () => void {
  let timer: ReturnType<typeof setTimeout>;
  let isOver = false;
  const wait = () => {
    timer = setTimeout(async () => {
      if (isSeen()) await work().catch(() => undefined);
      if (!isOver) wait();
    }, pause);
  };
  wait();
  return () => {
    isOver = true;
    clearTimeout(timer);
  };
}
