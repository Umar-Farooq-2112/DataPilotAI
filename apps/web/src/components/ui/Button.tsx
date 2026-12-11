import { type ButtonHTMLAttributes, forwardRef } from "react";

import { cn } from "@/src/lib/cn";
import { Spinner } from "./Spinner";

export type ButtonVariant = "primary" | "secondary" | "danger" | "ghost";
export type ButtonSize = "sm" | "md";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  /** Shows a spinner in place of the label and disables clicks, without the button's width
   * jumping around - children stay rendered (invisible) so the button keeps its size. */
  loading?: boolean;
}

const VARIANT_CLASSES: Record<ButtonVariant, string> = {
  // Reference product's primary CTA is a solid near-black pill, not the indigo accent — indigo is
  // reserved for active/live state elsewhere (filter pills, links, focus rings).
  primary:
    "bg-foreground text-background shadow-sm hover:opacity-90 active:opacity-95",
  secondary:
    "bg-surface text-foreground border border-border shadow-sm hover:bg-surface-muted active:bg-border/30",
  danger:
    "bg-danger text-danger-foreground shadow-sm hover:opacity-90 active:opacity-95",
  ghost: "bg-transparent text-foreground hover:bg-surface-muted active:bg-border/30",
};

const SIZE_CLASSES: Record<ButtonSize, string> = {
  sm: "h-8 px-3 text-sm",
  md: "h-10 px-4 text-sm",
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  function Button(
    {
      className,
      variant = "primary",
      size = "md",
      type = "button",
      loading = false,
      disabled,
      children,
      ...props
    },
    ref,
  ) {
    return (
      <button
        ref={ref}
        type={type}
        disabled={disabled || loading}
        aria-busy={loading || undefined}
        className={cn(
          "relative inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-full font-medium transition-all duration-150 active:scale-[0.97]",
          "disabled:opacity-50 disabled:pointer-events-none disabled:shadow-none disabled:active:scale-100",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background",
          "motion-reduce:transition-none motion-reduce:active:scale-100",
          VARIANT_CLASSES[variant],
          SIZE_CLASSES[size],
          className,
        )}
        {...props}
      >
        {loading ? (
          <Spinner className="absolute" label="Working" />
        ) : null}
        <span
          aria-hidden={loading || undefined}
          className={cn("inline-flex items-center gap-2", loading && "invisible")}
        >
          {children}
        </span>
      </button>
    );
  },
);
