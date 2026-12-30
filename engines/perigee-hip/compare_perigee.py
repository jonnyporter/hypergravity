"""Compatibility entry point for the original Perigee smoke test."""
from bench.compare_perigee import *  # noqa: F401,F403
from bench.compare_perigee import main

if __name__ == "__main__":
    raise SystemExit(main())
