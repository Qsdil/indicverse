import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { setLanguage, type Language } from "../i18n";
import "./TopBar.css";

const LANGUAGES: Language[] = ["en", "hi"];

export function Wordmark() {
  const { t } = useTranslation();
  return (
    <Link className="wordmark" to="/" aria-label={`${t("app.nameDev")} ${t("app.name")}`}>
      <span className="wordmark-dev" lang="hi" aria-hidden="true">
        {t("app.nameDev")}
      </span>
      <span className="wordmark-latin" lang="en" aria-hidden="true">
        {t("app.name")}
      </span>
    </Link>
  );
}

export function LanguageSwitch() {
  const { t, i18n } = useTranslation();
  return (
    <div className="lang-switch" role="group" aria-label={t("language.label")}>
      {LANGUAGES.map((language) => (
        <button
          key={language}
          type="button"
          lang={language}
          aria-pressed={i18n.language === language}
          onClick={() => void setLanguage(language)}
        >
          {t(`language.${language}`)}
        </button>
      ))}
    </div>
  );
}

export function TopBar() {
  return (
    <header className="top-bar">
      <Wordmark />
      <LanguageSwitch />
    </header>
  );
}
