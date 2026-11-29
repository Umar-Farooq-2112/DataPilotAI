import { Spinner } from "@/src/components/ui/Spinner";

export default function RootLoading() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-background">
      <Spinner label="Loading Datapilot AI" />
    </div>
  );
}
