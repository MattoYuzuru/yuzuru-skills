"""Network-free unit tests for local-model-discovery helpers (hub_leads.py & local_probe.py)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS_DIR))

import hub_leads  # noqa: E402
import local_probe  # noqa: E402


class LocalModelDiscoveryTests(unittest.TestCase):
    def test_cli_help_runs_without_network(self) -> None:
        for script in ("hub_leads.py", "local_probe.py"):
            proc = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / script), "--help"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_hub_leads_rejects_non_hf_origin(self) -> None:
        with self.assertRaises(ValueError):
            hub_leads._http_json("https://example.invalid/api/models", timeout=5)

    def test_hub_inspect_extracts_formats_license_and_weight_size(self) -> None:
        meta = {
            "id": "mlx-community/demo-q4",
            "sha": "abc123",
            "gated": False,
            "library_name": "mlx",
            "pipeline_tag": "text-generation",
            "downloads": 4200,
            "lastModified": "2026-12-01T00:00:00Z",
            "tags": ["mlx", "license:apache-2.0"],
        }
        tree = [
            {"type": "file", "path": "config.json", "size": 1024},
            {"type": "file", "path": "tokenizer.json", "size": 2048},
            {"type": "file", "path": "model-00001.safetensors", "size": 2 * 1024**3},
        ]
        with mock.patch.object(hub_leads, "_http_json", side_effect=[(meta, {}), (tree, {})]):
            res = hub_leads.inspect_repo("mlx-community/demo-q4", timeout=5)
        self.assertEqual(res["licenses"], ["apache-2.0"])
        self.assertIn("mlx", res["detected_formats"])
        self.assertIn("safetensors", res["detected_formats"])
        self.assertTrue(res["has_config_json"])
        self.assertTrue(res["has_tokenizer"])
        self.assertEqual(res["total_weight_gib"], 2.0)

    def test_local_probe_fit_distinguishes_comfortable_vs_unlikely(self) -> None:
        ok_fit = local_probe.estimate_fit(7.0, "q4", 8192, 16.0, ram_gib=32.0, overhead_ratio=0.2)
        self.assertEqual(ok_fit["verdict"], "fits_comfortably")
        self.assertEqual(ok_fit["evidence_level"], "estimate")

        too_big = local_probe.estimate_fit(70.0, "fp16", 8192, 16.0, ram_gib=32.0, overhead_ratio=0.2)
        self.assertEqual(too_big["verdict"], "unlikely_exceeds_budget")

    def test_local_probe_inventory_scans_synthetic_home(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            snap = home / ".cache" / "huggingface" / "hub" / "models--org--demo" / "snapshots" / "rev1"
            snap.mkdir(parents=True)
            (snap / "weights.bin").write_bytes(b"0" * 1024)
            inv = local_probe.probe_inventory(limit=10, home=home)
            self.assertEqual(inv["stores"]["huggingface_hub"]["count"], 1)
            self.assertEqual(inv["stores"]["huggingface_hub"]["models"][0]["id"], "org/demo")
            self.assertEqual(inv["stores"]["huggingface_hub"]["models"][0]["evidence_level"], "cached_on_disk_only")


if __name__ == "__main__":
    unittest.main()
