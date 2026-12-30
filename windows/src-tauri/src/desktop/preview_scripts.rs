//! What Preview adds to a page, from `PreviewPointerScript.swift`.

use serde_json::Value;

/// The browser only takes a picture when it draws, and a page that stands still can keep it waiting for
/// more than a second. This makes it draw for a moment, without a change that anybody sees.
pub const DRAW: &str = r#"(() => {
  if (self.drawing?.currentTime < 500) return;
  const root = document.documentElement;
  const opacity = Number(getComputedStyle(root).opacity);
  self.drawing = root.animate({ opacity: [opacity, opacity * 0.999] }, 1000);
})()"#;

/// The controls live in a world of their own. The page can neither see nor call them.
pub const WORLD: &str = "HypergravityPreview";
/// How the controls speak. It exists in their world only.
pub const POST: &str = "hgPreviewPost";

/// In every frame and in the world of the page: takes away what would lead out of the preview.
pub const RESTRICT: &str = r#"
(function() {
  function hide(obj, name) {
    try { if (name in obj) { Object.defineProperty(obj, name, { value: undefined, configurable: false }); } } catch (_) {}
  }
  for (const name of ["clipboard", "share", "usb", "serial", "hid", "bluetooth"]) { hide(Navigator.prototype, name); }
  hide(Document.prototype, "execCommand");
  for (const name of ["RTCPeerConnection", "webkitRTCPeerConnection", "showOpenFilePicker", "showSaveFilePicker", "showDirectoryPicker"]) { hide(window, name); }
  try { Object.defineProperty(window, "print", { value: function() {}, configurable: false }); } catch (_) {}
  for (const event of ["copy", "cut", "paste", "drop", "dragover"]) {
    window.addEventListener(event, ev => { ev.preventDefault(); ev.stopImmediatePropagation(); }, true);
  }
})();
"#;

/// Pointing at elements, and what an agent may ask of the page. `ACCENT` stands before it.
const CONTROLS: &str = r##"
  if (window.top !== window || window.__hgPreview) { return; }
  function post(msg) {
    try { hgPreviewPost(JSON.stringify(msg)); } catch (_) {}
  }

  var isPointing = false;
  var isHeld = false;
  var shield = null;
  var overlay = null;
  var refMap = new Map();
  var nextRef = 1;

  function isSensitiveField(el) {
    if (!el || el.nodeType !== 1) { return false; }
    var tag = (el.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea") {
      var type = (el.getAttribute("type") || "").toLowerCase();
      if (type === "password") { return true; }
      var ac = (el.getAttribute("autocomplete") || "").toLowerCase().split(/\s+/);
      for (var i = 0; i < ac.length; i++) {
        if (ac[i].indexOf("cc-") === 0 || ac[i] === "one-time-code" || ac[i] === "current-password" || ac[i] === "new-password") {
          return true;
        }
      }
    }
    return false;
  }

  function roleOf(el) {
    var explicit = (el.getAttribute && el.getAttribute("role")) || "";
    if (explicit) { return explicit.trim().toLowerCase().slice(0, 48); }
    var tag = (el.tagName || "").toLowerCase();
    if (tag === "a") { return "link"; }
    if (tag === "button") { return "button"; }
    if (tag === "img") { return "image"; }
    if (tag === "input") {
      var t = (el.getAttribute("type") || "text").toLowerCase();
      if (t === "submit" || t === "button" || t === "reset") { return "button"; }
      if (t === "checkbox" || t === "radio") { return t; }
      return "input";
    }
    if (tag === "textarea") { return "textbox"; }
    if (tag === "select") { return "select"; }
    if (/^h[1-6]$/.test(tag)) { return "heading"; }
    return tag || "element";
  }

  function safeTextOf(el) {
    if (!el || isSensitiveField(el)) { return ""; }
    var label = (el.getAttribute && el.getAttribute("aria-label")) || "";
    if (label && label.trim()) { return label.trim().slice(0, 240); }
    var tag = (el.tagName || "").toLowerCase();
    if (tag === "img") { return ((el.getAttribute("alt") || "").trim()).slice(0, 240); }
    if (tag === "textarea" || el.isContentEditable) { return ""; }
    if (tag === "input") {
      var type = (el.getAttribute("type") || "").toLowerCase();
      if (type === "submit" || type === "button" || type === "reset") {
        return ((el.value || "").trim()).slice(0, 240);
      }
      return ((el.getAttribute("placeholder") || "").trim()).slice(0, 240);
    }
    var txt = (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim();
    return txt.slice(0, 240);
  }

  function selectorOf(el) {
    if (!el || el.nodeType !== 1) { return ""; }
    if (el.id && /^[A-Za-z_][A-Za-z0-9_-]*$/.test(el.id)) {
      return "#" + el.id;
    }
    var parts = [];
    var cur = el;
    var depth = 0;
    while (cur && cur.nodeType === 1 && depth < 5) {
      var tag = (cur.tagName || "").toLowerCase();
      if (cur.id && /^[A-Za-z_][A-Za-z0-9_-]*$/.test(cur.id)) {
        parts.unshift("#" + cur.id);
        break;
      }
      var piece = tag;
      if (typeof cur.className === "string") {
        var cls = cur.className.trim().split(/\s+/).filter(function(c) {
          return /^[A-Za-z_][A-Za-z0-9_-]*$/.test(c);
        }).slice(0, 2);
        if (cls.length) { piece += "." + cls.join("."); }
      }
      var parent = cur.parentElement;
      if (parent && parent.children.length > 1) {
        var same = 0, index = 0;
        for (var i = 0; i < parent.children.length; i++) {
          if (parent.children[i].tagName === cur.tagName) {
            same++;
            if (parent.children[i] === cur) { index = same; }
          }
        }
        if (same > 1 && index > 0) { piece += ":nth-of-type(" + index + ")"; }
      }
      parts.unshift(piece);
      cur = parent;
      depth++;
    }
    return parts.join(" > ").slice(0, 400);
  }

  // What a framework keeps on its elements stays in the world of the page. Attributes are seen here too.
  function sourceHintOf(el) {
    var cur = el;
    for (var depth = 0; cur && cur.nodeType === 1 && depth < 6; depth++, cur = cur.parentElement) {
      var dataSrc = cur.getAttribute("data-hg-source") || cur.getAttribute("data-source");
      if (dataSrc) {
        var m = dataSrc.match(/^(.*?):(\d+)$/);
        if (m) { return { file: m[1], line: parseInt(m[2], 10) }; }
        return { file: dataSrc, line: null };
      }
      var dataFile = cur.getAttribute("data-file");
      if (dataFile) {
        var dataLine = parseInt(cur.getAttribute("data-line") || "", 10);
        return { file: dataFile, line: isNaN(dataLine) ? null : dataLine };
      }
    }
    return null;
  }

  function active() { return isPointing || isHeld; }

  function layer(looks) {
    var el = document.createElement("div");
    el.setAttribute("data-hg-preview-overlay", "1");
    el.style.cssText = "all: initial; position: fixed; z-index: 2147483647; box-sizing: border-box; display: none;" + looks;
    document.documentElement.appendChild(el);
    return el;
  }

  // While someone points, a clear layer takes the pointer, so that neither the page nor a frame in it can act.
  function show() {
    if (!document.documentElement) { return; }
    if (active()) {
      if (!shield || !shield.isConnected) { shield = layer("inset: 0; cursor: crosshair;"); }
      if (!overlay || !overlay.isConnected) { overlay = layer("pointer-events: none; border: 1px solid " + ACCENT + ";"); }
      shield.style.display = "block";
    } else {
      if (shield) { shield.style.display = "none"; }
      if (overlay) { overlay.style.display = "none"; }
    }
  }

  function under(x, y) {
    return document.elementsFromPoint(x, y).find(function(el) { return el !== shield && el !== overlay; }) || null;
  }

  function hold(on) {
    if (isHeld === on) { return; }
    isHeld = on;
    show();
  }

  window.addEventListener("mousemove", function(ev) {
    if (!ev.isTrusted) { return; }
    hold(ev.altKey);
    if (!active()) { return; }
    var el = under(ev.clientX, ev.clientY);
    var r = el && el.getBoundingClientRect();
    if (!r || r.width <= 0 || r.height <= 0) { overlay.style.display = "none"; return; }
    overlay.style.left = Math.round(r.left) + "px";
    overlay.style.top = Math.round(r.top) + "px";
    overlay.style.width = Math.round(r.width) + "px";
    overlay.style.height = Math.round(r.height) + "px";
    overlay.style.display = "block";
  }, true);

  for (const kind of ["pointerdown", "pointerup", "mousedown", "mouseup", "click", "dblclick", "auxclick", "contextmenu"]) {
    window.addEventListener(kind, function(ev) {
      if (!ev.isTrusted || !(ev.altKey || active())) { return; }
      ev.preventDefault();
      ev.stopImmediatePropagation();
      if (kind === "click") { pin(under(ev.clientX, ev.clientY)); }
    }, true);
  }
  window.addEventListener("keydown", function(ev) { if (ev.isTrusted && ev.key === "Alt") { hold(true); } }, true);
  window.addEventListener("keyup", function(ev) { if (ev.isTrusted && ev.key === "Alt") { hold(false); } }, true);
  window.addEventListener("blur", function() { hold(false); });

  function pin(target) {
    if (!target || target.nodeType !== 1) { return; }
    var r = target.getBoundingClientRect();
    var hint = sourceHintOf(target);
    post({
      kind: "pin",
      role: roleOf(target),
      text: safeTextOf(target),
      selector: selectorOf(target),
      rect: [Math.round(r.left), Math.round(r.top), Math.round(Math.max(0, r.width)), Math.round(Math.max(0, r.height))],
      view: [window.innerWidth, window.innerHeight],
      sourceFile: hint ? hint.file : null,
      sourceLine: hint ? hint.line : null,
      isSensitive: isSensitiveField(target)
    });
  }

  function findTarget(target) {
    if (!target) { return null; }
    if (refMap.has(target)) {
      var cached = refMap.get(target);
      if (cached && cached.el.isConnected && cached.meta === JSON.stringify(targetMeta(cached.el))) {
        return cached.el;
      }
    }
    return null;
  }

  function targetMeta(el) {
    var form = el.form || (el.closest ? el.closest("form") : null);
    var submitBtn = form ? form.querySelector('button[type="submit"], input[type="submit"]') : null;
    return {
      role: roleOf(el),
      type: (el.getAttribute && el.getAttribute("type")) || "",
      autocomplete: (el.getAttribute && el.getAttribute("autocomplete")) || "",
      name: (el.getAttribute && el.getAttribute("name")) || "",
      aria_label: (el.getAttribute && el.getAttribute("aria-label")) || "",
      text: safeTextOf(el),
      is_password: isSensitiveField(el),
      submit_label: submitBtn ? safeTextOf(submitBtn) : "",
      href: el.getAttribute("href") || "",
      form_action: form ? (form.getAttribute("action") || "") : ""
    };
  }

  function needsPerson(el) {
    const meta = targetMeta(el);
    const label = Object.values(meta).join(" ").normalize("NFKC").replace(/[\u200b-\u200f\u202a-\u202e\u2066-\u2069]/g, "");
    return meta.is_password || /^(file|hidden)$/i.test(meta.type) ||
      /\b(checkout|pay|buy|order|send|post|publish|sign\s*in|log\s*in|delete|purchase|subscribe|transfer)\b/i.test(label);
  }

  function look(args) {
    if (args && args.scroll_to !== undefined && args.scroll_to !== null) {
      var sc = String(args.scroll_to);
      if (/^-?\d+$/.test(sc)) {
        window.scrollTo(0, parseInt(sc, 10));
      } else {
        var target = findTarget(sc);
        if (target && target.scrollIntoView) { target.scrollIntoView({ block: "center" }); }
      }
    }
    refMap.clear();
    var nodes = document.querySelectorAll('a, button, input, textarea, select, [role="button"], [role="link"], [role="tab"]');
    var elements = [];
    for (var i = 0; i < nodes.length && elements.length < 80; i++) {
      var el = nodes[i];
      var r = el.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) { continue; }
      var ref = "e" + (nextRef++);
      refMap.set(ref, { el: el, meta: JSON.stringify(targetMeta(el)) });
      elements.push({
        ref: ref,
        role: roleOf(el),
        text: safeTextOf(el),
        selector: selectorOf(el),
        type: (el.getAttribute("type") || ""),
        autocomplete: (el.getAttribute("autocomplete") || ""),
        is_password: isSensitiveField(el),
        rect: [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]
      });
    }
    var bodyText = (document.body && document.body.innerText) ? document.body.innerText.replace(/\s+/g, " ").trim().slice(0, 4000) : "";
    return {
      url: location.href,
      origin: location.origin,
      title: document.title || "",
      viewport: { width: window.innerWidth, height: window.innerHeight },
      scroll: { x: Math.round(window.scrollX), y: Math.round(window.scrollY) },
      elements: elements,
      text: bodyText
    };
  }

  function refused() { return { ok: false, payload: { error: "Check the element again or use it in Preview yourself." } }; }

  window.__hgPreview = {
    setPointing: function(on) { isPointing = Boolean(on); show(); },
    setHeld: function(on) { hold(Boolean(on)); },
    find: function(text, back, isNew) {
      var selection = window.getSelection();
      if (!text) { selection.removeAllRanges(); return true; }
      // Another letter goes on with the match that is there, and not with the next one.
      if (isNew && selection.rangeCount) { selection.collapseToStart(); }
      return window.find(text, false, back, true, false, false, false);
    },
    execute: function(tool, args) {
      args = args || {};
      if (tool === "browser_look") {
        return { ok: true, payload: look(args) };
      }
      if (tool === "browser_click") {
        var clickEl = findTarget(args.target);
        if (!clickEl || needsPerson(clickEl)) { return refused(); }
        var clickMeta = targetMeta(clickEl);
        clickEl.click();
        return { ok: true, payload: { clicked: true, target: args.target, meta: clickMeta } };
      }
      if (tool === "browser_type") {
        var typeEl = findTarget(args.target);
        if (!typeEl || needsPerson(typeEl)) { return refused(); }
        var typeMeta = targetMeta(typeEl);
        typeEl.focus();
        if (typeEl !== findTarget(args.target)) { return { ok: false, payload: {} }; }
        var value = String(args.text || "");
        if ("value" in typeEl) {
          var setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(typeEl), "value");
          if (setter && setter.set) { setter.set.call(typeEl, value); }
          else { typeEl.value = value; }
          typeEl.dispatchEvent(new Event("input", { bubbles: true }));
          typeEl.dispatchEvent(new Event("change", { bubbles: true }));
        } else if (typeEl.isContentEditable) {
          typeEl.textContent = value;
          typeEl.dispatchEvent(new Event("input", { bubbles: true }));
        }
        if (args.submit && typeEl === findTarget(args.target) && !needsPerson(typeEl)) {
          if (typeEl.form && typeEl.form.requestSubmit) { typeEl.form.requestSubmit(); }
          else if (typeEl.form) { typeEl.form.submit(); }
          else { typeEl.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })); }
        }
        // Never echo typed text back to the helper or model.
        return { ok: true, payload: { typed: true, submitted: Boolean(args.submit), target: args.target, meta: typeMeta } };
      }
      return { ok: false, payload: { error: "Unsupported preview command." } };
    }
  };
"##;

/// The controls with the accent of the app, or the usual one when that is not a plain color.
pub fn controls(accent: &str) -> String {
    let is_plain = accent.len() == 7 && accent.starts_with('#') && accent[1..].bytes().all(|b| b.is_ascii_hexdigit());
    let accent = if is_plain { accent } else { "#9297ff" };
    format!("(function() {{\n  var ACCENT = \"{accent}\";{CONTROLS}}})();")
}

/// Asks the controls for something. A page from elsewhere is not asked, and neither is one without them.
pub fn execute(origin: &str, tool: &str, args: &Value) -> String {
    let (origin, tool) = (Value::from(origin), Value::from(tool));
    format!(
        "(function() {{ return location.origin === {origin} && window.__hgPreview ? window.__hgPreview.execute({tool}, {args}) : {{ ok: false, payload: {{ error: 'Preview script not ready.' }} }}; }})()"
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn only_a_plain_color_gets_into_the_page() {
        assert!(controls("#12ab3F").contains("ACCENT = \"#12ab3F\";"));
        for bad in ["red", "#12ab3", "#12ab3g", "\";alert(1)//", "#ääà"] {
            assert!(controls(bad).contains("ACCENT = \"#9297ff\";"), "{bad}");
        }
    }

    #[test]
    fn what_an_agent_sends_stays_text() {
        let script = execute("http://localhost:3000", "browser_type", &json!({ "text": "\"); alert(1); (\"" }));
        assert!(script.contains(r#"{"text":"\"); alert(1); (\""}"#));
        assert!(script.contains(r#"location.origin === "http://localhost:3000""#));
    }
}
