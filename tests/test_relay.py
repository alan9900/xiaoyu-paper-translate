"""Exercise the installed PDFMathTranslate and BabelDOC adapters without a network."""

import json
import os
import tempfile
import unittest
from importlib.util import find_spec
from unittest.mock import patch

import httpx


@unittest.skipUnless(find_spec("pdf2zh_next"), "Install project dependencies to test the cloud adapter")
class RelayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Importing the engine opens its SQLite cache in the user's home directory.
        home = cls.enterClassContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))
        cls.enterClassContext(patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}))
        from pdf2zh_next.translator.cache import db

        cls.addClassCleanup(db.close)

    def service(self, *responses):
        from babeldoc.rust_translation_service import RustTranslatorService
        from pdf2zh_next.config.model import SettingsModel, TranslationSettings
        from pdf2zh_next.config.translate_engine_model import SiliconFlowFreeSettings

        from free_cloud import FreeCloudTranslator, QPSRateLimiter

        self.requests = []
        self.errors = []

        def relay(request):
            if request.method == "GET":
                self.assertTrue(request.url.path.endswith("/config"))
                return httpx.Response(200, json={"qps": 4, "max_pool_size": 8, "status": "ok"})
            self.requests.append(request)
            self.assertLessEqual(len(self.requests), len(responses), "Unexpected retry")
            return responses[len(self.requests) - 1]

        client = self.enterContext(httpx.Client(transport=httpx.MockTransport(relay)))
        settings = SettingsModel(
            translation=TranslationSettings(lang_in="en", lang_out="zh-CN", ignore_cache=True),
            translate_engine_settings=SiliconFlowFreeSettings(siliconflow_free_enable_json_mode=True),
        )
        with patch("httpx.Client", return_value=client):
            translator = FreeCloudTranslator(settings, QPSRateLimiter(4), self.errors.append)
        service = RustTranslatorService(translator)
        self.assertTrue(service.supports_llm())
        self.assertEqual(self.requests, [])
        return service

    def test_rate_limit_and_client_errors_stop_the_entire_document(self):
        for status in (429, 400, 401):
            with self.subTest(status=status):
                service = self.service(httpx.Response(status))
                with self.assertRaises(httpx.HTTPStatusError):
                    service.llm_translate("First paragraph")
                with self.assertRaises(RuntimeError):
                    service.llm_translate("Second paragraph")
                self.assertEqual(len(self.requests), 1)
                self.assertEqual(len(self.errors), 1)
                self.assertEqual(self.errors[0].response.status_code, status)

    def test_transient_failure_retries_once_and_preserves_json_mode(self):
        service = self.service(httpx.Response(503), httpx.Response(200, json={"content": "<think>x</think>你好"}))
        self.assertEqual(service.llm_translate("Hello", {"request_json_mode": True}), "你好")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.errors, [])
        for request in self.requests:
            self.assertEqual(json.loads(request.content), {"text": "Hello", "requestJsonMode": True})

    def test_repeated_server_failure_is_bounded(self):
        service = self.service(httpx.Response(502), httpx.Response(502))
        with self.assertRaises(httpx.HTTPStatusError):
            service.llm_translate("Hello")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(len(self.errors), 1)

    def test_empty_translation_is_rejected(self):
        service = self.service(httpx.Response(200, json={"content": "  "}))
        with self.assertRaises(ValueError):
            service.llm_translate("Hello")
        self.assertEqual(len(self.errors), 1)
        self.assertEqual(len(self.requests), 1)
