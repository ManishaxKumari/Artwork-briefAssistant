"""Where "Show on artwork" draws its box.

Regression tests for a real carton (Dancing Fish Berry Crunch) on which the
boxes were wrong: arched headings stored one letter per span never matched,
loose words were stitched into boxes covering half the carton, a picture
description was boxed onto the word "Granola", and the model's guessed
barcode box landed on the top flap.
"""

from __future__ import annotations

from src.models import Artwork, Element, Page, TextSpan
from src.stages.artwork_inventory import attach_bboxes


def _span(text: str, x0: float, y0: float, x1: float, y1: float) -> TextSpan:
    return TextSpan(text=text, bbox=[x0, y0, x1, y1], page=1)


def _artwork(spans: list[TextSpan]) -> Artwork:
    page = Page(
        number=1, png_base64="", width_px=100, height_px=100,
        width_pt=1000, height_pt=1000, spans=spans,
    )
    return Artwork(path="carton.pdf", file_kind="pdf", pages=[page])


def _element(value: str, kind: str = "text", bbox=None) -> Element:
    return Element(
        id="E1", kind=kind, current_value=value, location="Front panel",
        page=1, bbox=bbox,
    )


def test_letter_per_span_heading_is_found():
    letters = [_span(c, 100 + 10 * i, 50, 110 + 10 * i, 60) for i, c in enumerate("PACKED")]
    # Overprint layers repeat the same letters in the same place.
    artwork = _artwork(letters + letters)
    element = _element("Packed")
    attach_bboxes([element], artwork)
    assert element.bbox == [100, 50, 160, 60]


def test_text_split_across_lines_is_found():
    artwork = _artwork([
        _span("Store in a cool,", 10, 500, 120, 510),
        _span("dry place.", 10, 512, 80, 522),
    ])
    element = _element("Store in a cool, dry place.")
    attach_bboxes([element], artwork)
    assert element.bbox == [10, 500, 120, 522]


def test_scattered_words_are_not_stitched_together():
    # Every word of the value is on the page, but never as one run of text.
    artwork = _artwork([
        _span("Calories", 10, 10, 60, 20),
        _span("Fat", 900, 900, 930, 910),
    ])
    element = _element("Calories 46kcal Fat 3.8g")
    attach_bboxes([element], artwork)
    assert element.bbox is None


def test_picture_description_gets_no_box():
    artwork = _artwork([_span("GRANOLA", 400, 400, 600, 450)])
    element = _element("Bowl of granola with berries", kind="image")
    attach_bboxes([element], artwork)
    assert element.bbox is None


def test_model_guess_is_dropped_when_it_covers_nothing_of_the_element():
    artwork = _artwork([_span("Oats", 50, 800, 80, 810)])
    element = _element("1 20000 00003 6", kind="barcode", bbox=[180, 60, 216, 131])
    attach_bboxes([element], artwork)
    assert element.bbox is None


def test_text_match_beats_the_model_guess():
    artwork = _artwork([_span("480g", 180, 779, 210, 800)])
    element = _element("480g", kind="weight", bbox=[0, 0, 5, 5])
    attach_bboxes([element], artwork)
    assert element.bbox == [180, 779, 210, 800]
