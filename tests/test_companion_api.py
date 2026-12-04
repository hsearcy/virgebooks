"""Tests for VirgeBooks local reading companion Flask endpoints.

These test the HTTP API contract (planning, status, whole-word and chunk-by-chunk
matching, non-retention of audio) deterministically using dry-run JSON and a
lightweight stub engine for WAV uploads. Real model inference is exercised in
`scripts/eval_companion.py`.
"""

import io
import json
import os
import sys
import unittest
from unittest import mock

import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app  # noqa: E402
import phonics  # noqa: E402
import speech_engine  # noqa: E402
import tts_hints  # noqa: E402
import voice_profile  # noqa: E402


def _make_wav_bytes(duration_s: float = 0.5, sr: int = 16000) -> bytes:
    t = np.linspace(0, duration_s, int(sr * duration_s), endpoint=False, dtype=np.float32)
    wave = (0.15 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, wave, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


class CompanionApiTests(unittest.TestCase):
    def setUp(self):
        app.app.testing = True
        self.client = app.app.test_client()

    def test_status_reports_local_and_no_audio_retention(self):
        res = self.client.get("/api/companion/status")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertFalse(data["audio_retained"])
        self.assertTrue(data["local_only"])

    def test_plan_endpoint_groups_digraphs_and_silent_e(self):
        res = self.client.post(
            "/api/companion/plan",
            json={"sentence": "The ship has cake."},
        )
        self.assertEqual(res.status_code, 200)
        words = res.get_json()["words"]
        self.assertEqual([w["word"] for w in words], ["The", "ship", "has", "cake"])
        self.assertEqual([c["text"] for c in words[1]["chunks"]], ["sh", "i", "p"])
        cake_chunks = words[3]["chunks"]
        self.assertEqual([c["text"] for c in cake_chunks], ["c", "a", "k", "e"])
        self.assertTrue(cake_chunks[3]["is_silent"])
        self.assertEqual(cake_chunks[3]["partner_index"], 1)

    def test_recognize_dry_run_sounding_out_ship(self):
        # 1. "sh"
        r1 = self.client.post(
            "/api/companion/recognize",
            json={"word": "ship", "ipa": "ʃ", "lit_chunks": []},
        ).get_json()
        self.assertFalse(r1["audio_retained"])
        self.assertEqual(r1["match"]["lit_chunk_indices"], [0])
        self.assertFalse(r1["match"]["word_complete"])

        # 2. "i"
        r2 = self.client.post(
            "/api/companion/recognize",
            json={"word": "ship", "ipa": "ɪ", "lit_chunks": r1["match"]["lit_chunk_indices"]},
        ).get_json()
        self.assertEqual(r2["match"]["lit_chunk_indices"], [0, 1])

        # 3. "puh" -> all chunks lit, ready to blend (not complete yet)
        r3 = self.client.post(
            "/api/companion/recognize",
            json={"word": "ship", "ipa": "pə", "lit_chunks": r2["match"]["lit_chunk_indices"]},
        ).get_json()
        self.assertFalse(r3["match"]["word_complete"])
        self.assertEqual(r3["match"]["status"], "ready_to_blend")
        self.assertEqual(r3["match"]["lit_chunk_indices"], [0, 1, 2])

        # 4. Blended whole word "ship" -> word complete!
        r4 = self.client.post(
            "/api/companion/recognize",
            json={"word": "ship", "ipa": "ʃɪp", "lit_chunks": r3["match"]["lit_chunk_indices"]},
        ).get_json()
        self.assertTrue(r4["match"]["word_complete"])
        self.assertEqual(r4["match"]["lit_chunk_indices"], [0, 1, 2])

    def test_recognize_wav_upload_in_memory_without_disk_writes(self):
        fake_rec = speech_engine.RecognitionOutput(
            ipa="kæt",
            frame_probs={"k": 0.92, "æ": 0.95, "t": 0.88},
            inference_ms=42.0,
            audio_duration_ms=500.0,
            rms=0.1,
            is_silent=False,
            device="stub",
            model_id="stub",
        )
        fake_engine = mock.Mock()
        fake_engine.recognize_wav_bytes.return_value = fake_rec

        wav_bytes = _make_wav_bytes()
        with mock.patch.object(speech_engine, "get_engine", return_value=fake_engine):
            res = self.client.post(
                "/api/companion/recognize",
                data={
                    "word": "cat",
                    "lit_chunks": json.dumps([]),
                    "uncertain_count": "0",
                    "audio": (io.BytesIO(wav_bytes), "clip.wav"),
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertFalse(body["audio_retained"])
        self.assertTrue(body["match"]["word_complete"])
        self.assertEqual(body["match"]["match_type"], "whole_word")
        fake_engine.recognize_wav_bytes.assert_called_once()

    def test_spoken_hints_do_not_spoil_target_word(self):
        for word, chunk_idx in [("cat", 0), ("ship", 0), ("cake", 1), ("dog", 0), ("sun", 0)]:
            plan = phonics.plan_word(word)
            spoken = plan.chunks[chunk_idx].spoken_hint.lower()
            self.assertTrue(spoken, f"Expected spoken hint for {word}")
            self.assertNotIn(word, spoken, f"Spoken hint spoiled '{word}': {spoken}")
            self.assertNotIn(word, plan.blend_spoken_hint.lower())

    def test_tts_endpoint_falls_back_when_key_missing(self):
        with mock.patch.dict(os.environ, {"ELEVENLABS_API_KEY": ""}, clear=False):
            st = self.client.get("/api/companion/tts/status").get_json()
            self.assertFalse(st["configured"])
            self.assertEqual(st["provider"], "browser-fallback")

            res = self.client.post("/api/companion/tts", json={"text": "Try the snake sound!"})
            self.assertEqual(res.status_code, 503)
            self.assertEqual(res.get_json()["fallback"], "browser")

    def test_tts_endpoint_returns_mp3_and_caches_locally(self):
        import tempfile

        fake_mp3 = b"ID3FAKE_ELEVENLABS_MP3_BYTES"

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return fake_mp3

        with tempfile.TemporaryDirectory() as tmpdir:
            with (
                mock.patch.object(tts_hints, "CACHE_DIR", tmpdir),
                mock.patch.dict(os.environ, {"ELEVENLABS_API_KEY": "test-key"}, clear=False),
                mock.patch("urllib.request.urlopen", return_value=_FakeResp()) as mock_open,
            ):
                r1 = self.client.post("/api/companion/tts", json={"text": "Make the quiet shhh sound!"})
                self.assertEqual(r1.status_code, 200)
                self.assertEqual(r1.mimetype, "audio/mpeg")
                self.assertEqual(r1.data, fake_mp3)
                self.assertEqual(r1.headers.get("X-TTS-Cache"), "miss")
                self.assertEqual(mock_open.call_count, 1)

                # Second call serves from local cache with zero extra API calls
                r2 = self.client.post("/api/companion/tts", json={"text": "Make the quiet shhh sound!"})
                self.assertEqual(r2.status_code, 200)
                self.assertEqual(r2.data, fake_mp3)
                self.assertEqual(r2.headers.get("X-TTS-Cache"), "hit")
                self.assertEqual(mock_open.call_count, 1)

    def test_voice_calibration_learns_plausible_sound_and_rejects_unrelated_noise(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            prof_path = os.path.join(tmpdir, ".voice_profile.json")
            with mock.patch.object(voice_profile, "PROFILE_PATH", prof_path):
                # Before calibration: 'θ' alone does NOT meet the single-chunk threshold for 's' in "sun"
                r_before = self.client.post(
                    "/api/companion/recognize",
                    json={"word": "sun", "ipa": "θ", "lit_chunks": []},
                ).get_json()
                self.assertEqual(r_before["match"]["lit_chunk_indices"], [])

                # Calibrate 's' with a frontal-lisp child pronunciation 'θ' -> accepted!
                cal_ok = self.client.post(
                    "/api/companion/profile/calibrate",
                    json={"target_kind": "phone", "target_value": "s", "ipa": "θ", "item_id": "s"},
                ).get_json()
                self.assertTrue(cal_ok["calibration"]["accepted"])
                self.assertFalse(cal_ok["audio_retained"])

                # Now 'θ' lights 's' in "sun"!
                r_after = self.client.post(
                    "/api/companion/recognize",
                    json={"word": "sun", "ipa": "θ", "lit_chunks": []},
                ).get_json()
                self.assertEqual(r_after["match"]["lit_chunk_indices"], [0])

                # Unrelated noise/giggle ('m') during 's' calibration MUST be rejected
                cal_bad = self.client.post(
                    "/api/companion/profile/calibrate",
                    json={"target_kind": "phone", "target_value": "s", "ipa": "m"},
                ).get_json()
                self.assertFalse(cal_bad["calibration"]["accepted"])

                # Calibrate soft blank 'p' (frame_probs={'p': 0.16}) -> lowers 'p' rescue floor
                cal_p = self.client.post(
                    "/api/companion/profile/calibrate",
                    json={"target_kind": "phone", "target_value": "p", "ipa": "", "frame_probs": {"p": 0.16}},
                ).get_json()
                self.assertTrue(cal_p["calibration"]["accepted"])

                r_soft_p = self.client.post(
                    "/api/companion/recognize",
                    json={"word": "pig", "ipa": "", "frame_probs": {"p": 0.15}, "lit_chunks": []},
                ).get_json()
                self.assertEqual(r_soft_p["match"]["lit_chunk_indices"], [0])

                # Reset clears profile cleanly
                res_del = self.client.delete("/api/companion/profile").get_json()
                self.assertEqual(res_del["profile"]["samples_accepted"], 0)
                self.assertEqual(res_del["profile"]["phone_boosts"], {})

    def test_passive_learn_endpoint_updates_profile_safely(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            prof_path = os.path.join(tmpdir, ".voice_profile.json")
            with mock.patch.object(voice_profile, "PROFILE_PATH", prof_path):
                res = self.client.post(
                    "/api/companion/profile/learn",
                    json={"word": "sun", "chunk_index": 0, "ipa": "θ", "frame_probs": {"θ": 0.9}},
                ).get_json()
                self.assertTrue(res["calibration"]["accepted"])
                self.assertIn("s", res["calibration"]["profile"]["phone_boosts"])
                self.assertFalse(res["audio_retained"])


if __name__ == "__main__":
    unittest.main()
