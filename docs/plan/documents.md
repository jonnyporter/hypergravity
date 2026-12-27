# Step 6 contract: documents, pictures, and small pages

Third part of Step 6 in [the design notes](../contracts.md): everything that is not code. Covers the feature list rows for PDF, table, audio, video, archive, and Office previews; agents reading and writing PDF, Word, spreadsheet, and slide files; inline pictures, sandboxed HTML pages, and MCP Apps inside answers; LaTeX formulas; and `⌘⇧`-click capture of another app’s window with its text.

## 1. What it is for

Hypergravity lets people view and verify non-code files inside the same `Files` and `Changes` pages, lets every agent read slices of documents (with local OCR for scanned PDFs) and create valid Word, Excel, and Keynote files, and renders formulas, local pictures, sandboxed HTML pages, and MCP Apps directly inside answers. Captured windows attach a screenshot plus extracted text in one step, asking macOS permissions only at that moment with a clear reason. Text read from any outside document or third-party window follows the same untrusted-text rule as web pages in [tools.md](tools.md).

What a person can do afterward that they cannot do today:
- Preview PDFs, Word docs, spreadsheets (scrolling 200,000 rows), slides, audio, video, and archive listings inside `Files` on Mac and iPhone, and see document diffs as plain sentences (`Page 3: changed “$120” to “$145”`).
- Have models on this Mac read PDF, DOCX, XLSX, PPTX, ODT, ODS, ODP, CSV, and scanned pages locally without blowing conversation length, and write new `.docx`, `.xlsx`, or `.pptx` files.
- See LaTeX formulas, workspace pictures, zero-network HTML previews, and interactive MCP Apps inside answers, with no permissions of their own for tool-provided pages.
- Capture another app’s window (`⌘⇧`-click when armed) with its image and text attached to the message box.

## 2. What one sees

No new top-level place and no new side-panel tab are added. Document previews live in `FilesPage` / `FileScreen` (`SidePanel` tab `Files`), word diffs live in `ChangesPage` / `ChangesScreens`, rich blocks live inside `MessageText`, and window capture lives in `MessageBox` (Mac only). Look stays near black (`HG.background`), `Newsreader` (`.brand`) only for `Hypergravity`, one filled `HG.accent` button per screen, thin `Rule()` lines, no cards, no decorative icons, no badges, no emoji.

### Mac (1,100 pt wide: 270 pt `Sidebar`, 420 pt `ConversationView`, 410 pt `SidePanel`)

```text
+-----------------------+-----------------------------------+------------------------------------+
| Hypergravity      (+) | Pricing review            Changes | < pricing.xlsx            200,000  |
|                       | harbor-api, Qwen3 14B             | Sheet1  Prices  Notes Edit as text |
| (O) This Mac          | +0 -0  no checks  no clash  main  | ---------------------------------- |
|     Qwen3 14B         | --------------------------------- | Row | SKU    | Region | Price      |
|     14.2 of 36 GB     | Read outside text from report.pdf | ---------------------------------- |
|                       | New commands ask first. Reset care| 14  | A-104  | EU     | 145.00     |
| Needs you             | --------------------------------- | 15  | A-105  | US     | 89.50      |
| * Pricing review      | Price grows with volume:          | 16  | A-106  | APAC   | 210.00     |
|   After reading       |                                   | ...                                |
|   report.pdf: run...  |   P(n) = a + b * n^2              | Rows 1 to 200 of 200,000           |
|                       |                                   |                                    |
| Ready                 | [ inline chart.png, 640x360 ]     | ---------------------------------- |
| o Q3 deck draft       | --------------------------------- | Changes (when opened):             |
|   2 files changed     | Interactive preview   Expand      | > pricing.xlsx  1 cell changed     |
|                       | No network, no file access        |   Sheet Prices, row 14:            |
| Done                  | [ sandboxed HTML / MCP App ]      |   B14 changed “120.00” to “145.00” |
| v Import invoices     | --------------------------------- | > report.pdf  1 page changed       |
|                       | [Window: Safari, text 4.2 KB  x]  |   Page 3: changed “$120” to “$145” |
| Search     Pair phone | [Message...]  Capture  [  Send  ] |                                    |
+-----------------------+-----------------------------------+------------------------------------+
```

### iPhone (393 pt wide)

```text
+-----------------------------------+    +-----------------------------------+
| < pricing.xlsx      Edit as text  |    | < Pricing review                  |
| Sheet1   Prices   Notes           |    | +0 -0  no checks  no clash  main  |
| --------------------------------- |    | --------------------------------- |
| Row | SKU   | Region | Price      |    | Read outside text from report.pdf |
| --------------------------------- |    | New commands ask first. Reset care|
| 14  | A-104 | EU     | 145.00     |    | --------------------------------- |
| 15  | A-105 | US     | 89.50      |    | Price grows with volume:          |
| 16  | A-106 | APAC   | 210.00     |    |   P(n) = a + b * n^2              |
| --------------------------------- |    | [ inline chart.png ]              |
| Rows 1 to 200 of 200,000          |    | --------------------------------- |
|                                   |    | Interactive preview        Expand |
| (PDF / Word / Slides / Archive /  |    | No network, no file access        |
| Audio / Video reuse the same      |    | [ sandboxed MCP App ]             |
| FileScreen header + body area)    |    | --------------------------------- |
|                                   |    | [Message...]             [ Send ] |
+-----------------------------------+    +-----------------------------------+
```

### Parts from top to bottom

| Part | Shows | Route and field | `shared/Design` / view |
| --- | --- | --- | --- |
| File header | Name, sheet/page/duration/entry count, `Edit as text` (CSV/TSV <= 2 MB), `MoreMenu` (`Open in default app`, `Show in Finder`) | `GET /api/files/open` `path`, `kind`, `doc_meta` | `FileHead` / `ScreenHead`, `MoreMenu`, `Rule` |
| PDF preview | Native `PDFKit` pages, zoom, selection, find, page count | Mac local path or `GET /api/files/raw` (cached temp file) | `DocumentPreviewView` (`PDFView`) |
| Office/slide preview | `QLPreviewView` (Mac) / `QLPreviewController` (iOS) for `.docx`, `.doc`, `.odt`, `.rtf`, `.pptx`, `.ppt`, `.odp`, `.pages`, `.key`, `.numbers` | Mac local path or `GET /api/files/raw` | `DocumentPreviewView`, `Rule` |
| Table preview | Sticky header, sheet switcher, row numbers, horizontal scroll, virtualized 200-row pages | `GET /api/files/table?path=&sheet=&offset=&limit=200` | `TablePreviewView`, `SegmentRow`, `TypeStyle.monoSmall`, `Rule` |
| Audio/video preview | Native `AVPlayer` transport controls, duration, size, never auto-plays | Mac local path or `GET /api/files/raw` (`Range` 206) | `MediaPreviewView`, `TypeStyle.macNote` |
| Archive preview | Read-only entry list (path, size, compressed size, date), unsafe symlink/`..` marks, tap safe text member <= 256 KB | `GET /api/files/archive`, `GET /api/files/archive/entry` | `ArchivePreviewView`, `RowText`, `TypeStyle.monoSmall`, `Rule` |
| Document word diff | Plain sentences per changed page, slide, sheet row, or heading (`more_count` overflow) | `GET /api/sessions/{id}/changes` `files[].doc_diff` | `ChangedFile`, `MacRowText` / `RowText`, `Rule` |
| Inline image | Local workspace images and `data:` URLs with alt caption; remote URLs stay un-fetched links | `GET /api/files/raw` or `data:` | `InlineMediaView`, `TypeStyle.label` |
| LaTeX formula | Display (`$$`, `\[`) and inline (`$`, `\(`) math; `PlainMathView` stand-in shows raw LaTeX until `d6-5` adds `SwiftMath` (MIT); raw LaTeX VoiceOver label and streaming fallback | Assistant message content (`MarkdownBlockParser`) | `MathView` (`MathRenderer` + `PlainMathView`), `HG.ink` |
| HTML / MCP App box | Collapsed 480 pt sandbox (`Expand` to 720 pt or sheet), caption `No network, no file access`, `Open in browser` confirm | Code fence `html-preview`/`svg` (`bridgeEnabled = false`), or `GET /api/tools/mcp-app` | `MCPAppCard`, `SandboxWebView`, `Rule`, `QuietButtonStyle` |
| Window capture chip | Thumbnail in `pictures` + collapsible `Window: <App>, text 4.2 KB` chip with remove `x` (Mac only) | Local `ScreenCaptureKit` + `AXUIElement`/OCR -> `attachments` | `MessageBox`, `AttachedPicture`, `TypeStyle.macNote` |
| Permission sheet | Reason before macOS Screen Recording and Accessibility prompts (never at startup) | Local trigger state (`WindowCapture`) | `MacPillStyle` (`Allow` filled, `Cancel` outlined) |

## 3. Every state

| State | Shown | Button |
| --- | --- | --- |
| Nothing there yet | Empty CSV/sheet: `This sheet is empty.`; empty archive: `This archive is empty.`; blank PDF: `No readable text on this page.` | `Edit as text` (CSV/TSV) or `Open in default app` (Mac) |
| Still looking | `Opening document` / `Reading rows` / `Loading preview` with `OrbitRing` after 400 ms (never blocks conversation) | `Cancel` (remote download > 5 s) |
| Helper not reachable | Mac: `HelperNotice` / `ProblemLine`; iPhone: `OutOfReach` or dimmed cached preview with `Lost connection to Mac` | `Try again` (filled) |
| One | Single-sheet table hides sheet switcher; 1-page PDF shows `Page 1 of 1`; 1-entry archive renders 1 row; 1 diff sentence shows inline | Same header actions |
| Many (200) | 200,000-row table fetches 200 rows at a time in `LazyVStack` (keeps 3 pages in RAM); 200 archive entries paginate at 200 with `Show more`; 200 messages keep `WKWebView` lazy (at most 4 live views mounted) | `Show more` / `Show fewer` |
| An error | Corrupt file, encrypted PDF, zip-bomb guard, unsupported `.7z`/`.rar`, or permission denied: `HG.bad` sentence stating what failed and what stayed safe | `Try again` or `Open in default app` (Mac) |
| Very long name | File/member/sheet names truncate `.middle` in headers and `.head` in paths, full text in `.help` and VoiceOver; cells truncate at 2,000 chars | Same |
| Large text | Table rows grow without fixed height; sheet switcher wraps; formula font scales via `Dynamic Type`; capture permission sheet stacks buttons | Same |
| Phone off same network | Streams tables, archive lists, PDFs, media ranges, and MCP App HTML over encrypted relay (`MacChannel`); auto-downloads previews up to 50 MB via chunked `Range` / streaming to temp file (warns above 50 MB, hard cap 250 MB, bypassing `APIClient`’s 64 MB buffered cap); hides Mac window capture | `Download 84 MB` (above 50 MB) or `Cancel` |

## 4. What each tap, click, and key does

Nothing is fetched from external hosts, extracted to disk, executed, sent, or approved without explicit user action.

| Control / Key | Effect | While under way | On failure |
| --- | --- | --- | --- |
| Open doc/media/archive in `Files` | Calls `GET /api/files/open`; routes by `kind` to native viewer or paged table/archive call | `OrbitRing` after 400 ms | Shows `HG.bad` reason + `Open in default app` (Mac) |
| Scroll table / switch sheet | Fetches `GET /api/files/table` page (`offset`, `limit=200`), prefetches adjacent page | Keeps previous rows visible | Inline `ProblemLine` + `Try again` |
| Tap `Edit as text` (CSV/TSV <= 2 MB) | Re-opens with `as_text=true` in existing `FileText` editor | Standard `FileWork` flow | Refuses > 2 MB with `Too large to edit as text.` |
| Tap archive member | Calls `GET /api/files/archive/entry` (text <= 256 KB, ratio <= 100:1, read-only) | `Opening entry` | Refuses `..`/symlink/bomb/binary with reason |
| Tap formula | Copies raw LaTeX source (context menu `Copy LaTeX` on Mac, long-press on iOS) | Instant | N/A |
| Tap remote image link in answer | Never auto-loads; shows `Open image in browser` with exact host confirmation | Opens system browser after confirm | Quiet error notice |
| Tap `Expand` on HTML / MCP App | Expands sandbox from 480 pt to 720 pt (Mac) or modal sheet (iPhone) | Instant | N/A |
| MCP App `ui/open-link` | Rejects non-`https://`; requires explicit user click and 1 s cooldown; shows confirmation naming exact host before opening browser | Wait for confirm | Silently drops non-`https://` or unclicked calls |
| MCP App `ui/message` | Requires explicit user click and 1 s cooldown; places draft in `MessageBox` / `ComposerBar` only when empty (else asks `Replace draft` / `Append` / `Cancel`, never auto-sends) | Instant | Keeps existing unsent draft untouched |
| MCP App `tools/call` | Checks `(server_id, tool_name)` against `allowed_tools` from `GET /api/tools/mcp-app`; routes through normal approval flow (`ask`, blocked in `ask`/`plan`) and records taint on output | Shows `Waiting for approval` | Unlisted server/tool rejected without prompt; refusal text returned to sandbox |
| `Capture window` / armed `⌘⇧`-click (Mac) | If permissions missing, shows reason sheet first; otherwise arms crosshair (`Esc` cancels), captures clicked window image + AX text (or Vision OCR fallback) | Crosshair cursor + `Click a window, or press Esc.` | Refuses blocked apps (Keychain, password managers, System Settings Privacy) and `AXSecureTextField` |
| `Allow` / `Deny` on tainted session | Same `POST /api/sessions/{id}/do` flow as `t5-2c`; `Reset care` clears taint | Existing `WorkRowView` flow | 409 refreshes row |

Tap check against [the design notes](../contracts.md): seeing what needs me (0), knowing whether it works (0), allowing or denying tainted actions (1), opening changed files (1), inspecting a preview from `Files` (1), capturing a window (arm + click, or `⌘⇧`-click once armed).

## 5. Data

### Libraries, macOS frameworks, and licences (100% local, zero GPL)

| Job | Choice | Licence / source | Why |
| --- | --- | --- | --- |
| PDF read, preview, page image | macOS `PDFKit` (`docs-helper/`, `shared/Documents/`) | Apple OS framework | Built in, fast, zero extra bytes |
| Scanned PDF + window OCR | macOS `Vision` (`VNRecognizeTextRequest`, `.accurate`) | Apple OS framework | On-device, offline, no Tesseract binary |
| Office/slide preview | `QuickLookUI` (`QLPreviewView`) / `QuickLook` (`QLPreviewController`) | Apple OS framework | Native rendering for Word, Excel, Keynote, Pages |
| Audio and video preview | `AVKit` / `AVPlayer` | Apple OS framework | Native scrubbing and streaming ranges |
| CSV, TSV, ZIP, TAR, ODT/ODS/ODP read | Python stdlib `csv`, `zipfile`, `tarfile`, `xml.etree.ElementTree` | PSF (bundled) | Zero new dependencies, streaming safe |
| DOCX read and write | Own reader/writer using Python stdlib `zipfile`, `xml.etree.ElementTree` | PSF (bundled) | Zero new packages; size/depth limits, no DTD or external entities, raw pictures only |
| XLSX read (stream) and write | Own streaming `iterparse` reader and writer using Python stdlib `zipfile`, `xml.etree.ElementTree` | PSF (bundled) | Zero new packages; values, formulas, numbers, dates, percent, column widths |
| PPTX read and write | Own reader/writer using Python stdlib `zipfile`, `xml.etree.ElementTree` | PSF (bundled) | Zero new packages; title, points, tables, raw pictures, notes |
| LaTeX math rendering | `SwiftMath` (macOS 14+, iOS 17+), added in `d6-5` (`(needs the library)`) | MIT (SwiftPM) | Behind `MathRenderer` protocol; `PlainMathView` stand-in needs no library |

`mac/make-app.sh` builds `docs-helper/` into `Contents/Resources/helper/bin/hypergravity-docs` (same `otool -L` OS-library check as `hypergravity-engine`), signs it with `--identifier net.oovra.hypergravity.docs` before `codesign --verify --deep --strict "$NEW"`, and updates line 150’s signed-part count from `+ 2` to `+ 3`. No new Python packages are added, so `server/pyproject.toml` stays unchanged. `mac/licenses/swiftmath.txt` supplies `SwiftMath`’s MIT license via `licenses.py:57` in piece `d6-5` (`(needs the library)`).

**OOXML limits and scope (zero new packages):** `docs/ooxml_safe.py` guards every `.docx`, `.xlsx`, `.pptx`, `.odt`, `.ods`, and `.odp` archive with caps on total uncompressed size, per-member size, compression ratio (100:1), entry count, and XML nesting depth, rejects `<!DOCTYPE` / `<!ENTITY` declarations on raw XML bytes before parsing with `xml.etree.ElementTree` (no external entities, no external relationships fetched), and validates picture attachments by magic bytes and size without decoding or re-encoding. Reading extracts text by page (approximate section/page-break split for `.docx`/`.odt`), sheet, or slide, plus tables and speaker notes. Writing creates new files: `.docx` (headings, paragraphs, lists, tables, raw pictures), `.pptx` (title, bullet points, optional table, raw pictures, speaker notes), and `.xlsx` (values, formulas, numbers, dates, percent, column widths).

### Existing code and routes reused

- `server/hypergravity_server/files/api.py`, `files/pages.py` (`Kind`, `Place`, `disk.read`, `spots.find`, `Refused`, `may_see_keys`, `Cache-Control: no-store`), `files/hiding.py` (`looks_secret`, `names_only`, `without_secrets`), `files/net.py` (`Nets`).
- `shared/Files/FilesService.swift` (`OpenedFile.Kind` already falls back to `.binary` for unknown kinds), `shared/Files/FilesCalls.swift`, `shared/Networking/APIClient.swift`, `shared/Networking/MacChannel.swift` (`start` streaming), `mac/Hypergravity/Views/FilePage.swift`, `ios/Hypergravity/Views/FilePage.swift`.
- `shared/Transcript/MessageText.swift` (`MarkdownBlockParser`, `MessageText`), `shared/Transcript/Bubbles.swift`, `shared/Transcript/Steps.swift` (`StepWords`), `shared/Models/ProtocolModels.swift`, `shared/Networking/SessionSocket.swift`, `mac/Hypergravity/Views/MessageBox.swift` (`mostPictures` = 6, `ImageEncodingHelper`).
- `t5-4` `mcp_client.py` (for fetching `ui://` MCP App HTML), `t5-2b`/`t5-2c` (`WorkRecord.tainted_by`, `Work.outside_read`, approval enforcement, `Reset care`), `t5-3b` (`PermissionBridge`).

### `docs-helper` JSON-lines protocol (`docs-helper/Sources/hypergravity-docs`)

Same framing as `engine.md` (one JSON object per line, request `id`, OS frameworks only, no network, exits when stdin closes):
- `{"id": 1, "do": "pdf_info", "path": "..."}` -> `{"id": 1, "ok": {"pages": 42, "encrypted": false, "title": "..."}}`
- `{"id": 2, "do": "pdf_pages", "path": "...", "start": 1, "end": 3, "ocr": false}` -> `{"id": 2, "ok": {"pages": [{"page": 1, "text": "...", "used_ocr": false}], "total": 42}}` (runs `VNRecognizeTextRequest` only when `ocr: true` or embedded text < 20 chars on that page; 30 s per-page cap).
- `{"id": 3, "do": "ocr_image", "path": "..."}` -> `{"id": 3, "ok": {"text": "..."}}` (fallback for window capture if Accessibility is denied).

### Extended and new HTTP routes

All routes declare `allow("look")` using `p8-1`'s `rights.py` (`verify_route_scopes(app)` fails closed) and set `Cache-Control: no-store`. Phone callers may only access known sessions or projects (`place_for` in `files/api.py`; standalone files return 403).

| Method and route | Scope | Query / Response |
| --- | --- | --- |
| `GET /api/files/open` (extended) | `look` | Extends `kind` (`pdf`, `table`, `document`, `audio`, `video`, `archive`) and adds optional `doc_meta` (`pages`, `rows`, `cols`, `sheets`, `duration_seconds`, `entry_count`, `format`, `can_edit_as_text`, `can_preview_table`, `can_extract_text`); `files/pages.py:159` passes `0` to `disk.read` only for non-text preview kinds and `files/pages.py:163` bypasses `elif found.data is None: kind = why_not = "large"` (setting `why_not = "binary"` while keeping `kind`). On `as_text=true` for CSV/TSV, passes `MOST_TO_CHANGE` (2 MB) to `disk.read` and returns `kind: "text"` with `doc_meta.can_preview_table: true` so `FileWork.keep()` saves offline drafts |
| `GET /api/files/raw?path=` | `look` | Streams bytes with `Range` (206), `Accept-Ranges: bytes`, `X-Content-Type-Options: nosniff`, `Content-Disposition: inline`; 403 for `.git`, `config.json`, `env`, `secret`, or phone standalone files |
| `GET /api/files/table?path=&sheet=&offset=0&limit=200` | `look` | `limit` capped at 500; CSV/TSV uses cached `(path, version)` byte-offset line index; XLSX uses our stdlib streaming `iterparse` reader (`docs/ooxml_read.py`); cells capped at 2,000 chars |
| `GET /api/files/archive?path=&offset=0&limit=200` | `look` | Lists `zip`, `tar`, `tar.gz`, `tgz`, `tar.bz2`, `tar.xz` without extracting; flags `..`, absolute, and symlink entries `is_safe: false`; caps at 10,000 scanned entries (`is_complete: false` past cap) |
| `GET /api/files/archive/entry?path=&member=` | `look` | Reads one safe text member <= 256 KB, compression ratio <= 100:1; rejects traversal, symlinks, bombs, binary, and applies `names_only` on secret-named members |
| `GET /api/sessions/{id}/changes` (extended) | `look` | Adds optional `doc_diff: list[str]` and `doc_diff_more: int` on binary document files (structural unit comparison, capped at 20 lines, scrubbed via `nets.out_of`) |
| `GET /api/tools/mcp-app?server=&uri=` | `look` | Fetches `ui://` HTML resource via `t5-4` only if `uri` matches a listed tool’s `_meta.ui.resourceUri` on an enabled server; max 256 KB, `text/html;profile=mcp-app`, returns `{html, csp, title, server_id, allowed_tools}` |

```json
// GET /api/files/table?session=s1&path=pricing.xlsx&sheet=Prices&offset=13&limit=2
{
  "sheet": "Prices", "sheets": ["Sheet1", "Prices", "Notes"],
  "headers": ["Row", "SKU", "Region", "Price"],
  "rows": [["14", "A-104", "EU", "145.00"], ["15", "A-105", "US", "89.50"]],
  "total_rows": 200000, "total_cols": 4, "offset": 13, "is_complete": true, "truncated_cells": 0
}
```

### Agent tools, message attachments, sandboxing, and taint

- **Two new local-model tools** (`TOOL_DEFINITIONS` appends after `v6-5a`'s 28 tools to reach 30; `r7-5` appends 1 more for 31; `_INT_PARAM_NAMES` adds `page_start`, `page_end`, `row_start`, `row_end`; `_JSON_PARAM_NAMES` adds `spec`):
  - `read_document(path, page_start=1, page_end=1, sheet=None, row_start=1, row_end=50, ocr=False)`: read-only (`_ONLY_LOOKS`), returns only the requested slice (max 3 PDF pages, 5 slides, or 200 rows; `MAX_OUTPUT_CHARS` 16,384) with a header stating total pages/rows and next slice. Reuses `_open_workspace_file_readonly` (`O_NOFOLLOW` symlink refusal), rejects `.git`, workspace escapes, and secret files (`looks_secret`/`_holding_keys`). Also proxied via `PermissionBridge` (`t5-3b`) for external agents.
  - `write_document(path, kind, spec)`: `kind` in `"docx" | "xlsx" | "pptx"`. Validates `spec` JSON, writes via temp file + atomic replace, reuses `preview_write_file` guards (`tools.py:1487-1505`: symlink refusal, directory refusal, `_verify_parent_inside_workspace`, and `looks_secret`/`_holding_keys` rejection on secret paths), and runs `starts_programs` (`agent.py:2459-2465`, which still asks in `auto` mode when `sandbox_policy != "unrestricted"`). Blocks in `ask`/`plan`; asks in `agent` (outline summary preview); auto-runs in `auto` only while untainted. For `.xlsx` string cells, flags `at_stake` when leading text (after stripping whitespace, tab, CR, or LF) starts with `=`, `+`, `-`, or `@`, or contains case-insensitive `DDE`, `DDEAUTO`, `HYPERLINK`, `WEBSERVICE`, or `IMPORTDATA` (plain numeric values stay unflagged).
- **Untrusted text rule (`tools.md`)**: `read_document` outputs and window-capture attachments are stripped of bidi/zero-width Unicode, have XML delimiters escaped, are wrapped in `<external_content source="file:report.pdf">` (or `source="window:Safari"`), and append their source to `WorkRecord.tainted_by` (`t5-2b`, enforced by `t5-2c`). While tainted, `run_command`, `write_document`, `web_search`, `web_fetch`, `git push`, and external MCP `call_tool` ask again even in `Auto`. Human archive previews (`GET /api/files/archive/entry`) carry no session `WorkRecord` and do not taint; any future agent archive-read tool must wrap and taint the same way.
- **Message attachments (`ChatMessage.attachments`, `QueuedSteer.attachments`)**: optional `list[{kind: "window", title, source, text}]` (max 4, text <= 16 KB, persisted in `messages.attachments_json`), delivered end to end through `SessionSocket.swift`, `Conversation.swift`, `ChatModel.swift`, `dispatch_ws_client_event` (`main.py:189-201`), `conversation.py`, and `agents/run.py:61-65` (wrapped in `<external_content>` for both local and external agents). Before `db.add_message` or any `broadcaster.broadcast` (`message_created`, `steer_queued`, `steer_applied`) when `attachments` is non-empty, `agent.py` awaits `self.nets.begin(session.id, *folders)` (`handle_user_message`, `handle_steer`, and `_drain_steers`). `db._said` (`db.py:956-961`) and `Nets.events` (`files/net.py:230-236`) always scrub `attachments` even when `role == "user"` or `"steer" in event["type"]` (while leaving `content` untouched for `role == "user"`).
- **Relay streaming and media playback (MacChannel)**: `APIClient.swift:240` caps buffered `request()` replies at 64 MB on `.wormhole`, so `APIClient` adds a streaming file download method backed by `MacChannel.start` (`MacChannel.swift:409-422`) or 4 MB chunked `Range` calls writing directly to a protected temp file (up to 250 MB, deleted on cancel/error/close). On iPhone and remote routes, `MediaPreviewView` plays audio/video through an `AVAssetResourceLoaderDelegate` backed by `GET /api/files/raw` `Range` requests (<= 2 MB per chunk, cancelled on seek/close) or a downloaded temp file for assets <= 50 MB; Mac loopback plays the verified local file directly.
- **HTML & MCP App sandbox (`WKWebView`)**: `WKWebsiteDataStore.nonPersistent()`, custom `hg-sandbox://` `WKURLSchemeHandler` serving only the single entry document (`hg-sandbox://app/index.html`, returning 403 for all other paths or methods), CSP `default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:`, `javaScriptCanOpenWindowsAutomatically = false`, external navigation cancelled (`decidePolicyFor: .cancel`), max 256 KB HTML, max 6 blocks per message, max 4 live views mounted. `SandboxPolicy.bridgeEnabled` is `false` for `html-preview` and `svg` fences (no `WKScriptMessageHandler` or `postMessage` bridge installed). Only verified MCP App resources enable the bridge, allowing `ui/initialize`, `ui/notifications/tool-input`, `ui/notifications/tool-result`, `ui/message` (user click + 1 s cooldown, never overwrites non-empty draft), `ui/open-link` (user click + 1 s cooldown, `https://` confirm), and `tools/call` (strictly validated against `(server_id, allowed_tools)`, routed through normal approval, blocked in `ask`/`plan`, and taints on output).
- **CSV/TSV text mode vs secret reveal**: `WindowModel` (`mac`) and `Route.chatFile` (`ios`) track `isTableText: Bool = false` separately from secret-reveal `isAsText`, so editing a CSV/TSV on iOS never enables `.hiddenInPictures` or calls `navigator.back()` on `scenePhase == .background`.
- **Older helper behavior**: pre-`d6` helpers omit `doc_meta` and `doc_diff`, return `kind: "binary"`, and answer 404 on `/api/files/table`, `/archive`, `/raw`, and `/api/tools/mcp-app`. Apps decode unknown `kind` as `.binary`, show `Update Hypergravity on your Mac for previews.`, and keep existing `FilePage` editing working.

## 6. Words (drafts)

Follows [voice.md](../voice.md): US English, sentence case, curly quotes, no em dashes, no exclamation marks, no banned jargon, periods on notes and errors only.

| Place | Draft text |
| --- | --- |
| Table footer / empty | `Rows 1 to 200 of 200,000` / `This sheet is empty.` |
| Table actions | `Edit as text` / `Too large to edit as text.` |
| Archive footer / empty / unsafe | `200 of 1,420 items` / `This archive is empty.` / `Skipped, unsafe path` |
| Archive bomb / unsupported | `Entry is too large to preview safely.` / `Can’t list this archive format. Open it on your Mac.` |
| Preview states | `Opening document` / `Reading rows` / `Loading preview` / `Download 84 MB` |
| Preview errors | `This PDF is password-protected.` / `Couldn’t open this file. It stayed unchanged on disk.` |
| Media notes | `Press play to start` / `Open in default app` |
| Document diff lines | `Page 3: changed “$120” to “$145”` / `Sheet Prices, row 14: B14 changed` / `Slide 2: title changed` / `Changed, couldn’t compare contents` |
| Inline image / math | `Remote image not loaded.` / `Open image in browser` / `Copy LaTeX` / `Couldn’t draw formula, showing source.` |
| HTML / MCP App card | `Interactive preview` / `No network, no file access` / `Expand` / `Collapse` |
| MCP App link confirm | `Open example.com in your browser?` / `Open link` / `Cancel` |
| MCP App tool confirm | `Linear app wants to run list_issues` / `Allow` / `Deny` |
| Window capture button / status | `Capture window` / `Click a window, or press Esc.` |
| Window capture permission title | `Allow window capture?` |
| Window capture permission note | `Hypergravity needs Screen Recording to capture the window you click, and Accessibility to read its text. Nothing leaves your Mac until you send.` |
| Window capture blocked app | `This app can’t be captured for your privacy.` |
| Window capture chip | `Window: Safari, text 4.2 KB` |
| Taint notice (reused from `t5`) | `Read outside text from report.pdf. New commands and sends ask first, even in Auto.` |
| Older helper notice | `Update Hypergravity on your Mac for previews.` |
| Step lines (`StepWords`) | `Reading pricing.xlsx` / `Writing report.docx` / `Running OCR on page 3 of scan.pdf` |
| `hyg` help lines | `hyg doc info FILE`, `hyg doc read FILE [--page N \| --rows A:B]` |

## 7. Pieces to build

Each piece stays at 600 lines or less including tests. Short plan name: `d6`.

| # | Title | After | Files | Done when | Tests |
| --- | --- | --- | --- | --- | --- |
| 1a | `docs-helper` Swift CLI (`PDFKit` and `Vision`) | none | `docs-helper/Package.swift` (new), `docs-helper/Sources/DocsKit/PDFReader.swift` (new), `docs-helper/Sources/DocsKit/OCR.swift` (new), `docs-helper/Sources/hypergravity-docs/main.swift` (new), `mac/make-app.sh`, `docs-helper/Tests/DocsKitTests/PDFReaderTests.swift` (new) | JSON-lines CLI handles `pdf_info`, `pdf_pages` (on-demand `VNRecognizeTextRequest` OCR), and `ocr_image` using OS frameworks only; `make-app.sh` checks `otool -L`, signs `hypergravity-docs` (`net.oovra.hypergravity.docs`) before `--verify --deep --strict`, and bumps line 150 count to `+ 3` | `docs-helper/Tests/DocsKitTests/PDFReaderTests.swift` |
| 1b | Streaming CSV/TSV table and archive readers | none | `server/hypergravity_server/docs/__init__.py` (new), `server/hypergravity_server/docs/tables.py` (new), `server/hypergravity_server/docs/archives.py` (new), `server/tests/test_docs_tables_archives.py` (new) | Stdlib CSV/TSV byte-offset paging scrolls 200,000 rows without full read; `zip`/`tar` list safely without extracting and block traversal, symlinks, and ratio > 100:1 bombs | `server/tests/test_docs_tables_archives.py` |
| 1c | Safe ZIP/XML guard and OOXML reader | none | `server/hypergravity_server/docs/ooxml_safe.py` (new), `server/hypergravity_server/docs/ooxml_read.py` (new), `server/tests/test_docs_ooxml_read.py` (new) | Stdlib `zipfile` + `xml.etree.ElementTree` only; enforces size, member count, ratio (100:1), and XML depth limits; rejects DTD, entity declarations, and external relationships; reads text by page/sheet/slide, tables, and speaker notes across `.docx`/`.xlsx`/`.pptx`/`.odt`/`.ods`/`.odp` (streaming 200,000-row `.xlsx`) | `server/tests/test_docs_ooxml_read.py` |
| 1d | OOXML writers for Word and PowerPoint | d6-1c | `server/hypergravity_server/docs/ooxml_write_doc.py` (new), `server/hypergravity_server/docs/ooxml_write_slides.py` (new), `server/tests/test_docs_ooxml_write.py` (new) | Zero new packages; creates valid `.docx` (headings, paragraphs, lists, tables, raw validated pictures) and `.pptx` (title, points, optional table, raw validated pictures, speaker notes) | `server/tests/test_docs_ooxml_write.py` |
| 1e | OOXML writer for Excel tables | d6-1c | `server/hypergravity_server/docs/ooxml_write_sheet.py` (new), `server/tests/test_docs_ooxml_sheet.py` (new) | Zero new packages; creates valid `.xlsx` with values, formulas, number formats, dates, percent format, and column widths | `server/tests/test_docs_ooxml_sheet.py` |
| 1f | Document extract, create dispatcher, and word diffs | d6-1a, d6-1b, d6-1d, d6-1e | `server/hypergravity_server/docs/extract.py` (new), `server/hypergravity_server/docs/create.py` (new), `server/hypergravity_server/docs/diff.py` (new), `server/tests/test_docs_read_write_diff.py` (new) | Slices PDF (via `hypergravity-docs`), `.docx`, `.xlsx`, `.pptx`, and `.odt`/`.ods`/`.odp`; dispatches new file writes to `d6-1d`/`d6-1e`; emits structural diff sentences capped at 20 and scrubbed; `server/pyproject.toml` unchanged | `server/tests/test_docs_read_write_diff.py` |
| 1g | Shared Swift models and math parser | none | `shared/Models/DocumentWork.swift` (new), `shared/Models/ProtocolModels.swift`, `shared/Transcript/MathParser.swift` (new), `shared/Design/Copy.swift`, `tests/Tests/SharedTests/DocumentWorkTests.swift` (new) | Kindly decodes `doc_meta`, table/archive pages, `doc_diff`, MCP App descriptors, and `ChatMessage`/`QueuedSteer` `attachments` (plus `ClientEvent` send payloads); splits `$$`/`\[`/`$`/`\(` math keeping currency plain; adds `Copy.Docs` | `tests/Tests/SharedTests/DocumentWorkTests.swift` |
| 1h | Shared `SandboxWebView` and MCP App policy | d6-1g | `shared/Documents/SandboxPolicy.swift` (new), `shared/Documents/SandboxWebView.swift` (new), `tests/Tests/SharedTests/SandboxPolicyTests.swift` (new) | Disables bridge on `html-preview`/`svg` (`bridgeEnabled = false`); serves only the entry URL on `hg-sandbox://`; enforces 256 KB cap, CSP, `allowed_tools` + `server_id` binding, user gesture + 1 s cooldown, and non-destructive draft handling | `tests/Tests/SharedTests/SandboxPolicyTests.swift` |
| 2a | Preview, raw `Range`, and MCP App routes | p8-1, d6-1b, d6-1c, d6-1f, t5-2a | `server/hypergravity_server/files/pages.py`, `server/hypergravity_server/files/api.py`, `server/hypergravity_server/docs/api.py` (new), `server/hypergravity_server/main.py`, `server/tests/test_docs_api.py` (new) | Extends `Kind` and bypasses `elif found.data is None` (`pages.py:165-166`) for non-text preview kinds (`as_text=true` on CSV/TSV reads 2 MB and returns `kind: "text"`); adds `doc_meta`, `/api/files/raw`, `/api/files/table` (using `d6-1c`'s streaming `.xlsx` reader), `/api/files/archive*`, and `/api/tools/mcp-app`, all declaring `allow("look")` (`no-store`, `nosniff`, 403 on secrets/`.git`/phone-alone) | `server/tests/test_docs_api.py` |
| 2b | Doc tools, taint, guards, and `doc_diff` | d6-1f, d6-2a, v6-5a, t5-2c, t5-3a, t5-3b, s3-4 | `server/hypergravity_server/docs/tools.py` (new), `server/hypergravity_server/tools.py`, `server/hypergravity_server/agent.py`, `server/hypergravity_server/agents/bridge.py`, `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/work_details.py`, `server/hypergravity_server/words.py`, `server/hypergravity_server/main.py`, `server/tests/test_docs_tools_taint.py` (new) | Appends `read_document` (`O_NOFOLLOW`) and `write_document` after `v6-5a`'s 28 tools (30 total, `preview_write_file` symlink/secret guards, `starts_programs`, widened Excel formula flags, tainted re-approval even in `auto`); wraps `read_document` in `<external_content>` and records `tainted_by`; adds `doc_diff` to `/changes` in `main.py` | `server/tests/test_docs_tools_taint.py` |
| 2c | Window attachments scrub and agent delivery | d6-2b, v6-5b | `server/hypergravity_server/models.py`, `server/hypergravity_server/db.py`, `server/hypergravity_server/files/net.py`, `server/hypergravity_server/agent.py`, `server/hypergravity_server/agents/run.py`, `server/hypergravity_server/conversation.py`, `server/hypergravity_server/main.py`, `server/tests/test_window_attachments.py` (new) | Persists `attachments_json` on `messages`, reads `attachments` in `dispatch_ws_client_event`, awaits `nets.begin` before DB write and broadcast on `handle_user_message`/`handle_steer`/`_drain_steers`, scrubs `attachments` in `db._said` and `Nets.events` even for `user`/`steer` (preserving `pins` scrubbing from `v6-5b`), wraps in `<external_content>` and taints for local and external agents | `server/tests/test_window_attachments.py` |
| 2d | `hyg doc` commands | d6-2a, d6-2b, s4-7 | `server/hypergravity_server/hyg/docs.py` (new), `server/hypergravity_server/hyg/__main__.py`, `server/hypergravity_server/hyg/words.py`, `server/tests/test_hyg_docs.py` (new) | Adds `hyg doc info FILE` and `hyg doc read FILE [--page N \| --rows A:B]` in `hyg/docs.py` with one line in `__main__.py` (`--json`, exit 0 or 1, handles 404 from older helper) | `server/tests/test_hyg_docs.py` |
| 3a | Shared Swift document viewers and relay streaming | d6-1g, d6-2a | `shared/Files/FilesService.swift`, `shared/Files/FilesCalls.swift`, `shared/Networking/APIClient.swift`, `shared/Documents/TablePreviewView.swift` (new), `shared/Documents/ArchivePreviewView.swift` (new), `shared/Documents/MediaPreviewView.swift` (new), `shared/Documents/DocumentPreviewView.swift` (new), `tests/Tests/SharedTests/DocumentTableTests.swift` (new) | Extends `OpenedFile.Kind` (fallback `.binary`), streams 50 to 250 MB downloads via `MacChannel.start` / chunked `Range` to temp file (bypassing 64 MB `maxReply`), plays relay media via `AVAssetResourceLoaderDelegate`, and builds 200,000-row table, archive, and `PDFKit`/Quick Look views | `tests/Tests/SharedTests/DocumentTableTests.swift` |
| 3b | Shared Swift inline answer rendering and math stand-in | d6-1g, d6-1h, w5-6 | `shared/Networking/SessionSocket.swift`, `shared/Transcript/Bubbles.swift`, `shared/Transcript/MessageText.swift`, `shared/Transcript/InlineMediaView.swift` (new), `shared/Transcript/MathView.swift` (new), `shared/Transcript/MCPAppCard.swift` (new), `shared/Transcript/Steps.swift`, `tests/Tests/SharedTests/MessageRichTests.swift` (new) | Sends/decodes `attachments` in `SessionSocket` and renders chips in `Bubbles`; defines `MathRenderer` protocol, `MathRendererRegistry.make` factory hook (defaulting to `PlainMathView`), and raw-LaTeX `PlainMathView` stand-in (no `SwiftMath` dep); parses images, math, `html-preview`/`svg`, and MCP Apps; never auto-fetches remote images; formats doc steps | `tests/Tests/SharedTests/MessageRichTests.swift` |
| 4a | Mac window capture (`⌘⇧`-click) | d6-1a, d6-2c | `mac/Hypergravity/Model/WindowCapture.swift` (new), `mac/Hypergravity/Views/WindowCaptureSheet.swift` (new), `mac/Hypergravity/Views/MessageBox.swift`, `mac/Hypergravity/Model/AppCommand.swift`, `mac/Tests/WindowCaptureTests.swift` (new) | Requests Screen Recording (`CGRequestScreenCaptureAccess`) and Accessibility (`AXIsProcessTrustedWithOptions`) only when triggered with reason sheet (no `Info.plist` key needed on macOS); blocks private apps and secure fields; arms `⌘⇧`-click with `Esc` cancel (no fixed key per `terminal.md` section 4); attaches image + 16 KB text chip (`mostPictures = 6`). By hand: trigger window capture, accept macOS prompts, and verify a private app is blocked. | `mac/Tests/WindowCaptureTests.swift` |
| 4b | Mac `Files`, `Changes`, and `ConversationView` | d6-3a, d6-3b, d6-4a, t5-4a, s3-7b, s4-9, l5-9 | `mac/Hypergravity/Model/Conversation.swift`, `mac/Hypergravity/Model/WindowModel.swift`, `mac/Hypergravity/Views/FilePage.swift`, `mac/Hypergravity/Views/SidePanel.swift`, `mac/Hypergravity/Views/ConversationView.swift`, `mac/Tests/ModelTests.swift` | Routes new `OpenedFile.Kind` previews plus CSV/TSV `isTableText` (separate from secret `isAsText`); carries `attachments` in `Conversation.swift`; renders `doc_diff` in `ChangesPage`; wires `MessageText` workspace images, MCP Apps, and capture chips. By hand: preview a PDF, 200,000-row table, video, and sandboxed HTML page in the Mac app. | `mac/Tests/ModelTests.swift` |
| 4c | iPhone `Files`, `Changes`, and `ChatScreen` | d6-3a, d6-3b, t5-4b, s3-8, s4-10, l5-10 | `ios/Hypergravity/App/ChatModel.swift`, `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity/Views/FilePage.swift`, `ios/Hypergravity/Views/ChangesScreens.swift`, `ios/Hypergravity/Views/ChatScreen.swift`, `ios/Hypergravity/Views/Composer.swift`, `tests/Tests/SharedTests/DocumentWorkTests.swift` | Streams/caches previews over LAN, Tailscale, and relay (50 MB auto-cap, 250 MB hard cap); keeps CSV/TSV `isTableText` visible on background; carries `attachments` in `ChatModel.swift`; renders `doc_diff`, media, math, sandboxes, and MCP Apps. By hand: preview a PDF, table, and audio clip over relay on an iPhone. | `tests/Tests/SharedTests/DocumentWorkTests.swift` |
| 5 | Add SwiftMath formula renderer (needs the library) | d6-3b, d6-4b, d6-4c | `shared/Transcript/SwiftMathView.swift` (new), `mac/Hypergravity/App/Main.swift`, `ios/Hypergravity/App/HypergravityApp.swift`, `mac/licenses/swiftmath.txt` (new), `mac/project.yml`, `ios/project.yml`, `mac/Hypergravity.xcodeproj/project.pbxproj`, `ios/Hypergravity.xcodeproj/project.pbxproj` | Adds MIT `SwiftMath` SPM package, conforms to `MathRenderer` under `#if canImport(SwiftMath)`, and registers `SwiftMathView` into `MathRendererRegistry.make` in `Main.swift` and `HypergravityApp.swift` so `MathView` uses it automatically (tested via factory registration); keeps `tests/Package.swift` dependency-free; records license in `mac/licenses/swiftmath.txt`; nothing else waits for this piece. By hand: confirm inline and display formulas render cleanly in SwiftMath on Mac and iPhone. | `tests/Tests/SharedTests/MessageRichTests.swift` |

## 8. What is left out on purpose, what is not certain, and expectations from sibling plans

**Left out on purpose:**
- Editing `.docx`, `.xlsx`, `.pptx`, or PDF files in place inside Hypergravity (only reading, creating new files, and editing CSV/TSV <= 2 MB as text).
- Extracting archives to disk automatically, or bundling `7z`/`rar`/FFmpeg/LibreOffice/Tesseract binaries.
- Auto-fetching remote `http://`/`https://` images inside answers (avoids tracking beacons and exfiltration).
- Using `KaTeX` inside WebViews for inline math (too heavy when an answer has dozens of formulas; native `SwiftMath` is lighter).
- Running HTML previews or MCP Apps with cookies, file access, network access, or silent tool execution.
- Spreadsheet charts, pivot-table recalculation, and `.doc`/`.ppt`/`.xls` legacy binary text extraction (Quick Look still previews them).

**Not certain:**
- Global passive `⌘⇧`-click conflicts with multi-selection in Finder, Xcode, and text editors on macOS; `d6-4a` defaults to an armed capture state (`Capture window` or shortcut) where `⌘⇧`-click grabs the window and `Esc` cancels. Confirm during Mac testing whether a user-enabled background event tap is wanted.
- Apple’s `AVFoundation` does not natively play every `.ogg` or `.webm` codec; unsupported files show `Open in default app` on Mac.
- `SwiftMath` (in `d6-5`) must be vendored or pre-cached before running `mac/make-app.sh` offline, because `make-app.sh` downloads nothing. Office files use Python stdlib `zipfile` and `xml.etree.ElementTree` with no new packages.
- Exact `.docx` page boundaries depend on viewer fonts and printer metrics; our reader splits by explicit page/section breaks.
- Exact MCP Apps specification revisions (`_meta.ui.resourceUri` and `postMessage` method names) may evolve; isolate them in `SandboxPolicy.swift` and `docs/api.py`.

**Expected from sibling plans (not yet in workspace):**
- `terminal.md` (`t6`): owns the single key table (section 4); `d6` window capture keeps `⌃\`` and `⌘K` unobstructed.
- `preview.md` (`v6`): never share `WKWebsiteDataStore`, cookies, or URL schemes between `v6`’s live app browser and `d6`’s zero-network `SandboxWebView`.
- `several.md` (`m6`): resolve `GET /api/files/*`, `read_document`, and `write_document` relative to the selected repository root inside multi-repo projects.
- `rules.md` (`r7`), `night.md` (`g7`): runs that invoke `read_document` on external files keep `tainted_by` active and wait for approval before commands or sends.
- `speaking.md` (`a8`), `glance.md` (`g8`), `places.md` (`p8`), `moving-in.md` (`i8`): `a8` reads `MathView` accessibility labels from raw LaTeX; `g8` shows tainted approval lines without rendering HTML; `p8` owns `rights.py` (`p8-1`) and tunnels `/api/files/raw`, `/table`, and `/archive` through the encrypted channel; `i8` preserves existing `image_data_urls`, ignores unknown `attachments`, and wraps `Copy.swift`/`words.py` last (`i8-2a..2g`).
- `computer.md`: if `hands/` is built, `WindowCapture.swift` reuses its Accessibility reader and blocked-app list; otherwise it falls back to direct `AXUIElement` plus `hypergravity-docs` OCR.
