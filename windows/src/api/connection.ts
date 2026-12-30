import type { PublicServerStatus } from "../types/hypergravity";

export function isTauriRuntime(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

const OFFLINE_STATUS: PublicServerStatus = {
  online: false,
  managedByApp: false,
  lastError: "Run Hypergravity inside the native Windows desktop shell.",
};

export async function getServerStatus(): Promise<PublicServerStatus> {
  if (!isTauriRuntime()) {
    return OFFLINE_STATUS;
  }
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<PublicServerStatus>("server_status");
}

export async function ensureServerStarted(): Promise<PublicServerStatus> {
  if (!isTauriRuntime()) {
    return OFFLINE_STATUS;
  }
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<PublicServerStatus>("ensure_server_started");
}

export async function subscribeServerReady(
  onReady: (status: PublicServerStatus) => void
): Promise<() => void> {
  if (!isTauriRuntime()) {
    return () => {};
  }
  const { listen } = await import("@tauri-apps/api/event");
  return listen<PublicServerStatus>("hg-server-ready", (event) => {
    onReady(event.payload);
  });
}

export async function setStayInTray(enabled: boolean): Promise<void> {
  if (!isTauriRuntime()) return;
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke("set_stay_in_tray", { enabled });
}
