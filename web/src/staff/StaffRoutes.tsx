import type { ComponentType } from "react";
import { useTranslation } from "react-i18next";
import { Navigate, Route, Routes } from "react-router";
import { AuditPage } from "./AuditPage";
import { IntakePage } from "./IntakePage";
import { LoginPage } from "./LoginPage";
import { PageTextPage } from "./PageTextPage";
import { PageTitle } from "./PageTitle";
import { ReadingPage } from "./ReadingPage";
import { RegisterPage } from "./RegisterPage";
import { ReleasesPage } from "./ReleasesPage";
import { RequireStaff } from "./RequireStaff";
import { ReviewPage } from "./ReviewPage";
import { hasRole, PAGE_ROLES, useStaffUser, type StaffPage } from "./session";
import { StaffLayout } from "./StaffLayout";
import { TotpPage } from "./TotpPage";
import { UsersPage } from "./UsersPage";

const PAGES: Record<StaffPage, ComponentType> = {
  register: RegisterPage,
  intake: IntakePage,
  review: ReviewPage,
  reading: ReadingPage,
  releases: ReleasesPage,
  audit: AuditPage,
  users: UsersPage,
};

/** Open a page only to the roles that the server permits. The server also decides. */
function GuardedPage({ page }: { page: StaffPage }) {
  const { t } = useTranslation();
  const Page = PAGES[page];
  return hasRole(useStaffUser(), PAGE_ROLES[page]) ? (
    <Page />
  ) : (
    <PageTitle title={t("staff.noPageAccess")} />
  );
}

function NotFound() {
  const { t } = useTranslation();
  return <PageTitle title={t("staff.notFound")} />;
}

/** All the pages below /staff. The router loads this file only for a staff path. */
export function StaffRoutes() {
  return (
    <Routes>
      <Route path="login" element={<LoginPage />} />
      <Route path="totp" element={<TotpPage />} />
      <Route element={<RequireStaff />}>
        <Route element={<StaffLayout />}>
          <Route index element={<Navigate to="/staff/register" replace />} />
          <Route path="register" element={<GuardedPage page="register" />} />
          <Route path="intake" element={<GuardedPage page="intake" />} />
          <Route path="review" element={<GuardedPage page="review" />} />
          {/* Each staff role can read and save the text of a page. */}
          <Route path="pages/:pageId/text" element={<PageTextPage />} />
          <Route path="reading" element={<GuardedPage page="reading" />} />
          <Route path="releases" element={<GuardedPage page="releases" />} />
          <Route path="audit" element={<GuardedPage page="audit" />} />
          <Route path="users" element={<GuardedPage page="users" />} />
          <Route path="*" element={<NotFound />} />
        </Route>
      </Route>
    </Routes>
  );
}
