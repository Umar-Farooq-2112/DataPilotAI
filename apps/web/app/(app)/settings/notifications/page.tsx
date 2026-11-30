"use client";

import { useEffect, useState } from "react";

import {
  ApiError,
  createChannel,
  deleteChannel,
  listChannels,
  testChannel,
  type ChannelOut,
} from "@/lib/api-client/notifications";

const SECURITY_MODES = ["none", "starttls", "tls"] as const;

function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return `${err.code}: ${err.message}`;
  return err instanceof Error ? err.message : "unknown error";
}

export default function NotificationsSettingsPage() {
  return (
    <main className="mx-auto flex max-w-3xl flex-col gap-10 p-8 text-black dark:text-zinc-50">
      <h1 className="text-2xl font-semibold">Settings &rsaquo; Notifications</h1>
      <ChannelsSection />
    </main>
  );
}

function ChannelsSection() {
  const [channels, setChannels] = useState<ChannelOut[]>([]);
  const [type, setType] = useState<"email" | "webhook">("webhook");
  const [name, setName] = useState("");
  const [status, setStatus] = useState("");

  // email fields
  const [host, setHost] = useState("");
  const [port, setPort] = useState("587");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [fromAddress, setFromAddress] = useState("");
  const [security, setSecurity] =
    useState<(typeof SECURITY_MODES)[number]>("starttls");

  // webhook fields
  const [url, setUrl] = useState("");
  const [secret, setSecret] = useState("");

  const refresh = () =>
    listChannels()
      .then(setChannels)
      .catch((e) => setStatus(errorMessage(e)));

  useEffect(() => {
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const create = async () => {
    setStatus("creating...");
    try {
      if (type === "email") {
        await createChannel(type, name, {
          host,
          port: Number(port),
          username: username || undefined,
          password: password || undefined,
          from_address: fromAddress,
          security,
        });
      } else {
        await createChannel(type, name, { url, secret });
      }
      setName("");
      setPassword("");
      setSecret("");
      setStatus("created");
      refresh();
    } catch (e) {
      setStatus(errorMessage(e));
    }
  };

  const test = async (id: string) => {
    setStatus(`testing ${id}...`);
    try {
      const result = await testChannel(id);
      setStatus(result.ok ? `${id}: ok` : `${id}: ${result.detail ?? "failed"}`);
    } catch (e) {
      setStatus(errorMessage(e));
    }
  };

  const remove = async (id: string) => {
    setStatus(`deleting ${id}...`);
    try {
      await deleteChannel(id);
      setStatus("deleted");
      refresh();
    } catch (e) {
      setStatus(errorMessage(e));
    }
  };

  return (
    <section className="flex flex-col gap-3">
      <h2 className="text-lg font-medium">Channels</h2>
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b text-left">
            <th className="py-1">Name</th>
            <th>Type</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {channels.map((c) => (
            <tr key={c.id} className="border-b">
              <td className="py-1">{c.name}</td>
              <td>{c.type}</td>
              <td className="flex gap-3 py-1">
                <button className="underline" onClick={() => test(c.id)}>
                  Send test
                </button>
                <button className="underline" onClick={() => remove(c.id)}>
                  Delete
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="flex flex-wrap items-end gap-2">
        <label className="flex flex-col text-sm">
          Name
          <input
            className="border px-2 py-1"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <label className="flex flex-col text-sm">
          Type
          <select
            className="border px-2 py-1"
            value={type}
            onChange={(e) => setType(e.target.value as "email" | "webhook")}
          >
            <option value="webhook">webhook</option>
            <option value="email">email</option>
          </select>
        </label>

        {type === "email" ? (
          <>
            <label className="flex flex-col text-sm">
              Host
              <input
                className="border px-2 py-1"
                value={host}
                onChange={(e) => setHost(e.target.value)}
              />
            </label>
            <label className="flex flex-col text-sm">
              Port
              <input
                className="border px-2 py-1"
                value={port}
                onChange={(e) => setPort(e.target.value)}
              />
            </label>
            <label className="flex flex-col text-sm">
              Username
              <input
                className="border px-2 py-1"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
              />
            </label>
            <label className="flex flex-col text-sm">
              Password (write-only)
              <input
                type="password"
                className="border px-2 py-1"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </label>
            <label className="flex flex-col text-sm">
              From address
              <input
                className="border px-2 py-1"
                value={fromAddress}
                onChange={(e) => setFromAddress(e.target.value)}
              />
            </label>
            <label className="flex flex-col text-sm">
              Security
              <select
                className="border px-2 py-1"
                value={security}
                onChange={(e) =>
                  setSecurity(e.target.value as (typeof SECURITY_MODES)[number])
                }
              >
                {SECURITY_MODES.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            </label>
          </>
        ) : (
          <>
            <label className="flex flex-col text-sm">
              URL
              <input
                className="border px-2 py-1"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
              />
            </label>
            <label className="flex flex-col text-sm">
              Secret (write-only, used as the HMAC key)
              <input
                type="password"
                className="border px-2 py-1"
                value={secret}
                onChange={(e) => setSecret(e.target.value)}
              />
            </label>
          </>
        )}

        <button className="border px-3 py-1" onClick={create}>
          Create
        </button>
      </div>
      {status && <p className="text-sm text-zinc-500">{status}</p>}
    </section>
  );
}
