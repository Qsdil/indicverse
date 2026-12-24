import { useTranslation } from "react-i18next";
import { Navigate, Outlet, useLocation } from "react-router";
import { Loading } from "../components/Loading";
import { SiteMenu } from "../components/SiteMenu";
import { TopBar } from "../components/TopBar";
import { ForgeDraftPage } from "../staff/ForgeDraftPage";
import { ForgePage } from "../staff/ForgePage";
import { loginReason, StaffSessionContext, useMe, type AuthState } from "../staff/session";
import { LoadError, LogoutButton } from "../staff/StaffParts";
import "./Reader.css";

/** The Rule Forge of a reader. The staff pages show the same page in their own layout. */
export function ReaderForge() {
  return (
    <main className="reader-page">
      <ForgePage />
    </main>
  );
}

export function ReaderDraft() {
  return (
    <main className="reader-page">
      <ForgeDraftPage />
    </main>
  );
}

export { AskPage } from "./AskPage";
export { MyRulesPage } from "./MyRulesPage";

/** Show the reader pages to each user who is logged in. The server also decides. */
export function ReaderLayout() {
  const { t } = useTranslation();
  const { pathname: from } = useLocation();
  const { state, reload, refresh } = useMe();

  const reason = state.status === "error" ? loginReason(state.error) : null;
  if (reason) {
    return <Navigate to="/staff/login" replace state={{ from, reason } satisfies AuthState} />;
  }
  return (
    <>
      <TopBar />
      <SiteMenu
        links={[
          { to: "/my-rules", text: t("menu.myRules") },
          { to: "/forge", text: t("menu.forge") },
        ]}
      >
        {state.status === "done" ? <LogoutButton from={from} /> : null}
      </SiteMenu>
      {state.status === "done" ? (
        <StaffSessionContext value={{ me: state.me, from, refresh }}>
          <Outlet />
        </StaffSessionContext>
      ) : (
        <main>
          {state.status === "error" ? (
            <LoadError error={state.error} onRetry={reload} />
          ) : (
            <Loading />
          )}
        </main>
      )}
    </>
  );
}
