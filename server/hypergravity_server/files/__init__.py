"""Files that a person opens and changes by hand, next to agents that work in the same folder.

- `spots`: which file a path means. Never one outside of its folder, never one inside of `.git`.
- `text`: bytes to lines and back, with encoding and line ends as they were.
- `merge`: where two texts differ, and how two edits of the same text come together.
- `disk`: reads, and swaps a new version in so that nothing of somebody else gets lost.
- `watching`: hears at once when an open file is written, replaced, moved or deleted.
- `pages`: open files, their versions, and who has to hear what.
- `finding`: names, words and folders.
- `api`: the routes. What they promise stands in `docs/plan/files-contract.md`.
"""
