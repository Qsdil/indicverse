import { useTranslation } from "react-i18next";
import type { ItemDetail } from "../api/knowledge";
import type { Load } from "./hooks";
import { DateTime, ErrorText, Stated } from "./PageParts";
import { errorKey, useStaffUser } from "./session";

/** The start of the reason of a version that a book study wrote (backend study/service.py). */
const STUDY = "Study run.";
export const isStudyReason = (reason: string | null | undefined) => reason?.startsWith(STUDY) ?? false;

interface WritersProps {
  load: Load<ItemDetail>;
  /** Also tell the rule of the second person, if a book study made the item. */
  withRule?: boolean;
}

/** The person who wrote each version. The API gives only the id of a person. */
export function Writers({ load, withRule }: WritersProps) {
  const { t } = useTranslation();
  const me = useStaffUser();
  if (load.error !== undefined) return <ErrorText>{t(errorKey(load.error))}</ErrorText>;
  if (!load.data) return null;
  const { versions } = load.data;
  return (
    <>
      <ul className="staff-decisions" aria-label={t("staff.study.writers")}>
        {versions.map(({ version, created_by, created_at, reason }) => (
          <li key={version}>
            <strong>{t("staff.version", { version })}</strong> ·{" "}
            {created_by === me.id ? t("staff.you") : t("staff.study.person", { id: created_by })} ·{" "}
            <DateTime value={created_at} />
            <p>
              {t("staff.review.reason")} <Stated value={reason} />
            </p>
          </li>
        ))}
      </ul>
      {withRule && isStudyReason(versions[0]?.reason) ? <p>{t("staff.study.secondPerson")}</p> : null}
    </>
  );
}
