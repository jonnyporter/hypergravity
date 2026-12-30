/** What always lies over the page while it is there. A small menu could slip between the points. */
const LAYERS = "[data-popover], [role=menu], [role=dialog]";
const POINTS = 7;
/** The handle that makes the panel wider reaches a little into the page. */
const INSET = 6;
const OFTEN = 60;

function isCovered(element: HTMLElement, area: DOMRect): boolean {
  if (document.querySelector("dialog[open]")) return true;
  for (const layer of document.querySelectorAll(LAYERS)) {
    const its = layer.getBoundingClientRect();
    if (!layer.contains(element) && its.width > 0 && its.right > area.left && its.left < area.right && its.bottom > area.top && its.top < area.bottom) return true;
  }
  for (let row = 0; row < POINTS; row += 1) {
    for (let column = 0; column < POINTS; column += 1) {
      const x = area.left + INSET + ((area.width - 2 * INSET) * column) / (POINTS - 1);
      const y = area.top + INSET + ((area.height - 2 * INSET) * row) / (POINTS - 1);
      const top = document.elementFromPoint(x, y);
      if (top && !element.contains(top) && !top.contains(element)) return true;
    }
  }
  return false;
}

/**
 * The browser of Preview stands above the page of the app, so nothing of the app can lie over it.
 * This says where its place is, and when something covers it, until the returned function is called.
 */
export function watchPlace(element: HTMLElement, tell: (area: DOMRect, isCovered: boolean) => void): () => void {
  let timer: number | undefined;
  let isDragged = false;
  const look = () => {
    window.clearTimeout(timer);
    timer = undefined;
    const area = element.getBoundingClientRect();
    tell(area, isDragged || isCovered(element, area));
  };
  const soon = () => {
    timer ??= window.setTimeout(look, OFTEN);
  };
  // What opens is a child of the body or a dialog. The rest of the page changes all the time.
  const onChange = (changes: MutationRecord[]) =>
    changes.some(({ target, attributeName }) => target === document.body || attributeName === "open") ? look() : soon();
  const watch = new MutationObserver(onChange);
  watch.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["open", "hidden", "class", "style"] });
  const sizes = new ResizeObserver(look);
  sizes.observe(element);

  const onDrag = (event: DragEvent) => {
    const is = event.type === "dragenter" || event.type === "dragstart" || (event.type === "dragleave" && event.relatedTarget !== null);
    if (is === isDragged) return;
    isDragged = is;
    look();
  };
  const drags = ["dragstart", "dragenter", "dragleave", "dragend", "drop"] as const;
  const moves = ["resize", "transitionend", "animationend"] as const;
  drags.forEach((name) => window.addEventListener(name, onDrag, true));
  moves.forEach((name) => window.addEventListener(name, look, true));
  look();
  return () => {
    window.clearTimeout(timer);
    watch.disconnect();
    sizes.disconnect();
    drags.forEach((name) => window.removeEventListener(name, onDrag, true));
    moves.forEach((name) => window.removeEventListener(name, look, true));
  };
}
