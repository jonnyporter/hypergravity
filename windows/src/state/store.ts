import { useSyncExternalStore } from "react";

/** One object that every part of a window reads. A change replaces it, so equal parts stay equal. */
export class Store<T extends object> {
  private listeners = new Set<() => void>();
  constructor(private value: T) {}

  get = (): T => this.value;

  set = (patch: Partial<T> | ((now: T) => Partial<T>)): void => {
    const next = typeof patch === "function" ? patch(this.value) : patch;
    if (Object.entries(next).every(([key, one]) => Object.is(this.value[key as keyof T], one))) return;
    this.value = { ...this.value, ...next };
    this.listeners.forEach((listener) => listener());
  };

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  /** `pick` must return a part of the state itself, not something made for this call. */
  use = <Part>(pick: (state: T) => Part): Part => useSyncExternalStore(this.subscribe, () => pick(this.value));
}
