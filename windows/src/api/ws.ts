import { UNREACHABLE } from "./client";
import { isTauriRuntime } from "./connection";

export type StreamKind =
  | { kind: "events" }
  | { kind: "session"; id: string }
  | { kind: "terminal"; id: string }
  | { kind: "files" }
  | { kind: "preview"; session_id: string; udid?: string | null };

export interface ManagedSocketCallbacks {
  onOpen?: () => void;
  onMessage: (raw: string) => void;
  onBinary?: (dataBase64: string) => void;
  onClose?: (code: number, reason: string) => void;
  onError?: (message: string) => void;
}

type StreamEvent =
  | { kind: "open" }
  | { kind: "message"; data: string }
  | { kind: "binary"; dataBase64: string }
  | { kind: "close"; code: number; reason: string }
  | { kind: "error"; message: string };

/**
 * Credential-free typed WebSocket stream bridged exclusively through Rust Tauri IPC.
 * The WebView never possesses or observes the localhost bearer token.
 */
export class ManagedSocket {
  private readonly streamKind: StreamKind;
  private readonly callbacks: ManagedSocketCallbacks;
  private readonly autoReconnect: boolean;
  private streamId: string | null = null;
  private closedByCaller = false;
  private sending: Promise<void> = Promise.resolve();
  private openState = false;
  private reconnectTimer: number | null = null;
  private pingTimer: number | null = null;
  private attempt = 0;

  constructor(kind: StreamKind, callbacks: ManagedSocketCallbacks, autoReconnect = true) {
    this.streamKind = kind;
    this.callbacks = callbacks;
    this.autoReconnect = autoReconnect;
    void this.connect();
  }

  private async connect(): Promise<void> {
    if (this.closedByCaller || !isTauriRuntime()) return;

    try {
      const { Channel, invoke } = await import("@tauri-apps/api/core");
      const channel = new Channel<StreamEvent>();
      channel.onmessage = (event) => {
        if (this.closedByCaller) return;
        switch (event.kind) {
          case "open":
            this.openState = true;
            this.attempt = 0;
            this.startPing();
            // A busy page hears of the opening before it has the id, and nothing can be sent without that.
            if (this.streamId) this.callbacks.onOpen?.();
            break;
          case "message":
            this.callbacks.onMessage(event.data);
            break;
          case "binary":
            this.callbacks.onBinary?.(event.dataBase64);
            break;
          case "error":
            console.warn(event.message);
            this.callbacks.onError?.(UNREACHABLE);
            break;
          case "close":
            this.openState = false;
            this.streamId = null;
            this.stopPing();
            this.callbacks.onClose?.(event.code, event.reason);
            this.scheduleReconnect(event.code);
            break;
        }
      };

      const assignedId = await invoke<string>("stream_open", {
        kind: this.streamKind,
        onEvent: channel,
      });

      if (this.closedByCaller) {
        void invoke("stream_close", { streamId: assignedId }).catch(() => {});
        return;
      }
      this.streamId = assignedId;
      if (this.openState) this.callbacks.onOpen?.();
    } catch (err) {
      console.warn(err);
      this.callbacks.onError?.(UNREACHABLE);
      this.scheduleReconnect(1006);
    }
  }

  private startPing(): void {
    this.stopPing();
    if (this.streamKind.kind === "terminal" || this.streamKind.kind === "files") return;
    this.pingTimer = window.setInterval(() => {
      if (!this.openState) return;
      const payload =
        this.streamKind.kind === "events"
          ? { type: "ping", watch_sessions: true }
          : { type: "ping" };
      this.sendJson(payload);
    }, 22_000);
  }

  private stopPing(): void {
    if (this.pingTimer !== null) {
      window.clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
  }

  private scheduleReconnect(code: number): void {
    if (this.closedByCaller || !this.autoReconnect) return;
    if (code >= 4400 && code < 4500) return;
    const delayMs = Math.min(12_000, 600 * Math.pow(1.6, this.attempt++));
    this.reconnectTimer = window.setTimeout(() => {
      void this.connect();
    }, delayMs);
  }

  sendJson(payload: Record<string, unknown>): void {
    this.sendRaw(JSON.stringify(payload));
  }

  sendRaw(data: string): void {
    if (this.closedByCaller || !this.streamId || !isTauriRuntime()) return;
    const id = this.streamId;
    // One after another, or a long paste could arrive in another order.
    this.sending = this.sending.then(async () => {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("stream_send", { streamId: id, data }).catch(() => {});
    });
  }

  close(): void {
    this.closedByCaller = true;
    this.openState = false;
    this.stopPing();
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    const id = this.streamId;
    this.streamId = null;
    if (id && isTauriRuntime()) {
      void import("@tauri-apps/api/core").then(({ invoke }) =>
        invoke("stream_close", { streamId: id }).catch(() => {})
      );
    }
  }
}
