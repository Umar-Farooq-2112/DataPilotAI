import { notFound } from "next/navigation";

import { PageHeader } from "@/src/components/ui/PageHeader";

import { ComponentsShowcase } from "./showcase";

/** A Storybook-free example page for every `src/components/ui` component (SPEC-003 R9). Dev only:
 * returns 404 outside local development so it never ships as a real product page. */
export default function ComponentsPage() {
  if (process.env.NODE_ENV === "production") {
    notFound();
  }

  return (
    <>
      <PageHeader
        title="Components"
        description="Every shared UI component, for local development."
      />
      <ComponentsShowcase />
    </>
  );
}
