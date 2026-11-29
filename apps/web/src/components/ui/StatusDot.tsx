import { cn } from "@/src/lib/cn";

export type StatusDotTone = "neutral" | "success" | "warning" | "danger";

export interface StatusDotProps {
  tone?: StatusDotTone;
  label: string;
  className?: string;
}

const TONE_CLASSES: Record<StatusDotTone, string> = {
  neutral: "bg-muted-foreground",
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-danger",
};

/** A small colored dot plus its visually-hidden label, so status is never color-only. */
export function StatusDot({
  tone = "neutral",
  label,
  className,
}: StatusDotProps) {
  return (
    <span className={cn("inline-flex items-center gap-2", className)}>
      <span
        aria-hidden="true"
        className={cn("h-2 w-2 rounded-full", TONE_CLASSES[tone])}
      />
      <span className="text-sm text-foreground">{label}</span>
    </span>
  );
}
