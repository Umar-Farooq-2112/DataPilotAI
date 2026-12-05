import { type InputHTMLAttributes, forwardRef } from "react";

import { cn } from "@/src/lib/cn";

export type InputProps = InputHTMLAttributes<HTMLInputElement>;

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  { className, ...props },
  ref,
) {
  return (
    <input
      ref={ref}
      className={cn(
        "h-10 w-full rounded-lg border border-border bg-surface px-3 text-sm text-foreground shadow-sm transition-colors",
        "placeholder:text-muted-foreground",
        "hover:border-muted-foreground/50",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:border-primary",
        "disabled:opacity-50 disabled:shadow-none",
        "aria-[invalid=true]:border-danger",
        className,
      )}
      {...props}
    />
  );
});
