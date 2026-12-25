// Light or dark is the one thing this page keeps in browser storage. It says nothing about the vault.
import { useSyncExternalStore } from "react";

export type Theme = "light" | "dark";
const KEY = "secure-hub-theme";
const listeners = new Set<() => void>();

const stored = localStorage.getItem(KEY);
let theme: Theme = stored === "light" || stored === "dark" ? stored
  : matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
const apply = () => document.documentElement.classList.toggle("dark", theme === "dark");
apply();

export function setTheme(next: Theme) {
  theme = next;
  localStorage.setItem(KEY, next);
  apply();
  for (const listener of listeners) listener();
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};
export const useTheme = () => useSyncExternalStore(subscribe, () => theme);
