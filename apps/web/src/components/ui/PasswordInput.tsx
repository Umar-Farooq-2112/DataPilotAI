"use client";

import { useId, useState } from "react";

import { Input, type InputProps } from "./Input";

export type PasswordInputProps = Omit<InputProps, "type">;

/** An `Input` with a show/hide toggle; the toggle is a real, labelled, keyboard-operable button. */
export function PasswordInput({ className, ...props }: PasswordInputProps) {
  const [visible, setVisible] = useState(false);
  const toggleId = useId();

  return (
    <div className="relative">
      <Input
        {...props}
        type={visible ? "text" : "password"}
        className={className ? `${className} pr-16` : "pr-16"}
      />
      <button
        id={toggleId}
        type="button"
        onClick={() => setVisible((value) => !value)}
        aria-label={visible ? "Hide password" : "Show password"}
        aria-pressed={visible}
        className="absolute inset-y-0 right-0 flex items-center px-3 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-md"
      >
        {visible ? "Hide" : "Show"}
      </button>
    </div>
  );
}
