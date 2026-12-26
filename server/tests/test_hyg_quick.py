"""A fresh CLI should not prepare every command to list sessions."""

import subprocess
import sys


def test_short_invocations_leave_unrelated_commands_unloaded() -> None:
    probe = """
import sys
from hypergravity_server.hyg.__main__ import read

for argv, name in [([], 'run'), (['--json'], 'run'), (['ls'], 'ls'), (['list', '--json'], 'ls')]:
    assert read(argv)[0] == name
for module in ('docs', 'rules', 'terminal', 'mcp', 'workers', 'preview', 'night'):
    assert 'hypergravity_server.hyg.' + module not in sys.modules, module
assert read(['rules'])[0] == 'rules'
"""
    subprocess.run([sys.executable, "-c", probe], check=True, timeout=20)
