"""Select the helper's host once at startup."""

import sys

if sys.platform == "win32":
    from . import windows as host
else:
    from . import mac as host
