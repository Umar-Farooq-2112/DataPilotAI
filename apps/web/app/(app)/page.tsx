import { Badge } from "@/src/components/ui/Badge";
import {
  Card,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/src/components/ui/Card";
import { PageHeader } from "@/src/components/ui/PageHeader";
import { StatusDot } from "@/src/components/ui/StatusDot";
import { fetchMe } from "@/src/api/server";

interface ReadyResponse {
  status: "ready" | "degraded";
  checks: Record<string, string>;
}

async function fetchReadiness(): Promise<ReadyResponse | null> {
  const baseUrl = process.env.API_INTERNAL_URL ?? "http://api:8000";
  try {
    const response = await fetch(`${baseUrl}/readyz`, { cache: "no-store" });
    return (await response.json()) as ReadyResponse;
  } catch {
    return null;
  }
}

const GET_STARTED_STEPS = [
  "Connect a database",
  "Review the knowledge map",
  "Build an agent",
];

// shortcut: time-of-day uses the server's clock (not the viewer's timezone); upgrade to a client
// component reading `Date` in the browser if that ever matters.
function timeOfDayGreeting(hour: number): string {
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

export default async function DashboardPage() {
  const [readiness, me] = await Promise.all([fetchReadiness(), fetchMe()]);
  const displayName = me?.email.split("@")[0] ?? null;
  const greeting = timeOfDayGreeting(new Date().getHours());

  return (
    <>
      <PageHeader
        title={displayName ? `${greeting}, ${displayName}` : "Dashboard"}
        description="System status and what to do next."
      />
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>System status</CardTitle>
            <CardDescription>
              Platform Postgres and Redis, as seen by the api service.
            </CardDescription>
          </CardHeader>
          {readiness ? (
            <div className="flex flex-col gap-2">
              <StatusDot
                tone={readiness.status === "ready" ? "success" : "danger"}
                label={readiness.status === "ready" ? "Ready" : "Degraded"}
              />
              <div className="flex flex-wrap gap-2">
                {Object.entries(readiness.checks).map(([name, value]) => (
                  <Badge
                    key={name}
                    tone={value === "ok" ? "success" : "danger"}
                  >
                    {name}: {value}
                  </Badge>
                ))}
              </div>
            </div>
          ) : (
            <StatusDot tone="danger" label="Unreachable" />
          )}
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Get started</CardTitle>
            <CardDescription>
              The path from a connection to a running agent.
            </CardDescription>
          </CardHeader>
          <ol className="flex flex-col gap-2 text-sm text-foreground">
            {GET_STARTED_STEPS.map((step, index) => (
              <li key={step} className="flex items-center gap-2">
                <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-surface-muted text-xs font-medium text-muted-foreground">
                  {index + 1}
                </span>
                {step}
              </li>
            ))}
          </ol>
        </Card>
      </div>
    </>
  );
}
