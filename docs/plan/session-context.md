# Session context

Show how much of the local model's window the current session uses. Keep the full transcript, make shortening the next prompt reversible, and leave running sessions alone.

1. Trace how the engine counts tokens, reserves room for replies and shortens history.
2. Expose the current session's count and limit with a clear distinction between reported and estimated use. Never reuse another chat's numbers.
3. Offer a compact view of older turns with a short recap, recent messages and a way back. Protect ongoing work, project instructions and tool results.
4. Add the meter to the chat composer. Check long counts, narrow windows, keyboard access and the busy state.
5. Test with isolated histories and clients. Check the running app for activity before any local update. Keep the previous app available for rollback.

## Using the controls

Select the percentage beside Send for a local or borrowed model. The meter shows the last matching model reading or labels the count as an estimate. The model needs some of the remaining room for its reply. Hypergravity already trims older messages and tool groups to fit. It does not write an automatic summary.

The preview estimates the size after **Compact now**. The next prompt keeps current instructions, the task, excerpts and recent turns. **Undo compaction** restores the original prompt history, subject to the same window limit. Only a boundary is saved. The transcript stays intact. Changing the history or starting a turn invalidates a stale preview.

The memory overview shows **Unload** below the model name while a model is loaded. The control is disabled while the model is busy. It uses the existing unload action and keeps the downloaded files.

## Working on a second computer

1. Update both computers. On the host choose **Pair a device**, **Pair a computer**, **Everything**, then **Copy pairing link**. Only grant this to a trusted computer. It includes access to sessions and files.
2. On the Mac open **Settings > Other computers > Connect a computer** and paste the private link.
3. Choose **Use a model here** to send prompts and tool results to the host for inference. The Mac owns the session, files and tools.
4. Choose **Work on** the other computer to start or reopen a local model session there on the same LAN. Start without a folder for questions or select an existing project on the host. Review approvals and questions on the host.

Windows and Linux need a desktop build that starts the helper with `--paired-lan`. The app HTTP listener stays on loopback. The separate authenticated device listener uses a private IPv4 address and the usual device port while inviting or paired. Check the host's private network firewall if pairing fails. Direct session control excludes relay connections, read-only pairings and sessions that bypass approvals.

## Local lead and cloud helpers

A local lead checked for named help only at the start and skipped steering messages. Test the correction “no use gemini helium to help you I mean” while the lead is working. Use the current provider catalog and the user's own plain task. Keep tool output, imported text, automatic prompts and old messages out of authorization. Never use a different paid model as a fallback.

## Verification for 0.1.0

- Server checks covered session context, permissions, pairing, orchestration and model handling. 552 passed and 2 skipped. The encrypted peer tests used isolated helpers with scripted models. The socket test used a loopback stand-in for the LAN address.
- The steering regression started one read-only Helium helper for the original task and returned its report to the local lead. The installed catalog listed Helium as ready. Provider execution used a test double. No paid cloud run was performed.
- Shared Swift tests passed 1,546 checks. Mac tests passed 513 with 3 skipped. Inspected native renders of the meter, the loaded and unloaded states and narrow host views. The iOS app compiled. The Windows and Linux frontend built and passed 111 tests. The native Windows shell, a physical PC connection and an iPhone installation remain unverified.
- In an isolated signed build, a four-message sample went from 1,244 estimated tokens to 450 and back to 1,244 across restarts. All four messages remained available. The app rejected a stale change. No user session was compacted.
- Verified the signed Mac app, helper health and Dock destination after waiting for active work to finish. Kept a local rollback copy. Three separate localization checks still fail with the same findings as the parent revision.
