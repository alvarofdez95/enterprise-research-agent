import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import { TRANSLATIONS, type Locale } from "./translations";
import { PreferencesContext, type PreferencesContextValue, type ThemeMode } from "./usePreferences";

interface PreferencesProviderProps {
  children: ReactNode;
  initialTheme?: ThemeMode;
  initialLocale?: Locale;
}

/**
 * Manages UI theme (light/dark) and language (EN/ES) strictly in memory without touching
 * localStorage/sessionStorage so auth-hygiene invariants remain spotless.
 */
export function PreferencesProvider({
  children,
  initialTheme = "light",
  initialLocale = "en",
}: PreferencesProviderProps) {
  const [theme, setTheme] = useState<ThemeMode>(initialTheme);
  const [locale, setLocale] = useState<Locale>(initialLocale);

  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle("dark", theme === "dark");
    root.dataset.theme = theme;
  }, [theme]);

  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);

  const toggleTheme = useCallback(() => {
    setTheme((prev) => (prev === "dark" ? "light" : "dark"));
  }, []);

  const toggleLocale = useCallback(() => {
    setLocale((prev) => (prev === "en" ? "es" : "en"));
  }, []);

  const value = useMemo<PreferencesContextValue>(
    () => ({
      theme,
      setTheme,
      toggleTheme,
      locale,
      setLocale,
      toggleLocale,
      t: TRANSLATIONS[locale],
    }),
    [theme, locale, toggleTheme, toggleLocale],
  );

  return <PreferencesContext.Provider value={value}>{children}</PreferencesContext.Provider>;
}
