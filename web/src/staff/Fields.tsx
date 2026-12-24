import { useId, type ComponentProps } from "react";
import { useTranslation } from "react-i18next";

interface LabelProps {
  label: string;
}

interface TextFieldProps extends LabelProps, ComponentProps<"input"> {
  /** The label says that the field is optional. */
  optional?: boolean;
}

export function TextField({ label, required, optional = !required, ...input }: TextFieldProps) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <div className="staff-field">
      <label htmlFor={id}>{optional ? t("staff.optional", { label }) : label}</label>
      {/* The pattern refuses a value that has only spaces. */}
      <input id={id} required={required} pattern={required ? ".*\\S.*" : undefined} {...input} />
    </div>
  );
}

export function NoteField({ label, ...input }: LabelProps & ComponentProps<"textarea">) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <div className="staff-field">
      <label htmlFor={id}>{t("staff.optional", { label })}</label>
      <textarea id={id} rows={2} maxLength={2000} {...input} />
    </div>
  );
}

interface SelectFieldProps extends LabelProps, ComponentProps<"select"> {
  options: { value: string; text: string; disabled?: boolean }[];
  /** Start with no value, so that the user must select one. */
  choose?: boolean;
}

export function SelectField({ label, options, choose, ...select }: SelectFieldProps) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <div className="staff-field">
      <label htmlFor={id}>{label}</label>
      <select id={id} required={choose} {...select}>
        {choose ? <option value="">{t("staff.choose")}</option> : null}
        {options.map(({ value, text, disabled }) => (
          <option key={value} value={value} disabled={disabled}>
            {text}
          </option>
        ))}
      </select>
    </div>
  );
}

export function CheckField({ label, ...input }: LabelProps & ComponentProps<"input">) {
  return (
    <label className="staff-check">
      <input type="checkbox" {...input} />
      <span>{label}</span>
    </label>
  );
}

/** Give the text of a field. A field that is not text gives an empty string. */
export function formText(data: FormData, name: string): string {
  const value = data.get(name);
  return typeof value === "string" ? value : "";
}

/** Give the fields that have a value. The server uses its own value for an empty field. */
export function filledFields(data: FormData, names: string[]): Record<string, string> {
  const filled = names.map((name): [string, string] => [name, formText(data, name).trim()]);
  return Object.fromEntries(filled.filter(([, value]) => value));
}
