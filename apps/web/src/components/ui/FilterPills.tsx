import { cn } from "@/src/lib/cn";

export interface FilterPillOption {
  key: string;
  label: string;
  /** Omitted when the count isn't cheaply known (e.g. a server-side-filtered list where only the
   * selected filter's rows are ever fetched) - the pill just has no count badge then. */
  count?: number;
}

export interface FilterPillsProps {
  options: FilterPillOption[];
  value: string;
  onChange: (key: string) => void;
  className?: string;
}

/** SPEC-016 R11: pill-shaped filter buttons with a count badge (`All 12`, `Live 4`), replacing a
 * plain tab-style filter row. */
export function FilterPills({ options, value, onChange, className }: FilterPillsProps) {
  return (
    <div className={cn("flex flex-wrap gap-2", className)} role="tablist">
      {options.map((opt) => {
        const active = opt.key === value;
        return (
          <button
            key={opt.key}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(opt.key)}
            className={cn(
              "inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-colors",
              active
                ? "border-primary bg-primary text-primary-foreground"
                : "border-border bg-surface text-muted-foreground hover:bg-surface-muted",
            )}
          >
            {opt.label}
            {opt.count !== undefined ? (
              <span
                className={cn(
                  "rounded-full px-1.5 py-0.5 text-[10px] font-semibold",
                  active ? "bg-white/20 text-primary-foreground" : "bg-surface-muted text-muted-foreground",
                )}
              >
                {opt.count}
              </span>
            ) : null}
          </button>
        );
      })}
    </div>
  );
}
