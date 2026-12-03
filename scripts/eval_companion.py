"""Local end-to-end inference benchmark for VirgeBooks reading companion.

Uses a local Piper ONNX voice (`/tmp/eval-tts`, zero external/paid APIs) to
synthesize spoken English whole words and isolated phonics sounds in memory,
then evaluates:
  1. `drivendata/pasketti-phonetic` (CUDA fp32) on:
     - Whole-word reading across VirgeBooks levels (CVC, blends, digraphs, long vowels, sight)
     - Wrong-word rejection (must stay neutral and never falsely complete)
     - Sounding out chunk-by-chunk with pauses (separate clips + stitched clip)
     - Self-correction sequence
  2. End-to-end Flask `/api/companion/recognize` with real WAV bytes
  3. Side-by-side comparison against locally cached `Systran/faster-whisper-small`
  4. Hardware latency benchmark (CUDA fp32 vs CPU fp32)

IMPORTANT CAVEAT:
  Piper generates clean adult-like synthetic speech (en_US-lessac-medium), NOT
  real young child speech. Real accuracy on Virginia's voice, articulation,
  whispered consonants, pauses, and room acoustics still requires live validation.
"""

from __future__ import annotations

import base64
import io
import json
import os
import subprocess
import sys
import time
from typing import Dict, List, Optional, Tuple

import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app  # noqa: E402
import phonics  # noqa: E402
import phonics_matcher  # noqa: E402
import speech_engine  # noqa: E402


PIPER_PYTHON = os.environ.get("VB_EVAL_PIPER_PYTHON", "/tmp/eval-tts/bin/python")
PIPER_VOICE = os.environ.get(
    "VB_EVAL_PIPER_VOICE", "/tmp/eval-tts/voices/en_US-lessac-medium.onnx"
)

_PIPER_WORKER_CODE = r"""
import base64, json, sys, numpy as np
from piper.voice import PiperVoice

voice = PiperVoice.load(sys.argv[1])
sr = int(voice.config.sample_rate)

for line in sys.stdin:
    req = json.loads(line)
    if req.get("phonemes"):
        ids = voice.phonemes_to_ids(req["phonemes"])
        audio = voice.phoneme_ids_to_audio(ids)
        arr = np.asarray(audio, dtype=np.float32).reshape(-1)
    else:
        chunks = [c.audio_float_array for c in voice.synthesize(req["text"])]
        arr = np.concatenate(chunks).astype(np.float32) if chunks else np.zeros(0, dtype=np.float32)
    b64 = base64.b64encode(arr.tobytes()).decode("ascii")
    sys.stdout.write(json.dumps({"sr": sr, "pcm_f32_b64": b64}) + "\n")
    sys.stdout.flush()
"""


class PiperLocalSynth:
    """Persistent subprocess wrapper around local Piper ONNX TTS."""

    def __init__(self) -> None:
        self._proc = subprocess.Popen(
            [PIPER_PYTHON, "-c", _PIPER_WORKER_CODE, PIPER_VOICE],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

    def close(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.stdin.close()
            self._proc.wait(timeout=5)

    def _call(self, payload: dict, pad_s: float = 0.14) -> np.ndarray:
        assert self._proc.stdin and self._proc.stdout
        self._proc.stdin.write(json.dumps(payload) + "\n")
        self._proc.stdin.flush()
        resp = json.loads(self._proc.stdout.readline())
        raw = base64.b64decode(resp["pcm_f32_b64"])
        wav = np.frombuffer(raw, dtype=np.float32).copy()
        wav = speech_engine.resample_to_16k(wav, resp["sr"])
        if pad_s > 0:
            pad = np.zeros(int(pad_s * 16000), dtype=np.float32)
            wav = np.concatenate([pad, wav, pad])
        return wav

    def say(self, text: str, pad_s: float = 0.14) -> np.ndarray:
        return self._call({"text": text}, pad_s=pad_s)

    def say_phonemes(self, phonemes: List[str], pad_s: float = 0.14) -> np.ndarray:
        return self._call({"phonemes": phonemes}, pad_s=pad_s)

    def concat_with_pauses(self, clips: List[np.ndarray], pause_s: float = 0.55) -> np.ndarray:
        pause = np.zeros(int(pause_s * 16000), dtype=np.float32)
        parts: List[np.ndarray] = []
        for idx, c in enumerate(clips):
            if idx > 0:
                parts.append(pause)
            parts.append(c)
        return np.concatenate(parts)


def wav_to_bytes(wav: np.ndarray, sr: int = 16000) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, wav, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def eval_whole_words(engine: speech_engine.PaskettiPhoneticEngine, synth: PiperLocalSynth) -> Tuple[int, int]:
    print("\n=== 1. WHOLE-WORD READING (drivendata/pasketti-phonetic, CUDA fp32) ===")
    words = [
        # CVC
        "cat", "dog", "sun", "hat", "bug", "pig", "fox", "red", "hop", "ran",
        # 4-letter blends
        "frog", "jump", "swim", "fast", "pond", "duck",
        # Digraphs
        "ship", "fish", "chin", "bath", "when", "sheep", "three",
        # Long vowels / magic-e / vowel teams
        "cake", "bike", "boat", "rain", "feet", "play",
        # Sight / joining words
        "the", "is", "in", "on", "to", "and",
    ]
    passed = 0
    latencies: List[float] = []
    for w in words:
        wav = synth.say(w)
        rec = engine.recognize_array(wav, 16000)
        plan = phonics.plan_word(w)
        m = phonics_matcher.match_word_attempt(plan, rec.ipa, [], rec.frame_probs)
        latencies.append(rec.inference_ms)
        ok = m.word_complete
        if ok:
            passed += 1
        mark = "PASS" if ok else "MISS"
        print(
            f"  [{mark}] {w:6s} | expected={'/'.join(''.join(s) for s in plan.whole_word_ipa[:2]):10s} "
            f"| heard='{rec.ipa:10s}' | {m.match_type:10s} conf={m.confidence:.2f} | {rec.inference_ms:5.1f} ms"
        )
    print(
        f"Whole-word summary: {passed}/{len(words)} matched "
        f"(median latency {np.median(latencies):.1f} ms, max {max(latencies):.1f} ms)"
    )
    return passed, len(words)


def eval_wrong_words(engine: speech_engine.PaskettiPhoneticEngine, synth: PiperLocalSynth) -> Tuple[int, int]:
    print("\n=== 2. WRONG-WORD REJECTION (must NOT falsely complete or mark wrong) ===")
    pairs = [
        ("cat", "bat"),
        ("cat", "dog"),
        ("ship", "fish"),
        ("ship", "cup"),
        ("cake", "sun"),
        ("frog", "hat"),
        ("red", "pig"),
    ]
    rejected = 0
    for target, spoken in pairs:
        wav = synth.say(spoken)
        rec = engine.recognize_array(wav, 16000)
        plan = phonics.plan_word(target)
        m = phonics_matcher.match_word_attempt(plan, rec.ipa, [], rec.frame_probs, uncertain_count=1)
        ok = (not m.word_complete) and (m.status == "listening") and (len(m.lit_chunk_indices) == 0)
        if ok:
            rejected += 1
        mark = "OK  " if ok else "FP! "
        print(
            f"  [{mark}] target={target:5s} spoken={spoken:5s} | heard='{rec.ipa:10s}' "
            f"| status={m.status:14s} lit={m.lit_chunk_indices}"
        )
    print(f"Wrong-word rejection: {rejected}/{len(pairs)} cleanly stayed neutral without false light-up")
    return rejected, len(pairs)


def eval_sounding_out(engine: speech_engine.PaskettiPhoneticEngine, synth: PiperLocalSynth) -> Tuple[int, int]:
    print("\n=== 3. SOUNDING OUT CHUNK-BY-CHUNK WITH PAUSES (natural phonics syllables) ===")
    # Uses natural spoken syllables (what a parent/child actually says when sounding
    # out: "kuh", "ah", "tuh", "shuh", "puh", "fuh", "ruh", "guh", "aw", "uh", "nuh", "oh")
    # so Piper produces intelligible speech instead of single-phoneme VITS artifacts.
    cases: List[Tuple[str, List[Tuple[str, str]]]] = [
        ("cat", [("c", "kuh"), ("a", "ah"), ("t", "tuh")]),
        ("ship", [("sh", "shuh"), ("i", "ih"), ("p", "puh")]),
        ("fish", [("f", "fuh"), ("i", "ih"), ("sh", "shuh")]),
        ("sun", [("s", "suh"), ("u", "uh"), ("n", "nuh")]),
        ("boat", [("b", "buh"), ("oa", "oh"), ("t", "tuh")]),
        ("frog", [("f", "fuh"), ("r", "ruh"), ("o", "aw"), ("g", "guh")]),
    ]
    full_pass = 0
    step_hits = 0
    step_total = 0
    for word, steps in cases:
        plan = phonics.plan_word(word)
        lit: List[int] = []
        clips: List[np.ndarray] = []
        print(f"  Word '{word}' (chunks: {[c.text for c in plan.chunks]}):")
        word_ok = True
        for chunk_label, spoken in steps:
            step_total += 1
            wav = synth.say(spoken)
            clips.append(wav)
            rec = engine.recognize_array(wav, 16000)
            m = phonics_matcher.match_word_attempt(plan, rec.ipa, lit, rec.frame_probs)
            progressed = len(m.newly_lit_indices) > 0
            if progressed:
                step_hits += 1
            else:
                word_ok = False
            lit = m.lit_chunk_indices
            print(
                f"    chunk '{chunk_label:2s}' spoken='{spoken:4s}' -> heard='{rec.ipa:8s}' "
                f"| status={m.status:14s} lit={lit} ({rec.inference_ms:.1f} ms)"
            )
        # Also test one-clip paused sounding out
        stitched = synth.concat_with_pauses(clips, pause_s=0.55)
        rec_s = engine.recognize_array(stitched, 16000)
        m_s = phonics_matcher.match_word_attempt(plan, rec_s.ipa, [], rec_s.frame_probs)
        print(
            f"    [stitched w/ 0.55s pauses] heard='{rec_s.ipa}' -> complete={m_s.word_complete} "
            f"lit={m_s.lit_chunk_indices} ({rec_s.inference_ms:.1f} ms)"
        )
        if word_ok and all(idx in lit for idx in plan.sound_indices):
            full_pass += 1
    print(f"Chunk-by-chunk sounding-out: {step_hits}/{step_total} individual sounds lit, {full_pass}/{len(cases)} full words completed")
    return full_pass, len(cases)


def eval_self_correction_and_flask_e2e(
    engine: speech_engine.PaskettiPhoneticEngine, synth: PiperLocalSynth
) -> None:
    print("\n=== 4. END-TO-END FLASK /api/companion/recognize (REAL WAV BYTES, ZERO DISK) ===")
    app.app.testing = True
    client = app.app.test_client()
    # Inject our already-loaded local engine
    speech_engine._engine = engine

    # Walkthrough on "ship": "sh" -> wrong sound "mmm" -> repeat "sh" -> whole word "ship"
    steps = [
        ("sound 'sh'", synth.say_phonemes(["ʃ", "ʃ"])),
        ("wrong 'mmm'", synth.say_phonemes(["m", "m"])),
        ("repeat 'sh'", synth.say_phonemes(["ʃ", "ʃ"])),
        ("whole 'ship'", synth.say("ship")),
    ]
    lit: List[int] = []
    uncertain = 0
    for label, wav in steps:
        res = client.post(
            "/api/companion/recognize",
            data={
                "word": "ship",
                "lit_chunks": json.dumps(lit),
                "uncertain_count": str(uncertain),
                "audio": (io.BytesIO(wav_to_bytes(wav)), "clip.wav"),
            },
            content_type="multipart/form-data",
        )
        body = res.get_json()
        m = body["match"]
        r = body["recognition"]
        if m["status"] == "listening":
            uncertain += 1
        elif m["status"] in ("chunk_progress", "word_complete"):
            uncertain = 0
        lit = m["lit_chunk_indices"]
        print(
            f"  {label:14s} -> HTTP {res.status_code} | heard='{r['ipa']:8s}' "
            f"| status={m['status']:14s} lit={lit} complete={m['word_complete']} "
            f"| retained={body['audio_retained']} ({r['inference_ms']} ms)"
        )


def eval_whisper_comparison(synth: PiperLocalSynth) -> None:
    print("\n=== 5. COMPARISON: locally cached faster-whisper-small (CPU int8) ===")
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("  faster-whisper not installed; skipping.")
        return

    t0 = time.perf_counter()
    model = WhisperModel("small", device="cpu", compute_type="int8", local_files_only=True)
    print(f"  Loaded faster-whisper-small in {time.perf_counter() - t0:.2f}s")

    test_items: List[Tuple[str, np.ndarray]] = [
        ("whole: cat", synth.say("cat")),
        ("whole: ship", synth.say("ship")),
        ("whole: pip", synth.say("Pip")),
        ("whole: frog", synth.say("frog")),
        ("whole: bath", synth.say("bath")),
        ("sound: /ʃ/ (sh)", synth.say_phonemes(["ʃ", "ʃ"])),
        ("sound: /kə/ (c)", synth.say_phonemes(["k", "ə"])),
        ("sound: /f/ (f)", synth.say_phonemes(["f", "f"])),
        (
            "paused: c...a...t",
            synth.concat_with_pauses(
                [synth.say_phonemes(["k", "ə"]), synth.say_phonemes(["æ"]), synth.say_phonemes(["t", "ə"])],
                pause_s=0.55,
            ),
        ),
    ]
    for label, wav in test_items:
        t1 = time.perf_counter()
        segs, _ = model.transcribe(wav, language="en", beam_size=1, vad_filter=False)
        text = " ".join(s.text.strip() for s in segs).strip()
        ms = (time.perf_counter() - t1) * 1000.0
        print(f"  {label:20s} -> whisper='{text:20s}' ({ms:6.1f} ms)")


def eval_latency_gpu_vs_cpu(engine_cuda: speech_engine.PaskettiPhoneticEngine, synth: PiperLocalSynth) -> None:
    print("\n=== 6. LATENCY BENCHMARK: CUDA fp32 vs CPU fp32 (pasketti-phonetic) ===")
    w_cat = synth.say("cat", pad_s=0.05)
    w_ship = synth.say("ship", pad_s=0.4)
    w_paused = synth.concat_with_pauses(
        [synth.say_phonemes(["k", "ə"]), synth.say_phonemes(["æ"]), synth.say_phonemes(["t", "ə"])],
        pause_s=0.55,
    )
    clips = {
        "short word": w_cat,
        "medium clip": w_ship,
        "paused 3-sound": w_paused,
    }
    engine_cuda.recognize_array(w_cat, 16000)  # warmup
    for name, wav in clips.items():
        runs = [engine_cuda.recognize_array(wav, 16000).inference_ms for _ in range(3)]
        print(f"  CUDA fp32 | {name:15s} ({len(wav)/16000:.2f}s): median {np.median(runs):5.1f} ms")

    engine_cpu = speech_engine.PaskettiPhoneticEngine(device="cpu", local_files_only=True)
    engine_cpu.load()
    print(f"  CPU load time: {engine_cpu.status()['load_time_s']}s")
    engine_cpu.recognize_array(w_cat, 16000)  # warmup
    for name, wav in clips.items():
        runs = [engine_cpu.recognize_array(wav, 16000).inference_ms for _ in range(2)]
        print(f"  CPU  fp32 | {name:15s} ({len(wav)/16000:.2f}s): median {np.median(runs):5.1f} ms")


def main() -> None:
    synth = PiperLocalSynth()
    try:
        engine = speech_engine.PaskettiPhoneticEngine(device="cuda", local_files_only=True)
        engine.load()
        print(f"Engine status: {engine.status()}")
        eval_whole_words(engine, synth)
        eval_wrong_words(engine, synth)
        eval_sounding_out(engine, synth)
        eval_self_correction_and_flask_e2e(engine, synth)
        eval_whisper_comparison(synth)
        eval_latency_gpu_vs_cpu(engine, synth)
    finally:
        synth.close()


if __name__ == "__main__":
    main()
