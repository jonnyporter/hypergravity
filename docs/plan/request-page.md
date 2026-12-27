# Pull request review page

`GET /api/sessions/{session_id}/page` returns one self-contained HTML file about what a session changed. A person can open it in any browser, save it, or send it to someone else.

## Route and headers

- Rights: same as `GET /api/sessions/{session_id}/changes` (`look`). Unknown session returns `404`. A session with no changed files returns `409` with `words.PAGE_NO_CHANGES`.
- Response: `text/html; charset=utf-8`, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `Content-Disposition: inline; filename="<project>-<branch>.html"` (ASCII safe).
- Policy: `default-src 'none'; img-src data:; style-src 'sha256-...'; script-src 'sha256-...'; base-uri 'none'; form-action 'none'`. Sent in the HTTP header and as the first `<meta>` element in `<head>`. Hashes are computed once from `pages/request.html`.

## Data contract and sources

`request_page.facts_of` reads from the helper's existing functions and stores, and never computes a second truth. Missing parts are `[]` or `null`.

- `title`, `project`, `branch`, `into`, `made_at`: session summary, `work_details.project_name`, Git refs (or `WorkRecord.facts`), UTC timestamp.
- `about`: fresh `ChangeReview.summary`, or `Agreed.goal` when present.
- `request`: `WorkRecord.request` (`number`, `url`, `host`, `state`) when a pull request exists, else `null`.
- `asked`: `WorkRecord.asked` points (ordered by `asked.judge.in_order`, skipping `set_aside`) when `files_mark` and `words_mark` still match a read-only check against `WorkAsked._changes` and `asked.pack.said_in`. Otherwise `[]`.
- `story`: `[]` in this version. The page walks `first` instead.
- `first`, `touches`: cached `WorkRecord.read_first` or read-only `work_review.run_read_first` when fresh for the current tree.
- `checks`: `WorkRecord.facts.results` matching the current tree.
- `tests`: `active_guard_findings(record)` (or `guard_findings` matching the current tree).
- `notes`: open `ChangeReview.notes` when fresh, plus pending `db.list_line_comments`.
- `looks`: `before` and `after` JPEG proof artifacts from `preview.proof.read_artifact` encoded as `data:` URLs. Omitted when `ProofRecord.had_sign_in` is true.
- `files`: Git diff (`-M`, ephemeral index) against the session base. Each item carries `path`, `old_path`, `kind`, `added`, `removed`, `what` (`code`, `test`, `docs`, `settings`, `made`, `picture`), `folded`, `folded_reason` (`"limit"`, `"not_text"`, `"secret"`, or `null`), and `hunks`.
- `words`: `words.page_words()`, localized through `i18n` and `locales/en.json`. `request.html` holds no fallback English copy.

## Limits

- Diff hunks: at most 20,000 lines across all files. Overflow files keep their counts with `hunks: []`, `folded: true`, and `folded_reason: "limit"`. Binary and picture files have `hunks: []`, `folded: true`, and `folded_reason: "not_text"`.
- Proof pictures: at most 6 MB combined across `data:` URLs, newest (`after`) before `before`.
- On-the-fly `read_first` runs only up to 6,000 changed lines so large diffs stay fast.

## What leaves the Mac

- Every string in the page goes through the same secret scrubber used before diffs leave the Mac (`_fresh_values`, session `nets`, `get_global_values`, and `_redact_review_secrets`), plus PEM private key block redaction.
- Secret files (`.env` and `looks_secret` paths) are named with `added: 0`, `removed: 0`, `folded: true`, `folded_reason: "secret"`, and no hunks.
- Proof captures with `had_sign_in` are omitted.
- Embedded JSON escapes `<`, U+2028, and U+2029 as `\uXXXX` inside the single `<script type="application/json" id="facts">` tag. The page makes no network requests.

## Missing in this version

- Narrative `story` groups (empty so the walk uses `first`).
- Multi-repository sessions and non-Git folder diffs.
- Video proof recordings (`recording_id`).

## In the apps

- The button "Walk through" stands in the pull request tab. The Mac opens the page in a window of its own beside the conversation, the iPhone over the whole screen. Reload makes it anew, Share and Save hand on the file itself.
- `shared/Transcript/RequestPageView.swift`: `RequestPageWork` fetches the file over the encrypted connection into a folder of its own, which goes when the page is closed. The page before stays while a new one is made or can't be made.
- The web view knows one address, `hg-page://page/`, and answers it from that file. It has a store of its own, so "Mark read" stays. A link leaves the page only when somebody touched it, only with `https`, and only into the browser. Everything else is refused.
