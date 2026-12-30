"""In-process HTTP contract tests. No external models, files or sockets."""
import json
import os
import unittest
from unittest.mock import patch

from local_ocr import LocalError, MODELS, omlx, request


class LocalTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"OMLX_API_KEY": "private-test-key"})
        env.start()
        self.addCleanup(env.stop)
        mock = patch("local_ocr.HTTPConnection")
        self.factory = mock.start()
        self.addCleanup(mock.stop)
        self.conn = self.factory.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200

    def replies(self, backend="glm", finish="stop", model=None):
        advertised = MODELS[backend][1]
        self.response.read.side_effect = [
            b'{"version":"fixture-runtime"}',
            json.dumps({"data": [{"id": advertised}]}).encode(),
            json.dumps({"model": model or advertised, "choices": [
                {"message": {"content": "Answer"}, "finish_reason": finish}]}).encode()]

    def test_both_models_loopback_and_header_only(self):
        for backend in MODELS:
            self.replies(backend)
            receipt = omlx(b"png", backend, 150)
            self.factory.assert_called_with("127.0.0.1", 8000, timeout=120)
            method, path, body, headers = self.conn.request.call_args.args
            self.assertEqual((method, path), ("POST", "/v1/chat/completions"))
            self.assertEqual(headers["Authorization"], "Bearer private-test-key")
            self.assertNotIn(b"private-test-key", body)
            self.assertNotIn("private-test-key", json.dumps(receipt))
            self.assertEqual(receipt["model"], MODELS[backend][1])
            self.assertEqual(receipt["runtime"], "fixture-runtime")
            self.assertFalse(receipt["degenerate"])

    def test_reject_mismatched_model(self):
        self.replies(model="other")
        with self.assertRaises(LocalError):
            omlx(b"png", "glm", 150)

    def test_redirect_not_followed(self):
        self.response.status = 302
        with self.assertRaises(LocalError):
            request("/v1/models")
        self.assertEqual(self.conn.request.call_count, 1)

    def test_reject_echoed_credentials(self):
        self.response.read.return_value = b'{"message":"private-test-key"}'
        with self.assertRaises(LocalError) as failure:
            request("/v1/models")
        self.assertNotIn("private-test-key", str(failure.exception))

    def test_version_and_model_required_before_upload(self):
        self.response.read.side_effect = [b'{}', b'{"version":"fixture"}', b'{"data":[]}']
        for _ in range(2):
            with self.assertRaises(LocalError):
                omlx(b"png", "glm", 150)
        self.assertTrue(all(call.args[0] == "GET" for call in self.conn.request.call_args_list))

    def test_truncation_quarantined(self):
        self.replies(finish="length")
        self.assertTrue(omlx(b"png", "glm", 150)["degenerate"])

    def test_escaped_key_echo_is_rejected_before_scoring(self):
        key = 'fixture"test-key'
        with patch.dict(os.environ, {"OMLX_API_KEY": key}):
            self.response.read.return_value = json.dumps({"choices":[{"content":key}]}).encode()
            with self.assertRaises(LocalError) as failure:
                request("/v1/models")
            self.assertNotIn(key, str(failure.exception))

    def test_model_must_not_be_a_url(self):
        with self.assertRaises(LocalError):
            omlx(b"png", "glm", 150, model="https://invalid.example/model")
        self.factory.assert_not_called()

    def test_receipt_metadata_cannot_carry_url_or_header(self):
        from run import validate
        self.replies()
        r = omlx(b"png", "glm", 150)
        for change in [dict(model="https://invalid.example"), dict(runtime="Bearer dummy"),
                       dict(quant="8bit\nheader"), dict(engine=" Cloud.fake")]:
            with self.assertRaises(ValueError):
                validate(dict(r, **change))
