# Updates of the Mac app

The Mac app is handed out on the website, signed with a Developer ID and notarized by Apple. So it has to bring its own updates. This is the contract between the two halves: `tools/release/` makes a release, the app finds, checks and installs it. An update replaces the program that runs commands on somebody's Mac, so the rule for every doubt is: install nothing, say why, keep the old one running.

## What a person sees

- **Settings, General, Updates.** A switch "check for updates" (on), one line with the state (up to date and when it was checked, ready, downloading, waiting for sessions, or what went wrong), and a button that checks now. One sentence says what is sent: a request for one public file, once a day, with nothing about the person or the Mac in it.
- **The app menu** has "Check for Updates…" below "About".
- **When there is one**, a quiet line stands at the bottom of the sidebar. No window opens by itself, no sound, no notification. One click opens the confirmation screen, the same one as for a merge (`shared/Design/SureSheet.swift`): from which version to which, what is new, how much is downloaded, what happens afterwards (the app closes and opens again, sessions stay), how to go back. Beside the button stand "Later" and "Skip this version".
- **While something works**, the button says that the update waits until nothing is running, and that is what it then does. A second, quiet choice stops the work and updates now. Something works when a session, a command in a terminal, a check, a merge, a download of a model, a call or a task in another app is under way, or the night shift begins within 15 minutes.
- **The download begins after the yes**, not before. It can be stopped and goes on where it was cut off. Not over a connection that costs money or that is set to save data, unless the person says so.
- **Afterwards** one quiet line says which version runs now, with the news behind it. Settings offers the way back to the version before for 14 days and says how much room that takes.
- **On the iPhone** nothing changes for now. `hyg version` says what runs and what is ready, `hyg update` asks in the terminal like every serious step and lets the app do it.

A copy that wasn't made by `tools/release/` (built by hand, signed for development or not at all) never asks for updates and never opens a connection for it. Its settings say that this copy is updated by hand.

## The list

One file at one https address that is fixed in the app when it is built. At most 256 KB. The signed app's Info.plist holds HGUpdateURL and HGUpdateKeys. The latter maps active and spare to base64 public keys. HGUpdateNumber is the integer number of the list for this release in the same Info.plist. The highest seen is always at least HGUpdateNumber, even on the first start.

```
{"list": "<base64 of the exact bytes of the inner JSON>", "signatures": [{"key": "<id>", "signature": "<base64>"}]}
```

The inner JSON:

```
{"kind": "net.oovra.hypergravity.mac.updates", "format": 1, "number": 17, "made": "2027-01-05T18:00:00Z",
 "release": {"version": "2.1.0", "build": "20270105.1800", "macos": "14.0", "arch": ["arm64"],
             "url": "https://…/Hypergravity-2.1.0.zip", "size": 187654321, "sha256": "<hex>",
             "notes": {"en": ["…", "…"]}, "important": false}}
```

- Ed25519 over the bytes `net.oovra.hypergravity.updates.v1`, a line feed, and the inner bytes. The app knows two public keys: one in use, one whose private half lies somewhere without a network. A list signed by either counts. As long as no key is in the source, the updater is off.
- `number` grows with every list. The app keeps the highest it has seen and refuses a smaller one, so nobody can hand out an old list again. An equal number is fine. Save the number of every verified list before deciding whether it offers anything. A new list can withdraw a bad release by offering the running build again.
- The hash is lower-case hex. The clock may be up to two days slow.
- Only a build that is higher than the running one is offered. Builds are compared number by number, not as text. A build that was skipped, or that didn't start here, is not offered again by itself.
- Notes are plain text: at most 12 lines of 200 characters, control characters taken out, never opened as a web page, no links.
- Unknown fields are ignored. An unknown `format` says that this version has to be replaced by hand.

## What has to be true before anything is installed

In this order. The first thing that isn't true ends it, removes what was downloaded, and leaves one sentence for the person and one line with the reason in the log.

1. **The list:** https, also after redirects. Size, signature over the exact bytes, kind, format, number, and that the release fits this macOS and this chip.
2. **The archive:** written into a new folder that only this user can open, never through a link. It ends as soon as more bytes come than were said. Size and SHA-256 as in the list. Only then is it unpacked, with `/usr/bin/ditto`, called with a list of arguments and never through a shell.
3. **The app in it:** exactly one item, `Hypergravity.app`. No link that leads out of it. Bundle id, version and build as in the list. The signature of everything in it holds, strictly, with all nested programs, and it meets this requirement: Apple's chain, our bundle id, the team that signed the app which is running now, a Developer ID certificate, notarized.
4. **Once more, right before the exchange,** the same as in 3, by the program that makes the exchange, on the files that it is about to move.

No name, path or address out of a list is ever used as a path on this Mac. Nothing here asks for an administrator's password. Where the app's folder can't be written, the person is told to load the new version from the website.

## The exchange

A small program of its own in the app (`Contents/Helpers/hypergravity-update`, no dependencies, no network) does it, because the app can't replace itself while its helper loads files out of it.

1. The app has saved everything, has ended its helper with all that belongs to it, and ends. The program waits for all of them by process id and start time, up to 60 seconds, and gives up when one doesn't end.
2. It moves the new app next to the old one on the same disk and exchanges the two in one step (`renamex_np` with `RENAME_SWAP`). At every moment there is one complete app at its place.
3. It opens the new one. When the app and its helper say within 120 seconds that they run, with the build that was expected, the old one goes to the place for the version before.
4. Otherwise the two are exchanged back, the old one is opened and says what happened. This build isn't offered again by itself.

What is under way stands in a small file, so that after a power cut at any point the next start either finishes or cleans up. Before a new build touches the helper's data for the first time, a copy of the database (made with SQLite's own backup) and of the settings is kept, readable only by this user, the newest two. Going back to the version before runs through the same program with the same checks. It is the only way to an older build, and it keeps the data as they are, because the database only ever gains columns and tables.

## Who may start it

A person in the Mac app, or in a real terminal with `hyg update`. No agent, no tool, no rule, no night shift, no request over MCP, no phone and no guest. The folders for the download, the version before, the file with the state, and the app itself are closed for everything that agents run, in every mode.

For external programs we refuse requests that name these places, but cannot stop access that their sandbox allows without asking us.

## Moving into Applications

macOS starts an app that lies in Downloads or on a disk image from a hidden read-only place, and there it can't be updated. So on its first start the app asks once whether it should move into the folder Applications (`~/Applications` where the other one can't be written), does it with the same check of the signature, and opens from there. With a no, Settings says that updates need this step.

## A release

`tools/release/make.sh <version>` on the owner's Mac. It uploads nothing and signs nobody in.

1. Refuses open changes, a version that exists, a build that isn't higher.
2. Builds with `mac/make-app.sh`, Release, signed with the Developer ID that it finds in the keychain. Every program in it has the hardened runtime and only the rights on a fixed list. No test driver, no path of this Mac, no user name, no test key in it.
3. Notarizes with `xcrun notarytool` and a profile that the owner has stored in the keychain, staples, and checks as a stranger's Mac would (`spctl`).
4. Makes the archive for the updater, and a disk image with the app and a link to Applications for the website, which is signed, notarized and stapled too.
5. Writes the list with the next number and signs it with the key from the owner's keychain. The private half is never printed, never written into the repository and never leaves the keychain.
6. Runs the app's own checks over the result, from outside, and only then says what is to be uploaded where.

`tools/release/keys.sh` makes the two keys. Only the owner runs it. The build number is the time of the release in UTC (`20270105.1800`), the same for the Mac and the iPhone.
