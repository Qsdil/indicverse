import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import { readSaved, save } from "../storage";
import en from "./en.json";
import hi from "./hi.json";

export type Language = "en" | "hi";
export const LANG_KEY = "jg.lang";

export function detectLanguage(navigatorLanguage: string): Language {
  const saved = readSaved(LANG_KEY);
  if (saved === "en" || saved === "hi") return saved;
  return navigatorLanguage.toLowerCase().startsWith("hi") ? "hi" : "en";
}

export async function setLanguage(language: Language): Promise<void> {
  save(LANG_KEY, language);
  await i18n.changeLanguage(language);
}

const initial = detectLanguage(navigator.language);

void i18n.use(initReactI18next).init({
  resources: { en: { translation: en }, hi: { translation: hi } },
  lng: initial,
  fallbackLng: "en",
  initAsync: false,
  interpolation: { escapeValue: false },
});

document.documentElement.lang = initial;
i18n.on("languageChanged", (language) => {
  document.documentElement.lang = language;
});

export default i18n;
