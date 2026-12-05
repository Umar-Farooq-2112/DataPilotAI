import Link from "next/link";

import { Card, CardDescription, CardTitle } from "@/src/components/ui";

export interface SettingsLink {
  href: string;
  title: string;
  description: string;
}

/** The three real settings subpages (SPEC-016 R9). Model management lives on its own top-level
 * `/models` page, not under Settings. Descriptions summarize what each page actually does (system
 * status, notification channels, the UI component showcase). */
export const SETTINGS_LINKS: SettingsLink[] = [
  {
    href: "/settings/system",
    title: "System",
    description: "Queue depth, scheduler and worker status, practice copies and pending approvals.",
  },
  {
    href: "/settings/notifications",
    title: "Notifications",
    description: "Email and webhook channels for run and approval notifications, with test sends.",
  },
  {
    href: "/settings/components",
    title: "Components",
    description: "A reference showcase of every shared UI component (local development only).",
  },
];

export function SettingsIndex() {
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      {SETTINGS_LINKS.map((link) => (
        <Link key={link.href} href={link.href}>
          <Card className="h-full transition-all hover:border-primary/50 hover:shadow-md">
            <CardTitle>{link.title}</CardTitle>
            <CardDescription className="mt-1">{link.description}</CardDescription>
          </Card>
        </Link>
      ))}
    </div>
  );
}
