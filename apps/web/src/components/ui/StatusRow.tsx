import { cn } from "@/src/lib/cn";

export type StatusRowTone = "done" | "live" | "pending" | "cancelled" | "warning" | "neutral";

export interface StatusRowProps {
  tone?: StatusRowTone;
  /** The row's main label, e.g. a pipeline stage or validation issue path. */
  label: string;
  /** Right-aligned trailing text, e.g. "Done" / "Cancelled", or any other short trailing value. */
  trailing: string;
  className?: string;
}

const ICON: Record<StatusRowTone, string> = {
  done: "✓",
  live: "●",
  pending: "○",
  cancelled: "✕",
  warning: "!",
  neutral: "–",
};

const TONE_CLASSES: Record<StatusRowTone, string> = {
  done: "border-success/40 bg-success/10 text-success",
  live: "border-success/40 bg-success/10 text-success",
  pending: "border-border bg-surface-muted text-muted-foreground",
  neutral: "border-border bg-surface-muted text-muted-foreground",
  cancelled: "border-danger/40 bg-danger/10 text-danger",
  warning: "border-warning/40 bg-warning/10 text-warning",
};

/** SPEC-016 R11: circular status icon + label + right-aligned trailing word, one row — the
 * reference product's step-list pattern ("Data collection ············ Done"). */
export function StatusRow({ tone = "neutral", label, trailing, className }: StatusRowProps) {
  return (
    <div className={cn("flex items-center gap-2 py-1.5 text-sm", className)}>
      <span
        aria-hidden="true"
        className={cn(
          "flex h-5 w-5 shrink-0 items-center justify-center rounded-full border text-[10px] font-semibold",
          TONE_CLASSES[tone],
        )}
      >
        {ICON[tone]}
      </span>
      <span className="flex-1 truncate text-foreground">{label}</span>
      <span className="shrink-0 text-xs font-medium text-muted-foreground">{trailing}</span>
    </div>
  );
}
