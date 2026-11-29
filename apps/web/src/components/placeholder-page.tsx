import { EmptyState } from "@/src/components/ui/EmptyState";
import { PageHeader } from "@/src/components/ui/PageHeader";

export interface PlaceholderPageProps {
  title: string;
  spec: string;
}

/** Every nav item opens one of these until its own spec lands (SPEC-003 R8). */
export function PlaceholderPage({ title, spec }: PlaceholderPageProps) {
  return (
    <>
      <PageHeader title={title} />
      <EmptyState
        title={`Coming in ${spec}`}
        description={`${title} will be built as part of ${spec}.`}
      />
    </>
  );
}
