// Sizes that follow the terminal window.
import { windowSize } from "./widgets";

export const compact = () => windowSize().width < 100;

// At the terminal's default cell size the rail grows from 22 to 26 columns.
export const railWidth = () => Math.min(26, Math.max(22, Math.floor(windowSize().width * 0.20)));

export function headerPath(path: string, versionLength: number) {
  const limit = Math.max(2, windowSize().width - versionLength - 14);
  return path.length > limit ? "…" + path.slice(1 - limit) : path;
}
