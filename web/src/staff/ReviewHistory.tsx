import { useTranslation } from "react-i18next";
import { useLoad } from "./hooks";
import { Badge, DateTime, Part, Stated } from "./PageParts";
import { STATE_ICONS, type ReviewItem } from "./review";

/** The JSON of GET /api/v1/passages/{item_id}/versions. */
interface PassageVersion {
  version: number;
  status: string;
  text_dev: string;
  created_at: string;
  /** Why the editor made this version. */
  change_reason: string | null;
  released_at: string | null;
  decided_at: string | null;
  decision_note: string | null;
}

/** Why a version is old: a reviewer rejected it, or a newer version is there. */
type End<T> = { kind: "rejected" } | { kind: "replaced" | "newer"; by: T };

// A version with one of these states had a release. "stale" is still in use.
const HAD_RELEASE = ["released", "stale", "replaced", "suspended", "purged"];

/** Give null for a version that is not old. A released version stays public until a new release. */
export function endOf<T extends { version: number; status: string }>(row: T, versions: T[]): End<T> | null {
  if (row.status === "rejected") return { kind: "rejected" };
  if (row.status === "released" || row.status === "stale") return null;
  const newer = versions
    .filter(({ version }) => version > row.version)
    .sort((a, b) => a.version - b.version);
  if (row.status === "replaced") {
    // Only a released version replaces a version. A rejected version between them did not.
    const by = newer.find(({ status }) => HAD_RELEASE.includes(status));
    return by ? { kind: "replaced", by } : null;
  }
  // A rejected version did not replace this version, so it does not make this version old.
  const last = newer.filter(({ status }) => status !== "rejected").at(-1);
  return last ? { kind: "newer", by: last } : null;
}

function MaybeDate({ value }: { value: string | null }) {
  return value ? <DateTime value={value} /> : <Stated value={null} />;
}

/** The reason and the date of the end of a version. */
function EndText({ end, row }: { end: End<PassageVersion>; row: PassageVersion }) {
  const { t } = useTranslation();
  if (end.kind === "rejected") {
    return (
      <p>
        {t("staff.review.rejectedReason")} <Stated value={row.decision_note} /> ·{" "}
        {t("staff.review.date")} <MaybeDate value={row.decided_at} />
      </p>
    );
  }
  const { version, change_reason, created_at, released_at } = end.by;
  const released = end.kind === "replaced";
  return (
    <p>
      {t(`staff.review.${end.kind}`, { version })} {t("staff.review.reason")}{" "}
      <Stated value={change_reason} /> ·{" "}
      {t(released ? "staff.review.releaseDateOf" : "staff.review.dateOf", { version })}{" "}
      <MaybeDate value={released ? released_at : created_at} />
    </p>
  );
}

interface VersionsProps {
  item: ReviewItem;
  versions: PassageVersion[];
}

function Versions({ item, versions }: VersionsProps) {
  const { t } = useTranslation();
  return (
    <ol className="staff-history" aria-label={t("staff.review.history")}>
      {[...versions].reverse().map((row) => {
        const end = endOf(row, versions);
        return (
          <li key={row.version}>
            <p className="staff-history-title">
              <strong>{t("staff.version", { version: row.version })}</strong>
              <Badge kind={STATE_ICONS[row.status] ?? "plain"}>
                {t(`staff.states.${row.status}`)}
              </Badge>
              <DateTime value={row.created_at} />
              {row.version === item.version ? <span>{t("staff.review.thisVersion")}</span> : null}
            </p>
            <p className="staff-verse" lang="sa">
              {end ? <s>{row.text_dev}</s> : row.text_dev}
            </p>
            {/* Version 1 comes from the import, so it has no reason. */}
            {row.version > 1 ? (
              <p>
                {t("staff.review.versionReason")} <Stated value={row.change_reason} />
              </p>
            ) : null}
            {end ? <EndText end={end} row={row} /> : null}
          </li>
        );
      })}
    </ol>
  );
}

/** All versions of a passage, the newest first. An old version is a struck row. */
export function ReviewHistory({ item }: { item: ReviewItem }) {
  const { t } = useTranslation();
  const versions = useLoad<PassageVersion[]>(`/api/v1/passages/${item.item_id}/versions`);
  return (
    <Part title={t("staff.review.history")} load={versions}>
      {(list) => <Versions item={item} versions={list} />}
    </Part>
  );
}
