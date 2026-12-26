import CoreGraphics
import Foundation

/// Strips sensitive HTTP headers and invisible Unicode characters before buffering or RPC return.
enum PreviewHeaderScrubber {
    static let sensitiveHeaders: Set<String> = [
        "cookie",
        "cookies",
        "set-cookie",
        "set_cookie",
        "authorization",
        "proxy-authorization",
    ]

    private static let headerLinePrefixes = [
        "cookie:",
        "set-cookie:",
        "authorization:",
        "proxy-authorization:",
    ]

    static func stripInvisibleUnicode(_ text: String, keepNewlines: Bool = true) -> String {
        guard !text.isEmpty else { return text }
        var out = String.UnicodeScalarView()
        out.reserveCapacity(text.unicodeScalars.count)
        for scalar in text.unicodeScalars {
            let value = scalar.value
            if scalar.properties.generalCategory == .format {
                continue
            }
            if value < 0x20 || value == 0x7F {
                if keepNewlines && (value == 0x0A || value == 0x0D || value == 0x09) {
                    out.append(scalar)
                }
                continue
            }
            out.append(scalar)
        }
        return String(out)
    }

    static func isSensitiveHeaderName(_ raw: String) -> Bool {
        let cleaned = stripInvisibleUnicode(raw, keepNewlines: false)
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
        return sensitiveHeaders.contains(cleaned)
    }

    static func stripHeaders(_ headers: [String: String]) -> [String: String] {
        var result: [String: String] = [:]
        for (rawKey, rawValue) in headers {
            let key = stripInvisibleUnicode(rawKey, keepNewlines: false)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            guard !key.isEmpty, !isSensitiveHeaderName(key) else { continue }
            result[key] = stripInvisibleUnicode(rawValue, keepNewlines: false)
        }
        return result
    }

    static func stripHeaderLines(_ text: String) -> String {
        let cleaned = stripInvisibleUnicode(text)
        return cleaned
            .split(omittingEmptySubsequences: false, whereSeparator: \.isNewline)
            .filter { line in
                let trimmed = line.trimmingCharacters(in: .whitespaces).lowercased()
                return !headerLinePrefixes.contains(where: { trimmed.hasPrefix($0) })
            }
            .joined(separator: "\n")
    }

    static func stripJSONValue(_ value: JSONValue) -> JSONValue {
        switch value {
        case let .string(text):
            return .string(stripHeaderLines(text))
        case let .array(items):
            return .array(items.map(stripJSONValue))
        case let .object(map):
            var out: [String: JSONValue] = [:]
            for (rawKey, rawVal) in map {
                let key = stripInvisibleUnicode(rawKey, keepNewlines: false)
                if isSensitiveHeaderName(key) { continue }
                let low = key.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                if low == "headers" || low == "request_headers" || low == "response_headers" {
                    out[key] = stripHeaderContainer(rawVal)
                } else {
                    out[key] = stripJSONValue(rawVal)
                }
            }
            return .object(out)
        case .int, .double, .bool, .null:
            return value
        }
    }

    private static func stripHeaderContainer(_ value: JSONValue) -> JSONValue {
        switch value {
        case let .object(map):
            var out: [String: JSONValue] = [:]
            for (rawKey, rawVal) in map {
                let key = stripInvisibleUnicode(rawKey, keepNewlines: false)
                guard !isSensitiveHeaderName(key) else { continue }
                out[key] = stripJSONValue(rawVal)
            }
            return .object(out)
        case let .array(items):
            var out: [JSONValue] = []
            for item in items {
                switch item {
                case let .array(pair) where pair.count >= 2:
                    if let name = pair[0].stringValue, isSensitiveHeaderName(name) { continue }
                    out.append(.array(pair.map(stripJSONValue)))
                case let .object(entry):
                    let name = entry["name"]?.stringValue
                        ?? entry["key"]?.stringValue
                        ?? entry["header"]?.stringValue
                    if let name, isSensitiveHeaderName(name) { continue }
                    out.append(stripJSONValue(item))
                case let .string(line):
                    let stripped = stripHeaderLines(line)
                    if !stripped.isEmpty { out.append(.string(stripped)) }
                default:
                    out.append(stripJSONValue(item))
                }
            }
            return .array(out)
        case let .string(raw):
            return .string(stripHeaderLines(raw))
        default:
            return value
        }
    }
}

/// Typed messages received from the injected Preview `WKUserScript`.
enum PreviewScriptMessage: Equatable, Sendable {
    struct PinPayload: Equatable, Sendable {
        var role: String
        var text: String
        var selector: String?
        var rect: [Double]?
        var sourceFile: String?
        var sourceLine: Int?
        var isSensitive: Bool
    }

    struct ConsolePayload: Equatable, Sendable {
        var level: String
        var text: String
        var timestamp: Date
    }

    struct NetworkPayload: Equatable, Sendable {
        var method: String
        var url: String
        var status: Int?
        var ok: Bool
        var durationMs: Double?
        var error: String?
        var headers: [String: String]
        var timestamp: Date
    }

    case pin(PinPayload)
    case console(ConsolePayload)
    case network(NetworkPayload)
    case hmr(url: String?)
}

/// Generates and parses the WebKit script used for Option pointing, console/network hooks, HMR, and browser RPC.
enum PreviewPointerScript {
    static let messageHandlerName = "hgPreview"
    static let maxTextLength = 240
    static let maxConsoleLength = 2000
    static let maxSelectorLength = 400
    static let maxURLLength = 2048

    static func accentHex(from rgb: RGB) -> String {
        String(format: "#%06x", rgb.hex & 0xFFFFFF)
    }

    static func jsStringLiteral(_ value: String) -> String {
        guard let data = try? JSONEncoder().encode([value]),
              let raw = String(data: data, encoding: .utf8),
              raw.count >= 2 else {
            return "\"\""
        }
        var literal = String(raw.dropFirst().dropLast())
        literal = literal.replacingOccurrences(of: "\u{2028}", with: "\\u2028")
        literal = literal.replacingOccurrences(of: "\u{2029}", with: "\\u2029")
        literal = literal.replacingOccurrences(of: "</", with: "<\\/")
        return literal
    }

    static func jsJSONLiteral(_ value: JSONValue) -> String {
        guard let data = try? JSONEncoder().encode(value),
              var raw = String(data: data, encoding: .utf8) else {
            return "{}"
        }
        raw = raw.replacingOccurrences(of: "\u{2028}", with: "\\u2028")
        raw = raw.replacingOccurrences(of: "\u{2029}", with: "\\u2029")
        raw = raw.replacingOccurrences(of: "</", with: "<\\/")
        return raw
    }

    static func parseMessage(_ raw: Any, now: Date = Date()) -> PreviewScriptMessage? {
        guard let dict = raw as? [String: Any],
              let rawKind = dict["kind"] as? String else {
            return nil
        }
        switch rawKind {
        case "pin":
            let role = boundedClean(dict["role"] as? String, limit: 48) ?? "element"
            let isSensitive = (dict["isSensitive"] as? Bool) ?? false
            let rawText = isSensitive ? "" : (boundedClean(dict["text"] as? String, limit: maxTextLength) ?? "")
            let selector = boundedClean(dict["selector"] as? String, limit: maxSelectorLength)
            let sourceFile = boundedClean(dict["sourceFile"] as? String, limit: 512).flatMap { path in
                path.hasPrefix("/") || path.hasPrefix("~") || path.contains("\\") ||
                path.split(separator: "/").contains("..") ? nil : path
            }
            let sourceLine = parsePositiveInt(dict["sourceLine"])
            let rect = parseRect(dict["rect"])
            return .pin(PreviewScriptMessage.PinPayload(
                role: role,
                text: rawText,
                selector: selector,
                rect: rect,
                sourceFile: sourceFile,
                sourceLine: sourceLine,
                isSensitive: isSensitive
            ))

        case "console":
            let rawLevel = (boundedClean(dict["level"] as? String, limit: 16) ?? "log").lowercased()
            let level = ["log", "info", "warn", "error", "debug"].contains(rawLevel) ? rawLevel : "log"
            let text = PreviewHeaderScrubber.stripInvisibleUnicode(
                String((dict["text"] as? String ?? "").prefix(maxConsoleLength))
            )
            return .console(PreviewScriptMessage.ConsolePayload(level: level, text: text, timestamp: now))

        case "network":
            let method = (boundedClean(dict["method"] as? String, limit: 16) ?? "GET").uppercased()
            guard let url = boundedClean(dict["url"] as? String, limit: maxURLLength) else {
                return nil
            }
            let status = parsePositiveInt(dict["status"])
            let error = boundedClean(dict["error"] as? String, limit: 500)
            let ok: Bool
            if let explicitOK = dict["ok"] as? Bool {
                ok = explicitOK
            } else if let status {
                ok = (200...399).contains(status) && error == nil
            } else {
                ok = error == nil
            }
            let durationMs = parseFiniteDouble(dict["durationMs"]).map { max(0, $0) }
            var headers: [String: String] = [:]
            if let rawHeaders = dict["headers"] as? [String: Any] {
                for (k, v) in rawHeaders {
                    if let s = v as? String { headers[k] = s }
                }
            }
            return .network(PreviewScriptMessage.NetworkPayload(
                method: method,
                url: url,
                status: status,
                ok: ok,
                durationMs: durationMs,
                error: error,
                headers: PreviewHeaderScrubber.stripHeaders(headers),
                timestamp: now
            ))

        case "hmr":
            let url = boundedClean(dict["url"] as? String, limit: maxURLLength)
            return .hmr(url: url)

        default:
            return nil
        }
    }

    static func makePin(
        from payload: PreviewScriptMessage.PinPayload,
        imageDataURL: String? = nil,
        id: String = "pin_\(UUID().uuidString.prefix(8).lowercased())"
    ) -> PreviewPin {
        let role = payload.role.isEmpty ? "element" : payload.role
        let safeText = payload.isSensitive ? "" : payload.text
        let safeImage: String?
        if payload.isSensitive {
            safeImage = nil
        } else if let imageDataURL, imageDataURL.hasPrefix("data:image/jpeg;base64,/9j/") {
            safeImage = imageDataURL
        } else {
            safeImage = nil
        }

        let probe = PreviewPin(
            id: id,
            kind: .dom,
            label: "",
            sourceFile: payload.sourceFile,
            sourceLine: payload.sourceLine,
            selector: payload.selector,
            role: role,
            text: safeText.isEmpty ? nil : safeText,
            rect: payload.rect,
            imageDataURL: safeImage
        )
        let label: String
        if let spot = probe.sourceSpot {
            let shortText = safeText.cut(to: 32)
            label = shortText.isEmpty ? "The \(role), \(spot)" : "The \(role) \(shortText), \(spot)"
        } else {
            // Keep label empty so `PreviewPin.displayLabel` uses the role, text, and size fallback.
            label = ""
        }
        return PreviewPin(
            id: id,
            kind: .dom,
            label: label,
            sourceFile: payload.sourceFile,
            sourceLine: payload.sourceLine,
            selector: payload.selector,
            role: role,
            text: safeText.isEmpty ? nil : safeText,
            rect: payload.rect,
            imageDataURL: safeImage
        )
    }

    /// Clamps a DOM rect into the web view bounds for fallback pin cropping.
    static func cropRect(for rawRect: [Double]?, in bounds: CGRect) -> CGRect? {
        guard let rawRect, rawRect.count == 4,
              bounds.width > 0, bounds.height > 0,
              rawRect.allSatisfy(\.isFinite),
              rawRect[2] > 0, rawRect[3] > 0 else {
            return nil
        }
        let candidate = CGRect(x: rawRect[0], y: rawRect[1], width: rawRect[2], height: rawRect[3])
            .insetBy(dx: -4, dy: -4)
        let clamped = candidate.intersection(bounds)
        guard !clamped.isNull, clamped.width >= 2, clamped.height >= 2 else { return nil }
        return clamped.integral
    }

    /// Converts a `WKWebView.evaluateJavaScript` value into a `JSONValue`, distinguishing booleans from numbers.
    static func convertJSON(_ raw: Any?) -> JSONValue {
        guard let raw, !(raw is NSNull) else { return .null }
        if let text = raw as? String { return .string(text) }
        if let number = raw as? NSNumber {
            if CFGetTypeID(number) == CFBooleanGetTypeID() {
                return .bool(number.boolValue)
            }
            let doubleValue = number.doubleValue
            guard doubleValue.isFinite else { return .null }
            if doubleValue == doubleValue.rounded(.towardZero),
               doubleValue >= -0x1p63,
               doubleValue < 0x1p63 {
                return .int(Int(doubleValue))
            }
            return .double(doubleValue)
        }
        if let array = raw as? [Any] {
            return .array(array.map(convertJSON))
        }
        if let dict = raw as? [String: Any] {
            var out: [String: JSONValue] = [:]
            for (k, v) in dict { out[k] = convertJSON(v) }
            return .object(out)
        }
        return .string(String(describing: raw))
    }

    // Page diagnostics have a separate handler. They can never cause a pin or an action.
    static let diagnostics = #"""
        (function() {
          const handler = window.webkit?.messageHandlers?.hgDiagnostics;
          function post(msg) {
            try { handler?.postMessage(msg); } catch (_) {}
          }
          // Console interception.
          ["log", "info", "warn", "error", "debug"].forEach(function(level) {
            var orig = console[level];
            if (typeof orig !== "function") { return; }
            console[level] = function() {
              try {
                var parts = [];
                for (var i = 0; i < arguments.length; i++) {
                  var arg = arguments[i];
                  if (typeof arg === "string") {
                    parts.push(arg);
                  } else if (arg && arg.message) {
                    parts.push(String(arg.message));
                  } else {
                    try { parts.push(JSON.stringify(arg)); } catch (_) { parts.push(String(arg)); }
                  }
                }
                post({ kind: "console", level: level, text: parts.join(" ").slice(0, 2000) });
              } catch (_) {}
              return orig.apply(this, arguments);
            };
          });

          window.addEventListener("error", function(ev) {
            var msg = (ev && ev.message) ? String(ev.message) : "Script error";
            post({ kind: "console", level: "error", text: msg.slice(0, 2000) });
          });

          window.addEventListener("unhandledrejection", function(ev) {
            var reason = ev && ev.reason;
            var msg = (reason && reason.message) ? String(reason.message) : String(reason || "Unhandled rejection");
            post({ kind: "console", level: "error", text: msg.slice(0, 2000) });
          });

          // Network interception (metadata only, never cookies, auth headers, or bodies).
          if (typeof window.fetch === "function") {
            var origFetch = window.fetch;
            window.fetch = function(input, init) {
              var method = ((init && init.method) || (input && input.method) || "GET").toUpperCase();
              var url = (typeof input === "string") ? input : (input && input.url) || "";
              var started = performance.now ? performance.now() : Date.now();
              return origFetch.apply(this, arguments).then(function(resp) {
                var dur = (performance.now ? performance.now() : Date.now()) - started;
                post({ kind: "network", method: method, url: String(url).slice(0, 2048), status: resp.status, ok: resp.ok, durationMs: dur, headers: {} });
                return resp;
              }, function(err) {
                var dur = (performance.now ? performance.now() : Date.now()) - started;
                post({ kind: "network", method: method, url: String(url).slice(0, 2048), status: null, ok: false, durationMs: dur, error: String((err && err.message) || err).slice(0, 500), headers: {} });
                throw err;
              });
            };
          }

          if (typeof window.XMLHttpRequest === "function") {
            var origOpen = XMLHttpRequest.prototype.open;
            var origSend = XMLHttpRequest.prototype.send;
            XMLHttpRequest.prototype.open = function(method, url) {
              this.__hgMethod = String(method || "GET").toUpperCase();
              this.__hgURL = String(url || "").slice(0, 2048);
              return origOpen.apply(this, arguments);
            };
            XMLHttpRequest.prototype.send = function() {
              var xhr = this;
              var started = performance.now ? performance.now() : Date.now();
              function report(errText) {
                var dur = (performance.now ? performance.now() : Date.now()) - started;
                var st = xhr.status || null;
                var ok = !errText && st !== null && st >= 200 && st < 400;
                post({ kind: "network", method: xhr.__hgMethod || "GET", url: xhr.__hgURL || "", status: st, ok: ok, durationMs: dur, error: errText || null, headers: {} });
              }
              xhr.addEventListener("load", function() { report(null); });
              xhr.addEventListener("error", function() { report("Network error"); });
              xhr.addEventListener("abort", function() { report("Aborted"); });
              return origSend.apply(this, arguments);
            };
          }

          // HMR activity detection for Vite, Next.js, and Astro.
          function noteHMR(url) { post({ kind: "hmr", url: url ? String(url).slice(0, 2048) : null }); }
          ["vite:beforeUpdate", "vite:afterUpdate", "vite:beforeFullReload", "astro:after-swap"].forEach(function(name) {
            window.addEventListener(name, function() { noteHMR(location.href); });
          });
          if (typeof window.WebSocket === "function") {
            var OrigWS = window.WebSocket;
            function WrappedWS(url, protocols) {
              var ws = protocols === undefined ? new OrigWS(url) : new OrigWS(url, protocols);
              try {
                var u = String(url || "");
                var protoStr = Array.isArray(protocols) ? protocols.join(",") : String(protocols || "");
                var looksHMR = /vite-hmr|webpack-hmr|__next|@vite|astro/i.test(u + " " + protoStr);
                if (looksHMR) {
                  ws.addEventListener("message", function(ev) {
                    var data = typeof ev.data === "string" ? ev.data : "";
                    if (/"type"\s*:\s*"(update|full-reload|css-update)"|"action"\s*:\s*"(built|sync)"/i.test(data)) {
                      noteHMR(u);
                    }
                  });
                }
              } catch (_) {}
              return ws;
            }
            WrappedWS.prototype = OrigWS.prototype;
            WrappedWS.CONNECTING = OrigWS.CONNECTING;
            WrappedWS.OPEN = OrigWS.OPEN;
            WrappedWS.CLOSING = OrigWS.CLOSING;
            WrappedWS.CLOSED = OrigWS.CLOSED;
            window.WebSocket = WrappedWS;
          }

        })();
        """#

    static let restrictPage = #"""
        (function() {
          function hide(obj, name) {
            try { Object.defineProperty(obj, name, { value: undefined, configurable: false }); } catch (_) {}
          }
          hide(Navigator.prototype, "clipboard");
          hide(Navigator.prototype, "share");
          hide(Document.prototype, "execCommand");
          hide(window, "RTCPeerConnection");
          hide(window, "webkitRTCPeerConnection");
          for (const event of ["copy", "cut", "paste", "drop", "dragover"]) {
            window.addEventListener(event, ev => { ev.preventDefault(); ev.stopImmediatePropagation(); }, true);
          }
        })();
        """#

    static func source(accentHex: String) -> String {
        let color = isValidHexColor(accentHex) ? accentHex : "#9297ff"
        return #"""
        (function() {
          if (window.__hgPreview) { return; }
          var handler = (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.hgPreview) || null;
          function post(msg) {
            try { if (handler) { handler.postMessage(msg); } } catch (_) {}
          }

          var ACCENT = \#(jsStringLiteral(color));
          var isPointing = false;
          var isOptionHeld = false;
          var overlay = null;
          var hovered = null;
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
              var keys = Object.keys(cur);
              for (var i = 0; i < keys.length; i++) {
                var k = keys[i];
                if (k.indexOf("__reactFiber$") === 0 || k.indexOf("__reactInternalInstance$") === 0) {
                  var fiber = cur[k];
                  for (var step = 0; fiber && step < 12; step++, fiber = fiber.return) {
                    var src = fiber._debugSource || (fiber._debugOwner && fiber._debugOwner._debugSource);
                    if (src && src.fileName) {
                      return { file: String(src.fileName), line: src.lineNumber ? Number(src.lineNumber) : null };
                    }
                  }
                }
                if (k === "__vueParentComponent") {
                  var v = cur[k];
                  if (v && v.type && v.type.__file) {
                    return { file: String(v.type.__file), line: null };
                  }
                }
                if (k === "__vue__") {
                  var v2 = cur[k];
                  if (v2 && v2.$options && v2.$options.__file) {
                    return { file: String(v2.$options.__file), line: null };
                  }
                }
                if (k === "__svelte_meta") {
                  var loc = cur[k] && cur[k].loc;
                  if (loc && loc.file) {
                    return { file: String(loc.file), line: loc.line ? Number(loc.line) : null };
                  }
                }
              }
            }
            return null;
          }

          function active() { return isPointing || isOptionHeld; }

          function ensureOverlay() {
            if (overlay) { return overlay; }
            if (!document.documentElement) { return null; }
            var el = document.createElement("div");
            el.setAttribute("data-hg-preview-overlay", "1");
            el.style.position = "fixed";
            el.style.pointerEvents = "none";
            el.style.zIndex = "2147483647";
            el.style.border = "1px solid " + ACCENT;
            el.style.boxSizing = "border-box";
            el.style.background = "transparent";
            el.style.display = "none";
            document.documentElement.appendChild(el);
            overlay = el;
            return el;
          }

          function hideOverlay() {
            hovered = null;
            if (overlay) { overlay.style.display = "none"; }
          }

          function drawOverlay(el) {
            if (!el || el === overlay || !active()) { hideOverlay(); return; }
            var ov = ensureOverlay();
            if (!ov) { return; }
            var r = el.getBoundingClientRect();
            if (r.width <= 0 || r.height <= 0) { hideOverlay(); return; }
            hovered = el;
            ov.style.left = Math.round(r.left) + "px";
            ov.style.top = Math.round(r.top) + "px";
            ov.style.width = Math.round(r.width) + "px";
            ov.style.height = Math.round(r.height) + "px";
            ov.style.display = "block";
          }

          function onMove(ev) {
            if (!ev.isTrusted) { return; }
            if (ev.altKey !== isOptionHeld) { isOptionHeld = ev.altKey; }
            if (!active()) { hideOverlay(); return; }
            drawOverlay(ev.target);
          }

          function onClick(ev) {
            if (!ev.isTrusted) { return; }
            if (ev.altKey) { isOptionHeld = true; }
            if (!active()) { return; }
            var target = ev.target;
            if (!target || target === overlay || target.nodeType !== 1) { return; }
            ev.preventDefault();
            ev.stopPropagation();
            if (ev.stopImmediatePropagation) { ev.stopImmediatePropagation(); }
            pin(target);
          }

          function pin(target) {
            if (!target || target === overlay || target.nodeType !== 1) { return; }
            var r = target.getBoundingClientRect();
            var hint = sourceHintOf(target);
            post({
              kind: "pin",
              role: roleOf(target),
              text: safeTextOf(target),
              selector: selectorOf(target),
              rect: [Math.round(r.left), Math.round(r.top), Math.round(Math.max(0, r.width)), Math.round(Math.max(0, r.height))],
              sourceFile: hint ? hint.file : null,
              sourceLine: hint ? hint.line : null,
              isSensitive: isSensitiveField(target)
            });
          }

          function onKeyDown(ev) {
            if (!ev.isTrusted) { return; }
            if (ev.key === "Alt") {
              isOptionHeld = true;
              if (hovered) { drawOverlay(hovered); }
            }
          }

          function onKeyUp(ev) {
            if (!ev.isTrusted) { return; }
            if (ev.key === "Alt") {
              isOptionHeld = false;
              if (!isPointing) { hideOverlay(); }
            }
          }

          function onBlur() {
            isOptionHeld = false;
            if (!isPointing) { hideOverlay(); }
          }

          document.addEventListener("mousemove", onMove, true);
          window.addEventListener("click", onClick, true);
          for (const kind of ["mousedown", "mouseup", "pointerdown", "pointerup"]) {
            window.addEventListener(kind, ev => {
              if (ev.isTrusted && (ev.altKey || active())) {
                ev.preventDefault();
                ev.stopImmediatePropagation();
              }
            }, true);
          }
          window.addEventListener("keydown", onKeyDown, true);
          window.addEventListener("keyup", onKeyUp, true);
          window.addEventListener("blur", onBlur);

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

          window.__hgPreview = {
            pointAt: function(x, y) {
              const el = document.elementFromPoint(x, y);
              if (!el || el === overlay || (hovered && hovered !== el)) { return; }
              pin(el);
            },
            setPointing: function(on) {
              isPointing = Boolean(on);
              if (!active()) { hideOverlay(); }
            },
            setOptionHeld: function(on) {
              isOptionHeld = Boolean(on);
              if (!active()) { hideOverlay(); }
            },
            execute: function(tool, args) {
              args = args || {};
              if (tool === "browser_look") {
                return { ok: true, payload: look(args) };
              }
              if (tool === "browser_click") {
                var clickEl = findTarget(args.target);
                if (!clickEl || needsPerson(clickEl)) { return { ok: false, payload: { error: "Check the element again or use it in Preview yourself." } }; }
                var clickMeta = targetMeta(clickEl);
                clickEl.click();
                return { ok: true, payload: { clicked: true, target: args.target, meta: clickMeta } };
              }
              if (tool === "browser_type") {
                var typeEl = findTarget(args.target);
                if (!typeEl || needsPerson(typeEl)) { return { ok: false, payload: { error: "Check the element again or use it in Preview yourself." } }; }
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
        })();
        """#
    }

    private static func isValidHexColor(_ raw: String) -> Bool {
        guard raw.count == 7, raw.hasPrefix("#") else { return false }
        return raw.dropFirst().allSatisfy { $0.isHexDigit }
    }

    private static func boundedClean(_ raw: String?, limit: Int) -> String? {
        guard let raw else { return nil }
        let cleaned = PreviewHeaderScrubber.stripInvisibleUnicode(raw, keepNewlines: false)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleaned.isEmpty else { return nil }
        return String(cleaned.prefix(limit))
    }

    private static func parsePositiveInt(_ raw: Any?) -> Int? {
        guard let num = raw as? NSNumber, CFGetTypeID(num) != CFBooleanGetTypeID() else { return nil }
        let value = num.doubleValue
        guard value.isFinite, value > 0, value < 0x1p63 else { return nil }
        return Int(value)
    }

    private static func parseFiniteDouble(_ raw: Any?) -> Double? {
        guard let num = raw as? NSNumber, CFGetTypeID(num) != CFBooleanGetTypeID() else { return nil }
        let value = num.doubleValue
        return value.isFinite ? value : nil
    }

    private static func parseRect(_ raw: Any?) -> [Double]? {
        guard let list = raw as? [Any], list.count == 4 else { return nil }
        var nums: [Double] = []
        nums.reserveCapacity(4)
        for item in list {
            guard let d = parseFiniteDouble(item) else { return nil }
            nums.append(d)
        }
        guard nums[2] >= 0, nums[3] >= 0 else { return nil }
        return nums
    }
}
