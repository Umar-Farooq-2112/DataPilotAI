export interface RowDiff {
  pk: Record<string, unknown>;
  before: Record<string, unknown> | null;
  // SPEC-022: null for a deleted row (`before` holds the row that goes away).
  after: Record<string, unknown> | null;
  changed_columns: string[];
}

const ASSIGNED = "assigned when applied";

// SPEC-022 R11: the preview's sequence values are rolled-back throwaways, so a key the
// database generates (`generatedKeys`) is labelled instead of shown.
export function RowDiffCells({ row, generatedKeys = [] }: { row: RowDiff; generatedKeys?: string[] }) {
  const deleted = row.after === null;
  const shown = (k: string, v: unknown) => (generatedKeys.includes(k) ? ASSIGNED : JSON.stringify(v));
  return (
    <tr className="border-b border-zinc-200 align-top dark:border-zinc-800">
      <td className="py-1 font-mono">{generatedKeys.length ? `{${Object.entries(row.pk).map(([k, v]) => `"${k}":${shown(k, v)}`).join(",")}}` : JSON.stringify(row.pk)}</td>
      <td className="py-1">
        {row.before
          ? Object.entries(row.before).map(([k, v]) => (
              <div
                key={k}
                className={
                  deleted || row.changed_columns.includes(k) ? "bg-red-100 dark:bg-red-950" : ""
                }
              >
                {k}: {JSON.stringify(v)}
              </div>
            ))
          : "(new row)"}
      </td>
      <td className="py-1">
        {row.after
          ? Object.entries(row.after).map(([k, v]) => (
              <div
                key={k}
                className={row.changed_columns.includes(k) ? "bg-green-100 dark:bg-green-950" : ""}
              >
                {k}: {shown(k, v)}
              </div>
            ))
          : "(deleted)"}
      </td>
    </tr>
  );
}
