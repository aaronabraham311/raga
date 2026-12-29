import json
import tempfile
import unittest
from pathlib import Path

from examples.repertoire import catalog


class RepertoireTests(unittest.TestCase):
    def test_discover_new_chart_without_player(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "artifacts").mkdir()
            (root / "artifacts/new-chart.json").write_text(
                json.dumps(
                    dict(title="New Song", artist="Test", capo=0, quarter_bpm=90)
                )
            )
            (root / "artifacts/new.gp").touch()
            (song,) = catalog(root)["songs"]
            self.assertEqual(song["gp"], "artifacts/new.gp")
            self.assertNotIn("player", song)
            self.assertNotIn("pdf", song)

    def test_empty_catalog_does_not_publish_local_media(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "artifacts").mkdir()
            for name in (
                "summer-review.html",
                "summer-day-two-review.html",
                "summer-bass-review.html",
            ):
                (root / "artifacts" / name).write_text("Private local media")
            self.assertEqual(catalog(root), {"songs": [], "clips": {}})
