import assert from "node:assert/strict";
import test from "node:test";
import { download, offer, due, day } from "../src/model/releases";

function release(version: string) {
  return { draft: false, prerelease: false, tag_name: version, assets: [
    { state: "uploaded", name: "Hypergravity-" + version + "-windows-x86_64-setup.exe", size: 42, browser_download_url: "https://invalid.example" }
  ] };
}
test("offer only a newer stable app with a matching published installer", () => {
  for (const v of ["0.1.9", "0.1.10", "0.1.11-beta", "0.1.11/evil", "1.0", "00.2.0", "perigee-0.2.0"]) {
    assert.equal(offer(release(v), "0.1.10", "windows"), null);
  }
  const r = release("0.1.11");
  assert.equal(offer(r, "0.1.9", "windows"), "0.1.11");
  for (const patch of [{ draft: true }, { prerelease: true }, { assets: [] }, { assets: [{ ...r.assets[0], state: "open" }] }])
    assert.equal(offer({ ...r, ...patch }, "0.1.9", "windows"), null);
  assert.equal(offer(r, "0.1.9", "linux"), null);
  assert.equal(download("0.1.11", "windows"), "https://github.com/jonnyporter/hypergravity/releases/download/0.1.11/Hypergravity-0.1.11-windows-x86_64-setup.exe");
  r.assets[0].name = "Hypergravity-0.1.11-linux-x86_64.AppImage";
  assert.equal(offer(r, "0.1.9", "linux"), "0.1.11");
});
test("one automatic check a day, including after a clock correction", () => {
  assert.equal(due(1, day), false);
  assert.equal(due(1, day + 1), true);
  assert.equal(due(day + 1, day), true);
});
