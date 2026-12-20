import { useTranslation } from "react-i18next";
import { useRouteError } from "react-router";

/** Browsers use these words when a file of the application does not load. */
const LOAD_FAILURE =
  /dynamically imported module|importing a module script|loading chunk|load failed/i;

/** Look at the error and at the errors that it wraps. */
function isLoadFailure(error: unknown): boolean {
  if (!(error instanceof Error)) return false;
  return LOAD_FAILURE.test(error.message) || isLoadFailure(error.cause);
}

/** React keeps a failed import, so only a new load of the document can try again. */
export function RouteError() {
  const { t } = useTranslation();
  const error = useRouteError();
  const key = isLoadFailure(error) ? "staff.loadFailed" : "staff.renderFailed";
  return (
    <main>
      <p role="alert">{t(key)}</p>
      <button
        type="button"
        className="button-primary"
        onClick={() => window.location.reload()}
      >
        {t("staff.reload")}
      </button>
    </main>
  );
}
