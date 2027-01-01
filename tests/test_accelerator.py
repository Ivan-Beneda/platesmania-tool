"""Overenie voľby zariadenia bez načítania modelov a bez sieťového pripojenia."""

import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from app import accelerator, config, recognize


class AcceleratorTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(config.cfg, "data", copy.deepcopy(config.DEFAULTS)))
        self.enterContext(patch.multiple(recognize, _alpr=None, _alpr_key=None, _runtime={}))
        self.hardware = {"candidate": accelerator.CUDA, "cpu_count": 24, "gpu_name": "Test",
                         "vram_mb": 8192, "available": True}
        self.enterContext(patch.object(accelerator, "hardware", return_value=self.hardware))
        self.ram = SimpleNamespace(available=64 * 1024**3)
        self.enterContext(patch.object(accelerator.psutil, "virtual_memory", return_value=self.ram))

    def test_worker_count_respects_cpu_memory_and_user_limit(self):
        self.assertEqual(accelerator.worker_count(), 12)
        self.assertEqual(accelerator.worker_count(3), 3)
        self.hardware["cpu_count"] = 4
        self.assertEqual(accelerator.worker_count(), 2)
        self.ram.available = 512 * 1024**2
        self.assertEqual(accelerator.worker_count(200), 1)

    def test_gpu_failure_reuses_cpu_instead_of_retrying_every_photo(self):
        cpu = object()
        with patch.object(accelerator, "_preload"), \
                patch.object(recognize, "_build_alpr", side_effect=[RuntimeError("GPU"), cpu]) as build:
            self.assertFalse(recognize.device_info()["ready"])
            self.assertIs(recognize.get_alpr(use_gpu=True), cpu)
            self.assertIs(recognize.get_alpr(use_gpu=True), cpu)
            self.assertEqual([call.args[1] for call in build.call_args_list], [accelerator.CUDA, accelerator.CPU])
            info = recognize.device_info()
            self.assertFalse(info["gpu"])
            self.assertTrue(info["ready"])
            self.assertTrue(info["reason"])

    def test_force_cpu_never_loads_cuda(self):
        with patch.object(accelerator, "_preload") as preload, patch.object(recognize, "_build_alpr"):
            recognize.get_alpr(use_gpu=False)
            preload.assert_not_called()
            self.assertEqual(recognize.device_info()["provider"], accelerator.CPU)

    def test_exif_orientation_is_consistent_for_jpeg_and_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "otočená.jpg"
            metadata = Image.Exif()
            metadata[274] = 6
            Image.new("RGB", (240, 160), "red").save(path, exif=metadata)
            arr, small = recognize.load_image(str(path))
            self.assertEqual(arr.shape, (240, 160, 3))
            self.assertEqual(small.size, (160, 240))
            self.assertGreater(int(arr[0, 0, 2]), 240)
            self.assertIsNone(recognize.load_image(str(path), need_pixels=False)[0])
            self.assertIsNone(recognize.load_image(str(path), need_small=False)[1])


if __name__ == "__main__":
    unittest.main()
