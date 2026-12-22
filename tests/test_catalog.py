"""Behavioral tests for bounded catalog retrieval and non-destructive upserts."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/capability-explorer/scripts/catalog.py"
spec = importlib.util.spec_from_file_location("catalog", SCRIPT)
catalog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(catalog)

class CatalogTests(unittest.TestCase):
    def fixture(self, count=120):
        return {"schema_version": 1, "settings": {"auto_save_explorations": True},
                "entries": [{"url": f"https://github.com/demo/tool-{i}",
                             "name": f"tool-{i}", "tags": ["video"],
                             "inferred_ideas": ["Keep this proposal"]} for i in range(count)]}

    def test_large_catalog_returns_five_and_offers_expansion(self):
        result = catalog.query(self.fixture(), "video")
        self.assertEqual(result["returned_entries"], 5)
        self.assertEqual(result["matching_entries"], 120)
        self.assertTrue(result["more_available"])
        self.assertTrue(result["offer_broader_pass"])

    def test_expansion_is_bounded_and_explicit(self):
        with self.assertRaises(ValueError):
            catalog.query(self.fixture(), "video", limit=15)
        result = catalog.query(self.fixture(), "video", limit=15, expanded=True)
        self.assertEqual(result["returned_entries"], 15)
        with self.assertRaises(ValueError):
            catalog.query(self.fixture(), "video", limit=16, expanded=True)

    def test_oversized_record_does_not_overflow_context(self):
        data = self.fixture(1)
        data["entries"][0]["inferred_ideas"] = ["video " * 5000]
        result = catalog.query(data, "video")
        self.assertLessEqual(result["record_characters"], 12000)
        self.assertEqual(result["returned_entries"], 0)
        self.assertTrue(result["more_available"])

    def test_upsert_deduplicates_and_preserves_unrelated_data(self):
        data = self.fixture(2)
        catalog.upsert(data, {"url": "https://github.com/DEMO/TOOL-0.git",
                             "name": "New name", "evidence_status": "documentation_inspected"})
        self.assertEqual(len(data["entries"]), 2)
        self.assertEqual(data["entries"][0]["inferred_ideas"], ["Keep this proposal"])
        self.assertEqual(data["entries"][1]["name"], "tool-1")
        self.assertTrue(data["settings"]["auto_save_explorations"])

    def test_roundtrip_and_duplicate_detection(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.json"
            data = self.fixture(2)
            catalog.save(path, data)
            self.assertEqual(catalog.load(path), data)
            data["entries"].append(dict(data["entries"][0]))
            catalog.save(path, data)
            with self.assertRaises(ValueError):
                catalog.load(path)

    def test_no_match_does_not_invent_history(self):
        result = catalog.query(self.fixture(4), "unrelated")
        self.assertEqual(result["records"], [])
        self.assertEqual(result["matching_entries"], 0)

    def test_oversized_record_does_not_hide_smaller_matches(self):
        data = self.fixture(7)
        for row in data["entries"][:5]:
            row["inferred_ideas"] = ["video demo " * 2000]
        result = catalog.query(data, "video demo")
        self.assertEqual([item["record"]["name"] for item in result["records"]],
                         ["tool-5", "tool-6"])
        self.assertLessEqual(result["record_characters"], 12000)
        self.assertTrue(result["more_available"])

    def test_field_names_are_not_searchable_text(self):
        data = self.fixture(3)
        data["entries"][0]["project_relevance"] = "Launch video project"
        data["entries"][1]["capabilities"] = {"search": ["trim clips"]}
        self.assertEqual(catalog.query(data, "project")["matching_entries"], 1)
        self.assertEqual(catalog.query(data, "trim")["matching_entries"], 1)
        for word in ("name", "tags", "capabilities", "interfaces", "null"):
            self.assertEqual(catalog.query(data, word)["matching_entries"], 0, word)

    def test_non_latin_text_survives_a_non_utf8_locale(self):
        name = "café → 日本"
        env = dict(os.environ, PYTHONUTF8="0", PYTHONIOENCODING="cp1252",
                   PYTHONCOERCECLOCALE="0", LC_ALL="C")
        with tempfile.TemporaryDirectory() as directory:
            path, record = Path(directory) / "catalog.json", Path(directory) / "record.json"
            catalog.save(path, self.fixture(1))
            # ASCII escapes: raw UTF-8 would round-trip byte for byte even through a wrong codec.
            record.write_text(json.dumps({"url": "https://github.com/demo/new", "name": name,
                                          "tags": ["unicode"]}), encoding="utf-8")
            def run(*args):
                return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)],
                                      env=env, capture_output=True)
            saved = run("upsert", path, "--record", record)
            self.assertEqual(saved.returncode, 0, saved.stderr)
            self.assertIn(name, path.read_text(encoding="utf-8"))
            found = run("query", path, "--query", "unicode")
            self.assertEqual(found.returncode, 0, found.stderr)
            self.assertEqual(json.loads(found.stdout.decode("utf-8"))["records"][0]["record"]["name"], name)

if __name__ == "__main__":
    unittest.main()
