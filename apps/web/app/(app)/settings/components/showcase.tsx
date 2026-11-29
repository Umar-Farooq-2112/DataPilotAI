"use client";

import { useState } from "react";

import { Badge } from "@/src/components/ui/Badge";
import { Button } from "@/src/components/ui/Button";
import { Card, CardHeader, CardTitle } from "@/src/components/ui/Card";
import { CodeBlock } from "@/src/components/ui/CodeBlock";
import { ConfirmDialog } from "@/src/components/ui/ConfirmDialog";
import { EmptyState } from "@/src/components/ui/EmptyState";
import { ErrorState } from "@/src/components/ui/ErrorState";
import { FormField } from "@/src/components/ui/FormField";
import { Input } from "@/src/components/ui/Input";
import { JsonViewer } from "@/src/components/ui/JsonViewer";
import { PasswordInput } from "@/src/components/ui/PasswordInput";
import { Select } from "@/src/components/ui/Select";
import { Skeleton } from "@/src/components/ui/Skeleton";
import { Spinner } from "@/src/components/ui/Spinner";
import { StatusDot } from "@/src/components/ui/StatusDot";
import { Table } from "@/src/components/ui/Table";
import { Tabs } from "@/src/components/ui/Tabs";
import { Textarea } from "@/src/components/ui/Textarea";
import { Tooltip } from "@/src/components/ui/Tooltip";
import { useToast } from "@/src/components/ui/Toast";

const SAMPLE_ROWS = [
  { id: "conn_1", name: "Pagila", status: "ready" },
  { id: "conn_2", name: "Chinook", status: "testing" },
];

function Section({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <Card className="mb-4">
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <div className="flex flex-col gap-3">{children}</div>
    </Card>
  );
}

export function ComponentsShowcase() {
  const [confirmOpen, setConfirmOpen] = useState(false);
  const { show } = useToast();

  return (
    <div>
      <Section title="Button">
        <div className="flex gap-2">
          <Button>Primary</Button>
          <Button variant="secondary">Secondary</Button>
          <Button variant="danger">Danger</Button>
          <Button variant="ghost">Ghost</Button>
          <Button disabled>Disabled</Button>
        </div>
      </Section>

      <Section title="Input / PasswordInput / Select / Textarea / FormField">
        <FormField label="Name" hint="Shown to other users.">
          <Input placeholder="Pagila" />
        </FormField>
        <FormField label="Password">
          <PasswordInput placeholder="correct horse battery staple" />
        </FormField>
        <FormField label="Engine" error="Required">
          <Select defaultValue="">
            <option value="" disabled>
              Choose one
            </option>
            <option value="postgres">PostgreSQL</option>
          </Select>
        </FormField>
        <FormField label="Description">
          <Textarea placeholder="Optional notes" />
        </FormField>
      </Section>

      <Section title="Card / Badge / StatusDot">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone="success">Ready</Badge>
          <Badge tone="warning">Pending</Badge>
          <Badge tone="danger">Failed</Badge>
          <StatusDot tone="success" label="Connected" />
        </div>
      </Section>

      <Section title="Table">
        <Table
          columns={[
            { key: "name", header: "Name", render: (r) => r.name },
            {
              key: "status",
              header: "Status",
              render: (r) => <Badge>{r.status}</Badge>,
            },
          ]}
          rows={SAMPLE_ROWS}
          rowKey={(r) => r.id}
        />
      </Section>

      <Section title="Tabs">
        <Tabs
          items={[
            {
              value: "a",
              label: "Tables",
              content: <p>Table list goes here.</p>,
            },
            {
              value: "b",
              label: "Rules",
              content: <p>Rule list goes here.</p>,
            },
          ]}
        />
      </Section>

      <Section title="Dialog / ConfirmDialog">
        <Button variant="danger" onClick={() => setConfirmOpen(true)}>
          Delete connection
        </Button>
        <ConfirmDialog
          open={confirmOpen}
          title="Delete connection?"
          description="This cannot be undone."
          destructive
          onConfirm={() => setConfirmOpen(false)}
          onCancel={() => setConfirmOpen(false)}
        />
      </Section>

      <Section title="Toast">
        <Button onClick={() => show({ title: "Saved", tone: "success" })}>
          Show toast
        </Button>
      </Section>

      <Section title="Tooltip">
        <Tooltip label="Opens the connection test">
          <Button variant="secondary">Test connection</Button>
        </Tooltip>
      </Section>

      <Section title="EmptyState / ErrorState / Spinner / Skeleton">
        <EmptyState
          title="No agents yet"
          description="Build one from a suggestion."
        />
        <ErrorState
          description="Could not reach the api service."
          onRetry={() => {}}
        />
        <Spinner label="Loading" />
        <Skeleton className="h-4 w-48" />
      </Section>

      <Section title="JsonViewer / CodeBlock">
        <JsonViewer data={{ name: "Pagila", tables: ["actor", "film"] }} />
        <CodeBlock language="sql" code={"SELECT * FROM film LIMIT 10;"} />
      </Section>
    </div>
  );
}
