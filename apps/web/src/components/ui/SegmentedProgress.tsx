import { cn } from "@/src/lib/cn";

export interface SegmentedProgressProps {
  /** Total count the segments represent (e.g. nodes in a workflow). */
  total: number;
  /** How many of `total` are "done" (filled segments). */
  filled: number;
  /** Caps the number of rendered segments so a large `total` doesn't produce a huge row. */
  max?: number;
  className?: string;
}

/** SPEC-016 R11: a row of small rounded-rect segments, not a single continuous bar — the
 * reference product's progress pattern (`[■][■][■][ ][ ]`), used for any count-of-total status. */
export function SegmentedProgress({ total, filled, max = 12, className }: SegmentedProgressProps) {
  if (total <= 0) return null;
  const segments = Math.min(total, max);
  const filledSegments = Math.round((Math.min(filled, total) / total) * segments);

  return (
    <div className={cn("flex items-center gap-2", className)}>
      <div
        role="img"
        aria-label={`${filled} of ${total} complete`}
        className="flex items-center gap-1"
      >
        {Array.from({ length: segments }, (_, i) => (
          <span
            key={i}
            aria-hidden="true"
            className={cn(
              "h-1.5 w-4 rounded-sm",
              i < filledSegments ? "bg-primary" : "bg-surface-muted",
            )}
          />
        ))}
      </div>
      <span className="text-xs text-muted-foreground">
        {filled}/{total}
      </span>
    </div>
  );
}
