import type { ReactNode } from "react";

import { Skeleton } from "./Skeleton";

export interface TableColumn<T> {
  key: string;
  header: string;
  render: (row: T) => ReactNode;
}

export interface TableProps<T> {
  columns: TableColumn<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  isLoading?: boolean;
  emptyMessage?: string;
}

/** A plain data table with built-in loading (skeleton rows) and empty states. */
export function Table<T>({
  columns,
  rows,
  rowKey,
  isLoading = false,
  emptyMessage = "No data yet.",
}: TableProps<T>) {
  return (
    <table className="w-full text-left text-sm">
      <thead>
        <tr className="border-b border-border text-muted-foreground">
          {columns.map((column) => (
            <th
              key={column.key}
              scope="col"
              className="px-3 py-2.5 text-xs font-semibold uppercase tracking-wide"
            >
              {column.header}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {isLoading ? (
          Array.from({ length: 3 }).map((_, rowIndex) => (
            <tr key={`skeleton-${rowIndex}`} className="border-b border-border">
              {columns.map((column) => (
                <td key={column.key} className="px-3 py-2.5">
                  <Skeleton className="h-4 w-full" />
                </td>
              ))}
            </tr>
          ))
        ) : rows.length === 0 ? (
          <tr>
            <td
              colSpan={columns.length}
              className="px-3 py-8 text-center text-muted-foreground"
            >
              {emptyMessage}
            </td>
          </tr>
        ) : (
          rows.map((row) => (
            <tr
              key={rowKey(row)}
              className="border-b border-border transition-colors last:border-0 hover:bg-surface-muted/60"
            >
              {columns.map((column) => (
                <td key={column.key} className="px-3 py-2.5 text-foreground">
                  {column.render(row)}
                </td>
              ))}
            </tr>
          ))
        )}
      </tbody>
    </table>
  );
}
