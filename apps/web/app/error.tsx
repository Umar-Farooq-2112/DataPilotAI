"use client";

import { useEffect } from "react";

import { Button } from "@/src/components/ui/Button";
import { ErrorState } from "@/src/components/ui/ErrorState";

/** The app-wide error boundary (SPEC-003 R8): catches any render error below the root layout. */
export default function ErrorBoundary({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-4">
      <div className="w-full max-w-sm">
        <ErrorState
          title="Something went wrong"
          description="An unexpected error occurred. You can try again."
          action={
            <Button onClick={reset} className="mt-2">
              Try again
            </Button>
          }
        />
      </div>
    </div>
  );
}
