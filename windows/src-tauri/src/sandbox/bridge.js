(() => {
  const { port1, port2 } = new MessageChannel();
  const send = port1.postMessage.bind(port1);
  const listen = window.addEventListener.bind(window);
  const tell = window.dispatchEvent.bind(window);
  const { stringify } = JSON;
  const Message = MessageEvent;

  // A click or a key of the person. The app acts on nothing without one.
  let down = null;
  listen("mousedown", (event) => {
    if (event.isTrusted && event.button === 0) down = event.ctrlKey ? null : [event.clientX, event.clientY];
  }, true);
  listen("mouseup", (event) => {
    if (!event.isTrusted || event.button !== 0 || !down) return;
    const [x, y] = down;
    down = null;
    if (Math.hypot(event.clientX - x, event.clientY - y) <= 8) send({ gesture: true });
  }, true);
  listen("keydown", (event) => {
    if (event.isTrusted && !event.repeat && !event.ctrlKey && !event.altKey && !event.metaKey && (event.key === "Enter" || event.key === " ")) send({ gesture: true });
  }, true);

  Object.defineProperty(window, "hgSandbox", {
    value: Object.freeze({ postMessage: (message) => send({ message: typeof message === "string" ? message : stringify(message) }) }),
  });
  port1.onmessage = ({ data }) => tell(new Message("message", { data, origin: "hg-sandbox://app" }));
  parent.postMessage("bridge", "*", [port2]);

  // None has a use here, and calls would get past the rules for the network.
  for (const name of ["RTCPeerConnection", "webkitRTCPeerConnection"]) delete window[name];
  if (window.chrome) delete window.chrome.webview;

  // A page without an origin has no storage. Many expect one, so theirs lasts as long as they do.
  const storage = () => {
    const kept = new Map();
    const own = {
      getItem: (key) => kept.get(`${key}`) ?? null,
      setItem: (key, value) => void kept.set(`${key}`, `${value}`),
      removeItem: (key) => void kept.delete(`${key}`),
      clear: () => kept.clear(),
      key: (index) => [...kept.keys()][index] ?? null,
    };
    return new Proxy(own, {
      get: (_, key) => (key === "length" ? kept.size : own[key] ?? kept.get(key)),
      set: (_, key, value) => (kept.set(key, `${value}`), true),
      deleteProperty: (_, key) => (kept.delete(key), true),
      has: (_, key) => key in own || kept.has(key),
      ownKeys: () => [...kept.keys()],
      getOwnPropertyDescriptor: (_, key) => (kept.has(key) ? { value: kept.get(key), writable: true, enumerable: true, configurable: true } : undefined),
    });
  };
  for (const name of ["localStorage", "sessionStorage"]) Object.defineProperty(window, name, { value: storage() });
  document.currentScript.remove();
})();
