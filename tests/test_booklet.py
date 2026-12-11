"""Tests for landscape half-fold booklet imposition and print endpoints."""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app  # noqa: E402
import booklet  # noqa: E402


def _make_story(num_story_pages, include_end=True, level="cvc"):
    pages = [
        {"sentence": f"Page {i} text.", "image": f"page_{i}.png"}
        for i in range(1, num_story_pages + 1)
    ]
    if include_end:
        pages.append({"sentence": "The End.", "image": "page_end.png"})
    return {
        "id": f"test-story-{num_story_pages}",
        "title": "Pip and the Cat",
        "level": level,
        "cover": "page_1.png" if pages else None,
        "pages": pages,
    }


def _simulate_physical_fold(sides):
    """Simulate stacking double-sided landscape sheets and folding in half.

    Sheets are printed in duplex short-edge order:
      Sheet 0 (outermost): front=[left, right], back=[left, right]
      Sheet 1:             front=[left, right], back=[left, right]
      ...
      Sheet k-1 (center):  front=[left, right], back=[left, right]

    When stacked with sheet 0 on the outside and sheet k-1 on the inside and
    folded down the vertical center:
      - First half of reading order (front cover -> center left):
          sheet 0 front.right, sheet 0 back.left,
          sheet 1 front.right, sheet 1 back.left, ...
      - Second half of reading order (center right -> back cover):
          sheet k-1 back.right, sheet k-1 front.left,
          sheet k-2 back.right, sheet k-2 front.left, ...
    """
    sheet_count = len(sides) // 2
    first_half = []
    second_half = []
    for s in range(sheet_count):
        front = sides[2 * s]
        back = sides[2 * s + 1]
        first_half.extend([front["right"], back["left"]])
    for s in range(sheet_count - 1, -1, -1):
        front = sides[2 * s]
        back = sides[2 * s + 1]
        second_half.extend([back["right"], front["left"]])
    return first_half + second_half


class BookletImpositionTests(unittest.TestCase):
    def test_physical_fold_reads_in_exact_order_for_all_sheet_counts(self):
        for total_pages in (4, 8, 12, 16, 20):
            pages = [{"booklet_page": i} for i in range(1, total_pages + 1)]
            sides = booklet.impose_booklet(pages)
            self.assertEqual(len(sides), total_pages // 2)

            folded = _simulate_physical_fold(sides)
            self.assertEqual(
                [p["booklet_page"] for p in folded],
                list(range(1, total_pages + 1)),
            )

    def test_impose_booklet_rejects_non_multiple_of_four(self):
        with self.assertRaises(ValueError):
            booklet.impose_booklet([{"booklet_page": i} for i in range(6)])
        with self.assertRaises(ValueError):
            booklet.impose_booklet([])

    def test_standard_story_lengths_pad_cleanly(self):
        # 4-page story: cover + belongs_to + 4 story + The End + back_cover = 8 (2 sheets)
        layout_4 = booklet.build_print_layout(_make_story(4), mode="booklet")
        self.assertEqual(layout_4["total_pages"], 8)
        self.assertEqual(layout_4["physical_sheets"], 2)
        folded_4 = _simulate_physical_fold(layout_4["sides"])
        self.assertEqual(
            [p["kind"] for p in folded_4],
            ["cover", "belongs_to", "story", "story", "story", "story", "end", "back_cover"],
        )

        # 6-page story: cover + 6 story + The End = 8 (2 sheets, zero filler!)
        layout_6 = booklet.build_print_layout(_make_story(6), mode="booklet")
        self.assertEqual(layout_6["total_pages"], 8)
        self.assertEqual(layout_6["physical_sheets"], 2)
        folded_6 = _simulate_physical_fold(layout_6["sides"])
        self.assertEqual(
            [p["kind"] for p in folded_6],
            ["cover", "story", "story", "story", "story", "story", "story", "end"],
        )

        # 8-page story: cover + belongs_to + 8 story + The End + back_cover = 12 (3 sheets)
        layout_8 = booklet.build_print_layout(_make_story(8), mode="booklet")
        self.assertEqual(layout_8["total_pages"], 12)
        self.assertEqual(layout_8["physical_sheets"], 3)

        # 10-page story (default): cover + 10 story + The End = 12 (3 sheets, zero filler!)
        layout_10 = booklet.build_print_layout(_make_story(10), mode="booklet")
        self.assertEqual(layout_10["total_pages"], 12)
        self.assertEqual(layout_10["physical_sheets"], 3)
        folded_10 = _simulate_physical_fold(layout_10["sides"])
        self.assertEqual(folded_10[0]["kind"], "cover")
        self.assertEqual(folded_10[-1]["kind"], "end")
        self.assertEqual(
            [p["page_number"] for p in folded_10[1:-1]],
            list(range(1, 11)),
        )

        # 12-page story: cover + belongs_to + 12 story + The End + back_cover = 16 (4 sheets)
        layout_12 = booklet.build_print_layout(_make_story(12), mode="booklet")
        self.assertEqual(layout_12["total_pages"], 16)
        self.assertEqual(layout_12["physical_sheets"], 4)

    def test_slack_three_adds_sketch_and_belongs_to_pages(self):
        # 3 story pages + The End = 4 content + 1 cover = 5 -> padded to 8 (slack=3)
        layout = booklet.build_print_layout(_make_story(3), mode="booklet")
        self.assertEqual(layout["total_pages"], 8)
        folded = _simulate_physical_fold(layout["sides"])
        self.assertEqual(
            [p["kind"] for p in folded],
            ["cover", "belongs_to", "story", "story", "story", "end", "sketch", "back_cover"],
        )

    def test_slack_one_adds_only_back_cover(self):
        # 5 story pages + The End = 6 content + 1 cover = 7 -> padded to 8 (slack=1)
        layout = booklet.build_print_layout(_make_story(5), mode="booklet")
        self.assertEqual(layout["total_pages"], 8)
        folded = _simulate_physical_fold(layout["sides"])
        self.assertEqual(
            [p["kind"] for p in folded],
            ["cover", "story", "story", "story", "story", "story", "end", "back_cover"],
        )

    def test_sequential_mode_pairs_in_order(self):
        layout = booklet.build_print_layout(_make_story(4), mode="sequential")
        # Cover + 4 story + The End = 6 pages -> 3 sheets
        self.assertEqual(layout["mode"], "sequential")
        self.assertEqual(layout["total_pages"], 6)
        self.assertEqual(layout["physical_sheets"], 3)
        flat = [p["kind"] for s in layout["sides"] for p in (s["left"], s["right"])]
        self.assertEqual(flat, ["cover", "story", "story", "story", "story", "end"])

        # Odd raw count pads with back_cover
        layout_odd = booklet.build_print_layout(_make_story(3), mode="sequential")
        self.assertEqual(layout_odd["total_pages"], 6)
        flat_odd = [p["kind"] for s in layout_odd["sides"] for p in (s["left"], s["right"])]
        self.assertEqual(flat_odd[-1], "back_cover")

    def test_manual_two_sided_passes_match_face_down_laser_feed(self):
        # Simulate a 3-sheet (12-page) booklet on a face-down top-output laser printer:
        # Pass 1 prints fronts [Sheet 1, Sheet 2, Sheet 3]; they land face-down in the
        # output tray with Sheet 3 on top and Sheet 1 on bottom. Moving the stack straight
        # to the input tray feeds Sheet 3 first, then Sheet 2, then Sheet 1.
        layout = booklet.build_print_layout(_make_story(10), mode="booklet")
        fronts, backs_rev = booklet.split_manual_passes(layout["sides"], reverse_backs=True)
        self.assertEqual([s["sheet_number"] for s in fronts], [1, 2, 3])
        self.assertEqual([s["sheet_number"] for s in backs_rev], [3, 2, 1])

        # Re-pair each physical sheet's front with the back printed on it during Pass 2.
        # In the output stack after Pass 1, feed order for Pass 2 is reversed(fronts).
        paired_sides = []
        back_by_sheet = {}
        for sheet_front, printed_back in zip(reversed(fronts), backs_rev):
            back_by_sheet[sheet_front["sheet_number"]] = printed_back
        for sheet_front in fronts:
            paired_sides.append(sheet_front)
            paired_sides.append(back_by_sheet[sheet_front["sheet_number"]])

        folded = _simulate_physical_fold(paired_sides)
        self.assertEqual(
            [p["booklet_page"] for p in folded],
            list(range(1, 13)),
        )

        # Forward back order option keeps Sheet 1..3 order.
        _, backs_fwd = booklet.split_manual_passes(layout["sides"], reverse_backs=False)
        self.assertEqual([s["sheet_number"] for s in backs_fwd], [1, 2, 3])


class PrintRoutesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.stories_dir = self.tmp.name
        story = _make_story(4, include_end=True, level="four-plus")
        story_folder = os.path.join(self.stories_dir, story["id"])
        os.makedirs(story_folder, exist_ok=True)
        with open(os.path.join(story_folder, "story.json"), "w", encoding="utf-8") as f:
            json.dump(story, f)
        self.story_id = story["id"]
        self.client = app.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_booklet_api_returns_imposed_layout(self):
        with mock.patch.object(app, "STORIES_DIR", self.stories_dir):
            resp = self.client.get(f"/api/stories/{self.story_id}/booklet")
            self.assertEqual(resp.status_code, 200)
            payload = resp.get_json()
            self.assertEqual(payload["story_id"], self.story_id)
            self.assertEqual(payload["mode"], "booklet")
            self.assertEqual(payload["total_pages"], 8)
            self.assertEqual(payload["physical_sheets"], 2)
            self.assertEqual(payload["level_label"], app.LEVELS["four-plus"]["label"])
            self.assertEqual(
                payload["sides"][0]["right"]["image_url"],
                f"/stories/{self.story_id}/page_1.png",
            )

    def test_booklet_api_sequential_mode(self):
        with mock.patch.object(app, "STORIES_DIR", self.stories_dir):
            resp = self.client.get(
                f"/api/stories/{self.story_id}/booklet?mode=sequential"
            )
            self.assertEqual(resp.status_code, 200)
            payload = resp.get_json()
            self.assertEqual(payload["mode"], "sequential")
            self.assertEqual(payload["total_pages"], 6)

    def test_print_page_serves_html_and_404s_unknown_story(self):
        with mock.patch.object(app, "STORIES_DIR", self.stories_dir):
            with self.client.get(f"/print/{self.story_id}") as ok:
                self.assertEqual(ok.status_code, 200)
                self.assertIn(b"Print booklet", ok.data)

            missing_html = self.client.get("/print/does-not-exist")
            self.assertEqual(missing_html.status_code, 404)

            missing_api = self.client.get("/api/stories/does-not-exist/booklet")
            self.assertEqual(missing_api.status_code, 404)


if __name__ == "__main__":
    unittest.main()
