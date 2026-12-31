"""Resolve a person's explicit collaboration request against the installed catalog.

Simple commands are deterministic. Leave open ended work to the lead and never
select another account, model version or paid provider to fill a missing slot.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .checks import AgentInfo, AgentModel

ALIASES = {
    "claude": ("claude", "anthropic"),
    "codex": ("codex", "chatgpt", "gpt", "openai"),
    "antigravity": ("antigravity", "gemini"),
}

_DIRECT = re.compile(
    r"^(?:please |can you |could you |please can you )?"
    r"(?P<verb>open|launch|start|spawn|use|ask|invite|have|delegate to|collaborate with|work with|team up with|"
    r"run a swarm of|launch a swarm of|start a swarm of|use a swarm of|swarm (?:it |this )?(?:with|using)|swarm) "
    r"(?:(?:a|an|the) )?(?P<names>[^?!;\n]{1,150}?)"
    r"(?: (?:to|on) |: )(?P<task>.+)$", re.I,
)
# A partner is the object of an explicit invitation. "And" can also join
# two model names, so split only immediately before a concrete action.
_ACTION = (r"audit|review|test|check|inspect|investigate|improve|build|make|implement|"
           r"fix|add|create|update|refactor|design|write|code|debug|develop|plan|compare|research")
_PARTNER = re.compile(
    r"(?:(?:can|could|would|will) you |please )?(?:please )?"
    r"(?:(?:work|collaborate|team up|partner) with|bring in|have|ask) "
    r"(?P<names>[\w.:-]+(?: [\w.:-]+){0,5}?)"
    r"(?:,? and (?:help (?:me|us|you) (?:to )?)?| (?:to )?(?:help|assist)(?: me| us| you)? (?:to )?|, )"
    rf"(?P<task>(?:{_ACTION}) [^;\n]+)", re.I,
)
_MENTION = re.compile(r"^@([\w.-]+(?::[\w.-]+)?)(?:\s+|,\s*|$)")
_CONTEXT = re.compile(
    r"\b(?:collaborate|collaboration|delegate|sub-?agents?|swarm|other agents?|available (?:models|agents)|"
    r"(?:agents|models) (?:can|are|do)|ask (?:an?|another) agent|hypergravity tools|"
    r"(?:cloud|installed) (?:agents?|models?)|orchestrat(?:e|ing|ion))\b", re.I,
)
_CONDITIONAL = re.compile(
    r"\b(?:unless|only (?:if|after)|if (?:you|it|needed|necessary|possible)|(?:do not|never|don['’]t) (?:ask|call|use|open|delegate|start|spawn|work with|collaborate|team up)|"
    r"never mind|nevermind|cancel that|what if|how (?:do|can) i)\b", re.I,
)
_SEPARATE = re.compile(r"\s+(?:and|&|\+)\s+|,\s*(?:and )?", re.I)
_SWARM_LINE = re.compile(r"Swarm of ([23])(?: at ([a-z][a-z0-9_-]{0,23}))?", re.I)
_SIZED = re.compile(r"(?P<size>\d+|one|two|three|four)\s+(?P<model>.+)", re.I)
_EFFORT = re.compile(r"\s+(?:at\s+)?(low|medium|high|xhigh|max|ultra|persistent)$", re.I)
# Only an imperative from the person, with a concrete task and a final, named selection.
_TRAILING = re.compile(
    r"(?:(?:can|could|would) you |please )?"
    r"(?P<task>(?:audit|review|test|check|inspect|investigate|improve|take|build|implement|fix|add|create|update|refactor) "
    r"[^?!;\n]{1,1500}?) and swarm (?:it|this)[?.]?\s+(?:with|using) (?P<model>[\w.:-]+(?: [\w.:-]+){0,6})[?.]?",
    re.I,
)


@dataclass(frozen=True)
class Request:
    names: tuple[str, ...]
    task: str
    effort: str | None = None
    replicated: bool = False


def _named(group: str, task: str, swarm: bool) -> Request | None:
    names = [re.sub(r"\s+(?:sub-?)?agents?$", "", word.strip(), flags=re.I).lstrip("@")
             for word in _SEPARATE.split(group)]
    count, effort = 1, None
    if len(names) == 1:
        if swarm:
            count = 2
            if size := _SIZED.fullmatch(names[0]):
                count = {"two": 2, "three": 3, "2": 2, "3": 3}.get(size["size"].lower(), 0)
                if not count:
                    return None
                names[0] = size["model"]
        if level := _EFFORT.search(names[0]):
            names[0] = re.sub(r"\s+agents?$", "", names[0][:level.start()], flags=re.I)
            effort = level[1].lower()
    if not all(re.fullmatch(r"[\w.-]+(?: [\w.-]+){0,5}(?::[\w.-]+)?", name) for name in names):
        return None
    return Request(tuple(names) * count, task, effort, count > 1)


def request(text: str) -> Request | None:
    text = text.strip()
    if not text or len(text) > 8000 or _CONDITIONAL.search(text):
        return None
    if text.startswith("@"):
        addresses = []
        while mention := _MENTION.match(text):
            addresses.append(mention[1])
            text = text[mention.end():]
            if len(addresses) > 3:
                return None
        if (
            not addresses or not text or text.startswith("@")
            or re.fullmatch(r"(?:hi|hello|hey|thanks|thank you)[ .!?]*", text, flags=re.I)
        ):
            return None
        if text.lower().startswith("swarm of "):
            line, _, body = text.partition("\n")
            sized = _SWARM_LINE.fullmatch(line.strip())
            goal = re.sub(r"^(?:Work in copies|Review together):\s*", "", body.strip(), flags=re.I)
            if (len(addresses) != 1 or sized is None or not goal
                    or goal == "2 after 1: Add and run tests against the implementation."):
                return None
            return Request(tuple(addresses) * int(sized[1]), body.strip(),
                           sized[2].lower() if sized[2] else None, True)
        return Request(tuple(addresses), text)
    if partner := _PARTNER.fullmatch(text):
        return _named(partner["names"], partner["task"].strip(), False)
    if trailing := _TRAILING.fullmatch(text):
        return _named(trailing["model"].rstrip("."), trailing["task"].strip(), True)
    if "\n" in text:
        return None
    matched = _DIRECT.fullmatch(text)
    if not matched:
        return None
    group = re.sub(r"^swarm of ", "", matched["names"].strip(), flags=re.I)
    # "Open Mail to check email" is an app command.
    if matched["verb"].lower() in {"open", "launch", "start"} and not group.lower().endswith((" agent", " agents")):
        return None
    swarm = "swarm" in matched["verb"].lower() or matched["names"].lower().startswith("swarm of ")
    return _named(group, matched["task"].strip(), swarm)


_ASSIST = re.compile(
    r"(?:(?:no[,!]|actually,?|i mean,?)\s+|(?P<no>no)\s+)?(?:please |can you |could you )?"
    r"(?:use|ask|get|have|bring in|work with|collaborate with|team up with) (?P<name>[\w.:-]+(?: [\w.:-]+){0,5}?)"
    r"(?: (?:to )?(?:help|assist)(?: you| us| me)?(?: with (?:this|that|it))?| (?:to )?work with (?:you|me|us))?"
    r"(?P<mean>,? i mean)?[.!?]*", re.I,
)
_WITH_HELP = re.compile(
    r"(?P<task>(?:(?:can|could|would) you |please )?(?:build|make|review|test|check|inspect|investigate|improve|"
    r"implement|fix|add|create|update|refactor|design|write) [^?!;\n]{1,1500}?)"
    r"(?:,? (?:and )?(?:use|using|with help from|with the help of|ask|work with|collaborate with|team up with) )"
    r"(?P<name>[\w.:-]+(?: [\w.:-]+){0,5}?)(?: to help(?: you| me| us)?)?[.?!]*", re.I,
)


def for_turn(text: str, previous: str | None) -> str:
    """Only the new message can name a helper. An earlier plain request may supply its task."""
    text = text.strip()
    if not text or len(text) > 8000 or _CONDITIONAL.search(text) or "\n" in text:
        return text
    if _PARTNER.fullmatch(text):
        return text
    if match := _WITH_HELP.fullmatch(text):
        name = match["name"].rstrip(".")
        if is_collaboration(name):
            return f"Ask {name} to {match['task'].rstrip(',')}"
    if match := _ASSIST.fullmatch(text):
        name = match["name"].rstrip(".")
        if (match["no"] and not match["mean"]) or re.search(r"\b(to|with|for|and|review|write|build|fix|check)\b", name, re.I):
            return text
        if is_collaboration(name) and previous and not declined(previous):
            # A follow-up gives the original task, never a transcript or an earlier helper's report.
            first = request(previous)
            goal = first.task if first else previous
            if goal and len(goal) <= 6000 and not _CONDITIONAL.search(goal):
                return f"Ask {name} to help with this task: {goal}"
    return text


def is_collaboration(text: str) -> bool:
    return bool(_CONTEXT.search(text) or re.search(r"^@|\b(?:agents?|sonnet|opus|haiku|codex|gemini|claude|astra|antigravity|helium)\b", text, re.I))


def unparsed_swarm(text: str) -> bool:
    """A malformed or quoted swarm is never authority for an ordinary provider retry."""
    return bool(re.search(r"\bswarm\b", text, re.I) and request(text) is None)


def interested(text: str) -> bool:
    # A named partner without a task should get the roster and a clarification,
    # never an unsolicited handoff or a search for account credentials.
    return bool(_CONTEXT.search(text) or (
        is_collaboration(text) and (request(text) or (not declined(text) and _ASSIST.fullmatch(text.strip())))
    ))


def declined(text: str) -> bool:
    return bool(_CONDITIONAL.search(text))


def _parts(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[a-z]+|[0-9]+", text.lower()))


def _names(info: AgentInfo) -> set[str]:
    return {info.id.lower(), info.name.lower(), *ALIASES.get(info.id, ())}


def match_model(info: AgentInfo, wanted: str) -> AgentModel | None:
    """Keep digits and their order. Sonnet 5.6 and 5.5 are different requests."""
    tokens = _parts(wanted)
    if not tokens:
        return None
    fields = [(m, (_parts(m.id), _parts(m.name))) for m in info.models]
    exact = [m for m, names in fields if tokens in names]
    if len(exact) == 1:
        return exact[0]
    for prefix in sorted(_names(info), key=len, reverse=True):
        start = _parts(prefix)
        if start and tokens[:len(start)] == start and len(tokens) > len(start):
            tokens = tokens[len(start):]
            break
    if not any(part.isalpha() for part in tokens):
        return None
    # People say "Astra 6.3" for the catalog's "GPT-6.3-Astra". Require the
    # full family and exact numeric components, even if only one version is ready.
    if len(tokens) == 3 and tokens[0].isalpha() and all(t.isdigit() for t in tokens[1:]):
        aliases = [m for m, names in fields if any(
            name == ("gpt", tokens[1], tokens[2], tokens[0]) for name in names
        )]
        if len(aliases) == 1:
            return aliases[0]
    candidates = [m for m, names in fields if any(
        tokens == name or (name and name[0] in _names(info) and tokens == name[1:])
        for name in names
    )]
    return candidates[0] if len(candidates) == 1 else None


def resolve(name: str, infos: list[AgentInfo]) -> tuple[AgentInfo, AgentModel | None] | None:
    called, _, provider = name.strip().lower().partition(":")
    choices = [i for i in infos if i.state == "ready" and (not provider or provider in _names(i))]
    direct = [i for i in choices if called in _names(i)]
    if len(direct) == 1:
        return direct[0], None
    found = [(i, m) for i in choices if (m := match_model(i, called)) is not None]
    return found[0] if len(found) == 1 else None


def available(infos: list[AgentInfo]) -> str:
    """Keep credentials, endpoints, usage and account details out of prompts."""
    def label(value: str) -> str:
        return re.sub(r"[^\w .()+-]", "", value)[:58]

    lines = []
    for info in infos:
        if info.state == "ready":
            models = [f"{label(m.name)} ({label(m.id)})" for m in info.models if m.id != "default"]
            lines.append(f"{label(info.name)} [{label(info.id)}] " + ", ".join(models[:12]))
    return "\n".join(lines)[:2400] or "No checked providers are ready."
