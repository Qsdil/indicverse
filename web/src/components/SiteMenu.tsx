import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { NavLink } from "react-router";
import "./SiteMenu.css";

interface SiteMenuProps {
  /** More links, for a user who is logged in. */
  links?: { to: string; text: string }[];
  /** The user controls. */
  children?: ReactNode;
}

/** The row below the top bar of the public pages and of the reader pages. */
export function SiteMenu({ links = [], children }: SiteMenuProps) {
  const { t } = useTranslation();
  const all = [{ to: "/", text: t("menu.quote") }, { to: "/ask", text: t("menu.ask") }, ...links];
  return (
    <div className="site-menu">
      <nav aria-label={t("menu.label")}>
        <ul>
          {all.map(({ to, text }) => (
            <li key={to}>
              <NavLink to={to} end>
                {text}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      {children}
    </div>
  );
}
