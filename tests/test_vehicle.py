"""Lokálne testy modelov vozidiel bez používateľských fotografií alebo siete."""
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import vehicle


class VehicleRecognition(unittest.TestCase):
    def test_missing_models_do_not_require_download(self):
        with TemporaryDirectory() as folder, patch.object(vehicle, "_ROOT", Path(folder)):
            self.assertFalse(vehicle.status()["ready"])
            self.assertFalse(vehicle.predict(Image.new("RGB", (240, 240)))["make"])

    def test_views_follow_plate_and_stay_inside(self):
        img = Image.new("RGB", (1000, 600), "white")
        crops = vehicle._views(img, [.92, .78, 1., .8])
        self.assertEqual(len(crops), 2)
        for crop in crops:
            self.assertEqual(crop.width, crop.height)
            self.assertEqual(crop.getextrema(), ((255, 255),) * 3)
        for invalid in ([], [0, 1], [.8, .2, .3, .7], [.50, .5, .51, .51], [-1, 0, 1, 1]):
            self.assertFalse(vehicle._views(img, invalid))

    def test_ambiguity_and_rejection(self):
        names = [("Škoda", "Fabia"), ("Škoda", "Octavia"), ("Honda", "Civic"), ("", "bus")]

        def result(*scores):
            p = vehicle._decision(names, [np.array(x) for x in scores], .8)
            return p["make"], p["model"]

        self.assertEqual(result([.95, .04, .01, 0]), ("Škoda", "Fabia"))
        self.assertEqual(result([.57, .41, .02, 0], [.45, .49, .06, 0]), ("Škoda", ""))
        self.assertEqual(result([.95, .04, .01, 0], [.03, .02, .95, 0]), ("", ""))
        self.assertEqual(result([.42, .05, .40, .13]), ("", ""))
        self.assertEqual(result([.02, .01, 0, .97]), ("", ""))

    def test_cpu_onnx_inference_if_installed(self):
        if not vehicle.status()["ready"]:
            self.skipTest("Lokálne váhy nie sú nainštalované.")
        euro, labels, _, names, vectors = vehicle._models(False)
        self.assertEqual(len(labels), 117)
        self.assertEqual(sum(bool(make) for make, _ in names), vehicle.status()["classes"])
        self.assertEqual(vectors.shape, (len(names), 768))
        output = euro.run(["logits"], {"images": np.zeros((1, 3, 224, 224), dtype=np.float32)})[0]
        self.assertEqual(output.shape, (1, 117))
        np.testing.assert_allclose(output[0, :3], [-1.0629, .08182, .35130], atol=.002)
        blank = Image.new("RGB", (480, 480), "white")
        self.assertEqual(vehicle.predict(blank, [.4, .6, .6, .65], use_gpu=False)["make"], "")


if __name__ == "__main__":
    unittest.main()
