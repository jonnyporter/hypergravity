// Operators change one Cloudflare text binding. Never accept a mode from clients.
export type RelayMode = "public" | "restricted" | "disabled";

export function relayMode(env: { RELAY_MODE?: string }): RelayMode {
  const value = env.RELAY_MODE;
  if (typeof value !== "string") return "disabled";
  const mode = value.trim().toLowerCase();
  return mode === "public" || mode === "restricted" ? mode : "disabled";
}

export function paused(status: "relay_disabled" | "registration_closed" = "relay_disabled"): Response {
  return Response.json({ status }, {
    status: 503,
    headers: { "Cache-Control": "no-store", "Retry-After": "300" },
  });
}

// Also cover sockets restored from hibernation when a deployment changes mode.
export function closeForPause(socket: WebSocket): void {
  try {
    socket.close(1013, "Relay disabled");
  } catch {
    // A peer might already be gone. Continue shutting down the other sockets.
  }
}
