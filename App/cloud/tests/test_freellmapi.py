import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from matick_cloud import freellmapi


class FakeResponse:
    def __init__(self, value):
        self.value = json.dumps(value).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _limit):
        return self.value


class FakeOpener:
    def __init__(self, response):
        self.response = response
        self.request = None

    def open(self, request, timeout):
        self.request = request
        self.timeout = timeout
        return self.response


class FreeLLMAPISettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "freellmapi.json"
        self.client = freellmapi.FreeLLMAPI(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_config_uses_continue_key_without_returning_or_persisting_it(self):
        with patch.object(freellmapi, "_read_api_key", return_value=("secret-value", "Continue")):
            result = self.client.update({"active": True, "model": "auto:fast"})

        self.assertTrue(result["ready"])
        self.assertEqual(result["key_source"], "Continue")
        self.assertNotIn("secret-value", json.dumps(result))
        self.assertNotIn("secret-value", self.path.read_text(encoding="utf-8"))
        self.assertEqual(result["base_url"], freellmapi.DEFAULT_BASE_URL)

    def test_external_hosts_and_activation_without_a_key_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "hosts remotos"):
            self.client.update({"base_url": "https://api.example.com/v1"})
        with patch.object(freellmapi, "_read_api_key", return_value=("", "")):
            with self.assertRaisesRegex(ValueError, "FREELLMAPI_API_KEY"):
                self.client.update({"active": True})

    def test_catalog_is_authenticated_and_returns_only_available_safe_fields(self):
        opener = FakeOpener(FakeResponse({"data": [
            {"id": "auto", "name": "Automatic", "available": True, "context_length": 1000},
            {"id": "hidden", "available": False},
            {"id": "invalid model id", "available": True},
        ]}))
        with patch.object(freellmapi, "_read_api_key", return_value=("secret-value", "Continue")), \
                patch.object(freellmapi, "build_opener", return_value=opener):
            models = self.client.models(refresh=True)

        self.assertEqual([model["key"] for model in models], ["auto"])
        self.assertEqual(opener.request.get_header("Authorization"), "Bearer secret-value")
        self.assertIn("available=true", opener.request.full_url)
        self.assertEqual(models[0]["source"], "freellmapi")

    def test_chat_uses_selected_model_and_does_not_store_the_key(self):
        with patch.object(freellmapi, "_read_api_key", return_value=("secret-value", "Continue")):
            self.client.update({"active": True, "model": "auto"})
        messages = [{"role": "user", "content": "hola"}]
        expected = {"content": "respuesta"}
        with patch.object(freellmapi, "_read_api_key", return_value=("secret-value", "Continue")), \
                patch.object(freellmapi, "OpenAICompatibleProvider") as provider:
            provider.return_value.respond.return_value = expected
            result = self.client.respond(messages, {"temperature": 0.2}, turn_context="hora actual")

        provider.assert_called_once_with(freellmapi.DEFAULT_BASE_URL, "auto", "secret-value")
        provider.return_value.respond.assert_called_once_with(
            messages, {"temperature": 0.2}, system_prompt=None, turn_context="hora actual", timeout=180)
        self.assertIs(result, expected)
        self.assertNotIn("secret-value", self.path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
