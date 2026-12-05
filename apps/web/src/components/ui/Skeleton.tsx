import { cn } from "@/src/lib/cn";

export type SkeletonVariant = "shimmer" | "pulse";

export type SkeletonProps = { className?: string; variant?: SkeletonVariant };

/** SPEC-016 R11: defaults to a shimmer sweep (the reference's loading pattern) instead of a flat
 * pulse; `variant="pulse"` is kept as an escape hatch for the rare spot that wants the old look. */
export function Skeleton({ className, variant = "shimmer" }: SkeletonProps) {
  return (
    <div
      aria-hidden="true"
      className={cn(
        "rounded-md bg-surface-muted",
        variant === "shimmer" ? "animate-shimmer" : "animate-pulse",
        className,
      )}
    />
  );
}
