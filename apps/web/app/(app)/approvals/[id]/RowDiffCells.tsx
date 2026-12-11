export interface RowDiff {
  pk: Record<string, unknown>;
  before: Record<string, unknown> | null;
  // SPEC-022: null for a deleted row (`before` holds the row that goes away).
  after: Record<string, unknown> | null;
  changed_columns: string[];
}

export function RowDiffCells({ row }: { row: RowDiff }) {
  const deleted = row.after === null;
  return (
    <tr className="border-b border-zinc-200 align-top dark:border-zinc-800">
      <td className="py-1 font-mono">{JSON.stringify(row.pk)}</td>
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
                {k}: {JSON.stringify(v)}
              </div>
            ))
          : "(deleted)"}
      </td>
    </tr>
  );
}
