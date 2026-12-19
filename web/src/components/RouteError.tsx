import { useTranslation } from "react-i18next";

/** React keeps a failed import, so only a new load of the document can try again. */
export function RouteError() {
  const { t } = useTranslation();
  return (
    <main>
      <p role="alert">{t("staff.loadFailed")}</p>
      <button type="button" className="button-primary" onClick={() => window.location.reload()}>
        {t("staff.reload")}
      </button>
    </main>
  );
}
