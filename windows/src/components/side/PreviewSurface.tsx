import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { PreviewPlace } from "../../api/native";
import { names } from "./parts";
import { watchPlace } from "./previewCover";
import type { PreviewSize, PreviewWork } from "./previewWork";
import { Preview as Words } from "./words";

const SCREENS: Record<PreviewSize, { width: number; height: number } | null> = { window: null, tablet: { width: 768, height: 1024 }, phone: { width: 390, height: 844 } };
const FOCUSABLE = "a[href], button:not(:disabled), input:not(:disabled), textarea:not(:disabled), select:not(:disabled), [tabindex]:not([tabindex='-1'])";
/** The browser goes after this time, even if its picture only comes later. */
const PATIENCE = 400;

/** Gives the cursor to what stands before or after an element. */
function moveOn(from: HTMLElement, isBack: boolean): void {
  const all = [...document.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((one) => one === from || one.checkVisibility({ visibilityProperty: true }));
  const at = all.indexOf(from) + (isBack ? -1 : 1);
  (all.at(at % all.length) ?? from).focus();
}

/**
 * The place of the browser. It is a window of its own above the page of the app, so a still picture
 * takes its place while something of the app covers it. A tablet or a phone keeps its size and gets
 * smaller as a whole.
 */
export function PreviewSurface({ work, isGone }: { work: PreviewWork; isGone: boolean }) {
  const { isOpen, url, size, zoom, isPointing, lastFrame } = work.use((state) => state);
  const box = useRef<HTMLDivElement>(null);
  const frame = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState({ width: 1, height: 1 });
  const [isHeld, setHeld] = useState(false);
  const [still, setStill] = useState<string | null>(null);

  useLayoutEffect(() => {
    const measure = () => setRoom({ width: Math.max(1, box.current!.clientWidth), height: Math.max(1, box.current!.clientHeight) });
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(box.current!);
    return () => watch.disconnect();
  }, []);

  const target = SCREENS[size] ?? room;
  const scale = Math.min(1, room.width / target.width, room.height / target.height);
  const isLit = isPointing || isHeld;
  const edge = isLit || size !== "window" ? 1 : 0;
  const isThere = isOpen && url !== null && !isGone;

  const shape = useRef({ edge, scale, zoom, isThere });
  shape.current = { edge, scale, zoom, isThere };
  const look = useRef(() => {});

  useEffect(() => {
    let told = "";
    let turn = 0;
    let covered = false;
    let area = new DOMRect();
    const put = (isFree: boolean) => {
      const now = shape.current;
      const dots = window.devicePixelRatio;
      const [left, top] = [Math.round((area.left + now.edge) * dots), Math.round((area.top + now.edge) * dots)];
      const place: PreviewPlace = {
        x: left,
        y: top,
        width: Math.round((area.right - now.edge) * dots) - left,
        height: Math.round((area.bottom - now.edge) * dots) - top,
        zoom: (now.scale * now.zoom) / 100,
        isShown: now.isThere && isFree,
      };
      const text = JSON.stringify(place);
      if (text === told) return;
      told = text;
      work.tell("place", { place });
    };
    const showStill = async (mine: number) => {
      const picture = await work.picture({ edge: 4096, quality: 0.9 });
      if (!picture || mine !== turn) return;
      const image = new Image();
      image.src = picture.dataUrl;
      await image.decode().catch(() => {});
      if (mine === turn) setStill(picture.dataUrl);
    };
    const cover = async (mine: number) => {
      if (shape.current.isThere) await Promise.race([showStill(mine), new Promise((done) => window.setTimeout(done, PATIENCE))]);
      if (mine !== turn) return;
      // The picture is on the screen before the browser goes.
      requestAnimationFrame(() => requestAnimationFrame(() => mine === turn && put(false)));
    };
    const take = (next: DOMRect, isCovered: boolean) => {
      area = next;
      if (isCovered === covered) return put(!covered);
      covered = isCovered;
      turn += 1;
      const mine = turn;
      if (covered) return void cover(mine);
      put(true);
      window.setTimeout(() => mine === turn && setStill(null), 120);
    };
    look.current = () => take(frame.current!.getBoundingClientRect(), covered);
    return watchPlace(frame.current!, take);
  }, [work]);
  useLayoutEffect(() => look.current(), [edge, scale, zoom, isThere, room]);

  // Alt shows what can be pointed at, wherever the cursor is.
  useEffect(() => {
    const hold = (on: boolean) => {
      setHeld(on);
      work.tell("hold", { on });
    };
    const onKey = (event: KeyboardEvent) => event.key === "Alt" && !event.repeat && hold(event.type === "keydown");
    const onBlur = () => hold(false);
    window.addEventListener("keydown", onKey);
    window.addEventListener("keyup", onKey);
    window.addEventListener("blur", onBlur);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("keyup", onKey);
      window.removeEventListener("blur", onBlur);
    };
  }, [work]);

  // Tab goes into the page and out of it again.
  useEffect(() => {
    let way: { isBack: boolean; at: number } | null = null;
    const onTab = (event: KeyboardEvent) => {
      way = event.key === "Tab" ? { isBack: event.shiftKey, at: event.timeStamp } : null;
    };
    const onFocus = (event: FocusEvent) => {
      if (way && event.timeStamp - way.at < 200 && shape.current.isThere) work.tell("focus", { back: way.isBack });
      way = null;
    };
    const element = frame.current!;
    work.onLeave = (isBack) => moveOn(element, isBack);
    window.addEventListener("keydown", onTab, true);
    element.addEventListener("focus", onFocus);
    return () => {
      work.onLeave = () => {};
      window.removeEventListener("keydown", onTab, true);
      element.removeEventListener("focus", onFocus);
    };
  }, [work]);

  const picture = isGone ? lastFrame : still;
  return (
    <div ref={box} className="preview-surface" hidden={url === null}>
      <div
        ref={frame}
        className={names("preview-screen", edge > 0 && "has-edge", isLit && "is-lit", isGone && "is-gone")}
        style={{ width: Math.round(target.width * scale), height: Math.round(target.height * scale) }}
        role="group"
        aria-label={Words.title}
        tabIndex={isThere ? 0 : -1}
      >
        {picture && <img src={picture} alt="" draggable={false} />}
      </div>
    </div>
  );
}
