/**
 * Light, dark or system theme, shared by the app (ui/app) and the dashboard (ui/dashboard).
 *
 * The choice lives in localStorage under THEME_KEY ("system" removes it) and is applied as
 * `data-theme` on <html>; the stylesheets define both palettes and follow the OS when the
 * attribute is absent. Each index.html applies the saved choice in an inline <head> script
 * before first paint, so a page never flashes the other theme. Pages of the same origin (other
 * tabs, the dashboard embedded in the app) follow a change through the `storage` event.
 *
 * No imports: each UI passes its own icon factory, so this file needs no packages.
 */

export type Theme = "light" | "dark" | "system";
export type ThemeIcon = "sun" | "moon" | "monitor";

export const THEME_KEY = "gitforge-theme";

export const THEMES: readonly { value: Theme; label: string; icon: ThemeIcon }[] = [
  { value: "light", label: "Light", icon: "sun" },
  { value: "dark", label: "Dark", icon: "moon" },
  { value: "system", label: "System", icon: "monitor" },
];

export function parseTheme(value: string | null | undefined): Theme {
  return value === "light" || value === "dark" ? value : "system";
}

export function savedTheme(): Theme {
  try {
    return parseTheme(localStorage.getItem(THEME_KEY));
  } catch {
    return "system"; // storage blocked
  }
}

function saveTheme(theme: Theme): void {
  try {
    if (theme === "system") localStorage.removeItem(THEME_KEY);
    else localStorage.setItem(THEME_KEY, theme);
  } catch {
    // storage blocked (private window): the choice lasts for this page only
  }
}

export function applyTheme(theme: Theme): void {
  if (theme === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
}

/** Fill `container` with a Light / Dark / System switch and keep it in step with the page. */
export function mountThemeSwitch(
  container: HTMLElement,
  icon: (name: ThemeIcon, size: number) => SVGElement,
): void {
  container.classList.add("theme-switch");
  container.setAttribute("role", "group");
  container.setAttribute("aria-label", "Color theme");
  const buttons = THEMES.map(({ value, label, icon: name }) => {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.theme = value;
    button.title = value === "system" ? "Match the system setting" : `${label} mode`;
    button.setAttribute("aria-label", value === "system" ? "System theme" : `${label} mode`);
    button.append(icon(name, 15));
    button.addEventListener("click", () => {
      saveTheme(value);
      show(value);
    });
    return button;
  });
  container.replaceChildren(...buttons);

  const show = (theme: Theme): void => {
    applyTheme(theme);
    for (const button of buttons) {
      button.setAttribute("aria-pressed", String(button.dataset.theme === theme));
    }
  };
  show(savedTheme());
  window.addEventListener("storage", (event) => {
    if (event.key === THEME_KEY || event.key === null) show(parseTheme(event.newValue));
  });
}
