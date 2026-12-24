import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router";
import { SelectField, TextField } from "./Fields";
import { useLoad } from "./hooks";
import { DataTable, DateTime, Part, Stated } from "./PageParts";
import { PageTitle } from "./PageTitle";

const LIMIT = 100;
// The target types that the backend writes to the audit log.
const TARGET_TYPES = [
  "source",
  "edition",
  "file",
  "page",
  "passage",
  "translation",
  "commentary",
  "dictionary",
  "node",
  "link",
  "forge_draft",
  "area",
  "answer_path",
  "test_set",
  "review_item",
  "release",
  "user",
  "api_key",
];

interface AuditEntry {
  id: number;
  at: string;
  actor_id: string | null;
  actor_name?: string | null;
  actor_role: string | null;
  action: string;
  target_type: string;
  target_id: string;
  reason: string | null;
}

function filters(type: string, id: string): URLSearchParams {
  const query = new URLSearchParams();
  if (type) query.set("target_type", type);
  if (id) query.set("target_id", id);
  return query;
}

export function AuditPage() {
  const { t } = useTranslation();
  const [search, setSearch] = useSearchParams();
  const type = search.get("target_type") ?? "";
  const id = search.get("target_id") ?? "";
  const query = filters(type, id).toString();
  const load = useLoad<AuditEntry[]>(`/api/v1/audit?limit=${LIMIT}${query ? `&${query}` : ""}`);

  // The fields follow the URL, for example after the Back button.
  const [entry, setEntry] = useState({ query, type, id });
  if (entry.query !== query) setEntry({ query, type, id });

  function apply(event: FormEvent) {
    event.preventDefault();
    setSearch(filters(entry.type, entry.id.trim()));
  }

  return (
    <>
      <PageTitle title={t("staff.pages.audit")} />
      <form className="staff-filters" onSubmit={apply}>
        <SelectField
          label={t("staff.audit.targetType")}
          value={entry.type}
          onChange={(event) => setEntry({ ...entry, type: event.target.value })}
          options={[
            { value: "", text: t("staff.audit.all") },
            ...TARGET_TYPES.map((value) => ({ value, text: t(`staff.targets.${value}`) })),
          ]}
        />
        <TextField
          label={t("staff.audit.targetId")}
          value={entry.id}
          onChange={(event) => setEntry({ ...entry, id: event.target.value })}
          optional={false}
          autoComplete="off"
          spellCheck={false}
        />
        <button type="submit" className="button-primary">
          {t("staff.audit.filter")}
        </button>
      </form>
      <Part title={t("staff.audit.entries")} load={load}>
        {(entries) =>
          entries.length === 0 ? (
            <p>{t(query ? "staff.audit.noMatch" : "staff.audit.empty")}</p>
          ) : (
            <>
              <DataTable
                title={t("staff.audit.entries")}
                columns={[
                  t("staff.audit.date"),
                  t("staff.audit.action"),
                  t("staff.audit.target"),
                  t("staff.audit.actor"),
                  t("staff.audit.reason"),
                ]}
              >
                {entries.map((row) => (
                  <tr key={row.id}>
                    <td className="staff-nowrap">
                      <DateTime value={row.at} />
                    </td>
                    <td translate="no">{row.action}</td>
                    <td>
                      {t(`staff.targets.${row.target_type}`, { defaultValue: row.target_type })}
                      <span className="staff-id">{row.target_id}</span>
                    </td>
                    <td>
                      {row.actor_name ? <span>{row.actor_name} </span> : null}
                      {row.actor_role ? (
                        <span className={row.actor_name ? "staff-muted" : undefined}>
                          {t(`staff.roles.${row.actor_role}`, { defaultValue: row.actor_role })}
                        </span>
                      ) : row.actor_name ? null : (
                        t(row.actor_id ? "staff.audit.user" : "staff.audit.system")
                      )}
                      {row.actor_id ? <span className="staff-id">{row.actor_id}</span> : null}
                    </td>
                    <td>
                      <Stated value={row.reason} />
                    </td>
                  </tr>
                ))}
              </DataTable>
              {entries.length === LIMIT ? <p>{t("staff.audit.limit", { limit: LIMIT })}</p> : null}
            </>
          )
        }
      </Part>
    </>
  );
}
