"use client";

import { type ReactElement, cloneElement, useId, useState } from "react";

export interface TooltipProps {
  label: string;
  children: ReactElement<{ "aria-describedby"?: string }>;
}

/** Shows `label` on hover or keyboard focus of `children`, wired via `aria-describedby`. */
export function Tooltip({ label, children }: TooltipProps) {
  const [visible, setVisible] = useState(false);
  const tooltipId = useId();

  const trigger = cloneElement(children, {
    "aria-describedby": tooltipId,
    onFocus: () => setVisible(true),
    onBlur: () => setVisible(false),
    onMouseEnter: () => setVisible(true),
    onMouseLeave: () => setVisible(false),
  } as Record<string, unknown>);

  return (
    <span className="relative inline-flex">
      {trigger}
      <span
        id={tooltipId}
        role="tooltip"
        className={
          visible
            ? "absolute bottom-full left-1/2 z-10 mb-2 -translate-x-1/2 whitespace-nowrap rounded-md bg-foreground px-2 py-1 text-xs text-background shadow-md"
            : "sr-only"
        }
      >
        {label}
      </span>
    </span>
  );
}
