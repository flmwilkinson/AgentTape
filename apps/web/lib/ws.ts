"use client";

// Minimal WS hook.
//
// Connects to a single channel and reconnects with a growing delay. The
// realtime service sends one of four frame types
// (snapshot/event/heartbeat/warning) — we route them all through onFrame
// and let the consumer decide what to do.

import { useEffect, useRef, useState } from "react";

const WS_BASE = process.env.NEXT_PUBLIC_REALTIME_URL ?? "ws://localhost:8002";

export type WsFrame =
  | { type: "snapshot"; scope: string; [k: string]: unknown }
  | { type: "event"; channel: string; event: Record<string, unknown> }
  | { type: "heartbeat" }
  | { type: "warning"; reason: string; detail: string };

export interface UseWsOptions {
  // Path on the realtime service. e.g. "/ws/ticker", "/ws/agent/foo".
  path: string;
  // Called with every frame the server sends.
  onFrame?: (frame: WsFrame) => void;
  // Disable connection (e.g. while a slug is undefined).
  enabled?: boolean;
}

export function useWebSocket({ path, onFrame, enabled = true }: UseWsOptions) {
  const [connected, setConnected] = useState(false);
  const onFrameRef = useRef(onFrame);
  onFrameRef.current = onFrame;

  useEffect(() => {
    if (!enabled) return;
    let socket: WebSocket | null = null;
    let attempts = 0;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    function connect() {
      if (stopped) return;
      // Connected means a frame has arrived. The server accepts a
      // socket before it can refuse it, so "open" alone proves nothing:
      // counting it as success restarted the backoff on every refusal,
      // and the page retried (and redrew) about once a second for good.
      let live = false;
      socket = new WebSocket(`${WS_BASE}${path}`);
      socket.onclose = (ev) => {
        if (live) setConnected(false);
        if (stopped) return;
        // 4400 and 4404: no such stream, so asking again won't help.
        if (ev.code === 4400 || ev.code === 4404) return;
        // 1s, 2s, 4s... up to a minute.
        const delay = Math.min(60_000, 1000 * 2 ** attempts);
        attempts += 1;
        timer = setTimeout(connect, delay);
      };
      socket.onerror = () => socket?.close();
      socket.onmessage = (ev) => {
        let frame: WsFrame;
        try {
          frame = JSON.parse(ev.data) as WsFrame;
        } catch {
          return;
        }
        if (!live) {
          live = true;
          attempts = 0;
          setConnected(true);
        }
        onFrameRef.current?.(frame);
      };
    }

    connect();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
      socket?.close();
    };
  }, [path, enabled]);

  return { connected };
}
