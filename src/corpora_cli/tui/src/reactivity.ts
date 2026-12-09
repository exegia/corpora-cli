import { createSignal, onCleanup } from "solid-js";

export interface Signal<T> {
  (): T;
  set(value: T): void;
  update(updater: (value: T) => T): void;
}

export function signal<T>(initial: T): Signal<T> {
  const [read, write] = createSignal(initial);
  return Object.assign(read, {
    set: (value: T) => { write(() => value); },
    update: (updater: (value: T) => T) => { write(updater); },
  });
}

export const cleanup = onCleanup;
export const colorScheme = signal<"light" | "dark">("dark");
export const setColorScheme = colorScheme.set;
