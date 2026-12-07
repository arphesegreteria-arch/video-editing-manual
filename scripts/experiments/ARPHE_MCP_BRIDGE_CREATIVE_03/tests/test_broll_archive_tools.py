from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from bridge import server


class BrollArchiveToolsTests(unittest.TestCase):
    def test_search_sends_a_named_gif_for_each_readable_candidate(self):
        config = SimpleNamespace(flags={"CAP_VERTICAL_SOCIAL": True})
        hits = [{"candidate_id": key, "start_frame": 0, "end_frame": 60}
                for key in ("first", "second")]
        with (patch.object(server, "load_config", return_value=config),
              patch.object(server, "search_broll", return_value=hits),
              patch.object(server, "get_broll_source", return_value=(Path("clip.mov"), Fraction(30))),
              patch.object(server, "preview_gif", side_effect=[OSError("file offline"), b"GIF89a"])):
            result = server.search_broll_archive("manipolo laser")
        self.assertFalse(result.is_error)
        candidates = result.structured_content["candidates"]
        self.assertFalse(candidates[0]["preview_available"])
        self.assertTrue(candidates[1]["preview_available"])
        self.assertEqual("second", result.content[1].text)
        self.assertEqual("image/gif", result.content[2].mime_type)

    def test_disabled_workflow_returns_before_opening_the_index(self):
        with (patch.object(server, "load_config", return_value=SimpleNamespace(flags={})),
              patch.object(server, "search_broll") as search,
              patch.object(server, "prepare_broll_selection") as prepare):
            result = server.search_broll_archive("laser")
            self.assertTrue(result.is_error)
            self.assertFalse(server.select_broll_candidate("id", 0, 60, 30, "scelta")["ok"])
        search.assert_not_called()
        prepare.assert_not_called()
