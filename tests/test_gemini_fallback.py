"""Tests for Gemini audio/TTS model fallback early-stop behavior."""

import unittest
from unittest.mock import MagicMock, patch

from utils import ai_provider


def _resp(status, payload=None):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = payload or {}
    return r


def _ok_audio_payload(text="hello"):
    return {"candidates": [{"content": {"parts": [{"text": text}]}}]}


def _ok_tts_payload():
    import base64
    return {"candidates": [{"content": {"parts": [{
        "inline_data": {"data": base64.b64encode(b"RIFF" + b"\x00" * 40).decode()}
    }]}}]}


class GeminiFallbackTests(unittest.TestCase):
    def setUp(self):
        self.api_key = "test-key"

    # --- call_gemini_audio ---

    def test_audio_fatal_404_stops_after_first_model(self):
        with patch.object(ai_provider.requests, "post",
                          return_value=_resp(404)) as post:
            text, err = ai_provider.call_gemini_audio(
                self.api_key, "sys", b"audiodata", "audio/webm", "prompt")
        self.assertIsNone(text)
        self.assertEqual(post.call_count, 1)  # no fallback on 404
        self.assertEqual(err, "provider")

    def test_audio_fatal_400_stops_after_first_model(self):
        with patch.object(ai_provider.requests, "post",
                          return_value=_resp(400)) as post:
            _, err = ai_provider.call_gemini_audio(
                self.api_key, "sys", b"audiodata", "audio/webm", "prompt")
        self.assertEqual(post.call_count, 1)
        self.assertEqual(err, "provider")

    def test_audio_fatal_403_stops_after_first_model(self):
        with patch.object(ai_provider.requests, "post",
                          return_value=_resp(403)) as post:
            _, err = ai_provider.call_gemini_audio(
                self.api_key, "sys", b"audiodata", "audio/webm", "prompt")
        self.assertEqual(post.call_count, 1)
        self.assertEqual(err, "provider")

    def test_audio_429_falls_back_to_next_model(self):
        responses = [
            _resp(429),
            _resp(200, _ok_audio_payload("answer")),
        ]
        with patch.object(ai_provider.requests, "post",
                          side_effect=responses) as post:
            text, err = ai_provider.call_gemini_audio(
                self.api_key, "sys", b"audiodata", "audio/webm", "prompt")
        self.assertEqual(post.call_count, 2)
        self.assertEqual(text, "answer")
        self.assertIsNone(err)

    def test_audio_503_falls_back_to_next_model(self):
        responses = [_resp(503), _resp(200, _ok_audio_payload("ok"))]
        with patch.object(ai_provider.requests, "post",
                          side_effect=responses) as post:
            text, err = ai_provider.call_gemini_audio(
                self.api_key, "sys", b"audiodata", "audio/webm", "prompt")
        self.assertEqual(post.call_count, 2)
        self.assertEqual(text, "ok")
        self.assertIsNone(err)

    def test_audio_all_models_429_returns_quota(self):
        with patch.object(ai_provider.requests, "post",
                          return_value=_resp(429)) as post:
            text, err = ai_provider.call_gemini_audio(
                self.api_key, "sys", b"audiodata", "audio/webm", "prompt")
        self.assertIsNone(text)
        self.assertEqual(err, "quota")
        self.assertEqual(post.call_count, len(ai_provider.AUDIO_UNDERSTANDING_MODELS))

    # --- call_gemini_tts ---

    def test_tts_fatal_404_stops_after_first_model(self):
        with patch.object(ai_provider.requests, "post",
                          return_value=_resp(404)) as post:
            wav, err = ai_provider.call_gemini_tts(self.api_key, "hello")
        self.assertIsNone(wav)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(err, "provider")

    def test_tts_429_falls_back_to_next_model(self):
        responses = [_resp(429), _resp(200, _ok_tts_payload())]
        with patch.object(ai_provider.requests, "post",
                          side_effect=responses) as post:
            wav, err = ai_provider.call_gemini_tts(self.api_key, "hello")
        self.assertEqual(post.call_count, 2)
        self.assertIsNotNone(wav)
        self.assertTrue(wav.startswith(b"RIFF"))
        self.assertIsNone(err)

    def test_tts_all_models_503_returns_network(self):
        with patch.object(ai_provider.requests, "post",
                          return_value=_resp(503)) as post:
            wav, err = ai_provider.call_gemini_tts(self.api_key, "hello")
        self.assertIsNone(wav)
        self.assertEqual(err, "network")
        self.assertEqual(post.call_count, len(ai_provider.TTS_MODELS))


if __name__ == "__main__":
    unittest.main()
