# Module behavior is kept explicit and local to this implementation.
"""Phase 3 - read the artwork and inventory every element on the pack.

Two passes, as the guide specifies:

  pass 1  inventory everything that is printed, page by page
  pass 2  a focused re-read that hunts for every place each requested change's
          concept appears (weight in any unit, 'honey', 'oil', the marketing
          line, servings, related claims and imagery)

Then merge, de-duplicate, and run the grounding check: for a PDF with a live
text layer, any `current_value` that is not actually in the extracted text is
flagged. That is the difference between "the model says the pack reads 480 g"
and "the file contains 480 g".
"""

from __future__ import annotations

from src.llm import forced_tool_call
from src.models import Artwork, ChangeList, Element, Inventory, Page, TextSpan
from src.normalise import normalise, value_is_grounded

PASS1_SYSTEM = """\
You are a packaging artwork reader. You are shown one page of a food pack
artwork, and (when the file carries a live text layer) the text extracted from
it with coordinates.

Inventory EVERY element on the page. For each one:

* `current_value` - transcribe the text EXACTLY as printed. Same words, same
  case, same punctuation, same quote characters. Join wrapped lines with a
  single space, but never change a word. If text is genuinely illegible write
  exactly `unreadable` - never guess.
* `kind` - text | ingredient | nutrition | claim | logo | barcode | image |
  weight | marketing | legal | other
* `panel` - front | back | left side | right side | top | bottom | unknown
* `region` - top-left | top-centre | top-right | centre-left | centre |
  centre-right | bottom-left | bottom-centre | bottom-right | unknown
* `location` - a human sentence a designer can act on, e.g.
  "Front panel, bottom-right, under the mascot"
* `note` - only if something is uncertain or worth flagging

Also inventory NON-TEXT elements that a change could touch: illustrations
(honey drops, bees, fruit, the fish mascot), dietary logos, certification
marks, the barcode area, promotional flashes, recycling marks.

Do not summarise and do not merge different elements into one. The ingredients
list is one element containing its full printed text; each separate claim is
its own element. Transcribe the whole ingredients block - do not truncate it.

If the extracted text layer is supplied, prefer it as the authority for exact
wording, and use the image for position and for anything with no text.

THE PACK'S OWN NAME. Read the brand and the product/variant name off the pack
into `brand_name` and `product_name`, exactly as printed. They head the brief,
so a guess is worse than an empty string.

IF THIS IS NOT PACKAGING. You may be handed the wrong file - an invoice, a CV,
a report, a slide, a photograph. If what you are looking at is plainly not
product packaging, set `looks_like_packaging` to false, say what it actually is
in `document_description`, and return no elements. Do not strain to read a pack
out of a document that is not one: a brief built from an invoice is worse than
no brief, because someone may act on it.

Use ids E1, E2, E3 ... continuing from the id you are told to start at.
"""

PASS2_SYSTEM = """\
You are doing a focused second read of a food pack artwork page. You already
have a first-pass inventory. Your job now is to catch what the first pass
MISSED, for one specific set of requested changes.

For each concept listed in the request, search the page for EVERY place it
appears, including places a quick read would skip:

* a weight: every repeat of the net weight, on any panel; any equivalent in
  another unit (oz, lb); 'servings per pack' or 'about N servings'; per-pack
  nutrition columns; size flashes such as 'NEW BIGGER PACK' or 'x% more'
* an ingredient: the ingredients list entry, allergen or 'may contain' lines,
  any claim naming that ingredient, any illustration of it, dietary logos that
  depend on it, percentage declarations, nutrition values affected by it
* a line of copy: every occurrence of that exact line on any panel, plus the
  space around it
* a barcode: the barcode itself, its human-readable digits, and anything
  printed inside its quiet zone

Report ONLY elements that are genuinely on this page. Transcribe exactly as
printed; write `unreadable` rather than guessing. It is correct and expected to
return an empty list if the first pass already caught everything on this page.

Use ids starting at the id you are told to start at.
"""


# --------------------------------------------------------------------------
# Building the user content for one page
# --------------------------------------------------------------------------


def _page_content(page: Page, instruction: str) -> list[dict]:
    """Image block + text-layer block + instruction, as one user message."""
    content: list[dict] = [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/png",
                "data": page.png_base64,
            },
        }
    ]

    if page.spans:
        span_lines = "\n".join(
            f"[{s.bbox[0]:.0f},{s.bbox[1]:.0f},{s.bbox[2]:.0f},{s.bbox[3]:.0f}] {s.text}"
            for s in page.spans
        )
        content.append(
            {
                "type": "text",
                "text": (
                    f"<extracted_text_layer page=\"{page.number}\" "
                    f"page_size_pt=\"{page.width_pt:.0f}x{page.height_pt:.0f}\">\n"
                    f"{span_lines}\n</extracted_text_layer>"
                ),
            }
        )
    else:
        content.append(
            {
                "type": "text",
                "text": (
                    "<extracted_text_layer>none - this is a flat image with no "
                    "live text. Read it from the picture only.</extracted_text_layer>"
                ),
            }
        )

    content.append({"type": "text", "text": instruction})
    return content


def _concepts_from_changes(changes: ChangeList) -> str:
    """The shopping list for pass 2, written from the extracted changes."""
    lines = []
    for change in changes.changes:
        value = change.new_value if change.new_value else "(no new value given)"
        lines.append(
            f"- {change.id}: {change.target} - {change.summary}. "
            f"New value: {value}. Email said: \"{change.source_quote}\""
        )
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Passes
# --------------------------------------------------------------------------


def _pass1(artwork: Artwork) -> tuple[list[Element], list[Inventory]]:
    """Returns the elements found, and each page's raw reply (for its flags)."""
    elements: list[Element] = []
    results: list[Inventory] = []
    for page in artwork.pages:
        start = len(elements) + 1
        instruction = (
            f"Inventory every element on page {page.number} of "
            f"{len(artwork.pages)}. Start your element ids at E{start}."
        )
        result = forced_tool_call(
            system=PASS1_SYSTEM,
            content=_page_content(page, instruction),
            schema_model=Inventory,
            tool_name="report_inventory",
            tool_description="Report every element printed on this artwork page",
            max_tokens=8000,
        )
        results.append(result)
        for element in result.elements:
            element.page = page.number
            elements.append(element)
    return elements, results


def _pass2(artwork: Artwork, changes: ChangeList, found: list[Element]) -> list[Element]:
    if not changes.changes:
        return []

    concepts = _concepts_from_changes(changes)
    extra: list[Element] = []

    for page in artwork.pages:
        already = [e for e in found if e.page == page.number]
        already_text = "\n".join(f"- {e.id} ({e.kind}): {e.current_value}" for e in already)
        start = len(found) + len(extra) + 1

        instruction = (
            f"<requested_changes>\n{concepts}\n</requested_changes>\n\n"
            f"<already_found_on_this_page>\n{already_text or '(nothing)'}\n"
            f"</already_found_on_this_page>\n\n"
            f"Page {page.number} of {len(artwork.pages)}. Find every place the "
            f"concepts above appear on this page that is NOT already listed. "
            f"Start your element ids at E{start}."
        )

        result = forced_tool_call(
            system=PASS2_SYSTEM,
            content=_page_content(page, instruction),
            schema_model=Inventory,
            tool_name="report_missed_elements",
            tool_description="Report elements the first pass missed for these changes",
            max_tokens=6000,
        )
        for element in result.elements:
            element.page = page.number
            extra.append(element)

    return extra


# --------------------------------------------------------------------------
# Merge, ground, attach coordinates
# --------------------------------------------------------------------------


def _dedupe_key(element: Element) -> tuple[str, str, int]:
    return (normalise(element.current_value), normalise(element.panel), element.page)


def merge_elements(primary: list[Element], extra: list[Element]) -> list[Element]:
    """Merge the two passes, dropping duplicates and re-numbering ids E1..En."""
    merged: list[Element] = []
    seen: set[tuple[str, str, int]] = set()

    for element in [*primary, *extra]:
        if not element.current_value.strip():
            continue
        key = _dedupe_key(element)
        if key in seen:
            continue
        seen.add(key)
        merged.append(element)

    # Deterministic order: page, then panel, then vertical position.
    panel_order = {
        "front": 0, "back": 1, "left side": 2, "right side": 3,
        "top": 4, "bottom": 5, "unknown": 6,
    }
    merged.sort(
        key=lambda e: (
            e.page,
            panel_order.get(normalise(e.panel), 6),
            e.bbox[1] if e.bbox else 0.0,
            normalise(e.current_value),
        )
    )

    for index, element in enumerate(merged, start=1):
        element.id = f"E{index}"
    return merged


# Kinds whose current_value describes a picture rather than quoting printed
# text: matching their words against the text layer only finds unrelated copy.
_PICTURE_KINDS = {"image"}

# The shortest run of characters (spaces ignored) we trust to point at one place.
_MIN_MATCH_CHARS = 3

# Long copy (an ingredients block, a claim) may be read slightly differently by
# the model further along; its opening words still say where it is printed.
_PREFIX_WORDS = (8, 5, 3)


def _compact_index(page: Page) -> tuple[str, list[TextSpan]]:
    """The page's text with all whitespace removed, and the span behind each character.

    Spacing is ignored on purpose. Packaging PDFs often store text one letter
    per span (arched or tracked-out headings) and break copy across lines, so
    the same words appear with arbitrary spaces in the text layer. Spans that
    repeat the same text in the same place (overprint and varnish layers) are
    kept once.
    """
    chars: list[str] = []
    owners: list[TextSpan] = []
    seen: set[tuple] = set()
    for span in page.spans:
        text = "".join(normalise(span.text).split())
        if not text:
            continue
        key = (text, tuple(round(v, 1) for v in span.bbox))
        if key in seen:
            continue
        seen.add(key)
        chars.append(text)
        owners.extend([span] * len(text))
    return "".join(chars), owners


def _box_for(needle: str, text: str, owners: list[TextSpan]) -> list[float] | None:
    """The box round the first place `needle` (spaces removed) is printed, if any."""
    if len(needle) < _MIN_MATCH_CHARS:
        return None
    start = text.find(needle)
    if start == -1:
        return None
    touched = owners[start : start + len(needle)]
    return [
        min(s.bbox[0] for s in touched),
        min(s.bbox[1] for s in touched),
        max(s.bbox[2] for s in touched),
        max(s.bbox[3] for s in touched),
    ]


def attach_bboxes(elements: list[Element], artwork: Artwork) -> None:
    """Give each element a bbox by finding its text in the PDF's text layer.

    Enables "Show on artwork" in the UI. The value must be found as one
    continuous run of printed text - never stitched together from words that
    happen to appear elsewhere on the page, which used to draw boxes over half
    the carton. No match, no bbox: the UI then says where to look instead.
    """
    indexes = {page.number: _compact_index(page) for page in artwork.pages}
    pages = {page.number: page for page in artwork.pages}

    for element in elements:
        # The model may send a box of its own. It is a guess (it put a carton's
        # barcode on the top flap), so it is only kept if no text match is
        # found below AND it actually covers text from this element.
        guessed = element.bbox
        element.bbox = None
        if element.kind in _PICTURE_KINDS:
            continue
        words = normalise(element.current_value).split()
        if not words or element.current_value.strip().lower() == "unreadable":
            continue
        # The element's own page first, then the rest, in case the model
        # numbered the page wrongly.
        order = [element.page] + [n for n in indexes if n != element.page]
        candidates = ["".join(words)] + [
            "".join(words[:n]) for n in _PREFIX_WORDS if len(words) > n
        ]
        for needle in candidates:
            for number in order:
                if number not in indexes:
                    continue
                box = _box_for(needle, *indexes[number])
                if box:
                    element.bbox = box
                    element.page = number
                    break
            if element.bbox:
                break
        if element.bbox is None and guessed and _covers_own_text(
            guessed, "".join(words), pages.get(element.page)
        ):
            element.bbox = guessed


def _covers_own_text(box: list[float], value: str, page: Page | None) -> bool:
    """True when `box` overlaps a printed span whose text is part of `value`."""
    if page is None or len(box) != 4:
        return False
    for span in page.spans:
        text = "".join(normalise(span.text).split())
        if len(text) < _MIN_MATCH_CHARS or text not in value:
            continue
        b = span.bbox
        if b[0] < box[2] and box[0] < b[2] and b[1] < box[3] and box[1] < b[3]:
            return True
    return False


def ground_elements(elements: list[Element], artwork: Artwork) -> None:
    """Set `grounded` per element against the artwork's live text layer.

    On a flat image there is no text to check against, so `grounded` stays
    False everywhere and the brief says rows are verified by the model's
    reading only. That is reported, not hidden.
    """
    if not artwork.has_live_text:
        for element in elements:
            element.grounded = False
        return

    text_by_page = {p.number: p.extracted_text() for p in artwork.pages}
    whole = artwork.extracted_text()

    for element in elements:
        if element.current_value.strip().lower() == "unreadable":
            element.grounded = False
            continue
        page_text = text_by_page.get(element.page, "")
        element.grounded = value_is_grounded(element.current_value, page_text) or (
            value_is_grounded(element.current_value, whole)
        )
        if not element.grounded and not element.note:
            element.note = "Not found in the artwork's live text - verify by eye."


def build_inventory(artwork: Artwork, changes: ChangeList) -> Inventory:
    """Stage 2: artwork -> full element inventory, grounded where possible."""
    primary, page_results = _pass1(artwork)
    extra = _pass2(artwork, changes, primary)
    elements = merge_elements(primary, extra)
    not_packaging = [r for r in page_results if not r.looks_like_packaging]
    attach_bboxes(elements, artwork)
    ground_elements(elements, artwork)
    unreadable = sum(1 for e in elements if e.current_value.strip().lower() == "unreadable")
    # Take the names off the first page that read them: a multi-page file
    # usually prints them on the front panel only.
    brand = next((r.brand_name for r in page_results if r.brand_name), "")
    product = next((r.product_name for r in page_results if r.product_name), "")
    return Inventory(
        elements=elements,
        unreadable_count=unreadable,
        brand_name=brand,
        product_name=product,
        # One page of a multi-page file may be a cover sheet; the file is only
        # "not packaging" when no page looked like a pack.
        looks_like_packaging=len(not_packaging) < len(page_results) if page_results else True,
        document_description=not_packaging[0].document_description if not_packaging else "",
    )


def format_inventory(inventory: Inventory, artwork: Artwork | None = None) -> str:
    """Printed table for the manual check in P3.1."""
    header = f"{len(inventory.elements)} element(s) found"
    if artwork is not None and not artwork.has_live_text:
        header += "  (flat image: no live text, nothing can be auto-grounded)"
    lines = [header, ""]
    lines.append(f"{'id':<5} {'kind':<11} {'grounded':<9} {'panel':<11} value")
    lines.append("-" * 100)
    for element in inventory.elements:
        value = element.current_value.replace("\n", " ")
        if len(value) > 52:
            value = value[:49] + "..."
        flag = "yes" if element.grounded else "NO"
        lines.append(
            f"{element.id:<5} {element.kind:<11} {flag:<9} {element.panel:<11} {value}"
        )
    if inventory.unreadable_count:
        lines.append("")
        lines.append(f"{inventory.unreadable_count} element(s) marked unreadable.")
    return "\n".join(lines)
