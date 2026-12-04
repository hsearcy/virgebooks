"""Local, privacy-safe voice calibration profile for VirgeBooks.

Stores ONLY tiny numeric phoneme adjustments in `.voice_profile.json` (never raw
audio recordings) so the matcher adapts to an individual child's voice and
articulation without model retraining.

Strict phonetic guardrails (`PLAUSIBLE_NEIGHBORS`) ensure a background noise,
giggle, or misread during onboarding can never map unrelated sounds together
(e.g. `m` will never be boosted to match `s`).
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Dict, List, Optional, Sequence, Set, Tuple

import phonics
import phonics_matcher

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROFILE_PATH = os.path.join(BASE_DIR, ".voice_profile.json")
_lock = threading.Lock()

# Phonetically plausible substitutions/confusions per canonical normalized phone.
# Only pairs listed here may receive a personalized similarity boost during
# voice calibration or parent-confirmed learning.
PLAUSIBLE_NEIGHBORS: Dict[str, Set[str]] = {
    "p": {"b", "t", "k", "ʔ", "f", "h"},
    "b": {"p", "d", "v", "m", "w"},
    "t": {"d", "ʔ", "ɾ", "k", "p", "θ", "s", "tʃ"},
    "d": {"t", "ɾ", "ð", "b", "g", "n"},
    "k": {"g", "t", "ʔ", "x", "χ", "p", "h"},
    "g": {"k", "d", "ʔ"},
    "f": {"v", "θ", "p", "h", "s"},
    "v": {"f", "ð", "b", "w"},
    "θ": {"ð", "f", "s", "t", "v"},
    "ð": {"θ", "d", "v", "z", "t"},
    "s": {"z", "θ", "ʃ", "t", "tʃ", "f"},
    "z": {"s", "ð", "ʒ", "d"},
    "ʃ": {"s", "tʃ", "ʒ", "ç", "θ", "z"},
    "ʒ": {"ʃ", "dʒ", "z"},
    "h": {"f", "x", "ç", "k", "ʔ"},
    "tʃ": {"ʃ", "dʒ", "t", "s"},
    "dʒ": {"tʃ", "ʒ", "d", "j"},
    "m": {"n", "b", "ŋ"},
    "n": {"m", "ŋ", "l", "d"},
    "ŋ": {"n", "m", "g"},
    "l": {"w", "ɹ", "j", "ɬ"},
    "ɹ": {"w", "l", "ɝ"},
    "w": {"ɹ", "l", "v", "u", "ʊ"},
    "j": {"i", "ɪ", "dʒ"},
    # Short & long vowel neighborhoods (never consonants)
    "æ": {"ɛ", "ɑ", "e", "ʌ", "ə", "aɪ"},
    "ɛ": {"æ", "ɪ", "e", "ə", "ʌ", "eɪ"},
    "ɪ": {"ɛ", "i", "ə", "ʌ", "e"},
    "ɑ": {"ɔ", "ʌ", "o", "ə", "æ", "oʊ"},
    "ɔ": {"ɑ", "o", "ʌ", "oʊ", "ə"},
    "ʌ": {"ə", "ɑ", "ɔ", "ʊ", "o", "ɛ"},
    "ʊ": {"u", "ʌ", "oʊ", "ə"},
    "ə": {"ʌ", "ɪ", "ɛ", "ɑ", "i"},
    "eɪ": {"e", "ɛ", "æ", "i", "aɪ"},
    "i": {"ɪ", "eɪ", "e"},
    "aɪ": {"ɑ", "æ", "ɪ", "eɪ"},
    "oʊ": {"o", "ɔ", "u", "ʊ", "ɑ"},
    "u": {"ʊ", "oʊ", "o"},
    "ɝ": {"ɹ", "ə", "ʌ", "ɛ"},
}

BOOST_SCORE = 0.80
MIN_ACOUSTIC_FLOOR = 0.12
DEFAULT_ACOUSTIC_THRESHOLD = 0.25


def _empty_profile() -> dict:
    return {
        "version": 1,
        "updated_at": None,
        "samples_accepted": 0,
        # target_phone -> { observed_phone: boosted_similarity }
        "phone_boosts": {},
        # target_phone -> personalized minimum CTC frame_prob for soft rescue
        "acoustic_thresholds": {},
        # Prompt IDs calibrated during onboarding
        "calibrated_items": [],
    }


def load_profile(path: Optional[str] = None) -> dict:
    """Load the saved local voice calibration profile (or an empty default)."""
    target_path = path or PROFILE_PATH
    with _lock:
        if not os.path.exists(target_path):
            return _empty_profile()
        try:
            with open(target_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return _empty_profile()
            base = _empty_profile()
            base.update(data)
            return base
        except (OSError, ValueError):
            return _empty_profile()


def save_profile(profile: dict, path: Optional[str] = None) -> dict:
    """Persist the JSON calibration profile atomically (no audio data)."""
    target_path = path or PROFILE_PATH
    profile["updated_at"] = int(time.time())
    with _lock:
        tmp = target_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(profile, f, indent=2, ensure_ascii=False)
        os.replace(tmp, target_path)
    return profile


def reset_profile(path: Optional[str] = None) -> dict:
    """Remove any saved calibration profile and return a clean empty profile."""
    target_path = path or PROFILE_PATH
    with _lock:
        if os.path.exists(target_path):
            try:
                os.unlink(target_path)
            except OSError:
                pass
    return _empty_profile()


def _is_plausible_neighbor(target_phone: str, observed_phone: str) -> bool:
    nt = phonics_matcher.normalize_phone(target_phone)
    no = phonics_matcher.normalize_phone(observed_phone)
    if not nt or not no or nt == no:
        return False
    return no in PLAUSIBLE_NEIGHBORS.get(nt, set())


def _apply_phone_observation(
    profile: dict,
    target_phone: str,
    observed_phones: Sequence[str],
    norm_probs: Dict[str, float],
) -> Tuple[bool, List[str]]:
    """Inspect an observation of `target_phone` and record safe boosts/thresholds.

    Returns (accepted, list_of_human_notes).
    """
    nt = phonics_matcher.normalize_phone(target_phone)
    if not nt:
        return False, []

    notes: List[str] = []
    accepted = False
    boosts: Dict[str, Dict[str, float]] = profile.setdefault("phone_boosts", {})
    thresholds: Dict[str, float] = profile.setdefault("acoustic_thresholds", {})

    # Check exact or already-strong match in observed phones
    exact_hit = any(phonics_matcher.normalize_phone(p) == nt for p in observed_phones)
    target_prob = norm_probs.get(nt, 0.0)

    if exact_hit:
        accepted = True
        notes.append(f"Heard /{nt}/ clearly!")
        # If the child's target phone peaked softly (<0.25), lower their rescue floor slightly
        if 0.12 <= target_prob < DEFAULT_ACOUSTIC_THRESHOLD:
            new_floor = round(max(MIN_ACOUSTIC_FLOOR, target_prob * 0.85), 3)
            prev = thresholds.get(nt, DEFAULT_ACOUSTIC_THRESHOLD)
            if new_floor < prev:
                thresholds[nt] = new_floor
                notes.append(f"Tuned soft /{nt}/ sensitivity ({new_floor:.2f}).")
        return accepted, notes

    # Check if a plausible neighbor appeared in the decoded phones (prefer onset for consonants)
    candidates = list(observed_phones)
    if nt not in phonics_matcher.VOWELS and candidates:
        # For isolated consonant ("sss", "puh", "tuh"), the first phone is most informative
        prioritized = [candidates[0]] + [p for p in candidates[1:] if p not in phonics_matcher.FILLER_PHONES]
    else:
        prioritized = candidates

    for obs in prioritized:
        no = phonics_matcher.normalize_phone(obs)
        if _is_plausible_neighbor(nt, no):
            base_sim = phonics_matcher.phone_similarity(nt, no)
            target_map = boosts.setdefault(nt, {})
            if base_sim < BOOST_SCORE and target_map.get(no, 0.0) < BOOST_SCORE:
                target_map[no] = BOOST_SCORE
                notes.append(f"Learned your /{nt}/ sound (boosted {no}→{nt}).")
            else:
                notes.append(f"Recognized your /{nt}/ sound (as {no}).")
            accepted = True
            break

    # Also check CTC frame_probs for soft unvoiced stops / fricatives that went blank
    if not accepted and target_prob >= MIN_ACOUSTIC_FLOOR:
        new_floor = round(max(MIN_ACOUSTIC_FLOOR, target_prob * 0.85), 3)
        prev = thresholds.get(nt, DEFAULT_ACOUSTIC_THRESHOLD)
        thresholds[nt] = min(prev, new_floor)
        notes.append(f"Tuned soft /{nt}/ sensitivity ({thresholds[nt]:.2f}).")
        accepted = True

    return accepted, notes


def record_calibration_sample(
    target_kind: str,
    target_value: str,
    raw_ipa: str,
    frame_probs: Optional[Dict[str, float]] = None,
    item_id: Optional[str] = None,
    path: Optional[str] = None,
) -> dict:
    """Update the local voice profile from one onboarding or parent-confirmed sample.

    Args:
        target_kind: "phone" (single phonics sound like "s", "p", "æ") or "word" (like "cat", "the").
        target_value: canonical IPA phone (for "phone") or English word (for "word").
        raw_ipa: IPA decoded by pasketti-phonetic.
        frame_probs: Peak CTC frame probabilities from pasketti-phonetic.
        item_id: Optional onboarding card ID to track completion.
    """
    profile = load_profile(path)
    observed = phonics_matcher.flatten_ipa(raw_ipa)
    norm_probs = phonics_matcher._normalize_frame_probs(frame_probs)

    accepted = False
    notes: List[str] = []

    if target_kind == "phone":
        accepted, notes = _apply_phone_observation(profile, target_value, observed, norm_probs)
    elif target_kind == "word":
        plan = phonics.plan_word(target_value)
        if plan.sound_indices:
            # Check if it already matches the word cleanly
            already = phonics_matcher.match_word_attempt(
                plan, raw_ipa, [], frame_probs, profile=profile
            )
            if already.word_complete:
                accepted = True
                notes.append(f'Heard "{plan.word}" clearly!')
            elif len(observed) >= 1 and len(observed) <= len(plan.sound_indices) + 2:
                # Pairwise align simple words of matching length to learn safe neighbor boosts
                # (e.g. child says "də" or "və" for "the", or "kɛt" for "cat").
                expected_seq = [
                    phonics_matcher.normalize_phone(plan.chunks[idx].ipa_options[0][0])
                    for idx in plan.sound_indices
                    if plan.chunks[idx].ipa_options
                ]
                if len(observed) == len(expected_seq):
                    all_ok = True
                    pair_notes: List[str] = []
                    for exp_p, obs_p in zip(expected_seq, observed):
                        if exp_p == obs_p or phonics_matcher.phone_similarity(exp_p, obs_p) >= 0.75:
                            continue
                        if not _is_plausible_neighbor(exp_p, obs_p):
                            all_ok = False
                            break
                    if all_ok:
                        for exp_p, obs_p in zip(expected_seq, observed):
                            ok_p, n_p = _apply_phone_observation(
                                profile, exp_p, [obs_p], norm_probs
                            )
                            if ok_p:
                                pair_notes.extend(n_p)
                        accepted = True
                        notes = pair_notes or [f'Learned how you say "{plan.word}"!']
                elif len(plan.sound_indices) == 1:
                    exp_p = plan.chunks[plan.sound_indices[0]].ipa_options[0][0]
                    accepted, notes = _apply_phone_observation(profile, exp_p, observed, norm_probs)

    if accepted:
        profile["samples_accepted"] = int(profile.get("samples_accepted", 0)) + 1
        if item_id:
            cal = list(profile.get("calibrated_items") or [])
            if item_id not in cal:
                cal.append(item_id)
                profile["calibrated_items"] = cal
        save_profile(profile, path)

    return {
        "accepted": accepted,
        "notes": notes,
        "message": (
            notes[0]
            if notes
            else "Didn't quite catch that sound — try again or tap Skip."
        ),
        "profile": profile,
    }
