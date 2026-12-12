/** Light / dark appearance. Kept in this computer's browser storage, applied before first paint by index.html. */
export type ThemeChoice = "light" | "dark" | "system";

const KEY = "appearance";
const media = window.matchMedia("(prefers-color-scheme: dark)");

export function getTheme(): ThemeChoice {
  const v = localStorage.getItem(KEY);
  return v === "light" || v === "dark" ? v : "system";
}

function apply(choice: ThemeChoice) {
  const dark = choice === "dark" || (choice === "system" && media.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}

export function setTheme(choice: ThemeChoice) {
  if (choice === "system") localStorage.removeItem(KEY);
  else localStorage.setItem(KEY, choice);
  apply(choice);
}

/** Follow Windows when the choice is "Match Windows". */
export function watchSystemTheme() {
  apply(getTheme());
  media.addEventListener("change", () => apply(getTheme()));
}
