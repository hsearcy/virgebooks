"""Booklet imposition for printing VirgeBooks stories in landscape and folding in half.

Takes a saved story dict and builds either:
  - ``booklet`` mode (default): saddle-stitch imposition for double-sided
    landscape sheets (flip on short edge) stacked and folded in half down the
    middle. Total pages are padded up to a multiple of 4 with tasteful filler
    pages (a "This book belongs to" page, a back cover, and if needed a
    "Draw your own picture!" page) so there are no awkward blank gaps.
  - ``sequential`` mode: simple 2-up left-to-right spreads for single-sided
    printing or cut-and-staple booklets.
"""

from __future__ import annotations

from typing import Any


VALID_MODES = ("booklet", "sequential")


def normalize_mode(mode: str | None) -> str:
    value = (mode or "").strip().lower()
    return value if value in VALID_MODES else "booklet"


def _is_end_page(page: dict[str, Any], index: int, total: int) -> bool:
    if index != total - 1:
        return False
    sentence = (page.get("sentence") or "").strip().lower().rstrip(".!")
    return sentence == "the end"


def _image_url(story_id: str, image: str | None) -> str | None:
    if not image:
        return None
    return f"/stories/{story_id}/{image}"


def build_booklet_pages(
    story: dict[str, Any],
    mode: str = "booklet",
    level_label: str | None = None,
) -> list[dict[str, Any]]:
    """Return the ordered list of logical half-pages for a printable book."""
    mode = normalize_mode(mode)
    story_id = story.get("id") or ""
    title = (story.get("title") or "A Story").strip() or "A Story"
    raw_pages = list(story.get("pages") or [])

    cover_image = story.get("cover") or next(
        (p.get("image") for p in raw_pages if p.get("image")),
        None,
    )

    cover_page: dict[str, Any] = {
        "kind": "cover",
        "label": "Front cover",
        "title": title,
        "sentence": title,
        "image": cover_image,
        "image_url": _image_url(story_id, cover_image),
        "level_label": level_label,
        "page_number": None,
    }

    content_pages: list[dict[str, Any]] = []
    story_num = 0
    for idx, page in enumerate(raw_pages):
        img = page.get("image")
        sentence = (page.get("sentence") or "").strip()
        if _is_end_page(page, idx, len(raw_pages)):
            content_pages.append(
                {
                    "kind": "end",
                    "label": "The End",
                    "sentence": sentence or "The End.",
                    "image": img,
                    "image_url": _image_url(story_id, img),
                    "page_number": None,
                }
            )
        else:
            story_num += 1
            content_pages.append(
                {
                    "kind": "story",
                    "label": f"Page {story_num}",
                    "sentence": sentence,
                    "image": img,
                    "image_url": _image_url(story_id, img),
                    "page_number": story_num,
                }
            )

    belongs_to_page: dict[str, Any] = {
        "kind": "belongs_to",
        "label": "Inside cover",
        "title": title,
        "sentence": "This book belongs to",
        "image": None,
        "image_url": None,
        "page_number": None,
    }

    sketch_page: dict[str, Any] = {
        "kind": "sketch",
        "label": "Draw a picture",
        "sentence": "Draw your own picture!",
        "image": None,
        "image_url": None,
        "page_number": None,
    }

    back_cover_page: dict[str, Any] = {
        "kind": "back_cover",
        "label": "Back cover",
        "title": title,
        "level_label": level_label,
        "sentence": "",
        "image": None,
        "image_url": None,
        "page_number": None,
    }

    if mode == "sequential":
        pages = [cover_page, *content_pages]
        if len(pages) % 2 == 1:
            pages.append(back_cover_page)
    else:
        raw_count = 1 + len(content_pages)
        padded_count = max(4, ((raw_count + 3) // 4) * 4)
        slack = padded_count - raw_count

        if slack == 0:
            pages = [cover_page, *content_pages]
        elif slack == 1:
            pages = [cover_page, *content_pages, back_cover_page]
        elif slack == 2:
            pages = [cover_page, belongs_to_page, *content_pages, back_cover_page]
        else:
            # slack == 3
            pages = [
                cover_page,
                belongs_to_page,
                *content_pages,
                sketch_page,
                back_cover_page,
            ]

    return [
        {**page, "booklet_page": idx + 1}
        for idx, page in enumerate(pages)
    ]


def impose_booklet(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Arrange pages into double-sided landscape sheets for center-fold saddle-stitch.

    For ``N`` pages (a positive multiple of 4), returns ``N // 2`` landscape
    sides in duplex print order (Sheet 1 Front, Sheet 1 Back, Sheet 2 Front, ...).
    When printed in landscape with **Flip on short edge**, stacked in order, and
    folded in half down the center, the resulting booklet reads 1, 2, ..., N.
    """
    n = len(pages)
    if n < 4 or n % 4 != 0:
        raise ValueError(f"Booklet page count must be a positive multiple of 4, got {n}")

    sides: list[dict[str, Any]] = []
    sheet_count = n // 4
    for s in range(sheet_count):
        sheet_num = s + 1
        front_left = pages[n - 1 - 2 * s]
        front_right = pages[2 * s]
        back_left = pages[2 * s + 1]
        back_right = pages[n - 2 - 2 * s]

        sides.append(
            {
                "sheet_number": sheet_num,
                "side": "front",
                "side_index": 2 * s + 1,
                "left": front_left,
                "right": front_right,
            }
        )
        sides.append(
            {
                "sheet_number": sheet_num,
                "side": "back",
                "side_index": 2 * s + 2,
                "left": back_left,
                "right": back_right,
            }
        )
    return sides


def impose_sequential(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Arrange pages sequentially two-up on landscape sheets."""
    n = len(pages)
    if n < 2 or n % 2 != 0:
        raise ValueError(f"Sequential page count must be a positive even number, got {n}")

    sides: list[dict[str, Any]] = []
    for idx in range(0, n, 2):
        sheet_num = idx // 2 + 1
        sides.append(
            {
                "sheet_number": sheet_num,
                "side": "front",
                "side_index": sheet_num,
                "left": pages[idx],
                "right": pages[idx + 1],
            }
        )
    return sides


def split_manual_passes(
    sides: list[dict[str, Any]],
    reverse_backs: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split booklet sides into (fronts_pass, backs_pass) for single-sided printers.

    When ``reverse_backs`` is True (default), back sides are ordered from the
    last sheet back to Sheet 1 — matching top-output face-down laser printers
    (like HP LaserJet M15w) where taking the printed stack straight off the
    output tray and dropping it into the input tray feeds the last sheet first.
    """
    fronts = [s for s in sides if s.get("side") == "front"]
    backs = [s for s in sides if s.get("side") == "back"]
    if reverse_backs:
        backs = list(reversed(backs))
    return fronts, backs


def build_print_layout(
    story: dict[str, Any],
    mode: str = "booklet",
    level_label: str | None = None,
) -> dict[str, Any]:
    """Build the complete printable layout payload for a story."""
    norm_mode = normalize_mode(mode)
    pages = build_booklet_pages(story, mode=norm_mode, level_label=level_label)
    if norm_mode == "sequential":
        sides = impose_sequential(pages)
        physical_sheets = len(sides)
    else:
        sides = impose_booklet(pages)
        physical_sheets = len(sides) // 2

    return {
        "story_id": story.get("id") or "",
        "title": (story.get("title") or "A Story").strip() or "A Story",
        "level": story.get("level"),
        "level_label": level_label,
        "mode": norm_mode,
        "total_pages": len(pages),
        "printed_sides": len(sides),
        "physical_sheets": physical_sheets,
        "sides": sides,
    }
