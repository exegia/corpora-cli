// Sizes that follow the terminal window.
import { windowSize } from "nsh";

export const compact = () => windowSize().width < 800;

// At the terminal's default cell size the rail grows from 22 to 26 columns.
export const railWidth = () => Math.min(208, Math.max(176, windowSize().width * 0.20));

export function headerPath(path: string, versionLength: number) {
  const limit = Math.max(2, Math.floor(windowSize().width / 8) - versionLength - 14);
  return path.length > limit ? "…" + path.slice(1 - limit) : path;
}
