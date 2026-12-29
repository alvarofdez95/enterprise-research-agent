import { createContext, useContext } from "react";

import { TRANSLATIONS, type Locale, type TranslationDictionary } from "./translations";

export type ThemeMode = "light" | "dark";

export interface PreferencesContextValue {
  theme: ThemeMode;
  setTheme: (next: ThemeMode) => void;
  toggleTheme: () => void;
  locale: Locale;
  setLocale: (next: Locale) => void;
  toggleLocale: () => void;
  t: TranslationDictionary;
}

export const PreferencesContext = createContext<PreferencesContextValue | null>(null);

const FALLBACK_PREFERENCES: PreferencesContextValue = {
  theme: "light",
  setTheme: () => {},
  toggleTheme: () => {},
  locale: "en",
  setLocale: () => {},
  toggleLocale: () => {},
  t: TRANSLATIONS.en,
};

export function usePreferences(): PreferencesContextValue {
  const ctx = useContext(PreferencesContext);
  return ctx ?? FALLBACK_PREFERENCES;
}
