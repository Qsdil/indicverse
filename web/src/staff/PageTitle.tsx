import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router";

interface PageTitleProps {
  title: string;
  /** Use false on a page where a field has autoFocus. */
  focus?: boolean;
}

/** The h1 and the document title of a staff page. It gets the focus after a page change. */
export function PageTitle({ title, focus = true }: PageTitleProps) {
  const { t } = useTranslation();
  const { pathname } = useLocation();
  const heading = useRef<HTMLHeadingElement>(null);
  const full = `${title} | ${t("app.name")}`;

  useEffect(() => {
    document.title = full;
  }, [full]);

  // The path starts this effect. A language change must not move the focus.
  useEffect(() => {
    if (focus) heading.current?.focus();
  }, [pathname, focus]);

  return (
    <h1 ref={heading} tabIndex={-1}>
      {title}
    </h1>
  );
}
