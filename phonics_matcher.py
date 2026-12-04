"""Forgiving, phonics-aware matcher for VirgeBooks reading companion.

Supports both:
  1. Whole-word reading ("cat", "ship", "cake") -> lights the whole word at once.
  2. Sounding out chunk by chunk with pauses ("c" ... "a" ... "t"; "sh" ... "i" ... "p")
     -> lights each recognized sound chunk left-to-right as the child goes.

Design principles for young readers:
  - Preserve progress across pauses and self-corrections.
  - Handle phonics epenthesis ("kuh", "puh", "tuh", "shuh") naturally.
  - Handle common child articulation variations (e.g. r/w gliding, th/f fronting,
    final unreleased stops, cot-caught vowel overlap) and pasketti-phonetic's
    ~33% PER using weighted phonetic similarity + optional CTC acoustic support.
  - NEVER mark the child "wrong" — unrecognized or ambiguous audio stays neutral
    and offers gentle hints instead.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import phonics


# ---------------------------------------------------------------------------
# IPA normalization tailored to drivendata/pasketti-phonetic's 55-token vocab
# as well as general IPA input.
# ---------------------------------------------------------------------------

_STRIP_CHARS = set("ː̃ˈˌʰ̪̥̬̩̚ˑʼ")

_DIPHTHONG_PATTERNS = [
    ("e͡ɪ", "eɪ"),
    ("eɪ", "eɪ"),
    ("ei", "eɪ"),
    ("ɑ͡ɪ", "aɪ"),
    ("a͡ɪ", "aɪ"),
    ("ɐ͡ɪ", "aɪ"),
    ("æ͡ɪ", "aɪ"),
    ("ɑɪ", "aɪ"),
    ("aɪ", "aɪ"),
    ("ɐɪ", "aɪ"),
    ("ɑi", "aɪ"),
    ("ai", "aɪ"),
    ("o͡ʊ", "oʊ"),
    ("oʊ", "oʊ"),
    ("ou", "oʊ"),
    ("ɑ͡ʊ", "aʊ"),
    ("a͡ʊ", "aʊ"),
    ("ɐ͡ʊ", "aʊ"),
    ("æ͡ʊ", "aʊ"),
    ("ɑʊ", "aʊ"),
    ("aʊ", "aʊ"),
    ("ɐʊ", "aʊ"),
    ("ɔ͡ɪ", "ɔɪ"),
    ("ɔɪ", "ɔɪ"),
    ("ɔi", "ɔɪ"),
    ("t͡ʃ", "tʃ"),
    ("tʃ", "tʃ"),
    ("d͡ʒ", "dʒ"),
    ("dʒ", "dʒ"),
]

_SINGLE_CHAR_MAP: Dict[str, str] = {
    "ɡ": "g",
    "ɫ": "l",
    "r": "ɹ",
    "ɚ": "ɝ",
    "ɐ": "ʌ",
    "ʧ": "tʃ",
    "ʤ": "dʒ",
    "ɟ": "g",
    "c": "k",
    "ʁ": "ɹ",
    "ʝ": "j",
    "a": "æ",
}

VOWELS: Set[str] = {
    "æ", "ɛ", "ɪ", "ɑ", "ɔ", "ʌ", "ʊ", "ə", "i", "u", "e", "o",
    "eɪ", "aɪ", "oʊ", "aʊ", "ɔɪ", "ɝ",
}

FILLER_PHONES: Set[str] = {"ə", "ʌ", "h", "ʔ"}

UNVOICED_STOPS: Set[str] = {"p", "t", "k"}
STOPS: Set[str] = {"p", "b", "t", "d", "k", "g", "ʔ"}


def normalize_phone(phone: str) -> str:
    """Normalize a single IPA phone symbol to internal canonical form."""
    cleaned = "".join(ch for ch in (phone or "") if ch not in _STRIP_CHARS and ch != "͡")
    if not cleaned:
        return ""
    for src, dst in _DIPHTHONG_PATTERNS:
        if cleaned == src.replace("͡", ""):
            return dst
    if len(cleaned) == 1 and cleaned in _SINGLE_CHAR_MAP:
        return _SINGLE_CHAR_MAP[cleaned]
    return cleaned


def tokenize_ipa(ipa: str) -> List[List[str]]:
    """Parse an IPA string into word-grouped lists of normalized phones.

    Example:
        "k æ t" -> [["k", "æ", "t"]]
        "k | æ | t" -> [["k"], ["æ"], ["t"]]
        "k e͡ɪ k" -> [["k", "eɪ", "k"]]
    """
    if not ipa:
        return []
    text = ipa.strip().replace("|", " ")
    # Split into whitespace-separated word groups first.
    word_groups: List[List[str]] = []
    for raw_group in re.split(r"\s+", text):
        if not raw_group:
            continue
        cleaned = "".join(ch for ch in raw_group if ch not in _STRIP_CHARS)
        phones: List[str] = []
        i = 0
        n = len(cleaned)
        while i < n:
            matched = False
            for pat, repl in _DIPHTHONG_PATTERNS:
                if cleaned.startswith(pat, i):
                    phones.append(repl)
                    i += len(pat)
                    matched = True
                    break
            if matched:
                continue
            ch = cleaned[i]
            if ch == "͡":
                i += 1
                continue
            mapped = _SINGLE_CHAR_MAP.get(ch, ch)
            if mapped:
                phones.append(mapped)
            i += 1
        if phones:
            word_groups.append(phones)
    return word_groups


def flatten_ipa(ipa: str) -> List[str]:
    """Parse an IPA string into a single flat sequence of normalized phones."""
    out: List[str] = []
    for grp in tokenize_ipa(ipa):
        out.extend(grp)
    return out


# ---------------------------------------------------------------------------
# Phonetic similarity table (symmetric pairs -> similarity in [0, 1]).
# Tuned for child speech + pasketti-phonetic acoustic confusions.
# ---------------------------------------------------------------------------

_SIM_PAIRS: List[Tuple[str, str, float]] = [
    # Voicing pairs (very common in CTC / isolated child consonants)
    ("p", "b", 0.72),
    ("t", "d", 0.72),
    ("k", "g", 0.72),
    ("f", "v", 0.75),
    ("s", "z", 0.78),
    ("ʃ", "ʒ", 0.78),
    ("tʃ", "dʒ", 0.75),
    ("θ", "ð", 0.90),
    # Child speech & allophonic variations
    ("t", "ʔ", 0.78),  # Glottalized final /t/
    ("t", "ɾ", 0.88),  # Alveolar flap
    ("d", "ɾ", 0.85),
    ("θ", "f", 0.72),  # Th-fronting ("baf" for "bath")
    ("θ", "s", 0.65),
    ("ð", "d", 0.70),  # Stopping ("dat" for "that")
    ("ð", "v", 0.68),
    ("ð", "z", 0.60),
    ("ɹ", "w", 0.70),  # Liquid gliding ("wed" for "red", "fwog" for "frog")
    ("l", "w", 0.62),  # L-vocalization
    ("ɹ", "ɝ", 0.78),
    ("ʃ", "tʃ", 0.68),
    ("ʃ", "s", 0.64),
    ("ʃ", "ç", 0.78),
    ("k", "x", 0.72),
    ("k", "χ", 0.70),
    ("h", "x", 0.68),
    ("h", "ç", 0.68),
    ("l", "ɬ", 0.75),
    ("n", "ŋ", 0.72),
    ("n", "m", 0.60),
    ("m", "ŋ", 0.55),
    # Vowel neighborhood (child formant variability + US dialect mergers)
    ("ɑ", "ɔ", 0.90),  # Cot-caught merger
    ("ɑ", "ʌ", 0.80),
    ("ɔ", "ʌ", 0.78),
    ("ʌ", "ə", 0.90),
    ("ə", "ɪ", 0.72),
    ("ə", "ɛ", 0.68),
    ("ə", "ɑ", 0.72),
    ("æ", "ɛ", 0.76),  # Front vowel raising/lowering
    ("æ", "ɑ", 0.65),
    ("ɛ", "ɪ", 0.70),
    ("ɛ", "e", 0.80),
    ("ɪ", "i", 0.78),
    ("ʊ", "u", 0.82),
    ("ʊ", "ʌ", 0.72),
    ("ʊ", "oʊ", 0.62),
    ("eɪ", "e", 0.88),
    ("eɪ", "ɛ", 0.62),
    ("oʊ", "o", 0.88),
    ("oʊ", "ɔ", 0.68),
    ("oʊ", "u", 0.60),
    ("o", "ɔ", 0.82),
    ("o", "ɑ", 0.78),
    ("o", "ʌ", 0.70),
    ("aɪ", "ɑ", 0.62),
    ("aɪ", "æ", 0.55),
    ("aʊ", "ɑ", 0.60),
    ("aʊ", "ɔ", 0.60),
    ("ɔɪ", "ɔ", 0.60),
    ("ɝ", "ə", 0.68),
    ("ɝ", "ʌ", 0.62),
]

_SIM_MAP: Dict[Tuple[str, str], float] = {}
for _a, _b, _score in _SIM_PAIRS:
    _SIM_MAP[(_a, _b)] = _score
    _SIM_MAP[(_b, _a)] = _score


def phone_similarity(
    a: str, b: str, profile: Optional[dict] = None
) -> float:
    """Return phonetic similarity in [0.0, 1.0] between target `a` and observed `b`.

    When a local voice calibration `profile` is provided, personalized plausible
    boosts (`phone_boosts[a][b]`) can raise similarity for that reader's voice.
    """
    na = normalize_phone(a)
    nb = normalize_phone(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    base = _SIM_MAP.get((na, nb), 0.0)
    if profile:
        boosts = profile.get("phone_boosts") or {}
        boost = float((boosts.get(na) or {}).get(nb, 0.0))
        if boost > base:
            return min(0.95, boost)
    return base


def _acoustic_threshold(target_phone: str, profile: Optional[dict] = None) -> float:
    if not profile:
        return 0.25
    thresholds = profile.get("acoustic_thresholds") or {}
    val = thresholds.get(normalize_phone(target_phone))
    if val is None:
        return 0.25
    return max(0.12, min(0.25, float(val)))


def _normalize_frame_probs(frame_probs: Optional[Dict[str, float]]) -> Dict[str, float]:
    if not frame_probs:
        return {}
    out: Dict[str, float] = {}
    for k, v in frame_probs.items():
        nk = normalize_phone(k)
        if nk:
            out[nk] = max(out.get(nk, 0.0), float(v))
    return out


def _acoustic_support(
    target_phone: str,
    norm_probs: Dict[str, float],
    profile: Optional[dict] = None,
) -> float:
    """Peak acoustic CTC probability supporting `target_phone` (or very close twins)."""
    if not norm_probs:
        return 0.0
    nt = normalize_phone(target_phone)
    best = norm_probs.get(nt, 0.0)
    # Also check high-similarity allophones (scaled down slightly)
    for p, prob in norm_probs.items():
        if p == nt:
            continue
        sim = phone_similarity(nt, p, profile=profile)
        if sim >= 0.72:
            best = max(best, prob * sim * 0.85)
    return best


# ---------------------------------------------------------------------------
# Alignment helpers
# ---------------------------------------------------------------------------

def _align_sequence(
    target: Sequence[str],
    observed: Sequence[str],
    norm_probs: Dict[str, float],
    profile: Optional[dict] = None,
) -> Tuple[float, List[float], int, int]:
    """Semi-global alignment of `target` inside `observed`.

    Returns:
        (mean_score, per_target_scores, start_obs_idx, end_obs_idx)
    """
    m = len(target)
    n = len(observed)
    if m == 0:
        return (0.0, [], 0, 0)
    if n == 0:
        return (0.0, [0.0] * m, 0, 0)

    # DP over target[0..m] and observed[0..n].
    # Free leading/trailing skips in observed so brief breaths don't hurt,
    # while internal insertions incur a small penalty (very small for schwa/h
    # fillers common when sounding out).
    NEG_INF = -1e9
    dp = [[NEG_INF] * (n + 1) for _ in range(m + 1)]
    back: List[List[Optional[Tuple[int, int, float]]]] = [
        [None] * (n + 1) for _ in range(m + 1)
    ]

    for j in range(n + 1):
        dp[0][j] = 0.0

    for i in range(1, m + 1):
        t_phone = normalize_phone(target[i - 1])
        # Deletion of target phone (heavy penalty, slightly softer for final stop
        # if acoustically supported).
        del_pen = -0.65
        if i == m and m >= 3 and t_phone in UNVOICED_STOPS:
            sup = _acoustic_support(t_phone, norm_probs, profile=profile)
            if sup >= 0.14:
                del_pen = -0.15
        for j in range(n + 1):
            # Option 1: delete target[i-1]
            cand = dp[i - 1][j] + del_pen
            if cand > dp[i][j]:
                dp[i][j] = cand
                back[i][j] = (i - 1, j, 0.0 if del_pen < -0.5 else 0.72)

            if j > 0:
                o_phone = normalize_phone(observed[j - 1])
                # Option 2: insert (skip) observed[j-1] inside the target span
                ins_pen = -0.06 if o_phone in FILLER_PHONES else -0.30
                cand_ins = dp[i][j - 1] + ins_pen
                if cand_ins > dp[i][j]:
                    dp[i][j] = cand_ins
                    back[i][j] = (i, j - 1, -1.0)

                # Option 3: substitute/match target[i-1] with observed[j-1]
                # Note: Do NOT apply un-timestamped global frame_probs here, because
                # a phone occurring later in a different word (e.g. 'ʃ' at the end of
                # "fish") would falsely credit an onset 'ʃ' (e.g. "ship").
                sim = phone_similarity(t_phone, o_phone, profile=profile)
                sub_val = sim if sim >= 0.50 else -0.55
                cand_sub = dp[i - 1][j - 1] + sub_val
                if cand_sub > dp[i][j]:
                    dp[i][j] = cand_sub
                    back[i][j] = (i - 1, j - 1, sim)

    # Pick best ending position in observed.
    best_j = max(range(n + 1), key=lambda j: dp[m][j])
    # Backtrack to collect per-target scores and span.
    per_target = [0.0] * m
    i, j = m, best_j
    end_j = best_j
    start_j = best_j
    while i > 0 and back[i][j] is not None:
        pi, pj, sc = back[i][j]
        if pi == i - 1:
            per_target[i - 1] = max(0.0, sc)
            if pj < j:
                start_j = pj
        i, j = pi, pj

    mean_score = sum(per_target) / m
    # Apply penalty for extra non-filler phones outside the matched span
    # (stronger on short 1-2 phone words so a 3-phone CVC word like "dɑg"
    # cannot falsely match a 2-phone word like "the").
    outside_phones = list(observed[:start_j]) + list(observed[end_j:])
    non_filler_outside = sum(1 for p in outside_phones if p not in FILLER_PHONES)
    if non_filler_outside > 0:
        per_phone_pen = 0.20 if m <= 2 else 0.08
        mean_score -= per_phone_pen * non_filler_outside
    return (max(0.0, mean_score), per_target, start_j, end_j)


def _collapse_repeats(phones: Sequence[str]) -> List[str]:
    """Collapse consecutive duplicate phones (e.g. stuttered 'k k' -> 'k')."""
    out: List[str] = []
    for p in phones:
        if not out or out[-1] != p:
            out.append(p)
    return out


def _score_single_chunk(
    chunk: phonics.PhonicsChunk,
    observed: Sequence[str],
    norm_probs: Dict[str, float],
    profile: Optional[dict] = None,
) -> float:
    """Score how well a short utterance matches a single phonics sound chunk.

    Explicitly accommodates isolated phonics production:
      - "kuh" (['k', 'ə'] or ['k', 'ʌ']) for 'c' (/k/)
      - "shhh" (['ʃ']) or "shuh" (['ʃ', 'ə']) for 'sh' (/ʃ/)
      - "k-k" (['k', 'k']) stuttered sound
      - "uh-p" (['ə', 'p']) or aspirated "p-h" (['p', 'h'])
      - 2-phone chunks like 'x' (/k s/) or 'ar' (/ɑ ɹ/)
    Rejects unrelated longer words so saying "bat" doesn't light 'c'.
    """
    if not chunk.ipa_options:
        return 0.0
    collapsed = _collapse_repeats(list(observed))
    if not collapsed:
        # Rescue very soft isolated unvoiced consonants (/p/, /t/, /k/, /s/, /f/)
        # where CTC greedy argmax stayed blank but softmax clearly peaked on the phone.
        best_blank = 0.0
        for opt in chunk.ipa_options:
            norm_opt = [normalize_phone(p) for p in opt]
            if len(norm_opt) == 1 and norm_opt[0] not in VOWELS:
                sup = _acoustic_support(norm_opt[0], norm_probs, profile=profile)
                thresh = _acoustic_threshold(norm_opt[0], profile)
                if sup >= thresh:
                    best_blank = max(best_blank, min(0.80, 0.62 + sup * 0.5))
        return best_blank

    best = 0.0
    for opt in chunk.ipa_options:
        norm_opt = [normalize_phone(p) for p in opt]
        if len(norm_opt) == 1:
            target_p = norm_opt[0]
            # Isolated single sound should be short (at most 3 phones after collapsing,
            # and any extra phones should mostly be fillers like schwa/h).
            if len(collapsed) > 3:
                continue
            non_target_non_filler = 0
            best_pos_sim = 0.0
            for idx, op in enumerate(collapsed):
                sim = phone_similarity(target_p, op, profile=profile)
                if sim > best_pos_sim:
                    best_pos_sim = sim
            # Count how many phones in the utterance are unrelated to target_p & not fillers.
            for op in collapsed:
                if phone_similarity(target_p, op, profile=profile) >= 0.62:
                    continue
                # If target is a consonant, trailing/leading schwa or h is normal ("kuh", "puh")
                if target_p not in VOWELS and op in FILLER_PHONES:
                    continue
                # If target is a vowel, leading/trailing 'h' or 'ʔ' (breath/glottal onset) is normal ("ha", "ah")
                if target_p in VOWELS and op in ("h", "ʔ"):
                    continue
                non_target_non_filler += 1

            if non_target_non_filler == 0 and best_pos_sim >= 0.65:
                best = max(best, best_pos_sim)
            elif (
                target_p not in VOWELS
                and len(collapsed) == 2
                and phone_similarity(target_p, collapsed[0], profile=profile) >= 0.68
                and collapsed[1] in VOWELS
            ):
                # Isolated phonics consonant + vowel release (e.g. "puh"->pɑ, "guh"->go,
                # "nuh"->no, "muh"->mɑ, "chuh"->ʧɑ). Empirically observed with
                # pasketti-phonetic's word-prior biasing isolated C+schwa into CV.
                best = max(best, phone_similarity(target_p, collapsed[0], profile=profile))
            elif (
                target_p not in VOWELS
                and len(collapsed) == 3
                and phone_similarity(target_p, collapsed[0], profile=profile) >= 0.68
                and collapsed[1] in VOWELS
                and collapsed[2] not in VOWELS
                and norm_probs
                and norm_probs.get(collapsed[2], 1.0) <= 0.60
            ):
                # Isolated phonics consonant where pasketti-phonetic's word prior
                # appends a low-confidence ghost coda (e.g. "kuh"->kʌp with p=0.44,
                # "tuh"->tɑɫ with ɫ=0.23, "suh"->sɑt with t=0.51). A genuinely spoken
                # wrong CVC word (e.g. "cup") has a strong coda prob (>0.75) and is
                # rejected here.
                best = max(best, phone_similarity(target_p, collapsed[0], profile=profile) * 0.92)
            elif (
                len(collapsed) == 1
                and target_p not in VOWELS
                and _acoustic_support(target_p, norm_probs, profile=profile) >= _acoustic_threshold(target_p, profile)
            ):
                # Soft isolated consonant whose argmax flipped (e.g. quiet /p/ heard as /b/ or /ʔ/)
                sup = _acoustic_support(target_p, norm_probs, profile=profile)
                if best_pos_sim >= 0.50 or collapsed[0] in STOPS or collapsed[0] in FILLER_PHONES:
                    best = max(best, min(0.82, 0.62 + sup * 0.5))
        else:
            # Multi-phone single chunk like 'x' (/k s/), 'qu' (/k w/), 'ar' (/ɑ ɹ/)
            if len(collapsed) > len(norm_opt) + 2:
                continue
            mean_sc, per_sc, _, _ = _align_sequence(norm_opt, collapsed, norm_probs, profile=profile)
            if per_sc and min(per_sc) >= 0.55 and mean_sc >= 0.72:
                best = max(best, mean_sc)
    return best


def _score_chunk_span(
    chunks: Sequence[phonics.PhonicsChunk],
    observed: Sequence[str],
    norm_probs: Dict[str, float],
    is_whole_word: bool = False,
    profile: Optional[dict] = None,
) -> float:
    """Score whether `observed` matches a contiguous span of 2+ sound chunks."""
    if len(chunks) == 1:
        return _score_single_chunk(chunks[0], observed, norm_probs, profile=profile)

    # Expand expected phoneme combinations for this span (capped for speed).
    seqs: List[List[str]] = [[]]
    for ch in chunks:
        next_seqs: List[List[str]] = []
        for s in seqs:
            for opt in ch.ipa_options:
                next_seqs.append(s + [normalize_phone(p) for p in opt])
                if len(next_seqs) >= 12:
                    break
            if len(next_seqs) >= 12:
                break
        seqs = next_seqs

    collapsed = _collapse_repeats(list(observed))
    best = 0.0
    for seq in seqs:
        if not seq:
            continue
        # Don't match tiny spans inside huge unrelated chatter
        if len(collapsed) > max(len(seq) * 2 + 2, len(seq) + 4):
            continue
        mean_sc, per_sc, _, _ = _align_sequence(seq, collapsed, norm_probs, profile=profile)
        if not per_sc:
            continue
        min_sc = min(per_sc)
        # For a partial 2-chunk prefix (e.g. C+V of a longer word like "cat" or
        # "frog"), require each chunk >= 0.76 so consonant schwa release ("ruh" -> ɹə,
        # "kuh" -> kɑ) lights only the consonant chunk instead of jumping ahead.
        # For a complete 2-chunk whole word (e.g. "the", "to", "is", "in", "on"),
        # allow natural child articulation variations (e.g. "də"/"dʌ"/"və" for "the").
        if len(chunks) == 2 and not is_whole_word:
            min_required = 0.76
            mean_required = 0.76
        elif len(chunks) == 2 and is_whole_word:
            min_required = 0.62
            mean_required = 0.74
        else:
            min_required = 0.55
            mean_required = 0.76
        # Allow a soft final stop to pass via acoustic support if earlier sounds are strong
        if min_sc >= min_required and mean_sc >= mean_required:
            best = max(best, mean_sc)
        elif (
            len(seq) >= 3
            and min(per_sc[:-1]) >= 0.72
            and seq[-1] in UNVOICED_STOPS
            and _acoustic_support(seq[-1], norm_probs, profile=profile) >= 0.14
            and mean_sc >= 0.70
        ):
            best = max(best, mean_sc)
    return best


def _with_silent_partners(word_plan: phonics.WordPlan, lit_set: Set[int]) -> List[int]:
    """Whenever a vowel chunk is lit, also light its linked silent-e partner."""
    expanded = set(lit_set)
    for ch in word_plan.chunks:
        if ch.is_silent and ch.partner_index is not None and ch.partner_index in expanded:
            expanded.add(ch.index)
    return sorted(expanded)


# ---------------------------------------------------------------------------
# Public Match Result & Entry Point
# ---------------------------------------------------------------------------

@dataclass
class MatchResult:
    status: str  # "word_complete" | "ready_to_blend" | "chunk_progress" | "repeated_chunk" | "listening" | "silence"
    match_type: str  # "whole_word" | "sounded_out" | "chunk" | "repeat" | "none"
    word_complete: bool
    lit_chunk_indices: List[int]
    newly_lit_indices: List[int]
    next_chunk_index: Optional[int]
    confidence: float
    message: str
    hint: Optional[str] = None
    spoken_hint: Optional[str] = None
    recognized_ipa: str = ""
    recognized_phones: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _next_unlit_sound_pos(
    sound_indices: Sequence[int], lit_set: Set[int]
) -> Optional[int]:
    for pos, chunk_idx in enumerate(sound_indices):
        if chunk_idx not in lit_set:
            return pos
    return None


def _build_gentle_hint(word_plan: phonics.WordPlan, next_chunk_idx: Optional[int]) -> Optional[str]:
    if next_chunk_idx is None:
        sound_texts = " · ".join(
            word_plan.chunks[i].text for i in word_plan.sound_indices
        )
        return f'Put the sounds together: {sound_texts} — now say "{word_plan.word}"!'
    if next_chunk_idx >= len(word_plan.chunks):
        return None
    chunk = word_plan.chunks[next_chunk_idx]
    return f'Try "{chunk.text}" — {chunk.hint}.'


def _build_spoken_hint(word_plan: phonics.WordPlan, next_chunk_idx: Optional[int]) -> Optional[str]:
    if next_chunk_idx is None:
        return word_plan.blend_spoken_hint or "You got every sound! Now put them together and say the whole word!"
    if next_chunk_idx >= len(word_plan.chunks):
        return None
    return word_plan.chunks[next_chunk_idx].spoken_hint or None


def match_word_attempt(
    word_plan: phonics.WordPlan,
    raw_ipa: str,
    lit_chunk_indices: Sequence[int] = (),
    frame_probs: Optional[Dict[str, float]] = None,
    uncertain_count: int = 0,
    profile: Optional[dict] = None,
) -> MatchResult:
    """Evaluate one spoken utterance against the active target word.

    Supports both direct whole-word reading and chunk-by-chunk sounding out.
    For multi-sound words (e.g. "frog" -> f / r / o / g), sounding out every
    chunk lights each chunk in turn and enters `ready_to_blend` — the word is
    only marked `word_complete` once the child blends and says the whole word
    (or a parent advances).
    """
    sound_indices = list(word_plan.sound_indices)
    lit_set = set(int(i) for i in lit_chunk_indices if 0 <= int(i) < len(word_plan.chunks))
    norm_probs = _normalize_frame_probs(frame_probs)

    word_groups = tokenize_ipa(raw_ipa)
    flat_phones = [p for grp in word_groups for p in grp]

    if not sound_indices:
        return MatchResult(
            status="word_complete",
            match_type="whole_word",
            word_complete=True,
            lit_chunk_indices=[],
            newly_lit_indices=[],
            next_chunk_index=None,
            confidence=1.0,
            message="Nice!",
            recognized_ipa=raw_ipa,
            recognized_phones=flat_phones,
        )

    all_chunks_already_lit = all(idx in lit_set for idx in sound_indices)
    next_pos = _next_unlit_sound_pos(sound_indices, lit_set)
    next_chunk_idx = sound_indices[next_pos] if next_pos is not None else None

    if not flat_phones and not norm_probs:
        return MatchResult(
            status="silence",
            match_type="none",
            word_complete=False,
            lit_chunk_indices=_with_silent_partners(word_plan, lit_set),
            newly_lit_indices=[],
            next_chunk_index=next_chunk_idx,
            confidence=0.0,
            message="Listening...",
            recognized_ipa=raw_ipa,
            recognized_phones=[],
        )

    # ------------------------------------------------------------------
    # 1. Check Blended Whole-Word match first (e.g. child reads "frog"
    #    normally, or says "fuh ... ruh ... frog" and blends at the end).
    #    If the clip has >= len(sound_indices) separate paused word groups
    #    (e.g. "fɑ ɹɑ ɔ gɛ"), treat that as paused sounding-out rather than
    #    a blended whole word, while still checking each individual group in
    #    case one group IS the blended word ("fɹɔg").
    # ------------------------------------------------------------------
    all_sound_chunks = [word_plan.chunks[i] for i in sound_indices]
    whole_score = 0.0

    candidates_for_whole: List[List[str]] = list(word_groups)
    # Allow flattening across at most 2 groups (in case pasketti-phonetic puts
    # a stray boundary inside one slow blended word), but NOT when the child
    # paused between every separate sound (3+ groups for a 3+ sound word).
    if len(all_sound_chunks) == 1 or len(word_groups) < min(len(all_sound_chunks), 3):
        if flat_phones not in candidates_for_whole:
            candidates_for_whole.insert(0, flat_phones)

    for cand in candidates_for_whole:
        if not cand:
            continue
        if len(all_sound_chunks) == 1:
            sc = _score_single_chunk(all_sound_chunks[0], cand, norm_probs, profile=profile)
            if sc >= 0.78:
                whole_score = max(whole_score, sc)
        else:
            sc = _score_chunk_span(
                all_sound_chunks, cand, norm_probs, is_whole_word=True, profile=profile
            )
            whole_thresh = 0.74 if len(all_sound_chunks) == 2 else 0.76
            if sc >= whole_thresh:
                whole_score = max(whole_score, sc)

    whole_pass = 0.74 if len(all_sound_chunks) == 2 else 0.76
    if whole_score >= whole_pass:
        new_lit_set = set(sound_indices)
        expanded = _with_silent_partners(word_plan, new_lit_set)
        newly = sorted(set(expanded) - set(_with_silent_partners(word_plan, lit_set)))
        return MatchResult(
            status="word_complete",
            match_type="whole_word",
            word_complete=True,
            lit_chunk_indices=expanded,
            newly_lit_indices=newly,
            next_chunk_index=None,
            confidence=round(whole_score, 3),
            message=f'Awesome! "{word_plan.word}"!',
            recognized_ipa=raw_ipa,
            recognized_phones=flat_phones,
        )

    # ------------------------------------------------------------------
    # 1b. If all individual chunks are ALREADY lit on a multi-sound word,
    #     keep them lit and warmly invite the child to blend the whole word.
    # ------------------------------------------------------------------
    if all_chunks_already_lit:
        expanded = _with_silent_partners(word_plan, lit_set)
        hint = _build_gentle_hint(word_plan, None) if uncertain_count >= 1 else None
        spoken = _build_spoken_hint(word_plan, None) if uncertain_count >= 1 else None
        msg = hint or f'All sounds lit! Now put them together and say "{word_plan.word}".'
        return MatchResult(
            status="ready_to_blend",
            match_type="none",
            word_complete=False,
            lit_chunk_indices=expanded,
            newly_lit_indices=[],
            next_chunk_index=None,
            confidence=0.0,
            message=msg,
            hint=hint,
            spoken_hint=spoken,
            recognized_ipa=raw_ipa,
            recognized_phones=flat_phones,
        )

    # ------------------------------------------------------------------
    # 2. Check incremental sound-by-sound progress (from next_pos, OR
    #    restarting from an earlier lit chunk and advancing past next_pos).
    # ------------------------------------------------------------------
    assert next_pos is not None
    best_advance_end = -1
    best_advance_score = 0.0

    # Try spans starting at next_pos (longest first) and also restart spans
    # starting at 0..next_pos-1 that extend at least through next_pos.
    start_candidates = [next_pos] + list(range(0, next_pos))
    for start_p in start_candidates:
        for end_p in range(len(sound_indices), next_pos, -1):
            span_chunks = [word_plan.chunks[i] for i in sound_indices[start_p:end_p]]
            threshold = 0.68 if len(span_chunks) == 1 else 0.76
            # Try both full flat phones and individual groups (if pauses inside clip)
            sc = _score_chunk_span(span_chunks, flat_phones, norm_probs, profile=profile)
            if len(word_groups) > 1 and len(span_chunks) == 1:
                for grp in word_groups:
                    sc = max(
                        sc,
                        _score_single_chunk(span_chunks[0], grp, norm_probs, profile=profile),
                    )
            if sc >= threshold:
                # Prefer advancing further; break ties by score.
                if (end_p > best_advance_end) or (
                    end_p == best_advance_end and sc > best_advance_score
                ):
                    best_advance_end = end_p
                    best_advance_score = sc

    if best_advance_end > next_pos:
        new_lit_set = set(lit_set)
        for pos in range(next_pos, best_advance_end):
            new_lit_set.add(sound_indices[pos])
        expanded = _with_silent_partners(word_plan, new_lit_set)
        prev_expanded = set(_with_silent_partners(word_plan, lit_set))
        newly = sorted(set(expanded) - prev_expanded)

        all_done = all(idx in new_lit_set for idx in sound_indices)
        next_after = _next_unlit_sound_pos(sound_indices, new_lit_set)
        next_idx_after = sound_indices[next_after] if next_after is not None else None

        if all_done:
            if len(sound_indices) == 1:
                return MatchResult(
                    status="word_complete",
                    match_type="whole_word",
                    word_complete=True,
                    lit_chunk_indices=expanded,
                    newly_lit_indices=newly,
                    next_chunk_index=None,
                    confidence=round(best_advance_score, 3),
                    message=f'Awesome! "{word_plan.word}"!',
                    recognized_ipa=raw_ipa,
                    recognized_phones=flat_phones,
                )
            # Multi-sound word: all sound chunks are now lit, wait for the
            # child to combine/blend the sounds into the whole word!
            return MatchResult(
                status="ready_to_blend",
                match_type="sounded_out",
                word_complete=False,
                lit_chunk_indices=expanded,
                newly_lit_indices=newly,
                next_chunk_index=None,
                confidence=round(best_advance_score, 3),
                message=f'Nice! Now put the sounds together and say "{word_plan.word}"!',
                spoken_hint=_build_spoken_hint(word_plan, None),
                recognized_ipa=raw_ipa,
                recognized_phones=flat_phones,
            )

        lit_texts = " ".join(word_plan.chunks[i].text for i in newly if not word_plan.chunks[i].is_silent)
        return MatchResult(
            status="chunk_progress",
            match_type="chunk",
            word_complete=False,
            lit_chunk_indices=expanded,
            newly_lit_indices=newly,
            next_chunk_index=next_idx_after,
            confidence=round(best_advance_score, 3),
            message=f'Nice "{lit_texts}"! Keep going...',
            recognized_ipa=raw_ipa,
            recognized_phones=flat_phones,
        )

    # ------------------------------------------------------------------
    # 3. Check if the child repeated an already-lit sound (self-correction
    #    or thinking out loud) -> stay warm and calm, keep progress.
    # ------------------------------------------------------------------
    if next_pos > 0:
        for prev_p in range(next_pos - 1, -1, -1):
            prev_chunk = word_plan.chunks[sound_indices[prev_p]]
            rep_sc = _score_single_chunk(prev_chunk, flat_phones, norm_probs, profile=profile)
            if rep_sc >= 0.68:
                return MatchResult(
                    status="repeated_chunk",
                    match_type="repeat",
                    word_complete=False,
                    lit_chunk_indices=_with_silent_partners(word_plan, lit_set),
                    newly_lit_indices=[],
                    next_chunk_index=next_chunk_idx,
                    confidence=round(rep_sc, 3),
                    message=f'Good "{prev_chunk.text}"! Now try the next sound.',
                    recognized_ipa=raw_ipa,
                    recognized_phones=flat_phones,
                )

    # ------------------------------------------------------------------
    # 4. Neutral / encouraging fallback — NEVER mark the child wrong.
    #    Offer a gentle hint after a couple of uncertain attempts.
    # ------------------------------------------------------------------
    hint = _build_gentle_hint(word_plan, next_chunk_idx) if uncertain_count >= 1 else None
    spoken = _build_spoken_hint(word_plan, next_chunk_idx) if uncertain_count >= 1 else None
    msg = (
        hint
        if hint
        else "Take your time — sound it out or say the whole word."
    )
    return MatchResult(
        status="listening",
        match_type="none",
        word_complete=False,
        lit_chunk_indices=_with_silent_partners(word_plan, lit_set),
        newly_lit_indices=[],
        next_chunk_index=next_chunk_idx,
        confidence=0.0,
        message=msg,
        hint=hint,
        spoken_hint=spoken,
        recognized_ipa=raw_ipa,
        recognized_phones=flat_phones,
    )
