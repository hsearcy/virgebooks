"""Local phonetic speech recognition engine for VirgeBooks.

Runs `drivendata/pasketti-phonetic` (WavLM-large CTC) 100% locally in memory:
  - No external or paid speech APIs.
  - No audio recordings are written to disk or retained after inference.
  - Loads in fp32 (as required by the model card — WavLM relative position bias
    can produce NaNs in fp16/bf16).
  - Uses CUDA when available and falls back to CPU automatically.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import io
import os
import threading
import time
from typing import Dict, Optional, Tuple

import numpy as np

DEFAULT_MODEL_ID = os.environ.get(
    "VB_PHONETIC_MODEL", "drivendata/pasketti-phonetic"
).strip()
DEFAULT_DEVICE = os.environ.get("VB_SPEECH_DEVICE", "auto").strip().lower()
TARGET_SAMPLE_RATE = 16000
MAX_AUDIO_SECONDS = 20.0
MIN_AUDIO_SECONDS = 0.08
SILENCE_RMS_THRESHOLD = 0.0025
SILENCE_PEAK_RMS_THRESHOLD = 0.007


@dataclass
class RecognitionOutput:
    ipa: str
    frame_probs: Dict[str, float] = field(default_factory=dict)
    inference_ms: float = 0.0
    audio_duration_ms: float = 0.0
    rms: float = 0.0
    is_silent: bool = False
    device: str = "unknown"
    model_id: str = DEFAULT_MODEL_ID

    def to_dict(self) -> dict:
        return asdict(self)


def decode_wav_bytes(audio_bytes: bytes) -> Tuple[np.ndarray, int]:
    """Decode WAV/FLAC/OGG audio bytes in memory to mono float32 numpy array."""
    import soundfile as sf

    with io.BytesIO(audio_bytes) as buf:
        data, sr = sf.read(buf, dtype="float32", always_2d=True)
    # Mix down to mono
    mono = data.mean(axis=1).astype(np.float32, copy=False)
    return mono, int(sr)


def resample_to_16k(audio: np.ndarray, sample_rate: int) -> np.ndarray:
    """Resample mono float32 audio to 16 kHz if needed."""
    if sample_rate == TARGET_SAMPLE_RATE or audio.size == 0:
        return audio.astype(np.float32, copy=False)
    from math import gcd
    from scipy.signal import resample_poly

    g = gcd(int(sample_rate), TARGET_SAMPLE_RATE)
    up = TARGET_SAMPLE_RATE // g
    down = int(sample_rate) // g
    resampled = resample_poly(audio, up, down)
    return resampled.astype(np.float32, copy=False)


def prepare_audio(
    audio: np.ndarray, sample_rate: int = TARGET_SAMPLE_RATE
) -> Tuple[np.ndarray, float, float]:
    """Ensure 16 kHz mono float32 audio, clip to MAX_AUDIO_SECONDS.

    Returns (wav, clip_rms, peak_frame_rms). Using peak_frame_rms prevents
    short crisp unvoiced stops (/p/, /t/, /k/) surrounded by silence from
    being discarded as silent by clip-wide RMS averaging.
    """
    wav = resample_to_16k(np.asarray(audio, dtype=np.float32).reshape(-1), sample_rate)
    max_samples = int(MAX_AUDIO_SECONDS * TARGET_SAMPLE_RATE)
    if wav.size > max_samples:
        wav = wav[-max_samples:]
    if wav.size == 0:
        return wav, 0.0, 0.0
    # Remove tiny DC offset before RMS check
    wav = wav - float(np.mean(wav))
    rms = float(np.sqrt(np.mean(wav * wav)))
    # Peak 25 ms frame RMS (400 samples at 16 kHz)
    win = 400
    if wav.size <= win:
        peak_rms = rms
    else:
        n_frames = wav.size // win
        frames = wav[: n_frames * win].reshape(n_frames, win)
        peak_rms = float(np.sqrt(np.max(np.mean(frames * frames, axis=1))))
    return wav, rms, peak_rms


class PaskettiPhoneticEngine:
    """Thread-safe local wrapper around drivendata/pasketti-phonetic."""

    def __init__(
        self,
        model_id: str = DEFAULT_MODEL_ID,
        device: str = DEFAULT_DEVICE,
        local_files_only: bool = False,
    ) -> None:
        self.model_id = model_id
        self.requested_device = device
        self.local_files_only = local_files_only

        self._lock = threading.Lock()
        self._processor = None
        self._model = None
        self._device: Optional[str] = None
        self._id_to_token: Dict[int, str] = {}
        self._pad_id: int = 0
        self._delim_id: int = 1
        self._load_time_s: Optional[float] = None
        self._loading: bool = False
        self._last_error: Optional[str] = None

    def _resolve_device(self) -> str:
        import torch

        if self.requested_device == "cpu":
            return "cpu"
        if self.requested_device == "cuda":
            if not torch.cuda.is_available():
                raise RuntimeError("VB_SPEECH_DEVICE=cuda requested, but CUDA is unavailable.")
            return "cuda"
        return "cuda" if torch.cuda.is_available() else "cpu"

    def status(self) -> dict:
        deps_ok = True
        cuda_available = False
        gpu_name = None
        try:
            import torch
            import transformers  # noqa: F401

            cuda_available = torch.cuda.is_available()
            if cuda_available:
                gpu_name = torch.cuda.get_device_name(0)
        except ImportError:
            deps_ok = False

        return {
            "available": deps_ok,
            "loaded": self._model is not None,
            "loading": self._loading,
            "model_id": self.model_id,
            "device": self._device or ("cuda" if cuda_available else "cpu"),
            "cuda_available": cuda_available,
            "gpu_name": gpu_name,
            "load_time_s": round(self._load_time_s, 2) if self._load_time_s is not None else None,
            "audio_retained": False,
            "local_only": True,
            "error": self._last_error,
        }

    def load(self) -> None:
        """Load processor and WavLMForCTC weights in fp32 (idempotent, thread-safe)."""
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            self._loading = True
            self._last_error = None
            try:
                t0 = time.perf_counter()
                import torch
                from transformers import Wav2Vec2Processor, WavLMForCTC

                device = self._resolve_device()
                # Prefer local cache first so normal runs never require internet;
                # fall back to downloading from Hugging Face if not yet cached.
                try:
                    processor = Wav2Vec2Processor.from_pretrained(
                        self.model_id, local_files_only=True
                    )
                    model = WavLMForCTC.from_pretrained(
                        self.model_id, local_files_only=True
                    )
                except OSError:
                    if self.local_files_only:
                        raise
                    processor = Wav2Vec2Processor.from_pretrained(self.model_id)
                    model = WavLMForCTC.from_pretrained(self.model_id)

                # IMPORTANT: Keep fp32! Model card warns WavLM relative position bias
                # can produce NaNs under fp16/bf16.
                model = model.to(dtype=torch.float32, device=device).eval()

                vocab = processor.tokenizer.get_vocab()
                self._id_to_token = {int(v): k for k, v in vocab.items()}
                self._pad_id = int(processor.tokenizer.pad_token_id or 0)
                self._delim_id = int(vocab.get("|", 1))
                self._processor = processor
                self._model = model
                self._device = device
                self._load_time_s = time.perf_counter() - t0
            except Exception as exc:
                self._last_error = str(exc)
                raise
            finally:
                self._loading = False

    def recognize_array(
        self, audio: np.ndarray, sample_rate: int = TARGET_SAMPLE_RATE
    ) -> RecognitionOutput:
        """Run phonetic CTC recognition on an in-memory float32 waveform."""
        wav, rms, peak_rms = prepare_audio(audio, sample_rate)
        duration_ms = (wav.size / TARGET_SAMPLE_RATE) * 1000.0

        if (
            wav.size < int(MIN_AUDIO_SECONDS * TARGET_SAMPLE_RATE)
            or (rms < SILENCE_RMS_THRESHOLD and peak_rms < SILENCE_PEAK_RMS_THRESHOLD)
        ):
            return RecognitionOutput(
                ipa="",
                frame_probs={},
                inference_ms=0.0,
                audio_duration_ms=round(duration_ms, 1),
                rms=round(rms, 5),
                is_silent=True,
                device=self._device or self.requested_device,
                model_id=self.model_id,
            )

        self.load()
        assert self._model is not None and self._processor is not None

        import torch

        with self._lock:
            t0 = time.perf_counter()
            inputs = self._processor(
                wav,
                sampling_rate=TARGET_SAMPLE_RATE,
                return_tensors="pt",
                padding=False,
            )
            input_values = inputs["input_values"].to(
                device=self._device, dtype=torch.float32
            )
            with torch.no_grad():
                logits = self._model(input_values=input_values).logits
                if self._device == "cuda":
                    torch.cuda.synchronize()
            inference_ms = (time.perf_counter() - t0) * 1000.0

            # Greedy CTC decode
            pred_ids = torch.argmax(logits, dim=-1)
            ipa = self._processor.batch_decode(pred_ids)[0].strip()

            # Compute peak non-blank probability per phone across frames for
            # acoustic fallback on soft child consonants.
            probs = torch.softmax(logits[0], dim=-1)
            max_probs = probs.max(dim=0).values.detach().cpu().numpy()
            frame_probs: Dict[str, float] = {}
            for tok_id, p_val in enumerate(max_probs):
                if tok_id in (self._pad_id, self._delim_id):
                    continue
                if p_val >= 0.08:
                    tok = self._id_to_token.get(tok_id)
                    if tok and not tok.startswith("<"):
                        frame_probs[tok] = round(float(p_val), 4)

        return RecognitionOutput(
            ipa=ipa,
            frame_probs=frame_probs,
            inference_ms=round(inference_ms, 1),
            audio_duration_ms=round(duration_ms, 1),
            rms=round(rms, 5),
            is_silent=False,
            device=self._device or "cpu",
            model_id=self.model_id,
        )

    def recognize_wav_bytes(self, audio_bytes: bytes) -> RecognitionOutput:
        """Decode WAV bytes in memory and run phonetic recognition (no disk writes)."""
        wav, sr = decode_wav_bytes(audio_bytes)
        return self.recognize_array(wav, sample_rate=sr)


# Shared lazy singleton for the Flask app.
_engine: Optional[PaskettiPhoneticEngine] = None
_engine_lock = threading.Lock()


def get_engine() -> PaskettiPhoneticEngine:
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                _engine = PaskettiPhoneticEngine()
    return _engine
