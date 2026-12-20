import { socketUrl, token } from './client';
import type { ActionFinal, WsEvent } from './types';

/** A browser or WebView cannot set headers on a socket: the bearer rides as a subprotocol. */
export function bearerProtocols(): string[] | undefined {
  const value = token();
  return value ? ['bifrost.bearer', value] : undefined;
}

export type LiveState = 'connecting' | 'live' | 'reconnecting' | 'offline';

export interface LiveOptions {
  onEvent: (event: WsEvent) => void;
  /**
   * Back after a drop: reload what the screens show. Sequence gaps say nothing here: the hub
   * throttles metric frames per socket, so the bus seq skips on every healthy connection.
   */
  onResync: () => void;
  onState: (state: LiveState) => void;
  /** The handshake was refused (403 shows as a close before open): the token is gone. */
  onRefused?: () => void;
}

const BACKOFF_MS = [1_000, 2_000, 5_000, 10_000, 30_000];
const PING_MS = 25_000;

/** /api/ws/ui: every bus event the screens care about, reconnecting with backoff. */
export class LiveSocket {
  private ws: WebSocket | null = null;
  private attempt = 0;
  private stopped = true;
  private retry: ReturnType<typeof setTimeout> | null = null;
  private ping: ReturnType<typeof setInterval> | null = null;
  private opened = false;

  constructor(private readonly options: LiveOptions) {}

  start(): void {
    if (!this.stopped) return;
    this.stopped = false;
    this.attempt = 0;
    this.open();
  }

  stop(): void {
    this.stopped = true;
    if (this.retry) clearTimeout(this.retry);
    if (this.ping) clearInterval(this.ping);
    this.retry = this.ping = null;
    const ws = this.ws;
    this.ws = null;
    ws?.close();
    this.options.onState('offline');
  }

  private open(): void {
    this.options.onState(this.attempt === 0 ? 'connecting' : 'reconnecting');
    this.opened = false;
    let ws: WebSocket;
    try {
      ws = new WebSocket(socketUrl('/api/ws/ui'), bearerProtocols());
    } catch {
      this.schedule();
      return;
    }
    this.ws = ws;
    ws.onopen = () => {
      this.opened = true;
      const reconnected = this.attempt > 0;
      this.attempt = 0;
      this.options.onState('live');
      if (this.ping) clearInterval(this.ping);
      this.ping = setInterval(
        () => ws.readyState === WebSocket.OPEN && ws.send('{"ping":true}'),
        PING_MS,
      );
      if (reconnected) this.options.onResync();
    };
    ws.onmessage = (message) => {
      let frame: WsEvent | { pong: true };
      try {
        frame = JSON.parse(String(message.data));
      } catch {
        return;
      }
      if (!('pong' in frame)) this.options.onEvent(frame);
    };
    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.ws = null;
      if (this.ping) clearInterval(this.ping);
      if (this.stopped) return;
      if (!this.opened && this.attempt >= 1) this.options.onRefused?.();
      this.schedule();
    };
  }

  private schedule(): void {
    if (this.stopped) return;
    const delay = BACKOFF_MS[Math.min(this.attempt, BACKOFF_MS.length - 1)] ?? 30_000;
    this.attempt += 1;
    this.options.onState('reconnecting');
    this.retry = setTimeout(() => this.open(), delay);
  }
}

export interface StreamHandlers {
  onLog: (chunk: string) => void;
  onEnd: (reason: string | null) => void;
  onError: (error: string) => void;
}

/** /api/ws/logs: a container's or workload's log, live. Close it to stop. */
export function streamLogs(target: string, handlers: StreamHandlers, tail = 300): () => void {
  const ws = new WebSocket(socketUrl('/api/ws/logs'), bearerProtocols());
  let ended = false;
  const end = (reason: string | null) => {
    if (ended) return;
    ended = true;
    handlers.onEnd(reason);
  };
  ws.onopen = () => ws.send(JSON.stringify({ target, tail }));
  ws.onmessage = (message) => {
    let frame: { log?: string; error?: string; end?: boolean; reason?: string; ok?: boolean };
    try {
      frame = JSON.parse(String(message.data));
    } catch {
      return;
    }
    if (frame.error) {
      ended = true;
      handlers.onError(frame.error);
    } else if (frame.log !== undefined) handlers.onLog(frame.log);
    else if (frame.end) end(frame.reason ?? null);
  };
  ws.onclose = () => end(null);
  ws.onerror = () => end(null);
  return () => {
    ended = true;
    ws.close();
  };
}

/** /api/ws/actions/{id}: the action's log, then its final state. */
export function followAction(
  id: number,
  onLog: (chunk: string) => void,
): { done: Promise<ActionFinal | null>; close: () => void } {
  const ws = new WebSocket(socketUrl(`/api/ws/actions/${id}`), bearerProtocols());
  let close = () => ws.close();
  const done = new Promise<ActionFinal | null>((resolve) => {
    let final: ActionFinal | null = null;
    ws.onmessage = (message) => {
      let frame: {
        log?: string;
        status?: ActionFinal['status'];
        error?: string | null;
        result?: ActionFinal['result'];
      };
      try {
        frame = JSON.parse(String(message.data));
      } catch {
        return;
      }
      if (frame.log !== undefined) onLog(frame.log);
      else if (frame.status)
        final = { status: frame.status, error: frame.error ?? null, result: frame.result ?? null };
    };
    ws.onclose = () => resolve(final);
    close = () => {
      ws.close();
      resolve(final);
    };
  });
  return { done, close: () => close() };
}
