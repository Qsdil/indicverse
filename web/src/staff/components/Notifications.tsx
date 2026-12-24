import { useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useLocation } from "react-router";
import type { Notice } from "../../api/bin";
import { Loading } from "../../components/Loading";
import { useAction, useLoad } from "../hooks";
import { Badge, DateTime, ErrorText } from "../PageParts";
import { errorKey, hasRole, PAGE_ROLES, useStaffRequest, useStaffUser } from "../session";
import "../Bin.css";

const PATH = "/api/v1/notifications";
/** The server marks this number of notices in one request. */
const MAX_IDS = 200;

/** The notices of the user in the staff bar. */
export function Notifications() {
  const { t } = useTranslation();
  const id = useId();
  const me = useStaffUser();
  const { pathname } = useLocation();
  const button = useRef<HTMLButtonElement>(null);
  // The list closes when the user opens a different page.
  const [openOn, setOpenOn] = useState<string | null>(null);
  const open = openOn === pathname;
  const { data, error, reload, update } = useLoad<Notice[]>(PATH);
  const request = useStaffRequest();
  const action = useAction();
  const unread = (data ?? []).filter(({ read_at }) => read_at === null);
  // Only these roles can open the bin.
  const bin = hasRole(me, PAGE_ROLES.bin);

  function markRead() {
    void action.run(async () => {
      const body = JSON.stringify({ ids: unread.slice(0, MAX_IDS).map(({ id: notice }) => notice) });
      const next = await request<Notice[]>(`${PATH}/read`, { method: "POST", body });
      update(() => next);
      // The button of this action goes away.
      button.current?.focus();
    });
  }

  function close() {
    setOpenOn(null);
    button.current?.focus();
  }

  return (
    // eslint-disable-next-line jsx-a11y/no-static-element-interactions -- The box only catches Escape from the controls inside it.
    <div
      className="staff-notices"
      onKeyDown={(event) => {
        if (event.key === "Escape" && open) close();
      }}
    >
      <button
        ref={button}
        type="button"
        className="staff-logout"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => {
          if (!open) reload();
          setOpenOn(open ? null : pathname);
        }}
      >
        <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
          <path d="M4 11V7a4 4 0 0 1 8 0v4l1 1.5H3zM6.5 14h3" />
        </svg>
        {data ? t("notices.count", { count: unread.length }) : t("notices.title")}
      </button>
      {open ? (
        <div id={id} className="staff-notice-panel">
          <ErrorText>{error === undefined ? null : t(errorKey(error))}</ErrorText>
          {data === undefined && error === undefined ? <Loading /> : null}
          <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
          {unread.length > 0 ? (
            <button type="button" className="button-secondary" aria-busy={action.busy} onClick={markRead}>
              {t("notices.markRead")}
            </button>
          ) : null}
          {data?.length === 0 ? <p>{t("notices.none")}</p> : null}
          {data && data.length > 0 ? (
            <ul aria-label={t("notices.title")}>
              {data.map((notice) => (
                <li key={notice.id}>
                  <p>
                    {notice.kind === "reference_deleted"
                      ? t("notices.deleted", { ref: notice.data.ref, rules: notice.data.rules })
                      : t("notices.other", { kind: notice.kind })}
                  </p>
                  <p className="staff-meta">
                    {notice.read_at === null ? <Badge kind="pending">{t("notices.new")}</Badge> : null}
                    <DateTime value={notice.created_at} />
                    <Link className="staff-link" to={bin ? "/staff/bin" : "/staff/updates"} onClick={() => setOpenOn(null)}>
                      {t(bin ? "notices.openBin" : "notices.openUpdates")}
                    </Link>
                  </p>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
