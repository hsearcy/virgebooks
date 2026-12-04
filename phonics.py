"""Phonics grapheme-to-phoneme chunker for VirgeBooks.

Splits English sentences into words and each word into phonics sound chunks
(e.g. "cat" -> c / a / t, "ship" -> sh / i / p, "cake" -> c / a(+e) / k)
paired with canonical General American IPA expectations and gentle kid-friendly
hints.

Designed around VirgeBooks' early-reader levels (CVC, four-letter blends,
sh/ch/th/wh digraphs, vowel teams, silent-e) plus a rule-based fallback for
arbitrary words.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Dict, List, Optional, Sequence, Tuple


@dataclass
class PhonicsChunk:
    """One visual grapheme chunk inside a word."""

    index: int
    text: str
    # Acceptable canonical IPA realizations for this single chunk (most common first).
    # Each realization is a tuple of IPA phones (length 1 for almost all chunks,
    # length 2 for multi-phone letters like 'x' -> ('k', 's') or 'qu' -> ('k', 'w')).
    ipa_options: List[List[str]]
    cue: str
    hint: str
    spoken_hint: str = ""
    is_silent: bool = False
    # For silent-e, points to the vowel chunk index that this silent letter modifies.
    partner_index: Optional[int] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class WordPlan:
    """Phonics reading plan for a single token in a sentence."""

    index: int
    raw: str
    word: str
    normalized: str
    leading_punct: str
    trailing_punct: str
    chunks: List[PhonicsChunk]
    # Indices into `chunks` that represent spoken sound units (excludes silent-e).
    sound_indices: List[int] = field(default_factory=list)
    # Acceptable whole-word IPA phone sequences (canonical General American IPA).
    whole_word_ipa: List[List[str]] = field(default_factory=list)
    is_sight_word: bool = False
    blend_spoken_hint: str = ""
    reveal_spoken_hint: str = ""

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "raw": self.raw,
            "word": self.word,
            "normalized": self.normalized,
            "leading_punct": self.leading_punct,
            "trailing_punct": self.trailing_punct,
            "chunks": [c.to_dict() for c in self.chunks],
            "sound_indices": list(self.sound_indices),
            "whole_word_ipa": [list(seq) for seq in self.whole_word_ipa],
            "is_sight_word": self.is_sight_word,
            "blend_spoken_hint": self.blend_spoken_hint,
            "reveal_spoken_hint": self.reveal_spoken_hint,
        }


# Kid-friendly sound cues & hints keyed by canonical primary IPA symbol.
PHONEME_HINTS: Dict[str, Tuple[str, str]] = {
    "p": ("p", 'soft puff of air, like "pig"'),
    "b": ("b", 'bouncy sound, like "bug"'),
    "t": ("t", 'quick tap, like "top"'),
    "d": ("d", 'like "dog"'),
    "k": ("k", 'quick click in back, like "cat"'),
    "ɡ": ("g", 'like "goat"'),
    "f": ("fff", 'gentle wind on your lip, like "fish"'),
    "v": ("vvv", 'buzzy lip sound, like "van"'),
    "θ": ("thhh", 'tongue softly between teeth, like "bath"'),
    "ð": ("th", 'buzzy tongue sound, like "this"'),
    "s": ("sss", 'snake sound, like "sun"'),
    "z": ("zzz", 'busy bee sound, like "zip"'),
    "ʃ": ("shhh", 'quiet sound, like "ship"'),
    "ʒ": ("zh", 'soft buzz, like "measure"'),
    "h": ("hhh", 'warm breath, like "hat"'),
    "tʃ": ("ch", 'train sound, like "chip"'),
    "dʒ": ("j", 'like "jam"'),
    "m": ("mmm", 'yummy sound, like "mat"'),
    "n": ("nnn", 'nose sound, like "net"'),
    "ŋ": ("ng", 'ringing sound, like "ring"'),
    "l": ("lll", 'tongue up, like "log"'),
    "ɹ": ("rrr", 'like "red"'),
    "w": ("www", 'round lips, like "web"'),
    "j": ("y", 'like "yes"'),
    "æ": ("a", 'short a, like "apple"'),
    "ɛ": ("e", 'short e, like "egg"'),
    "ɪ": ("i", 'short i, like "igloo"'),
    "ɑ": ("o", 'short o, like "octopus"'),
    "ɔ": ("aw", 'open o, like "dog"'),
    "ʌ": ("u", 'short u, like "up"'),
    "ʊ": ("oo", 'short oo, like "book"'),
    "ə": ("uh", 'soft "uh" sound'),
    "eɪ": ("ay", 'long a — says its name, like "cake"'),
    "i": ("ee", 'long e — says its name, like "feet"'),
    "aɪ": ("eye", 'long i — says its name, like "bike"'),
    "oʊ": ("oh", 'long o — says its name, like "boat"'),
    "u": ("ooo", 'long u / oo, like "mule" or "moon"'),
    "ju": ("yoo", 'long u — says its name, like "cute"'),
    "aʊ": ("ow", 'like "cow"'),
    "ɔɪ": ("oy", 'like "boy"'),
    "ɝ": ("er", 'like "her"'),
}


# Spoken-friendly phonics examples: (primary_example, backup_example, spoken_template).
# Uses ElevenLabs v4 native inline /IPA/ notation so the voice demonstrates the
# actual phoneme sound (e.g. /æː/ for apple, /ɪ/ for igloo, /ʃ/ for shoe) rather
# than saying misleading letter names. Backup example is chosen whenever the
# primary example matches the target word so a hint never spoils the word!
SPOKEN_PHONEME_EXAMPLES: Dict[str, Tuple[str, str, str]] = {
    "p": ("pig", "pop", "Try the sound, /p/, like at the start of... {ex}!"),
    "b": ("bug", "ball", "Try the sound, /b/, like at the start of... {ex}!"),
    "t": ("top", "tiger", "Try the sound, /t/, like at the start of... {ex}!"),
    "d": ("dog", "duck", "Try the sound, /d/, like at the start of... {ex}!"),
    "k": ("cat", "cup", "Try the sound, /k/, like at the start of... {ex}!"),
    "ɡ": ("goat", "gift", "Try the sound, /ɡ/, like at the start of... {ex}!"),
    "f": ("fish", "fan", "Try the sound, /f/, like at the start of... {ex}!"),
    "v": ("van", "vest", "Try the sound, /v/, like at the start of... {ex}!"),
    "θ": ("thumb", "bath", "Try the soft /θ/ sound, tongue between your teeth, like in... {ex}!"),
    "ð": ("this", "that", "Try the buzzy /ð/ sound, like at the start of... {ex}!"),
    "s": ("sun", "sock", "Try the snake sound, /s/, like at the start of... {ex}!"),
    "z": ("zip", "zoo", "Try the busy bee sound, /z/, like at the start of... {ex}!"),
    "ʃ": ("shoe", "ship", "Make the quiet sound, /ʃ/, like at the start of... {ex}!"),
    "ʒ": ("measure", "treasure", "Try the soft sound, /ʒ/, like in... {ex}!"),
    "h": ("hat", "hop", "Try a warm breath sound, /h/, like at the start of... {ex}!"),
    "tʃ": ("cheese", "chip", "Make the train sound, /tʃ/, like at the start of... {ex}!"),
    "dʒ": ("jam", "jump", "Try the sound, /dʒ/, like at the start of... {ex}!"),
    "m": ("mat", "moon", "Try the yummy sound, /mː/, like at the start of... {ex}!"),
    "n": ("net", "nest", "Try the nose sound, /nː/, like at the start of... {ex}!"),
    "ŋ": ("ring", "song", "Try the ringing sound, /ŋ/, like at the end of... {ex}!"),
    "l": ("log", "lamp", "Try the sound, /l/, like at the start of... {ex}!"),
    "ɹ": ("red", "rain", "Try the sound, /ɹ/, like at the start of... {ex}!"),
    "w": ("web", "wind", "Try the sound, /w/, like at the start of... {ex}!"),
    "j": ("yes", "yellow", "Try the sound, /j/, like at the start of... {ex}!"),
    "æ": ("apple", "ant", "Try the sound, /æː/, like at the start of... {ex}!"),
    "ɛ": ("egg", "elephant", "Try the sound, /ɛ/, like at the start of... {ex}!"),
    "ɪ": ("igloo", "itch", "Try the sound, /ɪ/, like at the start of... {ex}!"),
    "ɑ": ("octopus", "otter", "Try the sound, /ɑː/, like at the start of... {ex}!"),
    "ɔ": ("dog", "paw", "Try the sound, /ɔː/, like in... {ex}!"),
    "ʌ": ("umbrella", "up", "Try the sound, /ʌ/, like at the start of... {ex}!"),
    "ʊ": ("book", "foot", "Try the sound, /ʊ/, like in... {ex}!"),
    "ə": ("about", "banana", "Try a soft sound, /ə/!"),
    "eɪ": ("rain", "cake", "This vowel says its name, /eɪ/, like in... {ex}!"),
    "i": ("tree", "feet", "This vowel says its name, /iː/, like in... {ex}!"),
    "aɪ": ("kite", "bike", "This vowel says its name, /aɪ/, like in... {ex}!"),
    "oʊ": ("goat", "boat", "This vowel says its name, /oʊ/, like in... {ex}!"),
    "u": ("moon", "spoon", "Try the sound, /uː/, like in... {ex}!"),
    "ju": ("mule", "unicorn", "This vowel says its name, /juː/, like in... {ex}!"),
    "aʊ": ("cow", "owl", "Try the sound, /aʊ/, like in... {ex}!"),
    "ɔɪ": ("boy", "toy", "Try the sound, /ɔɪ/, like in... {ex}!"),
    "ɝ": ("bird", "fern", "Try the sound, /ɝ/, like in... {ex}!"),
}


def _spoken_hint_for(
    ipa_options: Sequence[Sequence[str]],
    grapheme: str,
    target_word_lower: str,
    has_magic_e: bool = False,
) -> str:
    if not ipa_options:
        return ""
    primary = ipa_options[0]
    key = primary[0] if len(primary) == 1 else "".join(primary)

    if primary == ["k", "s"]:
        ex = "box" if target_word_lower == "fox" else "fox"
        return f"This letter makes two quick sounds together, like at the end of... {ex}!"
    if primary == ["k", "w"]:
        ex = "quack" if target_word_lower == "queen" else "queen"
        return f"These two letters together sound like the start of... {ex}!"
    if primary == ["ɑ", "ɹ"]:
        ex = "car" if target_word_lower == "star" else "star"
        return f"Make the pirate sound, like in... {ex}!"
    if primary == ["ɔ", "ɹ"]:
        ex = "corn" if target_word_lower == "fork" else "fork"
        return f"These letters together sound like in... {ex}!"

    entry = SPOKEN_PHONEME_EXAMPLES.get(key)
    if not entry:
        return "Take your time and sound out this part!"

    ex1, ex2, tmpl = entry
    ex = ex2 if target_word_lower == ex1 else ex1
    body = tmpl.format(ex=ex)

    if has_magic_e:
        return f"See the magic e at the end? {body}"
    if len(grapheme) >= 2 and grapheme.lower() in (
        "sh", "ch", "th", "wh", "ck", "ng", "ai", "ay", "ee", "ea", "oa", "oo", "ph"
    ):
        return f"These two letters work together! {body}"
    return body


def _hint_for(ipa_options: Sequence[Sequence[str]], grapheme: str) -> Tuple[str, str]:
    if not ipa_options:
        return ("", f'silent "{grapheme}"')
    primary = ipa_options[0]
    if len(primary) == 1 and primary[0] in PHONEME_HINTS:
        return PHONEME_HINTS[primary[0]]
    key = "".join(primary)
    if key in PHONEME_HINTS:
        return PHONEME_HINTS[key]
    if primary == ["k", "s"]:
        return ("ks", 'two quick sounds together, like "fox"')
    if primary == ["k", "w"]:
        return ("kw", 'like "queen"')
    if primary == ["ɑ", "ɹ"]:
        return ("ar", 'pirate sound, like "star"')
    if primary == ["ɔ", "ɹ"]:
        return ("or", 'like "fork"')
    if primary == ["j", "u"]:
        return ("yoo", 'long u, like "cute"')
    return (grapheme.lower(), f'sound out "{grapheme}"')


# Special / sight / irregular words common in VirgeBooks stories and levels.
# Format: word -> (is_sight_word, [(grapheme, ipa_options, is_silent, partner_idx), ...])
CURATED_WORDS: Dict[str, Tuple[bool, List[Tuple[str, List[List[str]], bool, Optional[int]]]]] = {
    "a": (True, [("a", [["ə"], ["eɪ"], ["æ"]], False, None)]),
    "the": (True, [("th", [["ð"], ["θ"]], False, None), ("e", [["ə"], ["i"], ["ʌ"], ["ɪ"], ["ɑ"]], False, None)]),
    "is": (True, [("i", [["ɪ"]], False, None), ("s", [["z"], ["s"]], False, None)]),
    "has": (False, [("h", [["h"]], False, None), ("a", [["æ"]], False, None), ("s", [["z"], ["s"]], False, None)]),
    "his": (True, [("h", [["h"]], False, None), ("i", [["ɪ"]], False, None), ("s", [["z"], ["s"]], False, None)]),
    "as": (True, [("a", [["æ"], ["ə"]], False, None), ("s", [["z"], ["s"]], False, None)]),
    "to": (True, [("t", [["t"]], False, None), ("o", [["u"], ["ə"], ["ʊ"]], False, None)]),
    "do": (True, [("d", [["d"]], False, None), ("o", [["u"], ["ə"]], False, None)]),
    "of": (True, [("o", [["ʌ"], ["ə"], ["ɑ"]], False, None), ("f", [["v"], ["f"]], False, None)]),
    "was": (True, [("w", [["w"]], False, None), ("a", [["ʌ"], ["ɑ"], ["ə"]], False, None), ("s", [["z"], ["s"]], False, None)]),
    "are": (True, [("ar", [["ɑ", "ɹ"]], False, None), ("e", [], True, 0)]),
    "you": (True, [("y", [["j"]], False, None), ("ou", [["u"]], False, None)]),
    "we": (True, [("w", [["w"]], False, None), ("e", [["i"]], False, None)]),
    "he": (True, [("h", [["h"]], False, None), ("e", [["i"]], False, None)]),
    "she": (True, [("sh", [["ʃ"]], False, None), ("e", [["i"]], False, None)]),
    "me": (True, [("m", [["m"]], False, None), ("e", [["i"]], False, None)]),
    "be": (True, [("b", [["b"]], False, None), ("e", [["i"]], False, None)]),
    "go": (True, [("g", [["ɡ"]], False, None), ("o", [["oʊ"]], False, None)]),
    "no": (True, [("n", [["n"]], False, None), ("o", [["oʊ"]], False, None)]),
    "so": (True, [("s", [["s"]], False, None), ("o", [["oʊ"]], False, None)]),
    "my": (True, [("m", [["m"]], False, None), ("y", [["aɪ"]], False, None)]),
    "by": (True, [("b", [["b"]], False, None), ("y", [["aɪ"]], False, None)]),
    "fly": (False, [("f", [["f"]], False, None), ("l", [["l"]], False, None), ("y", [["aɪ"]], False, None)]),
    "put": (True, [("p", [["p"]], False, None), ("u", [["ʊ"], ["ʌ"]], False, None), ("t", [["t"]], False, None)]),
    "saw": (False, [("s", [["s"]], False, None), ("aw", [["ɔ"], ["ɑ"]], False, None)]),
    "her": (False, [("h", [["h"]], False, None), ("er", [["ɝ"], ["ə", "ɹ"]], False, None)]),
    "tiny": (False, [("t", [["t"]], False, None), ("i", [["aɪ"]], False, None), ("n", [["n"]], False, None), ("y", [["i"]], False, None)]),
    "this": (False, [("th", [["ð"], ["θ"]], False, None), ("i", [["ɪ"]], False, None), ("s", [["s"]], False, None)]),
    "that": (False, [("th", [["ð"], ["θ"]], False, None), ("a", [["æ"]], False, None), ("t", [["t"]], False, None)]),
    "then": (False, [("th", [["ð"], ["θ"]], False, None), ("e", [["ɛ"]], False, None), ("n", [["n"]], False, None)]),
    "them": (False, [("th", [["ð"], ["θ"]], False, None), ("e", [["ɛ"]], False, None), ("m", [["m"]], False, None)]),
    "with": (False, [("w", [["w"]], False, None), ("i", [["ɪ"]], False, None), ("th", [["θ"], ["ð"]], False, None)]),
    "have": (True, [("h", [["h"]], False, None), ("a", [["æ"]], False, None), ("v", [["v"]], False, None), ("e", [], True, None)]),
    "give": (True, [("g", [["ɡ"]], False, None), ("i", [["ɪ"]], False, None), ("v", [["v"]], False, None), ("e", [], True, None)]),
    "live": (True, [("l", [["l"]], False, None), ("i", [["ɪ"], ["aɪ"]], False, None), ("v", [["v"]], False, None), ("e", [], True, None)]),
    "love": (True, [("l", [["l"]], False, None), ("o", [["ʌ"]], False, None), ("v", [["v"]], False, None), ("e", [], True, None)]),
    "come": (True, [("c", [["k"]], False, None), ("o", [["ʌ"]], False, None), ("m", [["m"]], False, None), ("e", [], True, None)]),
    "some": (True, [("s", [["s"]], False, None), ("o", [["ʌ"]], False, None), ("m", [["m"]], False, None), ("e", [], True, None)]),
    "one": (True, [("one", [["w", "ʌ", "n"]], False, None)]),
    "two": (True, [("t", [["t"]], False, None), ("wo", [["u"]], False, None)]),
    "said": (True, [("s", [["s"]], False, None), ("ai", [["ɛ"]], False, None), ("d", [["d"]], False, None)]),
    "what": (True, [("wh", [["w"]], False, None), ("a", [["ʌ"], ["ɑ"]], False, None), ("t", [["t"]], False, None)]),
    "who": (True, [("wh", [["h"]], False, None), ("o", [["u"]], False, None)]),
    "where": (True, [("wh", [["w"]], False, None), ("ere", [["ɛ", "ɹ"]], False, None)]),
    "there": (True, [("th", [["ð"]], False, None), ("ere", [["ɛ", "ɹ"]], False, None)]),
    "cute": (False, [("c", [["k"]], False, None), ("u", [["j", "u"], ["u"]], False, None), ("t", [["t"]], False, None), ("e", [], True, 1)]),
    "mule": (False, [("m", [["m"]], False, None), ("u", [["j", "u"], ["u"]], False, None), ("l", [["l"]], False, None), ("e", [], True, 1)]),
    "tube": (False, [("t", [["t"]], False, None), ("u", [["u"], ["j", "u"]], False, None), ("b", [["b"]], False, None), ("e", [], True, 1)]),
    "read": (False, [("r", [["ɹ"]], False, None), ("ea", [["i"], ["ɛ"]], False, None), ("d", [["d"]], False, None)]),
    "eat": (False, [("ea", [["i"]], False, None), ("t", [["t"]], False, None)]),
    "eats": (False, [("ea", [["i"]], False, None), ("t", [["t"]], False, None), ("s", [["s"]], False, None)]),
    "wind": (False, [("w", [["w"]], False, None), ("i", [["ɪ"], ["aɪ"]], False, None), ("n", [["n"]], False, None), ("d", [["d"]], False, None)]),
    "five": (False, [("f", [["f"]], False, None), ("i", [["aɪ"]], False, None), ("v", [["v"]], False, None), ("e", [], True, 1)]),
    "three": (False, [("th", [["θ"]], False, None), ("r", [["ɹ"]], False, None), ("ee", [["i"]], False, None)]),
    "teeth": (False, [("t", [["t"]], False, None), ("ee", [["i"]], False, None), ("th", [["θ"]], False, None)]),
    "sheep": (False, [("sh", [["ʃ"]], False, None), ("ee", [["i"]], False, None), ("p", [["p"]], False, None)]),
    "white": (False, [("wh", [["w"]], False, None), ("i", [["aɪ"]], False, None), ("t", [["t"]], False, None), ("e", [], True, 1)]),
    "whale": (False, [("wh", [["w"]], False, None), ("a", [["eɪ"]], False, None), ("l", [["l"]], False, None), ("e", [], True, 1)]),
    "shake": (False, [("sh", [["ʃ"]], False, None), ("a", [["eɪ"]], False, None), ("k", [["k"]], False, None), ("e", [], True, 1)]),
    "shine": (False, [("sh", [["ʃ"]], False, None), ("i", [["aɪ"]], False, None), ("n", [["n"]], False, None), ("e", [], True, 1)]),
    "shade": (False, [("sh", [["ʃ"]], False, None), ("a", [["eɪ"]], False, None), ("d", [["d"]], False, None), ("e", [], True, 1)]),
    "chase": (False, [("ch", [["tʃ"]], False, None), ("a", [["eɪ"]], False, None), ("s", [["s"]], False, None), ("e", [], True, 1)]),
    "nose": (False, [("n", [["n"]], False, None), ("o", [["oʊ"]], False, None), ("s", [["z"], ["s"]], False, None), ("e", [], True, 1)]),
    "dragon": (False, [
        ("d", [["d"]], False, None),
        ("r", [["ɹ"]], False, None),
        ("a", [["æ"]], False, None),
        ("g", [["ɡ"]], False, None),
        ("o", [["ə"], ["ɪ"]], False, None),
        ("n", [["n"]], False, None),
    ]),
    "tiger": (False, [
        ("t", [["t"]], False, None),
        ("i", [["aɪ"]], False, None),
        ("g", [["ɡ"]], False, None),
        ("er", [["ɝ"], ["ə", "ɹ"]], False, None),
    ]),
}

# Multi-letter graphemes checked greedily from longest to shortest.
MULTI_GRAPHEMES: List[Tuple[str, List[List[str]]]] = [
    ("igh", [["aɪ"]]),
    ("tch", [["tʃ"]]),
    ("dge", [["dʒ"]]),
    ("sh", [["ʃ"]]),
    ("ch", [["tʃ"]]),
    ("th", [["θ"], ["ð"]]),
    ("wh", [["w"]]),
    ("ph", [["f"]]),
    ("ck", [["k"]]),
    ("ng", [["ŋ"]]),
    ("qu", [["k", "w"]]),
    ("kn", [["n"]]),
    ("wr", [["ɹ"]]),
    ("ai", [["eɪ"]]),
    ("ay", [["eɪ"]]),
    ("ee", [["i"]]),
    ("ea", [["i"], ["ɛ"]]),
    ("oa", [["oʊ"]]),
    ("oo", [["u"], ["ʊ"]]),
    ("ou", [["aʊ"], ["u"]]),
    ("ow", [["oʊ"], ["aʊ"]]),
    ("oi", [["ɔɪ"]]),
    ("oy", [["ɔɪ"]]),
    ("au", [["ɔ"], ["ɑ"]]),
    ("aw", [["ɔ"], ["ɑ"]]),
    ("ie", [["i"], ["aɪ"]]),
    ("ar", [["ɑ", "ɹ"]]),
    ("or", [["ɔ", "ɹ"]]),
    ("er", [["ɝ"], ["ə", "ɹ"]]),
    ("ir", [["ɝ"], ["ə", "ɹ"]]),
    ("ur", [["ɝ"], ["ə", "ɹ"]]),
    # Double consonants make a single sound.
    ("ll", [["l"]]),
    ("ss", [["s"]]),
    ("ff", [["f"]]),
    ("zz", [["z"]]),
    ("tt", [["t"]]),
    ("dd", [["d"]]),
    ("bb", [["b"]]),
    ("gg", [["ɡ"]]),
    ("mm", [["m"]]),
    ("nn", [["n"]]),
    ("pp", [["p"]]),
    ("rr", [["ɹ"]]),
]

SHORT_VOWELS: Dict[str, List[List[str]]] = {
    "a": [["æ"]],
    "e": [["ɛ"]],
    "i": [["ɪ"]],
    "o": [["ɑ"], ["ɔ"]],
    "u": [["ʌ"]],
}

LONG_VOWELS: Dict[str, List[List[str]]] = {
    "a": [["eɪ"]],
    "e": [["i"]],
    "i": [["aɪ"]],
    "o": [["oʊ"]],
    "u": [["u"], ["j", "u"]],
}

SINGLE_CONSONANTS: Dict[str, List[List[str]]] = {
    "b": [["b"]],
    "c": [["k"]],
    "d": [["d"]],
    "f": [["f"]],
    "g": [["ɡ"]],
    "h": [["h"]],
    "j": [["dʒ"]],
    "k": [["k"]],
    "l": [["l"]],
    "m": [["m"]],
    "n": [["n"]],
    "p": [["p"]],
    "q": [["k"]],
    "r": [["ɹ"]],
    "s": [["s"]],
    "t": [["t"]],
    "v": [["v"]],
    "w": [["w"]],
    "x": [["k", "s"]],
    "y": [["j"]],
    "z": [["z"]],
}

_SILENT_E_EXCEPTIONS = {
    "are", "have", "give", "live", "love", "come", "some", "done", "gone",
    "none", "one", "were", "there", "where", "move", "lose", "the", "be",
    "he", "me", "we", "she",
}

_VOWELS = set("aeiou")


def _preserve_case(template: str, start: int, length: int) -> str:
    return template[start : start + length]


def _has_silent_e(lower: str) -> bool:
    """Detect regular magic-e pattern like cake, bike, rope, smile, stone, takes."""
    if lower in _SILENT_E_EXCEPTIONS or len(lower) < 3:
        return False
    # Check ...VCe (e.g. cake, smile, stone, plane)
    if lower.endswith("e") and len(lower) >= 3:
        vowel_pos = len(lower) - 3
        cons_pos = len(lower) - 2
        if (
            lower[vowel_pos] in _VOWELS
            and lower[cons_pos] not in _VOWELS
            and lower[cons_pos] not in ("w", "y")
            # Avoid vowel team before consonant + e like "house", "goose", "cheese"
            and (vowel_pos == 0 or lower[vowel_pos - 1] not in _VOWELS)
        ):
            return True
    return False


def _decompose_regular(word: str) -> List[Tuple[str, List[List[str]], bool, Optional[int]]]:
    """Rule-based phonics decomposition into (grapheme, ipa_options, is_silent, partner_idx)."""
    lower = word.lower()
    silent_e = _has_silent_e(lower)
    silent_e_vowel_pos = len(lower) - 3 if silent_e else -1
    silent_e_pos = len(lower) - 1 if silent_e else -1

    raw_chunks: List[Tuple[str, List[List[str]], bool, Optional[int]]] = []
    vowel_chunk_idx: Optional[int] = None
    i = 0
    n = len(lower)

    while i < n:
        if silent_e and i == silent_e_pos:
            raw_chunks.append((_preserve_case(word, i, 1), [], True, vowel_chunk_idx))
            i += 1
            continue

        if silent_e and i == silent_e_vowel_pos:
            vowel_chunk_idx = len(raw_chunks)
            raw_chunks.append(
                (_preserve_case(word, i, 1), LONG_VOWELS[lower[i]], False, None)
            )
            i += 1
            continue

        # Try multi-letter graphemes, except do not consume the magic-e vowel
        # or trailing silent e as part of another grapheme.
        matched = False
        for grapheme, ipa_opts in MULTI_GRAPHEMES:
            end = i + len(grapheme)
            if lower.startswith(grapheme, i):
                if silent_e and (
                    (i <= silent_e_vowel_pos < end) or (i <= silent_e_pos < end)
                ):
                    continue
                raw_chunks.append((_preserve_case(word, i, len(grapheme)), ipa_opts, False, None))
                i = end
                matched = True
                break
        if matched:
            continue

        ch = lower[i]
        # Soft c / g before e, i, y
        if ch == "c" and i + 1 < n and lower[i + 1] in ("e", "i", "y"):
            ipa_opts = [["s"]]
        elif ch == "g" and i + 1 < n and lower[i + 1] in ("e", "i", "y") and i > 0:
            ipa_opts = [["dʒ"], ["ɡ"]]
        elif ch == "y" and i > 0:
            # Word-final y: 'by/sky' -> aɪ in 1-syllable, 'tiny/happy' -> i
            has_earlier_vowel = any(c in _VOWELS for c in lower[:i])
            ipa_opts = [["i"], ["aɪ"]] if has_earlier_vowel else [["aɪ"]]
        elif ch in SHORT_VOWELS:
            ipa_opts = SHORT_VOWELS[ch]
        elif ch in SINGLE_CONSONANTS:
            ipa_opts = SINGLE_CONSONANTS[ch]
        else:
            ipa_opts = []

        raw_chunks.append((_preserve_case(word, i, 1), ipa_opts, False, None))
        i += 1

    return raw_chunks


def _expand_whole_word_ipa(chunks: Sequence[PhonicsChunk], max_variants: int = 8) -> List[List[str]]:
    """Build acceptable whole-word IPA phone sequences from chunk alternatives."""
    sequences: List[List[str]] = [[]]
    for chunk in chunks:
        if chunk.is_silent or not chunk.ipa_options:
            continue
        next_seqs: List[List[str]] = []
        for seq in sequences:
            for opt in chunk.ipa_options:
                next_seqs.append(seq + list(opt))
                if len(next_seqs) >= max_variants:
                    break
            if len(next_seqs) >= max_variants:
                break
        sequences = next_seqs
    return [seq for seq in sequences if seq]


def plan_word(token: str, index: int = 0) -> WordPlan:
    """Build a Phonics WordPlan for a single whitespace-separated token."""
    m = re.match(r"^([^A-Za-z]*)([A-Za-z]+(?:['’][A-Za-z]+)?)([^A-Za-z]*)$", token)
    if not m:
        return WordPlan(
            index=index,
            raw=token,
            word=token,
            normalized=re.sub(r"[^a-z]", "", token.lower()),
            leading_punct="",
            trailing_punct="",
            chunks=[],
            sound_indices=[],
            whole_word_ipa=[],
            is_sight_word=False,
        )

    leading, word, trailing = m.group(1), m.group(2), m.group(3)
    lower = word.lower()

    is_sight = False
    if lower in CURATED_WORDS:
        is_sight, spec = CURATED_WORDS[lower]
        raw_chunks: List[Tuple[str, List[List[str]], bool, Optional[int]]] = []
        pos = 0
        for grapheme, ipa_opts, is_silent, partner_idx in spec:
            raw_chunks.append(
                (_preserve_case(word, pos, len(grapheme)), ipa_opts, is_silent, partner_idx)
            )
            pos += len(grapheme)
    else:
        raw_chunks = _decompose_regular(word)

    # Track which vowel chunk indices have a magic silent-e partner.
    magic_e_vowels = {
        partner_idx
        for _, _, is_silent, partner_idx in raw_chunks
        if is_silent and partner_idx is not None
    }

    chunks: List[PhonicsChunk] = []
    sound_indices: List[int] = []
    for idx, (text, ipa_opts, is_silent, partner_idx) in enumerate(raw_chunks):
        cue, hint = _hint_for(ipa_opts, text)
        spoken = _spoken_hint_for(
            ipa_opts, text, lower, has_magic_e=(idx in magic_e_vowels)
        )
        if is_silent and partner_idx is not None:
            cue = ""
            hint = f'magic "{text}" helps the vowel say its name'
            spoken = "The magic e at the end is quiet, and helps the vowel say its name!"
        chunk = PhonicsChunk(
            index=idx,
            text=text,
            ipa_options=[list(opt) for opt in ipa_opts],
            cue=cue,
            hint=hint,
            spoken_hint=spoken,
            is_silent=is_silent,
            partner_index=partner_idx,
        )
        chunks.append(chunk)
        if not is_silent and ipa_opts:
            sound_indices.append(idx)

    blend_spoken = "You got every sound! Now put them together and say the whole word!"
    reveal_spoken = f"This word is {word}. Try saying {word}!"

    return WordPlan(
        index=index,
        raw=token,
        word=word,
        normalized=lower,
        leading_punct=leading,
        trailing_punct=trailing,
        chunks=chunks,
        sound_indices=sound_indices,
        whole_word_ipa=_expand_whole_word_ipa(chunks),
        is_sight_word=is_sight,
        blend_spoken_hint=blend_spoken,
        reveal_spoken_hint=reveal_spoken,
    )


def plan_sentence(sentence: str) -> List[WordPlan]:
    """Build phonics plans for every word in a sentence."""
    tokens = [tok for tok in (sentence or "").strip().split() if tok]
    return [plan_word(tok, index=i) for i, tok in enumerate(tokens)]
