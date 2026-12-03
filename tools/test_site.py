"""Offline checks of site.py. Run: python3 -m unittest discover -s tools"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import site as _stdlib_site  # noqa: F401  (the standard library's `site` is already loaded under this name)
import importlib.util

SPEC = importlib.util.spec_from_file_location("visibility_site", Path(__file__).resolve().parent / "site.py")
site = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(site)

LIVE = {"observed_at": "2026-12-03T00:00:00Z", "gateway": "https://gateway.example.com",
        "counts": {"accepted": 1, "not-accepted": 0, "unknown": 0, "untracked": 1}, "no_session": ["demo/usw9-bb"],
        "sessions": [{"endpoint": "demo.example.com", "model": "demo/<model>", "status": "accepted",
                      "release": "demo/2026-12-01", "compose_hash": "a" * 64},
                     {"endpoint": "other.example.com", "model": None, "status": "untracked", "release": None, "compose_hash": None}]}


class Rich(unittest.TestCase):
    def test_escapes_then_marks_code_and_links(self):
        got = site.rich("Run `a<b` then see https://example.com/x, or <script>.")
        self.assertEqual(got, 'Run <code>a&lt;b</code> then see <a href="https://example.com/x">https://example.com/x</a>, or &lt;script&gt;.')


class Build(unittest.TestCase):
    def test_writes_the_page_and_the_files_for_programs(self):
        with tempfile.TemporaryDirectory() as tmp:
            live_path = Path(tmp) / "in.json"
            live_path.write_text(json.dumps(LIVE))
            names = site.build(Path(tmp) / "out", live_path=live_path)
            self.assertEqual(names, ["claims.json", "index.html", "live.json", "llms.txt", "repos.json"])
            page = (Path(tmp) / "out" / "index.html").read_text()
            claims = json.loads((Path(tmp) / "out" / "claims.json").read_text())
            for claim in claims["claims"]:
                self.assertIn(f'id="{claim["id"]}"', page)
            self.assertIn("demo/&lt;model&gt;", page)
            self.assertIn("demo/usw9-bb", page)
            self.assertNotIn("<script", page)

    def test_a_build_without_live_data_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertNotIn("live.json", site.build(tmp))
            self.assertIn("No live comparison is included", (Path(tmp) / "index.html").read_text())


if __name__ == "__main__":
    unittest.main()
