import CoreGraphics
import Foundation

/// The addresses a phone's preview loads. `hg-preview://port-5173/path` is the app that runs on port 5173
/// of the Mac, fetched through the helper. A page is content from outside, so nothing here trusts it.
enum PreviewAddress {
    static let scheme = "hg-preview"

    static func root(port: Int) -> URL? { url(port: port, pathAndQuery: "/") }

    static func url(port: Int, pathAndQuery: String) -> URL? {
        guard (1...65535).contains(port), pathAndQuery.hasPrefix("/") else { return nil }
        return URL(string: "\(scheme)://port-\(port)\(pathAndQuery)")
    }

    /// The port an address stands for, or nil for anything that is not one of these addresses.
    static func port(of url: URL) -> Int? {
        guard url.scheme?.lowercased() == scheme, url.user == nil, url.password == nil, url.port == nil,
              let host = url.host?.lowercased(), host.hasPrefix("port-"),
              let port = Int(host.dropFirst("port-".count)), (1...65535).contains(port),
              host == "port-\(port)" else { return nil }
        return port
    }

    /// Where the helper answers for this address. Nil when the port is not one of the project's, or when
    /// the path could lead out of the proxy.
    static func helperTarget(sessionID: String, url: URL, allowedPorts: [Int]) -> String? {
        guard let port = port(of: url), allowedPorts.contains(port),
              let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              isSafePath(parts.percentEncodedPath),
              let session = try? ProjectPath.segment(sessionID) else { return nil }
        var path = parts.percentEncodedPath
        if path.isEmpty { path = "/" }
        let query = parts.percentEncodedQuery.map { "?\($0)" } ?? ""
        return proxyRead(session: session, port: port, rest: String(path.dropFirst()) + query).path
    }

    /// The helper's two proxy routes, spelled so that the check of all calls can read them. `rest` is the
    /// page's own path without its first slash, with its query.
    private static func proxyRead(session: String, port: Int, rest: String) -> (method: String, path: String) {
        ("GET", "/api/sessions/\(session)/preview/proxy/\(port)/\(rest)")
    }

    static func socketPath(sessionID: String, port: Int, pathAndQuery: String) -> String? {
        guard let session = try? ProjectPath.segment(sessionID), pathAndQuery.hasPrefix("/") else { return nil }
        let rest = String(pathAndQuery.dropFirst())
        return "/ws/sessions/\(session)/preview/proxy/\(port)/\(rest)"
    }

    /// Only requests through the project proxy can skip the helper's usual request builder.
    static func isProxyTarget(_ target: String) -> Bool {
        let path = String(target.prefix { $0 != "?" })
        let parts = path.split(separator: "/", maxSplits: 7, omittingEmptySubsequences: false)
        guard parts.count == 8, parts[0].isEmpty, parts[1] == "api", parts[2] == "sessions",
              !parts[3].isEmpty, parts[4] == "preview", parts[5] == "proxy",
              let port = Int(parts[6]), (1...65535).contains(port) else { return false }
        return isSafePath(path)
    }

    static func isSafePath(_ encoded: String) -> Bool {
        let lower = encoded.lowercased()
        guard !lower.contains("\\"), !lower.contains("%2f"), !lower.contains("%5c"), !lower.contains("%00") else {
            return false
        }
        return encoded.split(separator: "/").allSatisfy { piece in
            let decoded = String(piece).removingPercentEncoding ?? String(piece)
            return decoded != "." && decoded != ".."
        }
    }

    /// The helper rewrites a redirect to its own proxy path. This is the same place for the web view.
    static func address(forHelperLocation location: String, sessionID: String, allowedPorts: [Int]) -> URL? {
        guard let session = try? ProjectPath.segment(sessionID) else { return nil }
        let prefix = "/api/sessions/\(session)/preview/proxy/"
        guard location.hasPrefix(prefix) else { return nil }
        let rest = location.dropFirst(prefix.count)
        let digits = rest.prefix { $0.isNumber }
        guard let port = Int(digits), allowedPorts.contains(port) else { return nil }
        let tail = String(rest.dropFirst(digits.count))
        return url(port: port, pathAndQuery: tail.hasPrefix("/") ? tail : "/" + tail)
    }

    /// Whether the web view may go there by itself. Everything else stays shut.
    static func mayOpen(_ url: URL, allowedPorts: [Int]) -> Bool {
        if url.absoluteString == "about:blank" { return true }
        return port(of: url).map(allowedPorts.contains) ?? false
    }

    private static let sentOn: Set<String> = [
        "accept", "accept-language", "content-type", "range", "x-requested-with",
    ]

    /// Only harmless headers of the page go to the Mac. The key of this phone is added by the app alone.
    static func requestHeaders(_ page: [String: String]) -> [String: String] {
        page.reduce(into: [:]) { out, pair in
            if sentOn.contains(pair.key.lowercased()) { out[pair.key] = pair.value }
        }
    }

    private static let kept: Set<String> = [
        "content-type", "content-range", "accept-ranges", "cache-control", "content-security-policy",
    ]

    static func responseHeaders(_ helper: [String: String]) -> [String: String] {
        helper.reduce(into: [:]) { out, pair in
            let name = pair.key.lowercased()
            if kept.contains(name) { out[name] = pair.value }
        }
    }
}

/// What the preview screen on a phone can show.
enum PreviewPhoneState: Equatable {
    case looking
    case unreachable
    case updateMac
    case nothing
    case running([Int])

    static func after(_ answer: Result<PreviewSupportResult<PreviewInfo>, Error>) -> PreviewPhoneState {
        switch answer {
        case .failure: return .unreachable
        case let .success(result):
            guard result.isSupported else { return .updateMac }
            var ports = result.value?.projectPorts ?? []
            if let port = result.value?.port, ports.contains(port) {
                ports.removeAll { $0 == port }
                ports.insert(port, at: 0)
            }
            return ports.isEmpty ? .nothing : .running(ports)
        }
    }

    var ports: [Int] {
        if case let .running(ports) = self { return ports }
        return []
    }

    func selection(keeping port: Int?) -> Int? {
        if let port, ports.contains(port) { return port }
        return ports.first
    }

    /// The one line that says why nothing is shown.
    var line: String? {
        switch self {
        case .looking: return Copy.Preview.looking
        case .unreachable: return Copy.Preview.lostMac
        case .updateMac: return Copy.Preview.updateMac
        case .nothing: return Copy.Preview.empty
        case .running: return nil
        }
    }
}

/// A page's WebSocket, which `WKURLSchemeHandler` can't intercept, goes through the app.
enum PreviewSocket {
    static let handlerName = "hgSocket"
    static let maxOpen = 8
    static let maxMessageBytes = 1_000_000
    static let maxProtocols = 4

    enum Ask: Equatable {
        case open(id: Int, port: Int, pathAndQuery: String, protocols: [String])
        case text(id: Int, String)
        case binary(id: Int, Data)
        case close(id: Int)
    }

    /// Reads what the page's script sent. Anything that is not exactly right is dropped.
    static func ask(_ body: Any, pagePort: Int, allowedPorts: [Int]) -> Ask? {
        guard let message = body as? [String: Any], let op = message["op"] as? String,
              let id = message["id"] as? Int, id > 0 else { return nil }
        switch op {
        case "open":
            guard allowedPorts.contains(pagePort), let raw = message["url"] as? String, raw.utf8.count <= 4096,
                  let parts = URLComponents(string: raw), let scheme = parts.scheme?.lowercased(),
                  scheme == "ws" || scheme == "wss", parts.user == nil, parts.password == nil,
                  let host = parts.host?.lowercased(),
                  ["localhost", "127.0.0.1", "port-\(pagePort)"].contains(host),
                  parts.port == nil || parts.port == pagePort,
                  PreviewAddress.isSafePath(parts.percentEncodedPath) else { return nil }
            let protocols = (message["protocols"] as? [String] ?? []).filter(isToken)
            let path = parts.percentEncodedPath.isEmpty ? "/" : parts.percentEncodedPath
            let query = parts.percentEncodedQuery.map { "?\($0)" } ?? ""
            return .open(id: id, port: pagePort, pathAndQuery: path + query, protocols: Array(protocols.prefix(maxProtocols)))
        case "send":
            if let text = message["text"] as? String, text.utf8.count <= maxMessageBytes { return .text(id: id, text) }
            if let coded = message["base64"] as? String, coded.utf8.count <= maxMessageBytes * 4 / 3 + 4,
               let data = Data(base64Encoded: coded), data.count <= maxMessageBytes { return .binary(id: id, data) }
            return nil
        case "close":
            return .close(id: id)
        default:
            return nil
        }
    }

    private static func isToken(_ text: String) -> Bool {
        !text.isEmpty && text.count <= 100 && text.unicodeScalars.allSatisfy {
            $0.isASCII && ($0.properties.isAlphabetic || ("0"..."9").contains($0) || "!#$%&'*+-.^_`|~".unicodeScalars.contains($0))
        }
    }

    /// Stands in for `window.WebSocket`. What comes back is handed to `window.__hgSocket`.
    static let script = """
    (() => {
      const post = m => window.webkit.messageHandlers.hgSocket.postMessage(m);
      const open = new Map(); let next = 1;
      const toBase64 = bytes => { let s = ''; for (let i = 0; i < bytes.length; i += 32768) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 32768)); return btoa(s); };
      class HGSocket extends EventTarget {
        constructor(url, protocols) {
          super(); this.id = next++; this.url = String(new URL(url, location.href)).replace(/^hg-preview:/, 'ws:');
          this.readyState = 0; this.protocol = ''; this.extensions = ''; this.bufferedAmount = 0; this.binaryType = 'blob';
          open.set(this.id, this);
          post({op: 'open', id: this.id, url: this.url, protocols: [].concat(protocols || [])});
        }
        send(data) {
          if (this.readyState !== 1) throw new DOMException('Not open', 'InvalidStateError');
          if (typeof data === 'string') return post({op: 'send', id: this.id, text: data});
          const bytes = data instanceof Blob ? data.arrayBuffer() : Promise.resolve(ArrayBuffer.isView(data) ? data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength) : data);
          bytes.then(b => post({op: 'send', id: this.id, base64: toBase64(new Uint8Array(b))}));
        }
        close() { if (this.readyState > 1) return; this.readyState = 2; post({op: 'close', id: this.id}); }
        fire(event) { const handler = this['on' + event.type]; if (handler) handler.call(this, event); this.dispatchEvent(event); }
      }
      Object.assign(HGSocket, {CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3});
      Object.assign(HGSocket.prototype, {CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3});
      window.__hgSocket = (id, kind, value, code) => {
        const s = open.get(id); if (!s) return;
        if (kind === 'open') { s.readyState = 1; s.protocol = value || ''; s.fire(new Event('open')); }
        else if (kind === 'text') s.fire(new MessageEvent('message', {data: value}));
        else if (kind === 'binary') { const b = Uint8Array.from(atob(value), c => c.charCodeAt(0)); s.fire(new MessageEvent('message', {data: s.binaryType === 'arraybuffer' ? b.buffer : new Blob([b])})); }
        else { s.readyState = 3; open.delete(id); s.fire(new CloseEvent('close', {code: code || 1006, reason: value || ''})); }
      };
      window.WebSocket = HGSocket;
    })();
    """

    /// The call that hands one answer back to the page. Values are written as JSON, never pasted in.
    static func answer(id: Int, kind: String, value: String = "", code: Int = 0) -> String {
        let json = (try? JSONSerialization.data(withJSONObject: [kind, value]))
            .flatMap { String(data: $0, encoding: .utf8) } ?? "[\"close\",\"\"]"
        return "(([k, v]) => window.__hgSocket && window.__hgSocket(\(id), k, v, \(code)))(\(json))"
    }
}

/// Pointing at an element of a page. The script runs in the app's own content world, so the page
/// can't call it, and what it reports is read as untrusted text.
enum PreviewPointing {
    static let handlerName = "hgPoint"

    static let script = """
    (() => {
      if (window.__hgPoint) return;
      let on = false;
      const spot = (e, names) => { for (let n = e; n && n.getAttribute; n = n.parentElement) for (const a of names) { const v = n.getAttribute(a); if (v) return v; } return null; };
      const selector = e => { const parts = []; for (let n = e; n && n.nodeType === 1 && parts.length < 5; n = n.parentElement) { if (n.id) { parts.unshift('#' + n.id); break; } let p = n.tagName.toLowerCase(); const same = n.parentElement ? [...n.parentElement.children].filter(c => c.tagName === n.tagName) : []; if (same.length > 1) p += ':nth-of-type(' + (same.indexOf(n) + 1) + ')'; parts.unshift(p); } return parts.join(' > '); };
      document.addEventListener('click', event => {
        if (!on) return;
        event.preventDefault(); event.stopImmediatePropagation();
        const e = event.target, r = e.getBoundingClientRect();
        window.webkit.messageHandlers.hgPoint.postMessage({
          role: e.getAttribute('role') || e.tagName.toLowerCase(),
          text: (e.getAttribute('aria-label') || e.innerText || e.getAttribute('alt') || '').slice(0, 200),
          selector: selector(e).slice(0, 500),
          file: spot(e, ['data-source-file', 'data-inspector-relative-path']),
          line: Number(spot(e, ['data-source-line', 'data-inspector-line'])) || 0,
          rect: [r.x, r.y, r.width, r.height]
        });
      }, true);
      window.__hgPoint = value => { on = value; };
    })();
    """

    static func pin(_ body: Any, id: String) -> PreviewPin? {
        guard let message = body as? [String: Any],
              let rect = (message["rect"] as? [Any])?.compactMap({ ($0 as? NSNumber)?.doubleValue }),
              rect.count == 4 else { return nil }
        func text(_ key: String, _ limit: Int) -> String? {
            (message[key] as? String).map {
                String($0.split(whereSeparator: \.isWhitespace).joined(separator: " ").prefix(limit))
            }
        }
        let role = text("role", 40)
        let words = text("text", 120)
        let file = text("file", 300)
        let line = (message["line"] as? NSNumber)?.intValue
        var pin = PreviewPin(
            id: id, kind: .dom, sourceFile: file, sourceLine: line,
            selector: text("selector", 500), role: role, text: words, rect: rect)
        if let role = pin.role, let words = pin.text {
            let named = "\(role) “\(words)”"
            pin.label = pin.sourceSpot.map { "\(named), \($0)" } ?? named
        }
        return pin
    }

    /// Where the finger tapped a simulator picture, as fractions of the picture, or nil outside it.
    static func fraction(of point: CGPoint, picture: CGSize, in frame: CGSize) -> CGPoint? {
        guard picture.width > 0, picture.height > 0, frame.width > 0, frame.height > 0 else { return nil }
        let scale = min(frame.width / picture.width, frame.height / picture.height)
        let shown = CGSize(width: picture.width * scale, height: picture.height * scale)
        let x = (point.x - (frame.width - shown.width) / 2) / shown.width
        let y = (point.y - (frame.height - shown.height) / 2) / shown.height
        guard (0...1).contains(x), (0...1).contains(y) else { return nil }
        return CGPoint(x: x, y: y)
    }
}
