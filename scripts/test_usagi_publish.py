import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import usagi_publish as publisher


class CatalogTests(unittest.TestCase):
    @staticmethod
    def entry(package, code, source_id):
        return {
            "packageName": package, "versionCode": code,
            "sources": [{"id": source_id, "language": "en"}],
        }

    def test_two_packages_and_upgrade_preserve_previous_items(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            checkout = root / "checkout"
            checkout.mkdir()
            publisher.command("git", "init", "-q", cwd=checkout)
            readme = checkout / "README.md"
            readme.write_text("README existente", encoding="utf-8")

            def update(package, code, source_id):
                jar = root / "test.jar"
                payload = f"{package}|{code}".encode()
                digest = hashlib.sha256(payload).hexdigest()
                with zipfile.ZipFile(jar, "w") as archive:
                    archive.writestr("extension.apk", payload)
                publisher.update_checkout(
                    checkout, jar, self.entry(package, code, source_id), b"fixture", "src/en/demo", digest,
                )

            update("test.hiperdex", 1, 3064755045370217842)
            update("test.other", 1, 42)
            update("test.hiperdex", 2, 3064755045370217842)
            entries = json.loads((checkout / "index.json").read_text(encoding="utf-8"))["extensionList"]["extensions"]
            self.assertEqual([(row["packageName"], row["versionCode"]) for row in entries],
                             [("test.hiperdex", 2), ("test.other", 1)])
            self.assertEqual(entries[0]["sources"][0]["id"], 3064755045370217842)
            self.assertEqual(readme.read_text(encoding="utf-8"), "README existente")
            self.assertEqual(len((checkout / "SHA256SUMS").read_text().splitlines()), 3)
            self.assertTrue((checkout / "jar/test.hiperdex-1.jar").is_file())
            with self.assertRaisesRegex(ValueError, "versão mais recente"):
                update("test.hiperdex", 1, 3064755045370217842)
            with self.assertRaisesRegex(ValueError, "IDs de fonte"):
                update("test.other", 2, 3064755045370217842)

    def test_failed_publication_keeps_local_artifact_for_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            jar = Path(directory) / "hiperdex.jar"
            jar.write_bytes(b"artefato")
            entry = {**self.entry("test.hiperdex", 1, 42), "name": "Hiperdex", "versionName": "1.6.1"}
            with (
                patch.object(publisher, "artifact_metadata", return_value=(entry, b"", "src/en/demo", "checksum")),
                patch.object(publisher, "check_destination", side_effect=ValueError("Permissão Write ausente")),
            ):
                state = publisher.publish(jar, lambda _message: None)
            self.assertTrue(state["validated"])
            self.assertNotIn("published", state)
            self.assertEqual(state["error"], "Permissão Write ausente")
            self.assertEqual(jar.read_bytes(), b"artefato")
            self.assertEqual(json.loads(jar.with_suffix(".publication.json").read_text(encoding="utf-8")), state)


if __name__ == "__main__":
    unittest.main()
