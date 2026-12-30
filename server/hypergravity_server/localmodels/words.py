"""Every text about models on this Mac that a person can see.

Each one says when it shows, what is true then, and how long it may be. How they are written stands
in docs/voice.md.
"""

from __future__ import annotations

import sys

from ..platform.names import here

GB = 1e9


def gb(amount: float) -> str:
    """A size as Finder writes it: 17.4, or 0.6, without the unit."""
    return f"{amount / GB:.1f}" if amount < 99.95 * GB else f"{amount / GB:.0f}"


# --- The line of a model in the list, 45 characters ------------------------------------------

# In memory, answers at once.
LOADED = "Loaded"
# On the disk, fits into what is free now.
READY = "Fits in memory"
# Help for the figure that says how much memory a loaded model takes. The Activity Monitor shows much
# less in the row of our engine, because the model's file is used where it is. 110 characters.
MEMORY_NOTE = {
    "darwin": "Activity Monitor counts this full amount in Wired Memory. Individual process rows show less.",
    "win32": "Task Manager can show less, because it leaves out the model file and graphics memory.",
}.get(sys.platform, "System monitors can show less, because they leave out the model file and graphics memory.")
# On the disk and fits into this Mac, but only when other apps give memory back.
READY_TIGHT = "Fits if you close other apps"
# The weights and a short conversation need more than this computer can ever give.
TOO_LARGE = "Too large for your computer’s memory"
# Files are missing: another app stopped downloading it, or a file was taken away.
INCOMPLETE = "Download stopped, missing files"
# The system does not let Hypergravity read the folder it is in.
NO_ACCESS = "Permission required to access this folder"
# Its family is not known to any engine in this version.
UNSUPPORTED = "Not supported in this version"
# It has no template for conversations. It was made to continue texts, not to answer.
NO_TEMPLATE = "Not made for conversations"
# Its weights are compressed in a way that only runs on other computers.
FOREIGN = "Compressed for other computers"
# An MLX model on a macOS that is older than our engine for them needs. `version` is "26.2" or so.
def needs_newer_macos(version: str) -> str:
    return f"MLX models need macOS {version} or newer"
# The engine for this kind of model is not part of this copy of the helper. For developers.
ENGINE_MISSING = "Required component isn’t installed"


# Being put into memory, `share` from 0 to 1.
def loading(share: float) -> str:
    return f"Loading, {round(share * 100)}%"


# It lies on a drive that is not connected now. `name` is the drive's name.
def drive_missing(name: str) -> str:
    return f"Drive disconnected, {name}"


# macOS still lists its drive, but the drive gave no answer for more than 20 seconds: a loose cable, or
# its electronics hang. It works again by itself as soon as the drive answers. Also the line of a
# folder on such a drive, and a part of `not_usable`. 60 characters without the name.
def drive_silent(name: str) -> str:
    return f"Drive not responding, {name}"


# Being fetched.
def downloading(done: float, total: float) -> str:
    return f"Downloading, {gb(done)} of {gb(total)} GB"


# --- Short notes beside the line, 24 characters ----------------------------------------------

# The model can look at pictures, and the file for that is there.
READS_IMAGES = "Can read images"
# It was not trained to use tools, so it can talk but hardly work on files.
NO_TOOLS = "Can’t use tools"


# The files belong to another app's folder.
def from_app(name: str) -> str:
    return f"From {name}"


# --- A folder where models are looked for, 45 characters ---------------------------------------

PLACE_NO_ACCESS = "Permission required to access this folder."
# A path was given that is no folder on this Mac, or on a drive that is not connected.
PLACE_NOT_A_FOLDER = "Folder not found."
# The folder to forget was never added, or it belongs to another app.
PLACE_UNKNOWN = "This folder wasn’t added in Hypergravity."
OWN_PLACE = "Hypergravity"


def place_drive_missing(name: str) -> str:
    return f"Drive disconnected, {name}"


# --- What the status says while a session works, 45 characters ---------------------------------

# Before the first word of an answer, while the model reads what is new.
def reading(share: float) -> str:
    return f"Reading the conversation, {round(share * 100)}%"


# The model is put into memory because of a message.
def loading_into_memory(share: float) -> str:
    return f"Loading model into memory, {round(share * 100)}%"


# Another session's answer is being written, this one is next.
WAITING_FOR_TURN = "Waiting for another session to finish"
# LM Studio holds a model in memory that nobody uses, and the room is needed.
MAKING_ROOM = "Unloading model in LM Studio"
# What was read before the pause comes back from the disk.
REMEMBERING = "Restoring conversation from disk"
READING_PICTURE = "Reading the picture"  # words: draft


# --- Why no model is loaded, while nobody works with one, 60 characters ------------------------


# Nobody used it for as long as the settings say. The next message loads it again.
def unloaded_after(minutes: int) -> str:
    return f"Unloaded after {minutes} minutes without use" if minutes != 1 else "Unloaded after 1 minute without use"


# Other apps needed the memory, and macOS was about to run out of it.
UNLOADED_FOR_MEMORY = "Unloaded because memory ran low"
# A person pressed Unload.
UNLOADED = "Unloaded"


# --- When something does not work, one or two sentences, 160 characters ------------------------


# A session or the list asks for a model that is not on this computer any more.
def not_found(name: str) -> str:
    return f"{name} is no longer on your computer. Choose another model."


# The files are there, but it can't be loaded: `line` is its line from above.
def not_usable(name: str, line: str) -> str:
    return f"{name} can’t be loaded. {line}."


# The weights and the shortest useful conversation need more than this computer can give.
def does_not_fit(name: str, needed: float, limit: float) -> str:
    return (
        f"{name} needs {gb(needed)} GB of memory. "
        f"Your computer gives models at most {gb(limit)} GB."
    )


# A length was chosen by hand that does not fit. `fitting` is the longest that does, in tokens.
def length_does_not_fit(name: str, wished: int, fitting: int) -> str:
    return (
        f"Conversation length {thousands(wished)} doesn’t fit with {name}. "
        f"Choose {thousands(fitting)} or less."
    )


def need_room(name: str, length: int) -> str:
    return (  # words: draft
        f"There isn’t enough memory right now for {name} at {thousands(length)}. "
        "Close other apps and try again, or choose a smaller model."
    )


def thousands(tokens: int) -> str:
    return f"{round(tokens / 1024)}K" if tokens >= 1024 else str(tokens)


# A picture in the conversation can't be opened: it is damaged, or a kind of file that we don't
# know. The model is well. The same message fails again until the picture is taken out or saved in
# another form. 140 characters.
PICTURE_UNREADABLE = "An image couldn’t be opened. Remove it, or save it as PNG or JPEG and add it again."
# LM Studio works on something, and the memory it uses is needed.
OTHER_APP_BUSY = "LM Studio is busy and using memory this model needs. Try again when it’s done."
# Another model is to be loaded. LM Studio holds memory that it needs, and does not give it back,
# or does not say whether somebody uses it. `held` in bytes. 160 characters.
def other_app_holds(name: str, held: float) -> str:
    return (
        f"LM Studio is using {gb(held)} GB of memory that {name} needs. "
        "Unload its model there, then try again."
    )


# The engine ended by itself while it was loading or answering.
ENGINE_STOPPED = "The model stopped unexpectedly. The next message will load it again."
# The engine ended because macOS had no memory left.
OUT_OF_MEMORY = (
    "The model ran out of memory. Close other apps, or choose a shorter conversation length."
)
# While a model was loading, nothing more came from its drive for two minutes, and the drive did not
# answer when it was asked. 160 characters with both names.
def drive_stopped(name: str, drive: str) -> str:
    return (
        f"Stopped loading {name} from {drive} after 2 min with no response. No files were changed. "
        "Unplug and reconnect the drive, then try again."
    )


# Loading took longer than ten minutes, or the engine does not answer at all.
ENGINE_SILENT = "The model didn’t respond and was unloaded. The next message will load it again."
# A person pressed Cancel while it was loading.
LOAD_CANCELLED = "Loading was stopped"


# The newest part of a conversation alone is longer than what the model has room for: the last
# message, the files that the agent has just read, images. Older messages are left out by themselves.
# `can_be_longer` is true when a longer length can be chosen for this model on this Mac.
def conversation_too_long(length: int, can_be_longer: bool) -> str:
    line = (
        "This message and any files or images read with it don’t fit in conversation length "
        f"{thousands(length)}"
    )
    if can_be_longer:
        return f"{line}. Choose a longer length, or send less."
    return f"{line}, the maximum on this computer. Send a shorter message, or include less."


# The engine refused a message for a reason that has no words of its own, or its answer made no
# sense. `reason` is a technical text in English, or empty. 100 characters without it.
def model_refused(reason: str) -> str:
    line = "The model couldn’t reply. Send the message again, or choose another model."
    return _with_reason(line, "The model", reason)


def _with_reason(line: str, who: str, reason: str) -> str:
    reason = reason.strip()
    if not reason:
        return line
    end = "" if reason[-1] in ".!?" else "."
    return f"{line} {who} reported: “{reason}{end}”"


# The file of the weights can't be read, or the engine ends whenever it loads the model.
def damaged(name: str) -> str:
    return f"{name} couldn’t be loaded. A file may be damaged. Download it again."


# LM Studio was asked to load a model and failed. `reason` is what its command wrote, technical, often
# empty. 100 characters without it.
def not_loaded_by_lm_studio(name: str, reason: str) -> str:
    return _with_reason(f"LM Studio couldn’t load {name}. Try again there.", "LM Studio", reason)


# --- Moving a model to the Trash ---------------------------------------------------------------


# Asked before a model goes to the Trash that only Hypergravity knows. `helper` is the size of its
# helper model, when that goes along because no other model uses it.
def ask_trash(name: str, size: float, helper: float = 0) -> str:
    if helper:
        return here(f"Move {name} and its helper model to the Trash? They use {gb(size + helper)} GB of disk space.")
    return here(f"Move {name} to the Trash? It uses {gb(size)} GB of disk space.")


# The same, when the files lie in the folder of another app, which loses the model too.
def ask_trash_shared(name: str, app: str, size: float, helper: float = 0) -> str:
    if helper:
        return (
            here(f"Move {name} and its helper model to the Trash? "
            f"{app} will lose this model too. They use {gb(size + helper)} GB of disk space.")
        )
    return (
        here(f"Move {name} to the Trash? "
        f"{app} will lose this model too. It uses {gb(size)} GB of disk space.")
    )


TRASH_IN_USE = "This model is loaded. Unload it first."
# Ollama keeps a list of its models, and would miss the files.
TRASH_IN_OLLAMA = "This model belongs to Ollama. Remove it there."
TRASH_FAILED = here("Couldn’t move this model to the Trash.")


# --- Helper models ----------------------------------------------------------------------------

# A second, small model guesses the next words of a large one, which then only checks them. The
# answers are the same as without it. They come up to two or three times as fast, most of all when
# a file is changed. It is fetched with new models, and can be fetched for a model that is there.
# All of these stand beside a model. 70 characters.

# It is there and is used, or it is a part of the model itself.
HELPER_USED = "Faster replies with a helper model"
# It is there, but helper models are turned off in settings.
HELPER_OFF = "Off, turn on for faster replies"
# It is there, but is left out because the memory is needed for the model itself.
HELPER_NO_ROOM = "Not enough free memory for its helper model"


# What a download is called that fetches only the helper.
def helper_title(name: str) -> str:
    return f"Helper model for {name}"


# It is not there yet. Beside this is the button that fetches it.
def helper_missing(size: float) -> str:
    return f"A {gb(size)} GB helper model speeds up replies"


# Beside a model on offer: it is fetched along with it.
def helper_along(size: float) -> str:
    return f"Includes a {gb(size)} GB helper model for faster replies"


# Somebody asked for the helper of a model that has one: it is here, or a part of the model itself.
HELPER_THERE = "This model already has a helper model"
# We know of none that fits this model.
HELPER_NONE = "No helper model found for this model"


# --- Getting models ----------------------------------------------------------------------------


# Nothing on huggingface.co fits the words.
def nothing_found(words: str) -> str:
    return f"No models found for “{words}”"


# Models were found, but none that runs on this computer.
def nothing_fits(words: str) -> str:
    return f"All models for “{words}” are too large for your computer"


# This computer has too little memory for any of the models we suggest.
NOTHING_TO_SUGGEST = "Not enough memory on your computer for suggested models"
# What a suggested model is good at, one short sentence, 70 characters.
SUGGESTED = {
    # The strongest at work on code that fits, but it takes its time.
    "strong": "Strongest for coding, though slower to reply.",
    # A mixture: only a small part of it works on each word, so it answers two to four times faster.
    "fast": "Fast replies and solid for coding.",
    # Good at everything, also sees pictures.
    "all_round": "Good for coding and conversation. Can read images.",
    # Leaves most of the memory to other apps.
    "small": "Uses little memory. Good for smaller tasks.",
    # Runs on computers with 8 GB.
    "tiny": "Fits on 8 GB computers. Good for questions and small changes.",
}

# huggingface.co can't be reached at all, or answers with an error.
NO_INTERNET = "Can’t reach huggingface.co. Check your internet connection."
SITE_TROUBLE = "huggingface.co isn’t responding as expected. Try again later."


# The disk has too little room for a model. `free` leaves out the reserve.
def no_room(needed: float, free: float) -> str:
    return (
        f"This download needs {gb(needed)} GB of disk space. "
        f"Only {gb(max(0.0, free))} GB is free."
    )


# Time that is left, from the speed of the last seconds.
def time_left(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 2:
        return "1 minute left" if seconds >= 45 else "Less than 1 minute left"
    if minutes >= 600:
        return f"{round(minutes / 60)} hours left"
    hours, minutes = divmod(minutes, 60)
    counted = [f"{n} {what}{'s' if n != 1 else ''}" for n, what in ((hours, "hour"), (minutes, "minute")) if n]
    return f"{' '.join(counted)} left"


DOWNLOAD_WAITING = "Waiting for another download"
DOWNLOAD_PAUSED = "Download paused"  #
DOWNLOAD_OFFLINE = "Offline, download will resume automatically"  #
DOWNLOAD_CHECKING = "Verifying download"  #
DOWNLOAD_DONE = "Download complete"  #
# Shows for a moment, until the row goes.
DOWNLOAD_CANCELLED = "Download canceled"


def download_failed(reason: str) -> str:  #
    return f"Download failed, {reason}"


# Reasons for `download_failed`, without a full stop.
WHY_NO_ROOM = "disk is full"
WHY_DAMAGED = "a file arrived damaged twice"
WHY_GONE = "files are no longer available"
WHY_GATED = "model requires an account"
WHY_DRIVE = "drive disconnected"
WHY_DRIVE_SILENT = "drive not responding"
WHY_NOT_WRITABLE = "can’t write to folder"
WHY_OTHER = "huggingface.co refused the download"

# A download was asked for that is not there any more.
DOWNLOAD_UNKNOWN = "This download has ended."

# The model asks for an account at huggingface.co and a yes to its terms.
GATED = (
    "You need an account and must accept this model’s terms on huggingface.co. Open the page?"
)


# The licence that the maker names for the model.
def licence(name: str) -> str:
    return f"Model license, {name}"


NO_LICENCE = "No license listed"
