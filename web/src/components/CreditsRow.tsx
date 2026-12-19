import { useTranslation } from "react-i18next";
import { NOT_STATED, type QuoteCredits } from "../api/types";
import "./CreditsRow.css";

export function CreditsRow({ credits }: { credits: QuoteCredits }) {
  const { t } = useTranslation();
  const stated = (value: string) => (value === NOT_STATED ? t("notStated") : value);
  const items = [
    t("credits.edition", { value: stated(credits.edition) }),
    t("credits.translator", { value: stated(credits.translator) }),
    t("credits.approver", { value: stated(credits.approver) }),
    t("credits.version", { value: credits.version }),
  ];
  return <p className="credits-row">{items.join(" · ")}</p>;
}
