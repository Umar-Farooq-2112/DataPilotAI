import { getReadiness } from "@/lib/api-client/client";

export default async function Home() {
  let label = "unreachable";
  let detail = "";

  try {
    const readiness = await getReadiness();
    label = readiness.status;
    detail = JSON.stringify(readiness.checks);
  } catch (err) {
    detail = err instanceof Error ? err.message : "unknown error";
  }

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-4 bg-zinc-50 dark:bg-black">
      <h1 className="text-2xl font-semibold text-black dark:text-zinc-50">API: {label}</h1>
      <p className="text-zinc-600 dark:text-zinc-400">{detail}</p>
    </main>
  );
}
