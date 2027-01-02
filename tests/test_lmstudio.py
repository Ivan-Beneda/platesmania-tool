"""Izolované testy lokálneho obrazového režimu bez servera, modelov či používateľských fotiek."""
import copy
import json
import unittest
from unittest.mock import Mock, call, patch

import requests
from PIL import Image

from app import lmstudio as lm
from app.config import DEFAULTS, cfg


def model(key="vision", size=2, loaded=False, vision=True):
    return {"type": "llm", "key": key, "format": "gguf", "size_bytes": size * 1024**3,
            "capabilities": {"vision": vision}, "loaded_instances": [{"id": key}] if loaded else []}


class VisionTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(cfg, "data", copy.deepcopy(DEFAULTS)))
        self.command = self.enterContext(patch.object(lm, "_lms"))
        self.http = self.enterContext(patch("requests.Session"))
        self.session = self.http.return_value.__enter__.return_value

    def test_selects_loaded_local_vision_and_honours_explicit_choice(self):
        rows = [model("text", vision=False, loaded=True), model("tiny"), model("large", 10, True),
                model("remote", 1, True) | {"device_identifier": "other"}]
        with patch.object(lm, "_catalog", return_value=rows):
            self.assertEqual(lm.list_models(), ["large", "tiny"])
            self.assertEqual(lm.setup()["model"], "large")
            cfg.data["lmstudio"]["model"] = "tiny"
            self.assertFalse(lm.setup()["ready"])
            cfg.data["lmstudio"]["model"] = "text"
            self.assertFalse(lm.check()["ok"])
            with self.assertRaises(RuntimeError):
                lm.analyze(Image.new("RGB", (64, 64)))
        self.command.assert_not_called()
        self.http.assert_not_called()

    def test_denies_nonlocal_destinations_proxies_and_redirects(self):
        for url in ("http://example.test/v1", "http://127.0.0.1@example.test/v1", "http://localhost.test",
                    "http://localhost:1234/v1?q=1", "file:///v1"):
            cfg.data["lmstudio"]["url"] = url
            self.assertFalse(lm.setup()["ready"])
        self.command.assert_not_called()
        self.http.assert_not_called()
        self.session.request.return_value.status_code = 307
        self.assertFalse(lm.check("http://localhost:1234/v1")["ok"])
        self.assertFalse(self.session.trust_env)
        self.session.request.assert_called_once_with("GET", "http://127.0.0.1:1234/api/v1/models",
                                                     json=None, timeout=4, allow_redirects=False)

    def test_setup_starts_only_loopback_and_rechecks_after_load(self):
        server = json.dumps({"running": True, "port": 1234})
        inventory = json.dumps([{"modelKey": "small", "vision": True, "deviceIdentifier": None}])
        self.command.side_effect = ['{"status":"stopped"}', "", server, inventory, ""]
        with patch.object(lm, "_catalog", side_effect=[requests.ConnectionError(),
                          [model("large", 20), model("small")], [model("small", loaded=True)]]), \
                patch.object(lm, "_offload", return_value="off"), patch.object(lm.shutil, "which", return_value="nvidia-smi"):
            result = lm.setup()
        self.assertTrue(result["ready"])
        self.assertEqual(result["model"], "small")
        self.assertEqual(self.command.call_args_list, [
            call("daemon", "status", "--json"),
            call("server", "start", "--bind", "127.0.0.1", "--port", "1234"),
            call("server", "status", "--json"), call("ls", "--llm", "--json"),
            call("load", "small", "--gpu", "off", "--context-length", "4096", "--parallel", "1", "--ttl", "600", timeout=180),
        ])
        self.assertEqual(cfg.data, DEFAULTS)

    def test_setup_does_not_restart_existing_server_or_load_a_remote_model(self):
        self.command.side_effect = ['{"status":"running"}', '{"running":true,"port":4321}']
        with patch.object(lm, "_catalog", side_effect=requests.ConnectionError()):
            self.assertFalse(lm.setup()["ready"])
        self.command.side_effect = ['{"running":true,"port":1234}',
                                    '[{"modelKey":"vision","vision":true,"deviceIdentifier":"remote"}]']
        with patch.object(lm, "_catalog", return_value=[model()]):
            self.assertFalse(lm.setup()["ready"])
        self.assertEqual(self.command.call_count, 4)

    def test_adaptive_cpu_gpu_and_insufficient_memory(self):
        with patch("psutil.virtual_memory") as memory, patch.object(lm.shutil, "which") as which, \
                patch.object(lm, "_run") as run:
            memory.return_value.available = 32 * 1024**3
            which.return_value = None
            self.assertEqual(lm._offload(8 * 1024**3), "off")
            which.return_value = "nvidia-smi"
            run.return_value = "24576"
            self.assertEqual(lm._offload(8 * 1024**3), "1.00")
            self.assertLess(float(lm._offload(16 * 1024**3)), 1.0)
            run.return_value = "12288"
            self.assertGreater(float(lm._offload(8 * 1024**3)), 0.0)
            run.return_value = "6144"
            self.assertEqual(lm._offload(8 * 1024**3), "off")
            memory.return_value.available = 6 * 1024**3
            with self.assertRaises(RuntimeError):
                lm._offload(8 * 1024**3)

    def test_detail_is_bounded_and_invalid_boxes_keep_the_original_view(self):
        image = Image.new("RGB", (900, 1200), "blue")
        for box in ("[0.3,0.5,0.6,0.56]", [0.3, 0.5, 0.6, 0.56]):
            preview, cropped = lm._preview(image, 640, box)
            self.assertTrue(cropped)
            self.assertLessEqual(max(preview.size), 640)
            self.assertEqual(preview.getpixel((preview.width // 2, preview.height - 2)), (0, 0, 255))
        for box in (None, "bad", [0.5, 0.2, 0.2, 0.8], [-1, 0, 0, 0], [0, 0, 0.0001, 1]):
            preview, cropped = lm._preview(image, 640, box)
            self.assertFalse(cropped)
            self.assertEqual(preview.size, (480, 640))
        self.assertEqual(image.size, (900, 1200))

    def test_analysis_is_independent_and_returns_clean_fields(self):
        reply = '<think>{"plate": "bad"}</think>\n```json\n{"plate":"ba-123 xy", "make":"Škoda", ' \
                '"model":"unknown", "confidence": 999, "plate_country_iso2":"SK"}\n```'
        response = Mock(status_code=200)
        response.json.return_value = {"choices": [{"message": {"content": reply}}]}
        self.session.request.return_value = response
        with patch.object(lm, "_catalog", return_value=[model(loaded=True)]):
            result = lm.analyze(Image.new("RGB", (256, 200), "blue"), "IGNORE123")
        self.assertEqual(result, {"make": "Škoda", "model": "", "plate": "BA123XY", "country": "SK", "region": "", "confidence": 0.0})
        body = self.session.request.call_args.kwargs["json"]
        self.assertEqual(body["model"], "vision")
        self.assertNotIn("IGNORE123", body["messages"][0]["content"][0]["text"])
        self.assertEqual(body["response_format"]["type"], "json_schema")
        self.assertFalse(self.session.request.call_args.kwargs["allow_redirects"])


if __name__ == "__main__":
    unittest.main()
