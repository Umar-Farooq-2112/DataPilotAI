import Link from "next/link";

import { EmptyState } from "@/src/components/ui/EmptyState";

export default function NotFound() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-4">
      <div className="w-full max-w-sm">
        <EmptyState
          title="Page not found"
          description="The page you're looking for doesn't exist."
          action={
            <Link
              href="/"
              className="inline-flex h-10 items-center justify-center rounded-md bg-primary px-4 text-sm font-medium text-primary-foreground hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              Back to dashboard
            </Link>
          }
        />
      </div>
    </div>
  );
}
