# Module behavior is kept explicit and local to this implementation.
"""Phase 1 - ingest the artwork and the email.

Turns any artwork file (PDF, PNG, JPG) into a list of `Page` objects carrying
a base64 PNG plus, for PDFs with a real text layer, text spans with bounding
boxes. Those spans are what later lets us *prove* a 'current value' is really
printed on the pack instead of trusting the model's reading.

CLI:
    python -m src.ingest samples/artwork.pdf
"""

from __future__ import annotations

import base64
import hashlib
import io
import sys
from pathlib import Path

from PIL import Image

from src.config import SETTINGS
from src.models import Artwork, Page, TextSpan

# PyMuPDF renamed its import from `fitz` to `pymupdf`. Support both.
try:  # pragma: no cover - import shim
    import pymupdf  # type: ignore
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # type: ignore

PDF_SUFFIXES = {".pdf"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}


class UnsupportedArtwork(ValueError):
    """The file is not a PDF or a supported raster image."""


class UnreadableArtwork(ValueError):
    """The file has the right extension but cannot be opened as artwork.

    Corrupt, truncated, empty, encrypted, or something else wearing a .pdf
    name. PyMuPDF raises half a dozen different exception types for these,
    several with messages like "code=7: image width must be > 0" that mean
    nothing to a brand manager, so they are all translated here.
    """


class BlankArtwork(ValueError):
    """The file opened, but there is nothing on it to read.

    Raised before any model call: analysing a blank page costs five API
    requests and produces a brief with no rows, which looks like a bug rather
    than the empty input it is.
    """


# --------------------------------------------------------------------------
# Image helpers - helps in image
# --------------------------------------------------------------------------


def downscale(image: Image.Image, max_side: int) -> Image.Image:
    """Shrink so the longest side is at most `max_side` px.

    Cost control (guide E4) and an API limit: very large pack artwork would
    otherwise be an expensive, slow request for no extra legibility.
    """
    longest = max(image.size)
    if longest <= max_side:
        return image
    scale = max_side / longest
    new_size = (max(1, int(image.width * scale)), max(1, int(image.height * scale)))
    return image.resize(new_size, Image.LANCZOS)


def to_png_base64(image: Image.Image) -> tuple[str, int, int]:
    """Encode a PIL image as base64 PNG. Returns (b64, width, height)."""
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return (
        base64.b64encode(buffer.getvalue()).decode("ascii"),
        image.width,
        image.height,
    )


# --------------------------------------------------------------------------
# Loaders
# --------------------------------------------------------------------------


# PyMuPDF's span "flags" bit for bold text.
_BOLD_FLAG = 16


def _is_bold(span: dict) -> bool:
    """True when PyMuPDF reports the span as bold, by flag or by font name.

    Some PDFs set the flag, others only name the font ("Helvetica-Bold"), so
    both are checked.
    """
    return bool(span.get("flags", 0) & _BOLD_FLAG) or "bold" in str(span.get("font", "")).lower()


def _open_pdf(path: Path):
    """Open a PDF, turning every library failure into one clear error."""
    if path.stat().st_size == 0:
        raise UnreadableArtwork(
            f"{path.name} is empty (0 bytes). Re-export or re-download the "
            f"artwork and try again."
        )
    try:
        doc = pymupdf.open(path)
    except Exception as exc:  # the library raises several unrelated types
        raise UnreadableArtwork(
            f"{path.name} could not be opened as a PDF. It may be corrupt, "
            f"only partly downloaded, or a different kind of file renamed to "
            f".pdf. Try opening it in a PDF reader first. ({type(exc).__name__})"
        ) from exc

    if doc.needs_pass:
        doc.close()
        raise UnreadableArtwork(
            f"{path.name} is password-protected. Save an unprotected copy and "
            f"upload that."
        )
    if doc.page_count == 0:
        doc.close()
        raise UnreadableArtwork(f"{path.name} has no pages in it.")
    return doc


def _load_pdf(path: Path) -> list[Page]:
    pages: list[Page] = []
    with _open_pdf(path) as doc:
        page_count = min(len(doc), SETTINGS.max_pages)
        for index in range(page_count):
            pdf_page = doc[index]

            # Render to a PNG at the configured dpi, then downscale.
            try:
                pixmap = pdf_page.get_pixmap(dpi=SETTINGS.render_dpi)
                image = Image.frombytes(
                    "RGB", (pixmap.width, pixmap.height), pixmap.samples
                )
            except Exception as exc:
                raise UnreadableArtwork(
                    f"{path.name}: page {index + 1} could not be rendered. The "
                    f"file is probably damaged. ({type(exc).__name__})"
                ) from exc
            image = downscale(image, SETTINGS.max_image_px)
            png_b64, width_px, height_px = to_png_base64(image)

            # Pull the live text layer, if any, span by span with its bbox.
            spans: list[TextSpan] = []
            text_dict = pdf_page.get_text("dict")
            for block in text_dict.get("blocks", []):
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        text = (span.get("text") or "").strip()
                        if not text:
                            continue
                        x0, y0, x1, y1 = span.get("bbox", (0, 0, 0, 0))
                        spans.append(
                            TextSpan(
                                text=text,
                                bbox=[float(x0), float(y0), float(x1), float(y1)],
                                page=index + 1,
                                bold=_is_bold(span),
                            )
                        )

            pages.append(
                Page(
                    number=index + 1,
                    png_base64=png_b64,
                    width_px=width_px,
                    height_px=height_px,
                    width_pt=float(pdf_page.rect.width),
                    height_pt=float(pdf_page.rect.height),
                    spans=spans,
                )
            )
    return pages


def _load_image(path: Path) -> list[Page]:
    if path.stat().st_size == 0:
        raise UnreadableArtwork(f"{path.name} is empty (0 bytes).")
    try:
        with Image.open(path) as raw:
            image = downscale(raw.convert("RGB"), SETTINGS.max_image_px)
            png_b64, width_px, height_px = to_png_base64(image)
    except UnreadableArtwork:
        raise
    except Exception as exc:
        raise UnreadableArtwork(
            f"{path.name} could not be opened as an image. It may be corrupt or "
            f"renamed from another format. ({type(exc).__name__})"
        ) from exc
    # A flat image has no text layer, so `spans` stays empty and every
    # 'current value' can only ever be "read by the model", not "proved".
    return [
        Page(
            number=1,
            png_base64=png_b64,
            width_px=width_px,
            height_px=height_px,
            spans=[],
        )
    ]


def page_is_blank(page: Page) -> bool:
    """True when a page carries no text and renders as one flat colour.

    Checked on the rendered pixels rather than the text layer alone, because a
    scanned blank sheet has no text either way. A page with any mark on it -
    a rule, a logo, a single word - has a spread of tones and is not blank.
    """
    import base64
    import io

    from PIL import Image

    if page.spans:
        return False
    try:
        image = Image.open(io.BytesIO(base64.b64decode(page.png_base64)))
        low, high = image.convert("L").getextrema()
    except Exception:
        return False  # If it cannot be measured, let the pipeline decide.
    return (high - low) < 8


def load_artwork(path: str | Path) -> Artwork:
    """Load a PDF or raster artwork file into page images plus text spans.

    Raises `UnreadableArtwork` for a file that cannot be opened and
    `BlankArtwork` for one that opens but has nothing on it - both before any
    model call is made, since neither can produce a brief.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Artwork file not found: {path}")

    suffix = path.suffix.lower()
    if suffix in PDF_SUFFIXES or suffix in IMAGE_SUFFIXES:
        kind = "pdf" if suffix in PDF_SUFFIXES else "image"
        loader = _load_pdf if kind == "pdf" else _load_image
        # A backstop around the whole load. PyMuPDF and Pillow raise a wide
        # family of exceptions from several different points - opening,
        # counting pages, rendering - and some of their messages ("code=7:
        # image width must be > 0") mean nothing outside the library. None of
        # them should ever reach the user who uploaded a file.
        try:
            artwork = Artwork(path=str(path), file_kind=kind, pages=loader(path))
        except (UnreadableArtwork, BlankArtwork, UnsupportedArtwork):
            raise
        except Exception as exc:
            raise UnreadableArtwork(
                f"{path.name} could not be read as artwork. It may be corrupt, "
                f"incomplete, or a different kind of file with a {suffix} name. "
                f"({type(exc).__name__})"
            ) from exc
    else:
        raise UnsupportedArtwork(
            f"{path.name}: expected a PDF or an image "
            f"({', '.join(sorted(PDF_SUFFIXES | IMAGE_SUFFIXES))})"
        )

    if all(page_is_blank(page) for page in artwork.pages):
        raise BlankArtwork(
            f"{path.name} opened, but every page is blank - there is nothing on "
            f"it to read. Check you uploaded the artwork rather than a template "
            f"or an empty export."
        )
    return artwork


def load_artwork_bytes(data: bytes, filename: str) -> Artwork:
    """Same as `load_artwork` but for an in-memory upload (Streamlit).

    The upload is saved under a hash of its contents, which is what makes the
    cache hit on a re-upload of the same file. That hash must not reach the
    user: "e3b0c44298fc1c14.pdf is empty" tells somebody who uploaded three
    files nothing about which one to fix, so any complaint about the file is
    re-raised naming the file they actually chose.
    """
    display_name = Path(filename).name or "the uploaded file"
    suffix = Path(filename).suffix.lower() or ".pdf"
    tmp_dir = SETTINGS.repo_root / "outputs" / "_uploads"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = tmp_dir / f"{hashlib.sha256(data).hexdigest()[:16]}{suffix}"
    tmp_path.write_bytes(data)
    try:
        return load_artwork(tmp_path)
    except (UnreadableArtwork, BlankArtwork, UnsupportedArtwork) as exc:
        message = str(exc).replace(tmp_path.name, display_name)
        message = message.replace(str(tmp_path), display_name)
        raise type(exc)(message) from exc.__cause__


def load_email(path: str | Path) -> str:
    """Read the product-team email as plain text, verbatim apart from BOM."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Email file not found: {path}")
    return path.read_text(encoding="utf-8-sig")


def artwork_fingerprint(path: str | Path) -> str:
    """Stable hash of the artwork file, used as a cache key."""
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return digest[:16]


# --------------------------------------------------------------------------
# CLI (verification step P1.1)
# --------------------------------------------------------------------------


def _main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: python -m src.ingest <artwork.pdf|artwork.png> [email.txt]")
        return 2

    artwork = load_artwork(argv[1])
    print(f"File       : {artwork.path}")
    print(f"Kind       : {artwork.file_kind}")
    print(f"Pages      : {len(artwork.pages)}")
    print(f"Live text  : {'yes' if artwork.has_live_text else 'no (flat image)'}")
    for page in artwork.pages:
        print(
            f"  page {page.number}: {page.width_px}x{page.height_px} px, "
            f"{len(page.spans)} text spans"
        )

    spans = [s for p in artwork.pages for s in p.spans]
    if spans:
        print("\nFirst 20 text spans:")
        for span in spans[:20]:
            box = ", ".join(f"{v:.0f}" for v in span.bbox)
            print(f"  p{span.page} [{box}]  {span.text!r}")
    else:
        print("\nNo live text layer - grounding will rely on the model's reading.")

    # Save page 1 as a PNG so the user can open it and confirm the render.
    out_dir = SETTINGS.repo_root / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "page1_render.png"
    out_path.write_bytes(base64.b64decode(artwork.pages[0].png_base64))
    print(f"\nSaved render of page 1 to {out_path} - open it and check it looks right.")

    if len(argv) > 2:
        email = load_email(argv[2])
        print(f"\nEmail      : {len(email)} characters, {len(email.splitlines())} lines")

    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_main(sys.argv))
