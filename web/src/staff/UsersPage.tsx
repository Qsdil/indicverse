import { useEffect, useRef, useState, type FormEvent } from "react";
import { flushSync } from "react-dom";
import { useTranslation } from "react-i18next";
import { useCopy } from "../components/CopyCitation";
import { filledFields, SelectField, TextField } from "./Fields";
import { useAction, useLoad } from "./hooks";
import {
  Badge,
  ConfirmButton,
  DataTable,
  DateTime,
  DoneText,
  ErrorText,
  FormPanel,
  Part,
} from "./PageParts";
import { PageTitle } from "./PageTitle";
import { useStaffRequest, useStaffUser } from "./session";
import { AREAS } from "./values";

const ROLES = ["reader", "reviewer", "expert", "developer", "superadmin"];
const AREA_ROLES = ["reviewer", "expert", "developer"];
const MIN_PASSWORD = 12;

interface StaffUser {
  id: string;
  email: string;
  display_name: string;
  is_active: boolean;
  roles: { role: string; area: string | null }[];
}

interface ApiKey {
  id: string;
  name: string;
  prefix: string;
  created_at: string;
  revoked_at: string | null;
}

interface RoleRow {
  key: number;
  role: string;
  area: string;
}

// The first role has the fewest permissions.
const FIRST_ROLE: RoleRow = { key: 0, role: "reader", area: "" };

function UserForm({ onCreated }: { onCreated: (user: StaffUser) => void }) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const action = useAction({
    email_exists: "staff.users.emailExists",
    invalid_role: "staff.users.invalidRole",
  });
  const [rows, setRows] = useState([FIRST_ROLE]);
  const nextKey = useRef(1);
  const addButton = useRef<HTMLButtonElement>(null);

  function change(key: number, values: Partial<RoleRow>) {
    setRows(rows.map((row) => (row.key === key ? { ...row, ...values } : row)));
  }

  function remove(key: number) {
    setRows(rows.filter((row) => row.key !== key));
    addButton.current?.focus();
  }

  function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    void action.run(async () => {
      const user = await request<StaffUser>("/api/v1/users", {
        method: "POST",
        body: JSON.stringify({
          ...filledFields(data, ["display_name", "email"]),
          // A space can be a part of the password.
          password: data.get("password"),
          roles: rows.map(({ role, area }) => ({
            role,
            area: AREA_ROLES.includes(role) ? area : null,
          })),
        }),
      });
      form.reset();
      setRows([FIRST_ROLE]);
      onCreated(user);
    });
  }

  return (
    <form className="staff-entry" aria-label={t("staff.users.add")} onSubmit={create}>
      <div className="staff-fields">
        <TextField label={t("staff.users.name")} name="display_name" required maxLength={200} autoComplete="off" />
        <TextField label={t("staff.users.email")} name="email" type="email" required maxLength={320} autoComplete="off" />
        <TextField
          label={t("staff.users.password", { count: MIN_PASSWORD })}
          name="password"
          type="password"
          required
          minLength={MIN_PASSWORD}
          maxLength={200}
          autoComplete="new-password"
        />
      </div>
      {rows.map(({ key, role, area }, index) => (
        <fieldset key={key} className="staff-role">
          <legend>{t("staff.users.roleNumber", { number: index + 1 })}</legend>
          <SelectField
            label={t("staff.users.role")}
            value={role}
            // eslint-disable-next-line jsx-a11y/no-autofocus -- A new role field gets the focus after the user adds it.
            autoFocus={key !== FIRST_ROLE.key}
            onChange={(event) => change(key, { role: event.target.value })}
            options={ROLES.map((value) => ({ value, text: t(`staff.roles.${value}`) }))}
          />
          {AREA_ROLES.includes(role) ? (
            <SelectField
              label={t("staff.area")}
              choose
              value={area}
              onChange={(event) => change(key, { area: event.target.value })}
              options={AREAS.map((value) => ({ value, text: t(`staff.areas.${value}`) }))}
            />
          ) : null}
          {rows.length > 1 ? (
            <button type="button" className="button-secondary" onClick={() => remove(key)}>
              {t("staff.users.removeRole", { number: index + 1 })}
            </button>
          ) : null}
        </fieldset>
      ))}
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
      <div className="staff-actions">
        <button type="submit" className="button-primary" aria-busy={action.busy}>
          {t("staff.users.create")}
        </button>
        <button
          ref={addButton}
          type="button"
          className="button-secondary"
          onClick={() => setRows([...rows, { ...FIRST_ROLE, key: nextKey.current++ }])}
        >
          {t("staff.users.addRole")}
        </button>
      </div>
    </form>
  );
}

function UsersPart() {
  const { t } = useTranslation();
  const me = useStaffUser();
  const request = useStaffRequest();
  const users = useLoad<StaffUser[]>("/api/v1/users");
  const [created, setCreated] = useState<string | null>(null);

  async function deactivate(id: string) {
    const changed = await request<StaffUser>(`/api/v1/users/${id}/deactivate`, { method: "POST" });
    users.update((list) => list.map((user) => (user.id === id ? changed : user)));
  }

  return (
    <>
      <Part title={t("staff.pages.users")} load={users}>
        {(list) =>
          list.length === 0 ? (
            <p>{t("staff.users.empty")}</p>
          ) : (
            <DataTable
              title={t("staff.pages.users")}
              columns={[
                t("staff.users.name"),
                t("staff.users.email"),
                t("staff.users.roles"),
                t("staff.users.state"),
                t("staff.users.action"),
              ]}
            >
              {list.map((user) => (
                <tr key={user.id}>
                  <th scope="row">{user.display_name}</th>
                  <td>{user.email}</td>
                  <td>
                    <ul className="staff-plain-list">
                      {user.roles.map(({ role, area }) => (
                        <li key={`${role} ${area}`}>
                          {area
                            ? t("staff.users.roleInArea", {
                                role: t(`staff.roles.${role}`),
                                area: t(`staff.areas.${area}`),
                              })
                            : t(`staff.roles.${role}`)}
                        </li>
                      ))}
                    </ul>
                  </td>
                  <td>
                    <Badge kind={user.is_active ? "plain" : "closed"}>
                      {t(user.is_active ? "staff.users.active" : "staff.users.notActive")}
                    </Badge>
                  </td>
                  <td>
                    {user.id === me.id ? (
                      t("staff.you")
                    ) : user.is_active ? (
                      <ConfirmButton
                        label={t("staff.users.deactivate")}
                        question={t("staff.users.deactivateEffect", { name: user.display_name })}
                        confirmLabel={t("staff.users.deactivateName", { name: user.display_name })}
                        onConfirm={() => deactivate(user.id)}
                      />
                    ) : null}
                  </td>
                </tr>
              ))}
            </DataTable>
          )
        }
      </Part>
      <FormPanel title={t("staff.users.add")}>
        <UserForm
          onCreated={(user) => {
            users.update((list) => [...list, user]);
            setCreated(user.display_name);
          }}
        />
      </FormPanel>
      <DoneText>{created ? t("staff.users.created", { name: created }) : null}</DoneText>
    </>
  );
}

/** Show the new key. The key is only in the state of the page. */
function NewKey({ value, onHide }: { value: string; onHide: () => void }) {
  const { t } = useTranslation();
  const { status, copy } = useCopy(value);
  return (
    <div className="staff-new-key">
      <code className="staff-key" translate="no">
        {value}
      </code>
      <div className="staff-actions">
        <button type="button" className="button-primary" onClick={copy}>
          {t("staff.keys.copy")}
        </button>
        <button type="button" className="button-secondary" onClick={onHide}>
          {t("staff.keys.hide")}
        </button>
        <span role="status">
          {status === "copied" ? t("citation.copied") : null}
          {status === "failed" ? t("staff.keys.copyFailed") : null}
        </span>
      </div>
    </div>
  );
}

function KeysPart() {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const keys = useLoad<ApiKey[]>("/api/v1/api-keys");
  const action = useAction();
  const [secret, setSecret] = useState<string | null>(null);
  const nameField = useRef<HTMLInputElement>(null);

  // The browser can keep the page and show it again after Back. Remove the key before that.
  // An answer that comes while the page is hidden must not show its key.
  const hidden = useRef(false);
  useEffect(() => {
    const clear = () => {
      hidden.current = true;
      flushSync(() => setSecret(null));
    };
    const show = () => {
      hidden.current = false;
    };
    window.addEventListener("pagehide", clear);
    window.addEventListener("pageshow", show);
    return () => {
      window.removeEventListener("pagehide", clear);
      window.removeEventListener("pageshow", show);
    };
  }, []);

  function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const body = JSON.stringify(filledFields(new FormData(form), ["name"]));
    void action.run(async () => {
      const { key } = await request<{ key: string }>("/api/v1/api-keys", { method: "POST", body });
      if (!hidden.current) setSecret(key);
      form.reset();
      keys.reload();
    });
  }

  async function revoke(id: string) {
    const changed = await request<ApiKey>(`/api/v1/api-keys/${id}/revoke`, { method: "POST" });
    keys.update((list) => list.map((key) => (key.id === id ? changed : key)));
  }

  return (
    <>
      <Part title={t("staff.keys.title")} load={keys}>
        {(list) =>
          list.length === 0 ? (
            <p>{t("staff.keys.empty")}</p>
          ) : (
            <DataTable
              title={t("staff.keys.title")}
              columns={[
                t("staff.keys.name"),
                t("staff.keys.prefix"),
                t("staff.keys.created"),
                t("staff.users.state"),
                t("staff.users.action"),
              ]}
            >
              {list.map((key) => (
                <tr key={key.id}>
                  <th scope="row">{key.name}</th>
                  <td translate="no">{key.prefix}</td>
                  <td className="staff-nowrap">
                    <DateTime value={key.created_at} />
                  </td>
                  <td>
                    <Badge kind={key.revoked_at ? "closed" : "plain"}>
                      {t(key.revoked_at ? "staff.keys.revoked" : "staff.users.active")}
                    </Badge>{" "}
                    {key.revoked_at ? <DateTime value={key.revoked_at} /> : null}
                  </td>
                  <td>
                    {key.revoked_at ? null : (
                      <ConfirmButton
                        label={t("staff.keys.revoke")}
                        question={t("staff.keys.revokeEffect", { name: key.name })}
                        confirmLabel={t("staff.keys.revokeName", { name: key.name })}
                        onConfirm={() => revoke(key.id)}
                      />
                    )}
                  </td>
                </tr>
              ))}
            </DataTable>
          )
        }
      </Part>
      <form className="staff-entry staff-keys-form" aria-label={t("staff.keys.create")} onSubmit={create}>
        <TextField
          ref={nameField}
          label={t("staff.keys.keyName")}
          name="name"
          required
          maxLength={200}
          autoComplete="off"
        />
        <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
        <button type="submit" className="button-primary" aria-busy={action.busy}>
          {t("staff.keys.create")}
        </button>
      </form>
      <DoneText>{secret ? t("staff.keys.once") : null}</DoneText>
      {secret ? (
        <NewKey
          key={secret}
          value={secret}
          onHide={() => {
            setSecret(null);
            nameField.current?.focus();
          }}
        />
      ) : null}
    </>
  );
}

export function UsersPage() {
  const { t } = useTranslation();
  return (
    <>
      <PageTitle title={t("staff.pages.users")} />
      <UsersPart />
      <KeysPart />
    </>
  );
}
