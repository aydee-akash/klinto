"use client";

// Live run state from the API's WebSocket, plus a hook that refetches whenever it changes.

import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { getJSON, type LiveState, type Run } from "@/lib/api";

type LiveContext = {
  live: LiveState | null;
  runId: number | null;
  version: number;
  connected: boolean;
  refresh: () => void;
};

const Ctx = createContext<LiveContext>({
  live: null,
  runId: null,
  version: 0,
  connected: false,
  refresh: () => {},
});

function wsUrl(): string {
  if (process.env.NEXT_PUBLIC_WS_URL) return process.env.NEXT_PUBLIC_WS_URL;
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${window.location.hostname}:8000/api/ws/live`;
}

export function LiveProvider({ children }: { children: React.ReactNode }) {
  const [live, setLive] = useState<LiveState | null>(null);
  const [latestRun, setLatestRun] = useState<number | null>(null);
  const [connected, setConnected] = useState(false);
  const [bump, setBump] = useState(0);

  useEffect(() => {
    let socket: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let closed = false;
    const open = () => {
      socket = new WebSocket(wsUrl());
      socket.onopen = () => setConnected(true);
      socket.onmessage = (e) => setLive(JSON.parse(e.data));
      socket.onclose = () => {
        setConnected(false);
        if (!closed) retry = setTimeout(open, 2000);
      };
    };
    open();
    return () => {
      closed = true;
      clearTimeout(retry);
      socket?.close();
    };
  }, []);

  useEffect(() => {
    getJSON<Run[]>("/api/runs")
      .then((runs) => setLatestRun(runs[0]?.id ?? null))
      .catch(() => setLatestRun(null));
  }, [bump]);

  const refresh = useCallback(() => setBump((b) => b + 1), []);
  const runId = live?.run_id ?? latestRun;
  const version = (live?.version ?? 0) * 1000 + bump;

  return <Ctx.Provider value={{ live, runId, version, connected, refresh }}>{children}</Ctx.Provider>;
}

export function useLive() {
  return useContext(Ctx);
}

/** Fetch `path` (skipped when null) and refetch whenever the live run moves on. */
export function useApi<T>(path: string | null) {
  const { version } = useLive();
  const [state, setState] = useState<{ path: string | null; data: T | null; error: string | null }>({
    path: null,
    data: null,
    error: null,
  });

  useEffect(() => {
    if (!path) return;
    let cancelled = false;
    getJSON<T>(path)
      .then((data) => !cancelled && setState({ path, data, error: null }))
      .catch((e: Error) => !cancelled && setState((s) => ({ ...s, path, error: e.message })));
    return () => {
      cancelled = true;
    };
  }, [path, version]);

  // Keep showing the previous data for the same path while a refetch is in flight.
  const current = state.path === path;
  return { data: current ? state.data : null, error: current ? state.error : null };
}
