"""The checker's layout rules in scripts/screens.py, with made-up numbers.

The page's own self-check (site/assets/app.js, ?measure=1) finds layout faults in a real browser and lists them;
these tests make sure the checker turns every such list into a failure, and that a result picture never starts
through a line of text (the cut top edge seen in round 2 of the Mac check).
"""

import importlib.util
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("screens", Path(__file__).resolve().parent.parent / "scripts" / "screens.py")
screens = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(screens)

GOOD = {"viewport": [1440, 900], "settled": True, "text_chars": 900, "ids": {}, "min_text_px": 14}
SHOT = {"png_size": [1440, 900], "distinct_colours_sampled": 40}


class LayoutRules(unittest.TestCase):
    def test_a_clean_report_passes(self):
        self.assertEqual(screens.judge("x", dict(GOOD), SHOT, [], {}), [])

    def test_every_layout_list_fails_the_page(self):
        for key, _ in screens.LAYOUT_RULES:
            with self.subTest(key=key):
                m = dict(GOOD, **{key: ["#a: example"]})
                problems = screens.judge("x", m, SHOT, [], {})
                self.assertEqual(len(problems), 1, problems)
                self.assertIn("#a: example", problems[0])

    def test_the_round_2_faults_are_named(self):
        m = dict(GOOD, overlap=['#l2 "Model" over #b1'], input_cut=["#q_seller_name: Brightwater Repairs"],
                 squeezed=["td: 6 lines for 9 words"], split_tokens=["span: 2026-12-01"], bad_text=["null"])
        text = " | ".join(screens.judge("x", m, SHOT, [], {}))
        for bit in ("over #b1", "Brightwater", "6 lines", "2026-12-01", "broken text: null"):
            self.assertIn(bit, text)

    def test_long_lists_are_shortened(self):
        m = dict(GOOD, overlap=["#a%d" % i for i in range(8)])
        self.assertEqual(screens.layout_problems(m)[0].count("#a"), 4)


class PictureEdge(unittest.TestCase):
    BANDS = [[100, 118], [124, 142], [300, 318]]

    def test_an_edge_inside_a_line_cuts_it(self):
        self.assertTrue(screens.cuts_line(110, self.BANDS))
        self.assertFalse(screens.cuts_line(120, self.BANDS))
        self.assertFalse(screens.cuts_line(100, self.BANDS))   # the first pixel of a line is not a cut
        self.assertFalse(screens.cuts_line(5, []))

    def test_the_start_moves_up_off_the_line(self):
        y = screens.clear_start(130, 10000, self.BANDS)
        self.assertLessEqual(y, 124)
        self.assertFalse(screens.cuts_line(y, self.BANDS))

    def test_a_clean_start_stays(self):
        self.assertEqual(screens.clear_start(200, 10000, self.BANDS), 200)

    def test_the_start_never_passes_the_bottom_limit(self):
        self.assertEqual(screens.clear_start(5000, 400, self.BANDS), 400)

    def test_text_all_the_way_up_keeps_the_start_and_reports_the_cut(self):
        bands = [[0, 5000]]
        y = screens.clear_start(4000, 10000, bands)
        self.assertEqual(y, 4000)
        self.assertTrue(screens.cuts_line(y, bands))


if __name__ == "__main__":
    unittest.main()
