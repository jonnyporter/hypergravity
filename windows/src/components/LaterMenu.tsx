import { useEffect, useRef, useState } from "react";
import { laterChoices } from "../model/sessions";
import { useApp } from "../state/app";
import { setLater } from "../state/commands";
import { useWindow, win } from "../state/window";
import { Menu, type MenuEntry } from "./mac";

/** The choices of Later where the pointer is, for whoever asked with the keys. */
export function LaterMenu() {
  const id = useWindow((state) => state.puttingAside);
  const session = useApp((state) => (id ? (state.sessions.find((one) => one.id === id) ?? state.details[id]?.session) : undefined));
  const pointer = useRef({ x: window.innerWidth / 2, y: window.innerHeight / 3 });
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  useEffect(() => {
    const follow = ({ clientX: x, clientY: y }: PointerEvent) => (pointer.current = { x, y });
    window.addEventListener("pointermove", follow, { passive: true });
    return () => window.removeEventListener("pointermove", follow);
  }, []);
  useEffect(() => setAt(id ? { ...pointer.current } : null), [id]);
  if (!session) return null;
  const entries: MenuEntry[] = [
    ...(session.later_until ? [{ title: "Bring back", onChoose: () => void setLater(session, "off") }] : []),
    ...laterChoices().map((choice) => ({ title: choice.title, onChoose: () => void setLater(session, choice.value()) })),
  ];
  return <Menu at={at} entries={entries} onClose={() => win.set({ puttingAside: null })} />;
}
