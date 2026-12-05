import { PageHeader } from "@/src/components/ui/PageHeader";
import { SettingsIndex } from "@/src/components/settings/SettingsIndex";

export default function SettingsPage() {
  return (
    <>
      <PageHeader
        title="Settings"
        description="System status, notification channels, model providers and the component showcase."
      />
      <SettingsIndex />
    </>
  );
}
