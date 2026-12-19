import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import "./CopyCitation.css";

const COPIED_MS = 2000;

/** Copy a text, and give the result. The result "copied" ends after 2 seconds. */
export function useCopy(text: string) {
  const [state, setState] = useState<{ status: "idle" | "copied" | "failed" }>({ status: "idle" });

  // Each copy sets a new object, so that a second click starts the time again.
  useEffect(() => {
    if (state.status !== "copied") return;
    const timer = setTimeout(() => setState({ status: "idle" }), COPIED_MS);
    return () => clearTimeout(timer);
  }, [state]);

  async function copy() {
    try {
      // The clipboard object is missing when the page does not use HTTPS.
      await navigator.clipboard.writeText(text);
      setState({ status: "copied" });
    } catch {
      setState({ status: "failed" });
    }
  }

  return { status: state.status, copy: () => void copy() };
}

export function CopyCitation({ citation }: { citation: string }) {
  const { t } = useTranslation();
  const { status, copy } = useCopy(citation);

  return (
    <div className="copy-citation">
      <button type="button" className="button-primary" onClick={copy}>
        {t("citation.copy")}
      </button>
      <div className="copy-citation-status" role="status">
        {status === "copied" ? t("citation.copied") : null}
        {status === "failed" ? (
          <>
            <p>{t("citation.failed")}</p>
            <p className="copy-citation-text">{citation}</p>
          </>
        ) : null}
      </div>
    </div>
  );
}
