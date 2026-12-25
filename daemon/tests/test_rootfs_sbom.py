"""Checks the release SBOM reflects the built rootfs, not the docs snapshot."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("rootfs_sbom", ROOT / "iso/scripts/generate_rootfs_sbom.py")
sbom = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sbom)


class SbomTests(unittest.TestCase):
    def test_inventory_status_arch_and_version(self):
        items = sbom.debian_components("installed\tfirmware-iwlwifi\t20250410-2\tall\n"
                                       "config-files\tobsolete\t1\tamd64\n"
                                       "installed\tlibnm0:amd64\t1:1.52.0-1\tamd64\n")
        self.assertEqual([item["name"] for item in items], ["firmware-iwlwifi", "libnm0"])
        self.assertIn("arch=amd64", items[1]["purl"])
        self.assertEqual(items[1]["version"], "1:1.52.0-1")

    def test_generate_from_actual_rootfs_and_label_npm_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("usr/local/bin/llama-server", "usr/local/bin/whisper-cli",
                         "usr/local/bin/vision-network", "usr/share/vision/model/vision.gguf",
                         "usr/share/vision/voice/voice.onnx", "usr/share/vision/hud/index.html"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"verified fixture")
            metadata = root / "opt/vision/venv/lib/python3.13/site-packages/example-1.dist-info/METADATA"
            metadata.parent.mkdir(parents=True)
            metadata.write_text("Name: example\nVersion: 1.0\n")
            lock = root / "package-lock.json"
            lock.write_text(json.dumps({"packages": {"": {}, "node_modules/@scope/example": {"version": "1.2.3"}}}))
            with patch.object(sbom.subprocess, "run") as run:
                run.return_value.stdout = "installed\tfirmware-realtek\t20250410-2\tall\n"
                bom = sbom.generate(root, lock)
            by_name = {item["name"]: item for item in bom["components"]}
            self.assertEqual(bom["specVersion"], "1.5")
            self.assertIn("firmware-realtek", by_name)
            self.assertIn("example", by_name)
            self.assertEqual(len(by_name["/usr/local/bin/vision-network"]["hashes"][0]["content"]), 64)
            self.assertEqual(by_name["@scope/example"]["properties"][0]["value"], "hud-build-input")
            self.assertIn(str(root / "var/lib/dpkg"), run.call_args.args[0])

    def test_empty_package_inventory_fails(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sbom.subprocess, "run") as run:
            run.return_value.stdout = ""
            with self.assertRaises(ValueError):
                sbom.generate(Path(tmp), Path(tmp) / "package-lock.json")

    def test_release_uses_fresh_sbom(self):
        workflow = (ROOT / ".github/workflows/build-iso.yml").read_text()
        self.assertIn("cp dist/SBOM.json", workflow)
        self.assertNotIn("cp docs/verification/SBOM.json", workflow)
        self.assertIn("generate_rootfs_sbom.py", (ROOT / "iso/build-iso.sh").read_text())


if __name__ == "__main__":
    unittest.main()
