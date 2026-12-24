import { useTranslation } from "react-i18next";
import { NavLink, Outlet } from "react-router";
import { Notifications } from "./components/Notifications";
import { hasRole, PAGE_ROLES, useStaffUser, type StaffPage } from "./session";
import { LogoutButton, StaffBar } from "./StaffParts";

const PAGES = Object.keys(PAGE_ROLES) as StaffPage[];

export function StaffLayout() {
  const { t } = useTranslation();
  const me = useStaffUser();
  const pages = PAGES.filter((page) => hasRole(me, PAGE_ROLES[page]));
  return (
    <>
      <StaffBar userName={me.display_name}>
        <Notifications />
        <LogoutButton />
      </StaffBar>
      <div className="staff-body">
        <nav className="staff-menu" aria-label={t("staff.menu")}>
          <ul>
            {pages.map((page) => (
              <li key={page}>
                <NavLink to={`/staff/${page}`}>{t(`staff.pages.${page}`)}</NavLink>
              </li>
            ))}
          </ul>
        </nav>
        <main className="staff-main">
          <Outlet />
        </main>
      </div>
    </>
  );
}
