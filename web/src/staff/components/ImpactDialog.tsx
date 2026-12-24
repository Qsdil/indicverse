import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import type { BinItemType, Effect, Impact } from "../../api/bin";
import { useAction, useLoad, useStored, type ErrorTexts } from "../hooks";
import { Badge, ErrorText, Part } from "../PageParts";
import { hasCode, useStaffRequest, useStaffUser } from "../session";
import "../Bin.css";

interface DialogProps {
  title: string;
  /** Escape does not close the dialog while a request runs. */
  busy: boolean;
  onClose: () => void;
  children: ReactNode;
}

/** A modal dialog. The title gets the focus, and the opening control gets it back. */
export function Dialog({ title, busy, onClose, children }: DialogProps) {
  const id = useId();
  const box = useRef<HTMLDialogElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    const dialog = box.current!;
    const opener = document.activeElement;
    dialog.showModal();
    heading.current?.focus();
    return () => {
      dialog.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    };
  }, []);

  return (
    <dialog
      ref={box}
      className="staff-dialog"
      aria-labelledby={id}
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
      // A browser can close the dialog without a cancel event that the page can stop.
      onClose={() => {
        if (box.current?.open) return;
        // The request continues, so the user must see its result.
        if (busy) box.current?.showModal();
        else onClose();
      }}
    >
      <h2 id={id} ref={heading} tabIndex={-1}>
        {title}
      </h2>
      {children}
    </dialog>
  );
}

interface ReasonDialogProps {
  title: string;
  reasonLabel: string;
  confirmLabel: string;
  /** The key of the reason in the storage of the tab. */
  storageKey: string;
  /** False while the page does not have all that the user must read. */
  ready?: boolean;
  errors?: ErrorTexts;
  /** What occurs next, and other fields. */
  children: ReactNode;
  onConfirm: (reason: string) => Promise<void>;
  onClose: () => void;
}

/** A dialog for an action that needs a reason. The reason stays until the server has it. */
export function ReasonDialog(props: ReasonDialogProps) {
  const { title, reasonLabel, confirmLabel, storageKey, ready = true, errors, children } = props;
  const { t } = useTranslation();
  const id = useId();
  const me = useStaffUser();
  const [reason, setReason, clear] = useStored(`jg.reason.${me.id}.${storageKey}`, () => "");
  const action = useAction(errors);
  const field = useRef<HTMLTextAreaElement>(null);
  const possible = ready && reason.trim() !== "";

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!possible) return;
    void action.run(async () => {
      try {
        await props.onConfirm(reason.trim());
      } catch (error) {
        // The button can be disabled now, and then it loses the focus.
        field.current?.focus();
        throw error;
      }
      clear();
    });
  }

  return (
    <Dialog title={title} busy={action.busy} onClose={props.onClose}>
      <form className="staff-dialog-form" onSubmit={submit}>
        {children}
        <div className="staff-field">
          <label htmlFor={id}>{reasonLabel}</label>
          {/* A text that the user types during the request would go away. */}
          <textarea
            ref={field}
            id={id}
            rows={3}
            maxLength={2000}
            required
            readOnly={action.busy}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </div>
        <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
        <div className="staff-actions">
          <button type="submit" className="button-danger" disabled={!possible} aria-busy={action.busy}>
            {confirmLabel}
          </button>
          <button
            type="button"
            className="button-secondary"
            aria-disabled={action.busy}
            onClick={() => {
              if (!action.busy) props.onClose();
            }}
          >
            {t("staff.cancel")}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

const EFFECT_ICONS = { suspended: "closed", stale: "pending", deleted: "closed" } as const;

/** The items that a delete changes, each with its effect in words. */
export function EffectList({ label, effects, linked }: { label: string; effects: Effect[]; linked?: boolean }) {
  const { t } = useTranslation();
  return (
    <ul className="staff-plain-list" aria-label={label}>
      {effects.map((entry) => {
        const name = entry.code
          ? `${entry.code} v${entry.version}`
          : `${t(`staff.types.${entry.type}`)} ${entry.item_id?.slice(0, 8)}`;
        return (
          <li key={entry.code ?? entry.item_id} className="staff-effect">
            {linked && entry.code ? (
              <Link className="staff-link" to={`/staff/updates?code=${encodeURIComponent(entry.code)}`}>
                {name}
              </Link>
            ) : (
              <span translate="no">{name}</span>
            )}{" "}
            <Badge kind={EFFECT_ICONS[entry.effect]}>{t(`bin.effect.${entry.effect}`)}</Badge>
          </li>
        );
      })}
    </ul>
  );
}

const ERRORS = {
  impact_changed: "bin.error.impactChanged",
  already_deleted: "bin.error.alreadyDeleted",
  reason_has_content: "bin.error.reasonHasText",
  forbidden: "updates.error.forbidden",
};

export interface DeleteTarget {
  type: BinItemType;
  id: string;
  ref: string;
}

interface ImpactDialogProps {
  target: DeleteTarget;
  onDeleted: () => void;
  onClose: () => void;
}

/** The impact list before a delete. The delete sends the token of the list that the user saw. */
export function ImpactDialog({ target, onDeleted, onClose }: ImpactDialogProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const load = useLoad<Impact>(`/api/v1/bin/impact/${target.type}/${target.id}`);
  // The token that the server refused. The user must see a new list first.
  const [refused, setRefused] = useState<string | null>(null);

  async function remove(reason: string) {
    const token = load.data!.token;
    const body = JSON.stringify({ item_type: target.type, item_id: target.id, reason, impact_token: token });
    try {
      await request("/api/v1/bin", { method: "POST", body });
    } catch (error) {
      if (hasCode(error, "impact_changed")) {
        setRefused(token);
        load.reload();
      }
      throw error;
    }
    onDeleted();
  }

  return (
    <ReasonDialog
      title={t(`bin.deleteTitle.${target.type}`, { ref: target.ref })}
      reasonLabel={t("bin.deleteReason")}
      confirmLabel={t("bin.move")}
      storageKey={`delete.${target.id}`}
      ready={load.data !== undefined && load.data.token !== refused}
      errors={ERRORS}
      onConfirm={remove}
      onClose={onClose}
    >
      <p>{t("bin.deleteNext")}</p>
      {target.type === "passage" ? <p>{t("bin.verseNotes")}</p> : null}
      <Part title={t("bin.impact")} load={load}>
        {(impact) => (
          <>
            {impact.rules.length === 0 ? (
              <p>{t("bin.noRules")}</p>
            ) : (
              <EffectList label={t("bin.rules")} effects={impact.rules} />
            )}
            {impact.summaries.length > 0 ? (
              <EffectList label={t("bin.others")} effects={impact.summaries} />
            ) : null}
            <p>{t("bin.links", { count: impact.links.length })}</p>
            <p>{t("bin.answers", { count: impact.answers })}</p>
            <p>{t("bin.personal", { count: impact.personal_rules })}</p>
            <p>{t("bin.drafts", { count: impact.drafts })}</p>
          </>
        )}
      </Part>
      <p className="staff-muted">{t("bin.noText")}</p>
    </ReasonDialog>
  );
}
