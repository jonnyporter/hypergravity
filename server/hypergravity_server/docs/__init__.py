"""Readers and guards for non-code documents, tables, and archives.

- `tables`: streaming CSV/TSV paging with a cached `(path, version)` byte-offset index.
- `archives`: read-only `zip` and `tar` listings and bounded single-member text reads.
"""
