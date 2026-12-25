// Hands every request to the relay Worker unchanged, WebSocket upgrades included.
// Rooms live in that Worker, so the old and the new address reach the same rooms.
export default {
  fetch(request, env) {
    return env.RELAY.fetch(request);
  },
};
