import { useTranslation } from "react-i18next";
import { Link, Navigate, Outlet, useLocation } from "react-router";
import { Loading } from "../components/Loading";
import { PageTitle } from "./PageTitle";
import { isStaff, loginReason, StaffSessionContext, useMe, type AuthState } from "./session";
import { LoadError, LogoutButton, StaffGate } from "./StaffParts";

function NoAccess() {
  const { t } = useTranslation();
  return (
    <StaffGate>
      <PageTitle title={t("staff.noAccess")} />
      <Link to="/ask">{t("menu.ask")}</Link>
      <LogoutButton />
    </StaffGate>
  );
}

/** Show the staff pages only to a staff user who passed the TOTP check. The server also decides. */
export function RequireStaff() {
  const { pathname, search, hash } = useLocation();
  const from = pathname + search + hash;
  const { state, reload, refresh } = useMe();

  if (state.status === "done") {
    const { me } = state;
    if (!isStaff(me)) return <NoAccess />;
    if (!me.totp_passed) {
      return <Navigate to="/staff/totp" replace state={{ from } satisfies AuthState} />;
    }
    return (
      <StaffSessionContext value={{ me, from, refresh }}>
        <Outlet />
      </StaffSessionContext>
    );
  }
  if (state.status === "error") {
    const reason = loginReason(state.error);
    if (reason) {
      return <Navigate to="/staff/login" replace state={{ from, reason } satisfies AuthState} />;
    }
    return (
      <StaffGate>
        <LoadError error={state.error} onRetry={reload} />
      </StaffGate>
    );
  }
  return (
    <StaffGate>
      <Loading />
    </StaffGate>
  );
}
