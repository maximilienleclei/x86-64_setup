"""What single players did to make a game start or stop crashing, out of ProtonDB's reports: few, short, and only what
may help here. For when the suggestions many players share (play/player_suggestions.py, which makes and reads the file)
don't. A report is only read if it says the game works in the end; of it, one of:

- the launch options of play/proton_options.py the game didn't run without;
- the older GE-Proton build it had to have;
- the one or two sentences with both the trouble and what was done about it. Not kept: what this setup does already
  (GE-Proton, no Steam client), what is of a Steam Deck, a mod or another system, and "the launch options fixed it"
  that doesn't say which.

Shown as written, never run."""

import os
import re
import time
from collections import defaultdict
from dataclasses import dataclass

from play import proton_options

DAYS = 730
KEPT = 8           # Of a game, in the file
SHOWN = 3
LENGTH = 40, 320   # Of a text
_NO_FIX = proton_options.TASTE, "PULSE_LATENCY_MSEC", "PROTON_PREFER_SDL"  # Never why a game didn't start
MAX_OPTIONS = 2    # More: thrown in together, nobody knows which one did it

_NOT = r"(won'?t|wouldn'?t|doesn'?t|didn'?t|does not|did not|would not|will not|never|refuse[sd]? to|fail(s|ed)? to|can'?t|couldn'?t|unable to)"
_START = re.compile(
    rf"\b{_NOT} (even )?(launch|start|boot|open|run)\b|\bblack ?screen"
    r"|\b(crash|freez|hang|froze|stuck|error)\w*\b[^.]{0,40}\b(launch|start|startup|boot|opening|loading|intro|splash|menu)\b"
    r"|\b(launch|start|startup|boot|opening)\w*\b[^.]{0,25}\b(crash|freez|hang|froze|stuck)", re.I)
_CRASH = re.compile(r"\bcrash(es|ed|ing)?\b|\bfreez(es|e|ing)\b|\bfroze\b", re.I)
_REMEDY = re.compile(
    r"\bfix(es|ed)?\b|\bsolv(es|ed)\b|\bresolv(es|ed)\b|\bworkaround\b|\bhad to\b|\bneed(s|ed)? to\b|\byou (must|have to)\b"
    r"|\brequire[sd]? (to|the)\b|\bunless\b|\bto (avoid|prevent)\b|\bwithout (the|this|these|it)\b|\bonly (works?|runs?|starts?)\b"
    r"|\bby (adding|setting|using|deleting|removing|disabling|installing|renaming|switching|changing)\b"
    r"|\bafter (adding|setting|deleting|removing|disabling|renaming|switching|changing)\b", re.I)
_CURE = re.compile(r"\bfix(es|ed)\b|\bsolv(es|ed)\b|\bresolv(es|ed)\b|\bto (avoid|prevent|fix)\b", re.I)  # For a mere crash
_DEED = re.compile(
    r"\b(delet|renam|remov|disabl|enabl|set|add|install|edit|chang|replac|cop(y|ied)|switch|turn(ed|ing)? (off|on)|window"
    r"|borderless|vulkan|winetricks|protontricks|config)|\b(dx|directx|d3d) ?(9|1[0-2])\b|\.(ini|exe|dll|cfg|xml|json)\b", re.I)
_USELESS = re.compile(
    r"steam ?(deck|input|overlay|os)|\bdeck\b|gam(e|ing) ?mode\b|overlay|native|linux version|experimental|hotfix|bleeding"
    r"|proton\b|\bge\b|compat|verif(y|ied|ying)|undervolt|cryoutil|swap ?file|flatpak|\bsnap\b|lutris|bottles|heroic|cachy"
    r"|ubuntu|fedora|\barch\b|gnome|kernel|drivers?\b|mesa|gamescope|mangohud|anti-?cheat|\beac\b|re-?install|\bmod(s|ded|ding)?\b"
    r"|vortex|alt?.?tab|\btab(s|bed|bing)?\b|minimi[sz]|\bcloud|custom (maps?|content)|voice chat|\bmint\b|cinnamon|browser|discord|on windows"
    r"|hard reset|as well as windows|performance|smooth|long session|hyprland|\bpackage|wine-mono|never been|restarting (the )?game|in full.?screen mode|by itself|shader|steam'?s? (settings|recording|inbuilt)|in steam\b|steam downloading|ntfs|\b[hs][ds]d\b"
    r"|hard drive|posix|\babove\b|linked|posted|the steps|some (parameters|environment)|adding the (previous|startup)|more launch|following command"
    r"|(second|external|other) (monitor|screen)|\bniri\b|old save|overclock|only (issue|problem) i|fresh install|preview|only used|fixed itself|virtual desktops|epic games store|\bgog\b|\b9\.0?-?4\b|partner|exit(ing)? (the )?(game|session)|steam's process|frame ?gen|\bfsr|dlss|xess|not sure|no idea|don'?t know|unfixable|\bno fix|(can'?t|not) (be )?fix"
    r"|did(n'?t| not) (fix|help|work)|nothing (fix|work|help)|still (crash|freez)|steam game recording|resizable|https?:", re.I)
_VAGUE = re.compile(r"\b(launch|start(up)?|command) (options?|commands?|arguments?|parameters?|flags?)|\bwithout (it|this|these|them)\b|\bone of the\b", re.I)
_NAMES_IT = re.compile(r"(^|[\s\"'`(])-{1,2}[a-z]\w+|\w+=\S|\.(ini|exe|dll|cfg|xml|json)\b", re.I)  # The option, or the file
_BUILD = re.compile(r"\b(?:ge-?proton|proton-?ge|ge)[ -]*((?:9|\d\d)-\d+)\b", re.I)
# A build is only worth going back to if a newer one doesn't do
_NEWER = re.compile(r"\bnewer\b|\bnewest\b|\blatest\b|\blater\b|\bolder\b|downgrad|\b(any )?other (versions?|proton|ge)\b|\bonly (works|runs|version)"
                    r"|incompatible|\bbreaks?\b|\bbroken\b|\bregress|\babove\b", re.I)
_DANGLING = re.compile(r"(after that|if said|but|also|this|that|it|then|so|without (it|this|these|them)|these|those)\b", re.I)
_ONLY = re.compile(r"\bonly\b|\bhad to\b|\bneed(s|ed)?\b|\brequire|\bmust\b|\bbreaks?\b|\bbroken\b|\bincompatible\b", re.I)
_DECK = re.compile(r"vangogh|0405|0932|1435|steam ?deck", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(])|\n+")
_CARD = {"nvidia": re.compile(r"nvidia|geforce|\brtx\b|\bgtx\b|VK_NV_", re.I), "amd": re.compile(r"\bamd\b|radeon|\brx ?\d{3}|radv", re.I)}


@dataclass(frozen=True)
class Fix:
    text: str = ""                 # As written
    option: str | None = None      # Of play/proton_options.py
    build: str | None = None       # A GE-Proton release
    month: str = ""                # Of the newest report ("2026-08")
    players: int = 1


def _texts(responses: dict) -> list[str]:
    notes = responses.get("notes")
    texts = [responses.get("concludingNotes"), *(notes.values() if isinstance(notes, dict) else ())]
    return [re.sub(r"</?\w+>", " ", t) for t in texts if isinstance(t, str) and len(t) >= LENGTH[0]]


def _told(texts: list[str], options: list[str]) -> tuple[int, str]:
    """(2: it didn't start, 1: it crashed; the sentences), or (0, "")."""
    best = 0, ""
    for text in texts:
        sentences = [s.strip() for s in _SENTENCE.split(text) if s.strip()]
        for count in (1, 2, 3):  # The fewest that say it
            for i in range(len(sentences)):
                first = i - 1 if i and _DANGLING.match(sentences[i]) else i
                said = " ".join(sentences[first:i + count])
                weight = 2 if _START.search(said) else 1 if _CRASH.search(said) and _CURE.search(said) else 0
                if (weight > best[0] and _REMEDY.search(said) and _DEED.search(said) and not _USELESS.search(said)
                        and LENGTH[0] <= len(said) <= LENGTH[1] and not said.endswith(":")
                        and (options or not _VAGUE.search(said) or _NAMES_IT.search(said))):
                    best = weight, said
    return best


def of_report(report: dict) -> tuple | None:
    """(score, text, options, build, when), or None: nothing in it."""
    responses, system = report.get("responses") or {}, report.get("systemInfo") or {}
    if responses.get("verdict") != "yes" or responses.get("variant") == "native" \
            or _DECK.search(f"{system.get('gpu')} {system.get('cpu')}"):
        return None
    texts = _texts(responses)
    needed = responses.get("triedOob") == "yes" and responses.get("verdictOob") == "no"  # "It didn't run as it came"
    if not needed and not texts:
        return None
    options = sorted(o for o in proton_options.found_in(str(responses.get("launchOptions") or "")) 
                     if not o.startswith(_NO_FIX))
    if len(options) > MAX_OPTIONS:
        options = []
    weight, text = _told(texts, options)
    build = None
    for said in (s for t in texts for s in _SENTENCE.split(t)):
        named = _BUILD.findall(said)
        if len(set(named)) == 1 and _ONLY.search(said) and _NEWER.search(said) and "only used" not in said and LENGTH[0] <= len(said) <= LENGTH[1] \
                and str(responses.get("customProtonVersion")).startswith(f"GE-Proton{named[0]}"):
            build = f"GE-Proton{named[0]}"
            if not text:
                text = said.strip()
            break
    if not needed and not (options and weight and _VAGUE.search(text)):
        options = []  # (Nothing says the game needs them)
    if not text and not options:
        return None
    return weight + needed + bool(options or build), text, tuple(options), build, report.get("timestamp") or 0


def _alike(one: str, other: str) -> bool:
    a, b = (set(re.findall(r"\w{4,}|\d+", t.lower())) for t in (one, other))
    return bool(a and b) and len(a & b) / min(len(a), len(b)) >= 0.5


def best(found: list[tuple], latest: int) -> list[dict]:
    """A game's, for the file: the same ones put together, the most telling first."""
    found = [f for f in found if f[-1] >= latest - DAYS * 86400]
    groups: dict[tuple, list] = defaultdict(list)
    for fix in found:
        _, text, options, build, _ = fix
        keys = [("option", o) for o in options] + ([("build", build)] if build else [])  # Each on its own: any can be ticked
        if text and not build and not any(_says(fix, o, "option") for o in options) and not (options and _VAGUE.search(text)):
            keys.append(next((k for k in groups if k[0] == "text" and _alike(k[1], text)), ("text", text)))  # Another matter
        for key in keys:
            groups[key].append(fix)
    out = []
    for (kind, what), fixes in groups.items():
        told = max(fixes, key=lambda f: (_says(f, what, kind), f[0], f[-1]))
        text = told[1] if _says(told, what, kind) else ""
        newest = max(f[-1] for f in fixes)
        score = max(f[0] for f in fixes) + min(len(fixes) - 1, 4) / 2 - (latest - newest) / (365 * 86400)
        out.append((score, {"text": text, "option": what if kind == "option" else None,
                            "build": what if kind == "build" else None, "card": _for_card(f"{text} {what}"),
                            "month": time.strftime("%Y-%m", time.gmtime(newest)), "players": len(fixes)}))
    return [fix for _, fix in sorted(out, key=lambda o: -o[0])[:KEPT]]


def _says(fix: tuple, what: str, kind: str) -> bool:
    """Its text is about this option: names it, or "the launch option" when it was the only one and no other is named."""
    _, text, options, _, _ = fix
    if kind != "option":
        return bool(text)
    named = re.search(rf"(?<![\w-])-*{re.escape(what.partition('=')[0].lstrip('-'))}\b", text, re.I)
    return bool(text) and (named is not None or len(options) == 1 and _VAGUE.search(text) is not None and not _NAMES_IT.search(text))


def _for_card(about: str) -> str:
    """The one make of card it names; "": any."""
    makes = [make for make, named in _CARD.items() if named.search(about)]
    return makes[0] if len(makes) == 1 else ""


def shown(entries: list[dict], card: str, newest: str | None, already: set) -> list[Fix]:
    """Those to show on a machine with that make of card. already: the options and builds suggested by many."""
    out, told = [], set()
    for e in entries:
        option, build = e["option"], e["build"]
        if e["card"] not in ("", card) or build and build == newest or {option, build} & already:
            continue
        if option and not (proton_options.known(option) and _fits(option)):
            continue
        text = "" if e["text"] in told else e["text"]  # (One report, two options)
        told.add(text)
        out.append(Fix(text, option, build, e["month"], e["players"]))
    return out[:SHOWN]


def _fits(option: str) -> bool:
    """Not for a processor with more cores than this one."""
    name, _, value = option.partition("=")
    return name != "WINE_CPU_TOPOLOGY" or all(int(core) < (os.cpu_count() or 1) for core in value.partition(":")[2].split(","))
