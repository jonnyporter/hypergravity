"""Look for tests that stopped protecting the code under change."""

from .compare import compare
from .types import Finding, Report

__all__ = ["Finding", "Report", "compare"]
