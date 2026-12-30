"""What a person reads when the voices are not there or don't work. The page itself is made by the apps."""

from __future__ import annotations


# The page for voices, instead of the button that gets them. The Mac runs an older macOS. 78 characters.
NEEDS_MACOS = "These voices need macOS 15 or later."  # words: draft
# The same place. This copy of the helper was built without the part that runs models. 78 characters.
NOT_INCLUDED = "This copy of Hypergravity can’t run these voices."  # words: draft
# The page for voices, above a line that fills. 28 characters.
def coming(percent: int) -> str:
    return f"Downloading, {percent}%"  # words: draft


# The page for voices. Everything was downloaded, and making it ready failed. 78 characters.
NOT_PREPARED = "The download is damaged. Get the voices again."  # words: draft
# Answered to an app that asked for speech. It reads with the voice of its own system then. 78 characters.
NOT_HERE = "These voices aren’t on your computer yet."  # words: draft
STOPPED = "The voice stopped. Try again."  # words: draft
# Answered to an app that asked for speech although a person chose the voice of each device. 78 characters.
DEVICE_VOICE = "Each device reads with its own voice."  # words: draft
