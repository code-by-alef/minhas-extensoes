import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import auto_add_site as engine
import site_pending as pending
import web_panel as panel


class SiteTests(unittest.TestCase):
    def test_subdomain_and_entities(self):
        self.assertEqual(engine.normalize_url("https://visualikigai.cmpunjabrashancard.pk/")[2], "visualikigai")
        self.assertEqual(engine.normalize_url("https://www.example.co.uk/")[2], "example")
        self.assertEqual(engine.site_name("<title>Comics &amp; Novelas</title>", "test"), "Comics & Novelas")

    def test_detection_requires_multiple_unambiguous_signals(self):
        themes = dict.fromkeys(["madara", "mangareader", "foolslide"], object())
        self.assertEqual(engine.detect_theme("wp-content/themes/madara page-item-detail", themes), "madara")
        self.assertEqual(engine.detect_theme("manga_list-sbs manga-poster", themes), "mangareader")
        self.assertIsNone(engine.detect_theme("manga-poster", themes))
        self.assertIsNone(engine.detect_theme("/directory/ /latest/", themes))
        self.assertIsNone(engine.detect_theme("manga_list-sbs manga-poster madara-core page-item-detail", themes))

    def test_custom_and_http_failure_are_distinct(self):
        def get(url, **_):
            status = 429 if "limit.example" in url else 200
            return engine.FetchResult(status, url, b"", "<title>Example</title>")

        with patch.object(engine, "find_existing", return_value=None), patch.object(engine, "fetch", side_effect=get):
            custom = engine.process_url("https://custom.example/", "auto", "auto", True, {})
            limited = engine.process_url("https://limit.example/", "auto", "auto", True, {})
        self.assertEqual(custom.category, "personalizado")
        self.assertIsNone(custom.error)
        self.assertFalse(custom.built)
        self.assertEqual(limited.category, "http_429")
        self.assertFalse(limited.custom)

    def test_existing_module_and_source_id_configuration_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module = root / "src/es/known"
            module.mkdir(parents=True)
            build_file = module / "build.gradle.kts"
            original = 'name = "Known"\nversionCode = 4\nbaseUrl = "https://known.example"\nversionId = 3\n'
            build_file.write_text(original, encoding="utf-8")
            with patch.object(engine, "ROOT", root), patch.object(engine, "run_gradle", return_value=True):
                result = engine.process_url("https://known.example/", "auto", "auto", False, {}, register=False)
            self.assertTrue(result.built)
            self.assertEqual(result.module, "src/es/known")
            self.assertEqual(build_file.read_text(encoding="utf-8"), original)


class PendingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        file = patch.object(pending, "FILE", Path(self.folder.name) / "pending.json")
        file.start()
        self.addCleanup(file.stop)
        self.outcome = {
            "url": "https://test.example/?token=private",
            "normalized": "https://test.example/",
            "category": "personalizado", "stage": "identificação",
        }

    def test_persistence_deduplication_platforms_exports_and_removal(self):
        pending.record("mihon", self.outcome, {"language": "es"})
        pending.record("mihon", self.outcome)
        pending.record("usagi", self.outcome)
        row, = pending.select("mihon")
        self.assertEqual(row["attempts"], 2)
        self.assertEqual(row["options"]["language"], "es")
        self.assertEqual(pending.export([row], False), b"https://test.example/\n")
        self.assertNotIn(b"private", pending.export([row], True))

        artifact = Path(self.folder.name) / "sample.apk"
        artifact.write_bytes(b"existing")
        pending.record("mihon", {**self.outcome, "category": "", "artifact": str(artifact)})
        self.assertEqual(pending.select("mihon")[0]["status"], "resolved")
        self.assertEqual(pending.export(pending.select("mihon"), False), b"")
        pending.remove("usagi", None)
        self.assertEqual(pending.select("usagi"), [])
        self.assertTrue(artifact.is_file())
        self.assertEqual(len(pending.select("mihon")), 1)

    def test_batch_retry_resolves_one_and_keeps_network_failure(self):
        pending.record("mihon", self.outcome)
        pending.record("mihon", {**self.outcome, "url": "https://other.example/", "normalized": "https://other.example/"})
        rows = pending.select("mihon")
        resolved = next(row for row in rows if "other" in row["url"])
        failure = next(row for row in rows if row is not resolved)
        job = panel.Job("test")
        with (
            patch.object(panel, "retry_site", side_effect=[
                OSError("timeout"), {**resolved, "recordId": resolved["id"], "category": "", "error": None},
            ]),
            patch.object(panel.Job, "log"),
        ):
            panel.retry_batch(job, "mihon", [failure, resolved], {})
        self.assertEqual(job.result["pending"], 1)
        self.assertFalse(job.running)
        states = {row["id"]: row["status"] for row in pending.select("mihon")}
        self.assertEqual(states, {failure["id"]: "pending", resolved["id"]: "resolved"})

    def test_retry_continues_from_compile(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module = root / "src/es/demo"
            module.mkdir(parents=True)
            (module / "build.gradle.kts").touch()
            pending.record("mihon", {**self.outcome, "module": "src/es/demo", "stage": "compilação"})
            row = pending.select("mihon")[0]
            with (
                patch.object(panel, "ROOT", root),
                patch.object(panel, "process_url", return_value=engine.SiteResult(row["url"], module="src/es/demo", built=True)) as process,
                patch.object(panel, "available_themes", return_value={}),
                patch.object(panel, "mihon_apk", return_value={"validated": True}),
                patch.object(panel, "register_module", return_value=False),
            ):
                result = panel.retry_site(panel.Job("test"), "mihon", row, {})
            self.assertEqual(process.call_args.kwargs["module"], "src/es/demo")
            self.assertTrue(result["validated"])

    def test_usagi_reuses_jar_for_publication_and_catalog(self):
        folder = Path(self.folder.name)
        jar = folder / "demo.jar"
        jar.touch()
        pending.record("usagi", {**self.outcome, "artifact": str(jar), "stage": "publicação"})
        row = pending.select("usagi")[0]
        publish = Mock(return_value={"available": True})
        verify = Mock(return_value={"available": True})
        with (
            patch.object(panel, "OUTPUT", folder),
            patch.object(panel, "local_jar", return_value=jar),
            patch.object(panel, "publish", publish),
            patch.object(panel, "resume_catalog", verify),
            patch.object(panel, "process_url") as process,
        ):
            self.assertTrue(panel.retry_site(panel.Job("test"), "usagi", row, {})["published"])
            self.assertTrue(panel.retry_site(panel.Job("test"), "usagi", {**row, "stage": "catálogo"}, {})["published"])
        publish.assert_called_once()
        verify.assert_called_once_with(jar)
        process.assert_not_called()


if __name__ == "__main__":
    unittest.main()
