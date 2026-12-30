// Photographs gallery scenes with the Edge or Chrome on this PC.
// node dev/shoot.mjs <folder> name[@WxH][?scene query][#script to run before the picture] ...
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [folder, ...args] = process.argv.slice(2);
const shots = args.flatMap((arg) => (arg.endsWith(".json") ? JSON.parse(readFileSync(arg, "utf8")) : [parse(arg)]));
function parse(arg) {
  const [, name, width, height, query, script] = arg.match(/^([^@?#]+)(?:@(\d+)x(\d+))?(?:\?([^#]*))?(?:#(.*))?$/s);
  return { name, width: +(width ?? 1440), height: +(height ?? 900), query: query ?? `scene=${name}`, script };
}

const browser = [
  process.env.HG_BROWSER,
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "/usr/bin/microsoft-edge",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
].find((path) => path && existsSync(path));
if (!browser) throw new Error("No Edge or Chrome found. Set HG_BROWSER.");

mkdirSync(folder, { recursive: true });
const profile = mkdtempSync(join(tmpdir(), "hypergravity-book-"));
const child = spawn(browser, [
  "--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run", "--hide-scrollbars",
  "--force-device-scale-factor=1",
  // HG_STILL=1 leaves the graphics card alone and shows a picture of the black hole instead.
  ...(process.env.HG_STILL ? ["--disable-gpu"] : ["--enable-unsafe-webgpu"]),
  "about:blank",
], { stdio: ["ignore", "ignore", "pipe"] });
const address = await new Promise((done, fail) => {
  let said = "";
  child.stderr.on("data", (part) => {
    said += part;
    const found = said.match(/ws:\/\/\S+/);
    if (found) done(found[0]);
  });
  child.on("exit", () => fail(new Error(`The browser ended: ${said}`)));
});

const socket = new WebSocket(address);
await new Promise((done) => socket.addEventListener("open", done));
let count = 0;
const waiting = new Map();
const problems = [];
socket.addEventListener("message", ({ data }) => {
  const said = JSON.parse(data);
  if (said.id) {
    const { done, fail } = waiting.get(said.id);
    waiting.delete(said.id);
    if (said.error) fail(new Error(said.error.message));
    else done(said.result);
  } else if (said.method === "Runtime.exceptionThrown") {
    problems.push(said.params.exceptionDetails.exception?.description ?? said.params.exceptionDetails.text);
  } else if (said.method === "Log.entryAdded" && ["error", "warning"].includes(said.params.entry.level)) {
    problems.push(said.params.entry.text.slice(0, 500));
  } else if (said.method === "Runtime.consoleAPICalled" && said.params.type === "error") {
    problems.push(said.params.args.map((one) => one.value ?? one.description).join(" ").slice(0, 300));
  }
});
const send = (method, params = {}, sessionId) =>
  new Promise((done, fail) => {
    const id = ++count;
    waiting.set(id, { done, fail });
    socket.send(JSON.stringify({ id, method, params, sessionId }));
  });
const pause = (ms) => new Promise((done) => setTimeout(done, ms));

try {
  for (const shot of shots) {
    const { width = 1440, height = 900 } = shot;
    const { browserContextId } = await send("Target.createBrowserContext");
    const { targetId } = await send("Target.createTarget", { url: "about:blank", browserContextId, width, height });
    const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
    const page = (method, params) => send(method, params, sessionId);
    const run = async (expression) => {
      const { result, exceptionDetails } = await page("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
      if (exceptionDetails) problems.push(`${shot.name}: ${exceptionDetails.exception?.description ?? exceptionDetails.text}`);
      return result?.value;
    };
    await page("Runtime.enable");
    await page("Page.enable");
    await page("Log.enable");
    await page("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
    await page("Page.navigate", { url: `http://127.0.0.1:1430/dev/book.html?${shot.query ?? `scene=${shot.name}`}` });
    await run(`new Promise((done) => { const from = Date.now(); const look = () => document.querySelector("#root *") && document.fonts.status === "loaded" || Date.now() - from > 15000 ? done() : setTimeout(look, 50); look(); })`);
    await pause(shot.wait ?? (process.env.HG_STILL || shot !== shots[0] ? 900 : 2200));
    if (shot.script) {
      await run(`(async () => {
        const wait = (ms) => new Promise((done) => setTimeout(done, ms));
        const all = (css) => [...document.querySelectorAll(css)];
        const words = (text, css = "button, a, [role=button], [role=tab], [role=menuitem], [role=option], label") => all(css).find((one) => one.textContent.trim() === text || one.getAttribute("aria-label") === text || one.title === text) ?? all(css).find((one) => one.textContent.includes(text) || one.getAttribute("aria-label")?.includes(text));
        const tap = async (what, css) => { const one = words(what, css) ?? (/^[.#[]/.test(what) ? document.querySelector(what) : null); if (!one) throw new Error("Nothing to press: " + what); one.click(); await wait(260); };
        const type = async (css, text) => { const one = document.querySelector(css); one.focus(); const set = Object.getOwnPropertyDescriptor(one.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype, "value").set; set.call(one, text); one.dispatchEvent(new Event("input", { bubbles: true })); await wait(200); };
        const press = async (key, more = {}) => { (document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent("keydown", { key, code: more.code ?? (key.length === 1 ? "Key" + key.toUpperCase() : key), bubbles: true, cancelable: true, ...more })); await wait(260); };
        ${shot.script}
      })()`);
      await pause(shot.settle ?? 350);
    }
    const { data } = await page("Page.captureScreenshot", { format: "png" });
    writeFileSync(join(folder, `${shot.name}.png`), Buffer.from(data, "base64"));
    const missing = await run("[...(window.__bookUnanswered ?? [])]");
    console.log(`${shot.name}.png ${width}x${height}${missing?.length ? `\n  no sample: ${missing.join(", ")}` : ""}`);
    await send("Target.disposeBrowserContext", { browserContextId });
  }
  for (const problem of new Set(problems)) console.log(`problem: ${problem}`);
} finally {
  await send("Browser.close").catch(() => {});
  await pause(400);
  child.kill();
  // The browser lets go of its files a moment after it has ended.
  await Promise.race([new Promise((done) => child.once("exit", done)), pause(3000)]);
  try {
    rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
  } catch (error) {
    console.log(`left behind: ${profile} (${error.code})`);
  }
}
