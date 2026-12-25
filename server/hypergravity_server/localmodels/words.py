"""Every text about models on this Mac that a person can see.

Each one says when it shows, what is true then, and how long it may be. "Astra" marks texts that
are final. All others are plain drafts that only have to be right until they are replaced.
"""

from __future__ import annotations

GB = 1e9


def gb(amount: float) -> str:
    """A size as Finder writes it: 17.4, or 0.6, without the unit."""
    return f"{amount / GB:.1f}" if amount < 99.95 * GB else f"{amount / GB:.0f}"


# --- The line of a model in the list, 45 characters ------------------------------------------

# In memory, answers at once. Astra.
LOADED = "Loaded"
# On the disk, fits into what is free now. Astra.
READY = "Fits in memory"
# On the disk and fits into this Mac, but only when other apps give memory back.
READY_TIGHT = "Fits when other apps are closed"
# The weights and a short conversation need more than this Mac can ever give. Astra.
TOO_LARGE = "Too large for this Mac’s memory"
# Files are missing: another app stopped downloading it, or a file was taken away. Astra.
INCOMPLETE = "Download stopped · Missing files"
# macOS does not let Hypergravity read the folder it is in.
NO_ACCESS = "macOS does not allow access to its folder"
# Its family is not known to any engine in this version. Astra.
UNSUPPORTED = "This version can’t run this model"
# It has no template for conversations. It was made to continue texts, not to answer.
NO_TEMPLATE = "Not made for conversations"
# Its weights are compressed in a way that only runs on other computers.
FOREIGN = "Compressed for other computers"
# An MLX model on a macOS that is older than our engine for them needs. `version` is "26.2" or so.
def needs_newer_macos(version: str) -> str:
    return f"MLX models need macOS {version} or newer"
# The engine for this kind of model is not part of this copy of the helper. For developers.
ENGINE_MISSING = "The engine for this model is not installed"


# Being put into memory, `share` from 0 to 1. Astra.
def loading(share: float) -> str:
    return f"Loading · {round(share * 100)}%"


# It lies on a drive that is not connected now. `name` is the drive's name. Astra.
def drive_missing(name: str) -> str:
    return f"Drive disconnected · {name}"


# Being fetched. Astra.
def downloading(done: float, total: float) -> str:
    return f"Downloading · {gb(done)} of {gb(total)} GB"


# --- Short notes beside the line, 24 characters ----------------------------------------------

# The model can look at pictures, and the file for that is there. Astra.
READS_IMAGES = "Can read images"
# It was not trained to use tools, so it can talk but hardly work on files.
NO_TOOLS = "Can’t use tools"


# The files belong to another app's folder. Astra.
def from_app(name: str) -> str:
    return f"From {name}"


# --- A folder where models are looked for, 45 characters ---------------------------------------

PLACE_NO_ACCESS = "macOS does not allow access to this folder"
# A path was given that is no folder on this Mac, or on a drive that is not connected.
PLACE_NOT_A_FOLDER = "This folder does not exist."
# The folder to forget was never added, or it belongs to another app.
PLACE_UNKNOWN = "This folder was not added here."
OWN_PLACE = "Hypergravity"


def place_drive_missing(name: str) -> str:
    return f"Drive disconnected · {name}"


# --- What the status says while a session works, 45 characters ---------------------------------

# Before the first word of an answer, while the model reads what is new. Astra.
def reading(share: float) -> str:
    return f"Reading the conversation · {round(share * 100)}%"


# The model is put into memory because of a message. Astra.
def loading_into_memory(share: float) -> str:
    return f"Loading the model into memory · {round(share * 100)}%"


# Another session's answer is being written, this one is next. Astra.
WAITING_FOR_TURN = "Waiting for another session to finish using the model"
# LM Studio holds a model in memory that nobody uses, and the room is needed.
MAKING_ROOM = "Unloading the model in LM Studio"
# What was read before the pause comes back from the disk.
REMEMBERING = "Reading the conversation back from the disk"


# --- Why no model is loaded, while nobody works with one, 60 characters ------------------------


# Nobody used it for as long as the settings say. The next message loads it again.
def unloaded_after(minutes: int) -> str:
    return f"Unloaded after {minutes} minutes without use" if minutes != 1 else "Unloaded after a minute without use"


# Other apps needed the memory, and macOS was about to run out of it.
UNLOADED_FOR_MEMORY = "Unloaded because this Mac ran short of memory"
# A person pressed Unload.
UNLOADED = "Unloaded"


# --- When something does not work, one or two sentences, 160 characters ------------------------


# A session or the list asks for a model that is not on this Mac any more.
def not_found(name: str) -> str:
    return f"The model {name} is not on this Mac any more. Choose another one."


# The files are there, but it can't be loaded: `line` is its line from above.
def not_usable(name: str, line: str) -> str:
    return f"{name} can’t be loaded. {line}."


# The weights and the shortest useful conversation need more than this Mac can give.
def does_not_fit(name: str, needed: float, limit: float) -> str:
    return (
        f"{name} needs {gb(needed)} GB of memory. "
        f"This Mac can give a model {gb(limit)} GB at most."
    )


# A length was chosen by hand that does not fit. `fitting` is the longest that does, in tokens.
def length_does_not_fit(name: str, wished: int, fitting: int) -> str:
    return (
        f"A conversation of {thousands(wished)} tokens does not fit with {name}. "
        f"{thousands(fitting)} do."
    )


def thousands(tokens: int) -> str:
    return f"{round(tokens / 1024)}K" if tokens >= 1024 else str(tokens)


# A picture in the conversation can't be opened: it is damaged, or a kind of file that we don't
# know. The model is well. The same message fails again until the picture is taken out or saved in
# another form. 140 characters.
PICTURE_UNREADABLE = "A picture could not be opened. Remove it, or save it as PNG or JPEG and add it again."
# LM Studio works on something, and the memory it uses is needed.
OTHER_APP_BUSY = "LM Studio is writing an answer and needs the memory. Try again when it is done."
# Another model is to be loaded. LM Studio holds memory that it needs, and does not give it back,
# or does not say whether somebody uses it. `held` in bytes. 160 characters.
def other_app_holds(name: str, held: float) -> str:
    return (
        f"LM Studio holds {gb(held)} GB of memory that {name} needs. "
        "Unload its model there, then try again."
    )


# The engine ended by itself while it was loading or answering.
ENGINE_STOPPED = "The model stopped working. The next message loads it again."
# The engine ended because macOS had no memory left.
OUT_OF_MEMORY = (
    "The model ran out of memory. Close other apps, or choose a shorter conversation length."
)
# Loading took longer than ten minutes, or the engine does not answer at all.
ENGINE_SILENT = "The model does not answer. It was unloaded. The next message loads it again."
# A person pressed Cancel while it was loading.
LOAD_CANCELLED = "Loading was cancelled"


# The conversation is longer than what the model keeps in mind.
def conversation_too_long(used: int, length: int) -> str:
    return (
        f"This conversation has {thousands(used)} tokens, and the model has room for "
        f"{thousands(length)}. Choose a longer conversation length, or start a new session."
    )


# The engine refused a message for a reason that has no words of its own. `reason` is technical.
def model_refused(reason: str) -> str:
    return f"The model could not take this message. {reason}".strip()


# The file of the weights can't be read. `detail` is a technical reason in English.
def damaged(name: str) -> str:
    return f"{name} could not be loaded. A file may be damaged. Download it again."


# --- Moving a model to the Trash ---------------------------------------------------------------


# Asked before a model goes to the Trash that only Hypergravity knows. `helper` is the size of its
# helper model, when that goes along because no other model uses it.
def ask_trash(name: str, size: float, helper: float = 0) -> str:
    if helper:
        return f"Move {name} and its helper model to the Trash? They take {gb(size + helper)} GB."
    return f"Move {name} to the Trash? It takes {gb(size)} GB."


# The same, when the files belong to another app. Astra.
def ask_trash_shared(app: str, helper: float = 0) -> str:
    question = f"Move this model to the Trash? {app} also uses it and will lose access to it."
    return f"{question} Its helper model goes too." if helper else question


TRASH_IN_USE = "This model is loaded. Unload it first."
# Ollama keeps a list of its models, and would miss the files.
TRASH_IN_OLLAMA = "This model belongs to Ollama. Remove it there."
TRASH_FAILED = "The model could not be moved to the Trash."


# --- Helper models ----------------------------------------------------------------------------

# A second, small model guesses the next words of a large one, which then only checks them. The
# answers are the same as without it. They come up to two or three times as fast, most of all when
# a file is changed. It is fetched with new models, and can be fetched for a model that is there.
# All of these stand beside a model. 70 characters.

# It is there and is used, or it is a part of the model itself.
HELPER_USED = "Writes faster with a helper model"
# It is there, but is left out because the memory is needed for the model itself.
HELPER_NO_ROOM = "Too little free memory for its helper model"


# What a download is called that fetches only the helper.
def helper_title(name: str) -> str:
    return f"Helper for {name}"


# It is not there yet. Beside this is the button that fetches it.
def helper_missing(size: float) -> str:
    return f"A helper model of {gb(size)} GB makes it write faster"


# Beside a model on offer: it is fetched along with it.
def helper_along(size: float) -> str:
    return f"Comes with a helper model of {gb(size)} GB that makes it write faster"


# Somebody asked for a helper that is there already, or that does not exist.
HELPER_NOTHING = "There is no helper model to get for this one"


# --- Getting models ----------------------------------------------------------------------------


# Nothing on huggingface.co fits the words. Astra.
def nothing_found(words: str) -> str:
    return f"No models found for “{words}”"


# Models were found, but none that runs on this Mac.
def nothing_fits(words: str) -> str:
    return f"None of the models for “{words}” runs on this Mac"


# This Mac has too little memory for any of the models we suggest.
NOTHING_TO_SUGGEST = "This Mac has too little memory for the models we know well"
# What a suggested model is good at, one short sentence, 70 characters.
SUGGESTED = {
    # The strongest at work on code that fits, but it takes its time.
    "strong": "The most capable at work on code. Takes its time.",
    # A mixture: only a small part of it works on each word, so it answers two to four times faster.
    "fast": "Answers fast and works well on code.",
    # Good at everything, also sees pictures.
    "all_round": "Good at work and at conversation. Can read images.",
    # Leaves most of the memory to other apps.
    "small": "Takes little memory. For smaller tasks.",
    # Runs on Macs with 8 GB.
    "tiny": "Runs on any Mac. For questions and small changes.",
}

# huggingface.co can't be reached at all, or answers with an error.
NO_INTERNET = "huggingface.co can’t be reached. Check the internet connection."
SITE_TROUBLE = "huggingface.co does not answer as expected. Try again later."


# The disk has too little room for a model. `free` leaves out the reserve. Astra.
def no_room(needed: float, free: float) -> str:
    return (
        f"This download needs {gb(needed)} GB of disk space. "
        f"Only {gb(max(0.0, free))} GB is free."
    )


# Time that is left, from the speed of the last seconds. Astra.
def time_left(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes >= 120:
        return f"{round(minutes / 60)} hours left"
    if minutes >= 2:
        return f"{minutes} minutes left"
    return "1 minute left" if seconds >= 45 else "Less than a minute left"


DOWNLOAD_WAITING = "Waiting for the other download"
DOWNLOAD_PAUSED = "Download paused"  # Astra
DOWNLOAD_OFFLINE = "Offline · Download will resume automatically"  # Astra
DOWNLOAD_CHECKING = "Checking that the download is complete"  # Astra
DOWNLOAD_DONE = "Download complete"  # Astra
# Shows for a moment, until the row goes.
DOWNLOAD_CANCELLED = "Download cancelled"


def download_failed(reason: str) -> str:  # Astra
    return f"Download failed · {reason}"


# Reasons for `download_failed`, without a full stop.
WHY_NO_ROOM = "The disk is full"
WHY_DAMAGED = "A file arrived damaged twice"
WHY_GONE = "The files are not there any more"
WHY_GATED = "The model asks for an account"
WHY_DRIVE = "The drive is not connected"
WHY_NOT_WRITABLE = "The folder can’t be written to"
WHY_OTHER = "huggingface.co refused the download"

# A download was asked for that is not there any more.
DOWNLOAD_UNKNOWN = "This download is over."

# The model asks for an account at huggingface.co and a yes to its terms. Astra.
GATED = (
    "You need an account and must accept this model’s terms on huggingface.co. Open the page?"
)


# The licence that the maker names for the model. Astra.
def licence(name: str) -> str:
    return f"Model licence · {name}"


NO_LICENCE = "The maker names no licence"
