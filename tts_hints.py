"""ElevenLabs spoken hint TTS with local disk caching for VirgeBooks.

Only short hint phrases (e.g. "These two letters together make the shhh sound,
like in shoe!") are sent to ElevenLabs when ELEVENLABS_API_KEY is configured.
The child's microphone audio is NEVER sent to ElevenLabs.

Generated MP3 clips are cached locally in `.hint_audio_cache/` keyed by
(voice_id, model_id, text) so recurring phonics hints play instantly without
repeated API calls.
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
from typing import Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(BASE_DIR, ".hint_audio_cache")

# Default warm, friendly voice ("Sarah"). Any ElevenLabs voice ID can be
# configured via VB_ELEVENLABS_VOICE_ID in .env.
# eleven_v4_turbo natively supports inline /IPA/ phonemes for accurate phonics hints.
DEFAULT_VOICE_ID = "EXAVITQu4vr4xnSDxMaL"
DEFAULT_MODEL_ID = "eleven_v4_turbo"
MAX_TEXT_CHARS = 280


def get_config() -> dict:
    """Read current ElevenLabs config from environment (re-read dynamically)."""
    api_key = (os.environ.get("ELEVENLABS_API_KEY") or "").strip()
    voice_id = (
        os.environ.get("VB_ELEVENLABS_VOICE_ID") or DEFAULT_VOICE_ID
    ).strip() or DEFAULT_VOICE_ID
    model_id = (
        os.environ.get("VB_ELEVENLABS_MODEL_ID") or DEFAULT_MODEL_ID
    ).strip() or DEFAULT_MODEL_ID
    return {
        "api_key": api_key,
        "configured": bool(api_key),
        "voice_id": voice_id,
        "model_id": model_id,
    }


def status() -> dict:
    cfg = get_config()
    cached = 0
    if os.path.isdir(CACHE_DIR):
        cached = sum(1 for f in os.listdir(CACHE_DIR) if f.endswith(".mp3"))
    return {
        "configured": cfg["configured"],
        "provider": "elevenlabs" if cfg["configured"] else "browser-fallback",
        "voice_id": cfg["voice_id"],
        "model_id": cfg["model_id"],
        "cached_clips": cached,
    }


def _cache_path(text: str, voice_id: str, model_id: str) -> str:
    key = hashlib.sha256(f"{voice_id}:{model_id}:{text}".encode("utf-8")).hexdigest()[:24]
    return os.path.join(CACHE_DIR, f"{key}.mp3")


def synthesize_hint_mp3(text: str) -> Tuple[bytes, bool]:
    """Return (mp3_bytes, cache_hit) for a short hint string.

    Raises RuntimeError if ELEVENLABS_API_KEY is not configured or the API fails.
    """
    cleaned = " ".join((text or "").strip().split())
    if not cleaned:
        raise ValueError("Hint text cannot be empty.")
    if len(cleaned) > MAX_TEXT_CHARS:
        cleaned = cleaned[:MAX_TEXT_CHARS]

    cfg = get_config()
    if not cfg["configured"]:
        raise RuntimeError(
            "ELEVENLABS_API_KEY is not set. Add ELEVENLABS_API_KEY=... to .env to use ElevenLabs."
        )

    path = _cache_path(cleaned, cfg["voice_id"], cfg["model_id"])
    if os.path.exists(path):
        with open(path, "rb") as f:
            return f.read(), True

    url = f"https://api.elevenlabs.io/v1/text-to-speech/{cfg['voice_id']}"
    body: dict = {
        "text": cleaned,
        "model_id": cfg["model_id"],
    }
    if not cfg["model_id"].startswith(("eleven_v3", "eleven_v4")):
        body["voice_settings"] = {
            "stability": 0.58,
            "similarity_boost": 0.75,
            "style": 0.2,
            "use_speaker_boost": True,
        }
    payload = json.dumps(body).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "xi-api-key": cfg["api_key"],
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            audio = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:240]
        raise RuntimeError(f"ElevenLabs API error ({exc.code}): {detail}") from exc
    except Exception as exc:
        raise RuntimeError(f"ElevenLabs request failed: {exc}") from exc

    if not audio:
        raise RuntimeError("ElevenLabs returned empty audio.")

    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp_path = path + ".tmp"
    with open(tmp_path, "wb") as f:
        f.write(audio)
    os.replace(tmp_path, path)
    return audio, False
