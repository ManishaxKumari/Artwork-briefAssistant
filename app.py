# UI behavior stays separate from the pipeline implementation.
"""Phase 8 - the review UI.

Run with:  streamlit run app.py

Flow:
  1. upload the artwork, paste or upload the email, press Analyse
  2. see the extracted changes, each tied to an exact email quote
  3. answer the follow-up questions one at a time
  4. review every brief row: sign off, edit or drop, with its source and a
     "verified on artwork" badge
  5. see the Do-not-change list and the Open items
  6. Finalise - disabled until every row has been reviewed - then download
  7. Later: upload the agency's revised artwork and check it against the
     brief (section 8) - every row done or missed, nothing protected changed

Nothing is final until the user has acted on every row. Rejected rows are
excluded from the brief but kept in the audit log.
"""

from __future__ import annotations

import base64
import html
import io
import traceback

import streamlit as st

from src.brief import (
    COLUMNS,
    NEEDS_VISUAL_VERIFICATION,
    build_brief,
    evidence_line,
    evidence_to_dataframe,
    export_all,
    open_item_label,
    pending_owner,
    rows_to_records,
)
from src.config import (
    PROVIDER_KEYS,
    SETTINGS,
    MissingAPIKey,
    has_api_key,
    sdk_is_installed,
)
from src.ingest import (
    BlankArtwork,
    UnreadableArtwork,
    UnsupportedArtwork,
    load_artwork_bytes,
)
from src.llm import LLMError
from src.pipeline import (
    EmptyRequest,
    NoChangesRequested,
    NotPackagingArtwork,
    analyse,
)
from src.revision import VERDICT_LABELS, summary_line
from src.spec_sheet import SPEC_EXTENSIONS, UnreadableSpecSheet, load_spec_sheet_bytes
from src.revision import to_dataframe as to_revision_dataframe
from src.stages.pack_checks import CHECK_LABELS
from src.stages.qa import apply_answer, defer_question, skip_question
from src.stages.verify_revision import check_revision, compare_rounds

st.set_page_config(page_title="Briefora -From Change Requests to Clarity.", layout="wide")


# --------------------------------------------------------------------------
# Session helpers
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# Toasts
# --------------------------------------------------------------------------
#
# A toast shown just before st.rerun() is lost: the rerun restarts the script
# and the message never reaches the browser. So actions QUEUE a toast in
# session state and the next run flushes it. That is also why feedback
# survives the rerun a button press causes.


# Streamlit's colour names, by outcome. The message itself is coloured, since
# st.toast has no tone of its own.
_TONE_COLOUR = {"ok": "green", "alert": "red", "warn": "orange", "info": None}


def queue_toast(
    message: str, icon: str = ":material/check_circle:", tone: str = "info"
) -> None:
    """Remember a message to show after the next rerun.

    `tone` colours it: ok (green) for something that succeeded, alert (red)
    for something that failed or was dropped, warn (orange) for something
    that needs attention. A reader should know the outcome from the colour
    before reading the words.
    """
    st.session_state.setdefault("_toasts", []).append((_tone_message(message, tone), icon))


def _tone_message(message: str, tone: str) -> str:
    """Wrap a message in Streamlit's colour markdown for its tone.

    Pure, so it can be tested on its own - the escaping matters, because a
    stray ']' inside the span would end the colour early and leak markup into
    the message.
    """
    colour = _TONE_COLOUR.get(tone)
    if not colour:
        return message
    safe = message.replace("[", "(").replace("]", ")")
    return f":{colour}[{safe}]"


def flush_toasts() -> None:
    """Show and clear any queued messages. Called once, early, each run."""
    for message, icon in st.session_state.pop("_toasts", []):
        st.toast(message, icon=icon)


def init_state() -> None:
    st.session_state.setdefault("_toasts", [])
    st.session_state.setdefault("artwork_page", 1)
    st.session_state.setdefault("state", None)
    st.session_state.setdefault("error", None)
    st.session_state.setdefault("error_detail", None)
    st.session_state.setdefault("finalised", None)
    st.session_state.setdefault("approved_reflow", False)
    st.session_state.setdefault("selected_row", None)
    st.session_state.setdefault("continue_with_open", False)
    st.session_state.setdefault("deck_index", 0)
    # Section 8: the agency's revision and the result of checking it.
    for key in REVISION_KEYS:
        st.session_state.setdefault(key, None)


REVISION_KEYS = (
    "revision_report",
    "revised_artwork",
    "revision_name",
    "revision_highlight",
    "revision_error",
    "revision_rounds",
)


def refresh_after_code_reload() -> None:
    """Rebuild saved session objects after Streamlit reloads edited code.

    When a source file changes, Streamlit re-imports it on the next run, which
    creates new classes. Objects already in session state still belong to the
    old classes, and pydantic rejects them ("Input should be a valid
    dictionary or instance of BriefRow"). Round-tripping them through plain
    data rebuilds them with the current classes, so the user's work survives.
    """
    from src import models
    from src.state import SessionState

    code_id = id(models.BriefRow)
    if st.session_state.get("_code_id") == code_id:
        return
    st.session_state["_code_id"] = code_id

    def rebuild(value, cls):
        if value is None:
            return None
        try:
            return cls.model_validate(value.model_dump())
        except Exception:  # noqa: BLE001 - unrecoverable: drop it rather than crash
            return None

    state = st.session_state.get("state")
    if state is not None:
        st.session_state["state"] = rebuild(state, SessionState)
    st.session_state["revision_report"] = rebuild(
        st.session_state.get("revision_report"), models.RevisionCheckReport
    )
    st.session_state["revised_artwork"] = rebuild(
        st.session_state.get("revised_artwork"), models.Artwork
    )
    rounds = st.session_state.get("revision_rounds") or []
    fresh_rounds = []
    for entry in rounds:
        report = rebuild(entry.get("report"), models.RevisionCheckReport)
        if report is not None:
            fresh_rounds.append({**entry, "report": report})
    st.session_state["revision_rounds"] = fresh_rounds or None


def reset() -> None:
    for key in (
        "state", "error", "error_detail", "finalised", "selected_row",
        "continue_with_open", *REVISION_KEYS,
    ):
        st.session_state[key] = None if key != "continue_with_open" else False
    st.session_state["artwork_page"] = 1
    st.session_state["deck_index"] = 0
    st.session_state["_toasts"] = []


# --------------------------------------------------------------------------
# Building blocks of the layout
# --------------------------------------------------------------------------


def section_head(number: int, title: str, blurb: str = "") -> None:
    """A numbered section row on a hairline rule: number, title, one line of why.

    A real <h3>, so screen readers and the page outline still see a heading.
    """
    st.markdown(
        f'<div class="section-wrap"><div class="section-head">'
        f'<span class="section-no">{number:02d}</span>'
        f'<h3 class="section-title">{html.escape(title)}</h3>'
        f'<p class="section-blurb">{html.escape(blurb)}</p></div></div>',
        unsafe_allow_html=True,
    )


def tiles(items: list[tuple[str, str, str]]) -> None:
    """A row of count tiles. Each item is (style, count text, label).

    style is lime (done), violet (needs attention), open (waiting) or plain.
    The label always says what the colour means, so colour is never alone.
    """
    cells = "".join(
        f'<div class="tile {style}"><span class="tile-label">{html.escape(label)}</span>'
        f'<span class="tile-count">{html.escape(count)}</span></div>'
        for style, count, label in items
    )
    st.markdown(f'<div class="tiles">{cells}</div>', unsafe_allow_html=True)


# --------------------------------------------------------------------------
# Sidebar
# --------------------------------------------------------------------------


def _docket_head() -> None:
    """The sidebar is a job bag: the artwork, the request, and the spec for
    one job. Print production hands work over in exactly that package, so the
    sidebar is labelled as one rather than as a generic settings panel."""
    st.markdown(
        '<div class="docket-head">'
        '<span class="docket-title">The job</span>'
        '<span class="docket-sub">the pack + the email + spec</span>'
        "</div>",
        unsafe_allow_html=True,
    )


def _step(number: int, label: str, mark: str = "", mark_kind: str = "quiet") -> None:
    """A numbered input step, with an optional status mark.

    Numbered because this genuinely is a sequence: there is no brief without
    an artwork and a request, in that order.
    """
    tag = f'<span class="mark {mark_kind}">{mark}</span>' if mark else ""
    st.markdown(
        f'<div class="step"><span class="step-no">{number:02d}</span>'
        f'<span class="step-label">{label}</span>{tag}</div>',
        unsafe_allow_html=True,
    )


def _setup_details() -> str:
    """The technical fix for a missing setup, for whoever installed the app."""
    env_var, console_url = PROVIDER_KEYS[SETTINGS.provider]
    if not sdk_is_installed():
        return (
            f"The {SETTINGS.provider} library is not installed. In a terminal in "
            f"the project folder run:\n\n```\npip install -r requirements.txt\n```\n\n"
            f"then restart the app."
        )
    return (
        f"Add these two lines to a file called `.env` in the project folder, "
        f"then restart the app:\n\n"
        f"```\nLLM_PROVIDER={SETTINGS.provider}\n{env_var}=your-key-here\n```\n\n"
        f"Get a key at {console_url}"
    )


def setup_ready() -> bool:
    return sdk_is_installed() and has_api_key()


SETUP_MESSAGE = (
    "The assistant isn't connected to its AI service yet, so it can't read "
    "the files. Ask whoever set up this app to finish the setup."
)


def _setup_warnings() -> None:
    """Said before Analyse is pressed, in plain words; the fix is tucked away."""
    if setup_ready():
        return
    st.warning(SETUP_MESSAGE)
    with st.expander("Setup steps (for whoever installed the app)"):
        st.markdown(_setup_details())


def input_panel(analysed: bool) -> tuple[bytes | None, str, str, bool, str, str]:
    """The three inputs - pack, email, optional spec sheet - and the button.

    It lives in the main column until there is a brief to show, then moves to
    the sidebar - so the first screen is about getting started, and afterwards
    the whole width belongs to the work. Every widget is keyed, so its value
    survives the move.
    """
    if analysed:
        target = st.sidebar
    else:
        _, target, _ = st.columns([1, 3, 1])
    with target:
        _docket_head()
        _setup_warnings()

        # ---- 1. the artwork -------------------------------------------------
        artwork_head = st.empty()
        upload = st.file_uploader(
            "Pack artwork",
            type=["pdf", "png", "jpg", "jpeg", "webp", "tif", "tiff"],
            help="The current pack design, as a PDF or an image.",
            label_visibility="collapsed",
            key="artwork_upload",
        )
        with artwork_head:
            if upload is not None:
                _step(1, "The pack artwork", "added", "done")
            else:
                _step(1, "The pack artwork", "PDF or image", "pending")

        # ---- 2. the change request -----------------------------------------
        request_head = st.empty()
        email_text = st.text_area(
            "Email text",
            height=170 if analysed else 220,
            label_visibility="collapsed",
            placeholder=(
                "Paste the email from the product team here.\n\n"
                "For example: \"We are moving Berry Crunch from 480 g to 600 g "
                "and replacing the honey with date syrup...\""
            ),
            key="email_text_input",
        )
        with request_head:
            if email_text.strip():
                _step(2, "The email", "added", "done")
            else:
                _step(2, "The email", "paste it below", "pending")

        # ---- 3. the spec / content sheet (optional) -------------------------
        spec_head = st.empty()
        spec_note = st.empty()
        spec_upload = st.file_uploader(
            "Spec sheet",
            type=list(SPEC_EXTENSIONS),
            help=(
                "Optional. The product content sheet (Excel or CSV). It helps "
                "spot everything else that has to change."
            ),
            label_visibility="collapsed",
            key="spec_upload",
        )
        spec_text = ""
        spec_name = ""
        spec_error = ""
        if spec_upload is not None:
            spec_name = spec_upload.name
            try:
                spec_text = load_spec_sheet_bytes(spec_upload.getvalue(), spec_name)
            except UnreadableSpecSheet as exc:
                spec_error = str(exc)
        with spec_head:
            if spec_text:
                _step(3, "Product spec sheet", "added", "done")
            elif spec_error:
                _step(3, "Product spec sheet", "can't read it", "pending")
            else:
                _step(3, "Product spec sheet", "optional", "quiet")
        with spec_note:
            if spec_error:
                st.error(spec_error)

        # ---- the action, right after the things it acts on ------------------
        st.markdown('<div class="docket-rule"></div>', unsafe_allow_html=True)
        ready = upload is not None and bool(email_text.strip())
        analyse_clicked = st.button(
            "Create the brief" if not analysed else "Create the brief again",
            type="primary",
            width="stretch",
            disabled=not ready,
            help=(
                "Read the pack and the email, work out every change, and draft the brief."
                if ready
                else "Add the pack artwork and paste the email first."
            ),
            key="analyse_button",
        )
        st.markdown(
            '<div class="docket-note">'
            + (
                "Takes about a minute."
                if ready
                else "Add the pack artwork and paste the email to start."
            )
            + "</div>",
            unsafe_allow_html=True,
        )

        if analysed and st.button("Start over", width="stretch", key="start_over"):
            reset()
            st.rerun()

    return (
        upload.getvalue() if upload is not None else None,
        upload.name if upload is not None else "",
        email_text,
        analyse_clicked,
        spec_text,
        spec_name,
    )


# --------------------------------------------------------------------------
# Sections
# --------------------------------------------------------------------------


def show_changes(state) -> None:
    section_head(
        1,
        "What the email asks for",
        "Each change is tied to the exact line that asked for it. If we couldn't "
        "find that line word for word, it's flagged.",
    )

    # One compact table: number, the change, the email line it came from.
    rows = []
    for number, change in enumerate(state.changes.changes, start=1):
        if change.status == "pending":
            note = '<span class="mark pending">arrives later</span>'
        elif not change.quote_verified:
            note = '<span class="mark implied">check wording</span>'
        else:
            note = '<span class="tick ok" title="Found in the email">&#10003;</span>'
        rows.append(
            f"<tr><td class='n'>{number}</td>"
            f"<td>{html.escape(change.summary)}</td>"
            f"<td class='q'>&ldquo;{html.escape(change.source_quote)}&rdquo;</td>"
            f"<td class='s'>{note}</td></tr>"
        )
    st.markdown(
        '<table class="changes-table"><thead><tr><th>#</th><th>Change</th>'
        "<th>From the email</th><th></th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>",
        unsafe_allow_html=True,
    )


def show_pack_checks(report, what: str) -> None:
    """Arithmetic and consistency checks on the printed text of one artwork.

    `what` names the artwork ("the pack", "the revision"). Opened by default
    when something does not add up, so a finding is never hidden.
    """
    count = len(report.findings)
    label = f"Pack checks on {what} - " + (
        f"{count} thing(s) do not add up" if count else "everything adds up"
    )
    with st.expander(label, expanded=bool(count), icon=":material/calculate:"):
        st.caption(
            "We checked that the numbers printed on the pack add up. Anything "
            "that doesn't is listed here and added to the brief for the product "
            "team to fix."
        )
        for note in report.notes:
            st.info(note)
        if report.checks_run:
            checked_labels = [CHECK_LABELS.get(n) or n for n in report.checks_run]
            st.caption("Checked: " + ", ".join(checked_labels))
        for finding in report.findings:
            st.warning(
                f"{finding.detail}  \nPage {finding.page}.",
                title=finding.title,
                icon=":material/error:",
            )


def show_questions(state) -> None:
    section_head(
        2,
        "A few questions first",
        "Only the ones that block a correct brief. We'd rather ask than guess.",
    )
    open_questions = [q for q in state.questions if q.state == "open"]

    if not open_questions:
        st.success("No questions. We have what we need.")
        return

    st.caption(
        f"{len(open_questions)} to go, one at a time."
    )

    question = open_questions[0]
    with st.container(border=True):
        st.markdown(f"**{question.text}**")
        st.caption(f"Why it matters: {question.why_it_matters}")
        if question.evidence:
            # Rendered rather than st.code: a code block does not wrap, so long
            # evidence was clipped at the right edge - and this is a quotation
            # from the email or the pack, not code.
            st.markdown(
                f'<div class="evidence">{html.escape(question.evidence)}</div>',
                unsafe_allow_html=True,
            )
        if question.blocks_rows:
            st.caption(f"Holding up rows {', '.join(question.blocks_rows)}")

        if question.suggested_answers:
            cols = st.columns(len(question.suggested_answers))
            for index, suggestion in enumerate(question.suggested_answers):
                if cols[index].button(suggestion, key=f"sug_{question.id}_{index}"):
                    _answer(state, question.id, suggestion)

        answer = st.text_input("Your answer", key=f"ans_{question.id}")
        a, b, c = st.columns(3)
        if a.button("Submit answer", key=f"sub_{question.id}", type="primary"):
            if answer.strip():
                _answer(state, question.id, answer.strip())
            else:
                st.warning("Type an answer, or skip for now.")
        if b.button("Skip for now", key=f"skip_{question.id}",
                    width="stretch"):
            skip_question(state, question.id)
            queue_toast(
                f"{question.id} skipped - affected rows marked 'to be supplied'",
                ":material/skip_next:",
                tone="warn",
            )
            st.rerun()
        if c.button("Ask me later", key=f"later_{question.id}",
                    width="stretch"):
            defer_question(state, question.id)
            queue_toast(
                f"{question.id} deferred - listed as an open item",
                ":material/schedule:",
                tone="warn",
            )
            st.rerun()

    if len(open_questions) > 1:
        with st.expander(f"{len(open_questions) - 1} more after this one"):
            for other in open_questions[1:]:
                st.markdown(f"- **{other.id}**: {other.text}")

    st.checkbox(
        "Continue to the brief with these questions still open",
        key="continue_with_open",
        help="Open items are listed clearly in the final brief.",
    )


def _answer(state, question_id: str, text: str) -> None:
    try:
        result = apply_answer(state, question_id, text)
        if result.contradicts_email:
            queue_toast(
                f"{question_id}: that answer disagrees with the email - nothing was "
                f"overwritten. Please confirm which to follow.",
                ":material/warning:",
                tone="warn",
            )
        else:
            updated = len(result.row_updates)
            queue_toast(
                f"{question_id} answered"
                + (f" - {updated} row{'s' if updated != 1 else ''} updated" if updated else ""),
                ":material/check_circle:",
                tone="ok",
            )
    except Exception as exc:  # noqa: BLE001 - surface a friendly message
        queue_toast(f"Could not apply that answer: {exc}", ":material/error:", tone="alert")
    st.rerun()


def locate_on_artwork(state, row) -> None:
    """Point the artwork pane at a row's element, and always say what happened.

    The old button silently did nothing whenever the element had no
    coordinates - an illustration, or any element on a flat image - which made
    it look broken. Now every outcome gets a message.
    """
    element = state.inventory.by_id(row.element_id)
    st.session_state["selected_row"] = row.id

    if element is None:
        queue_toast(f"{row.id}: no artwork element recorded", ":material/error:", tone="alert")
        return

    st.session_state["artwork_page"] = element.page

    if element.bbox:
        queue_toast(
            f"{row.id} highlighted on page {element.page} - {element.location}",
            ":material/my_location:",
            tone="info",
        )
    elif state.artwork and not state.artwork.has_live_text:
        queue_toast(
            f"This artwork is a flat image, so we can't point to the exact spot. "
            f"Look here: {element.location}",
            ":material/info:",
            tone="warn",
        )
    else:
        queue_toast(
            f"We can't point to the exact spot for the {row.element.lower()}. "
            f"Look here: {element.location}",
            ":material/info:",
            tone="warn",
        )


def show_artwork(state) -> None:
    """Artwork preview, with the selected row's element boxed in red."""
    if not state.artwork:
        return

    pages = state.artwork.pages
    page_numbers = [p.number for p in pages]

    # A row's "Show on artwork" sets this, so the right page is already shown.
    wanted = st.session_state.get("artwork_page", 1)
    if wanted not in page_numbers:
        wanted = page_numbers[0]

    if len(pages) > 1:
        wanted = st.selectbox(
            "Artwork page",
            page_numbers,
            index=page_numbers.index(wanted),
            format_func=lambda n: f"Page {n}",
            label_visibility="collapsed",
        )
        st.session_state["artwork_page"] = wanted

    page = next(p for p in pages if p.number == wanted)
    image_bytes = _decode_page(page.png_base64)

    row_id = st.session_state.get("selected_row")
    row = state.row(row_id) if row_id else None
    element = state.inventory.by_id(row.element_id) if row else None

    highlighted = False
    if (
        element
        and element.bbox
        and element.page == page.number
        and page.width_pt
        and page.height_pt
    ):
        image_bytes = _highlight_cached(
            image_bytes, page.width_pt, page.height_pt, tuple(element.bbox)
        )
        highlighted = True

    if row is not None:
        banner, clear = st.columns([4, 1])
        with banner:
            if highlighted:
                st.success(f"**{row.id}** - {row.element}", icon=":material/my_location:")
            else:
                st.info(
                    f"**{row.id}** - {row.element}  \n"
                    f"No box to draw; location: {row.location}",
                    icon=":material/info:",
                )
        with clear:
            if st.button("Clear", key="clear_highlight", width="stretch"):
                st.session_state["selected_row"] = None
                st.rerun()
    else:
        st.caption(
            "Press **Show on artwork** on any row below to box it here."
        )

    st.image(image_bytes, width="stretch", alt=f"The pack artwork, page {page.number}")


@st.cache_data(show_spinner=False, max_entries=16)
def _decode_page(png_base64: str) -> bytes:
    """Base64 -> PNG bytes, cached.

    Streamlit reruns the whole script on every click, and the artwork is a
    multi-megabyte image. Decoding it afresh each time is the single biggest
    cause of the UI feeling sluggish, and the result never changes.
    """
    return base64.b64decode(png_base64)


@st.cache_data(show_spinner=False, max_entries=32)
def _highlight_cached(
    image_bytes: bytes, width_pt: float, height_pt: float, bbox: tuple[float, ...]
) -> bytes:
    """Cached wrapper: the same row highlighted twice costs nothing the second time."""
    return _highlight_image(image_bytes, width_pt, height_pt, list(bbox))


def _highlight_image(
    image_bytes: bytes, width_pt: float, height_pt: float, bbox: list[float]
) -> bytes:
    """Draw a box around a bbox given in PDF points, on the rendered PNG."""
    from PIL import Image, ImageDraw

    image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    scale_x = image.width / width_pt
    scale_y = image.height / height_pt
    box = [
        bbox[0] * scale_x - 4,
        bbox[1] * scale_y - 4,
        bbox[2] * scale_x + 4,
        bbox[3] * scale_y + 4,
    ]
    draw = ImageDraw.Draw(image)
    draw.rectangle(box, outline=(220, 40, 40), width=max(2, image.width // 350))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def show_review_table(state) -> None:
    section_head(
        3,
        "The brief, row by row",
        "One row at a time. Sign off or drop it and the next undecided row comes up. "
        "Nothing goes to the agency until every row has your decision.",
    )

    if not state.rows:
        st.warning("We couldn't draft any rows. Check the changes and what we read on the pack, above.")
        return

    colour_bar(state)

    bulk1, bulk2, spacer, toggle = st.columns([1, 1, 1.2, 1.4], vertical_alignment="center")
    if bulk1.button("Sign off all", width="stretch",
                    help="Sign off every row not yet decided."):
        count = len(state.unreviewed_rows())
        for row in state.unreviewed_rows():
            state.accept_row(row.id)
        queue_toast(
            f"{count} row{'s' if count != 1 else ''} signed off" if count
            else "Nothing left to review",
            ":material/done_all:" if count else ":material/info:",
            tone="ok" if count else "info",
        )
        st.rerun()
    if bulk2.button("Reset", width="stretch",
                    help="Set every row back to not-yet-signed-off."):
        for row in state.rows:
            row.status = "pending"
        state.log("user", "reset-review")
        st.session_state["deck_index"] = 0
        queue_toast("All decisions cleared", ":material/restart_alt:", tone="info")
        st.rerun()
    show_all = toggle.toggle("Show all rows", key="deck_show_all")

    if show_all:
        for row in state.rows:
            _row_card(state, row)
        return

    # ---- the deck: one card, a strip of dots, previous / next ----------------
    index = min(max(st.session_state.get("deck_index", 0), 0), len(state.rows) - 1)
    st.session_state["deck_index"] = index
    row = state.rows[index]

    dots = []
    for position, other in enumerate(state.rows):
        classes = ["dot", other.status]
        if position == index:
            classes.append("here")
        dots.append(f'<span class="{" ".join(classes)}" title="{other.id}"></span>')
    st.markdown(
        f'<div class="deck-strip"><span class="deck-dots">{"".join(dots)}</span>'
        f'<span class="deck-count">{index + 1} of {len(state.rows)}</span></div>',
        unsafe_allow_html=True,
    )

    _row_card(state, row, in_deck=True)

    nav = st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center")
    back = jump = forward = nav
    if back.button("Previous", icon=":material/arrow_back:",
                   disabled=index == 0, key="deck_prev"):
        st.session_state["deck_index"] = index - 1
        st.rerun()
    choice = jump.selectbox(
        "Jump to row",
        options=list(range(len(state.rows))),
        index=index,
        format_func=lambda i: f"{state.rows[i].id}  {state.rows[i].element}",
        label_visibility="collapsed",
        key=f"deck_jump_{index}",
        width=260,
    )
    if choice != index:
        st.session_state["deck_index"] = choice
        st.rerun()
    if forward.button("Next", icon=":material/arrow_forward:", icon_position="right",
                      disabled=index == len(state.rows) - 1, key="deck_next"):
        st.session_state["deck_index"] = index + 1
        st.rerun()


def _next_undecided(state, after: int) -> int:
    """The position of the next row still waiting for a decision, else `after`."""
    count = len(state.rows)
    for step in range(1, count + 1):
        position = (after + step) % count
        if state.rows[position].status == "pending":
            return position
    return after


def _row_card(state, row, in_deck: bool = False) -> None:
    """One brief row: where it came from, the decision, the fields and the actions.

    In the deck, Sign off and Drop move straight on to the next undecided row,
    so reviewing feels like swiping through a stack rather than scrolling a wall.
    """
    # A proof is signed off, amended or dropped - the words a production person
    # already uses - rather than "accepted / edited / rejected".
    stamp_for = {
        "pending": ("waiting", "Not signed off"),
        "accepted": ("signed", "Signed off"),
        "edited": ("amended", "Amended"),
        "rejected": ("dropped", "Dropped"),
    }
    stamp_class, stamp_text = stamp_for[row.status]
    position = state.rows.index(row)

    def advance() -> None:
        if in_deck:
            st.session_state["deck_index"] = _next_undecided(state, position)

    # The status is in the key, so CSS can colour the whole card by it.
    # Streamlit gives every keyed element a `st-key-<key>` class.
    with st.container(border=True, key=f"rowcard_{row.status}_{row.id}"):
        st.markdown(
            f'<div class="ink-strip {row.origin}"></div>'
            f'<span class="prov-{row.origin}" hidden></span>',
            unsafe_allow_html=True,
        )
        head, badges = st.columns([3, 1])
        with head:
            st.markdown(
                f'<span class="row-head"><span class="row-ref">{row.id}</span>'
                f"{html.escape(row.element)}</span>",
                unsafe_allow_html=True,
            )
            marks = []
            # Both words: "Implied" is the term the brief is graded on, the
            # gloss after it is what a designer actually needs to know.
            if row.origin == "implied":
                marks.append(
                    '<span class="mark implied" title="Worked out from the '
                    'requested changes, not asked for in the email">'
                    "Implied &middot; not in the email</span>"
                )
            else:
                marks.append(
                    '<span class="mark email" title="Asked for in the email">'
                    "Explicit &middot; from the email</span>"
                )
            if row.pending_item:
                owner = html.escape(pending_owner(state, row))
                marks.append(f'<span class="mark pending">awaiting {owner}</span>')
            elif row.needs_confirmation:
                marks.append('<span class="mark pending">needs a value</span>')
            marks.append(
                '<span class="mark quiet" title="Current value was matched in text '
                'read from the artwork file">Verified &middot; matches the pack</span>'
                if row.verified_on_artwork
                else '<span class="mark pending" title="Current value could not be '
                'matched in text read from the artwork file">'
                "Needs visual verification</span>"
            )
            st.markdown("".join(marks), unsafe_allow_html=True)
        with badges:
            st.markdown(
                f'<div style="text-align:right">'
                f'<span class="stamp {stamp_class}">{stamp_text}</span></div>',
                unsafe_allow_html=True,
            )

        left, right = st.columns(2)
        with left:
            st.text_area(
                COLUMNS[1],
                value=row.current_value,
                key=f"cur_{row.id}",
                height=80,
                disabled=True,
                help="Read from the artwork - edit the artwork, not the brief.",
            )
            st.text_input(COLUMNS[3], value=row.location, key=f"loc_{row.id}")
        with right:
            st.text_area(COLUMNS[2], value=row.new_value, key=f"new_{row.id}", height=80)
            st.text_input(COLUMNS[4], value=row.reason, key=f"rea_{row.id}")

        st.caption(f"{COLUMNS[5]}: {row.source}")

        # A wrapping row: on a narrow column the buttons flow onto a second
        # line instead of being squeezed until their labels are cut off.
        actions = st.container(horizontal=True, gap="small")
        a = b = c = d = actions
        if a.button(
            "Sign off",
            key=f"acc_{row.id}",
            help="Keep this row in the brief, with any edits above.",
        ):
            changed = _save_edits(state, row.id)
            state.accept_row(row.id)
            advance()
            queue_toast(
                f"{row.id} signed off" + (" with your edits" if changed else ""),
                ":material/check_circle:",
                tone="ok",
            )
            st.rerun()
        if b.button(
            "Save edits",
            key=f"sav_{row.id}",
            help="Keep your changes without deciding on the row yet.",
        ):
            changed = _save_edits(state, row.id)
            queue_toast(
                f"{row.id} saved" if changed else f"{row.id}: nothing changed",
                ":material/save:" if changed else ":material/info:",
                tone="ok" if changed else "info",
            )
            st.rerun()
        if c.button(
            "Drop",
            key=f"rej_{row.id}",
            help="Drop this row from the brief. It stays in the audit log.",
        ):
            state.reject_row(row.id, reason="rejected in review")
            advance()
            queue_toast(
                f"{row.id} dropped - excluded from the brief",
                ":material/block:",
                tone="alert",
            )
            st.rerun()
        if d.button(
            "Show on artwork",
            key=f"loc2_{row.id}",
            help=(
                "Draw a red box around this element on the artwork image, "
                "so you can see exactly what the designer must change."
            ),
        ):
            locate_on_artwork(state, row)
            st.rerun()


def _save_edits(state, row_id: str) -> bool:
    """Copy the widget values back into the row. True if anything changed."""
    row = state.row(row_id)
    before = (row.new_value, row.location, row.reason) if row else None
    for field, key in (
        ("new_value", f"new_{row_id}"),
        ("location", f"loc_{row_id}"),
        ("reason", f"rea_{row_id}"),
    ):
        if key in st.session_state:
            state.edit_row(row_id, field, st.session_state[key])
    after = (row.new_value, row.location, row.reason) if row else None
    return before != after


def show_side_rail(state) -> None:
    """The column under the artwork: the job at a glance, in small boxes.

    Everything here used to be a full-width section further down the page.
    Moved beside the artwork it fills the empty space there and the main
    column gets much shorter.
    """
    brief = build_brief(
        state,
        approved_reflow=st.session_state["approved_reflow"],
        include_unreviewed=True,
    )
    signed = len(state.rows) - len(state.unreviewed_rows())
    open_questions = len([q for q in state.questions if q.state == "open"])
    tiles(
        [
            ("lime", f"{signed}/{len(state.rows)}", "Signed off"),
            ("violet", str(open_questions), "Questions open"),
        ]
    )

    show_pack_checks(state.pack_checks, "the pack")

    with st.container(border=True):
        st.markdown(
            f'<div class="rail-title">Leave these alone <span class="rail-count">'
            f"{len(brief.do_not_change)}</span></div>",
            unsafe_allow_html=True,
        )
        if brief.do_not_change:
            items = "".join(
                f'<li><span class="tick ok">&#10003;</span><span>{html.escape(item.element)}'
                f'<small>{html.escape(item.location)}</small></span></li>'
                for item in brief.do_not_change
            )
            st.markdown(f'<ul class="rail-list">{items}</ul>', unsafe_allow_html=True)
        else:
            st.caption("Nothing marked as protected yet.")

    with st.container(border=True):
        st.markdown(
            f'<div class="rail-title">Still open <span class="rail-count">'
            f"{len(brief.open_items)}</span></div>",
            unsafe_allow_html=True,
        )
        if brief.open_items:
            # The category first: a conflict needs a decision, missing
            # information needs a value, pending external input needs only
            # time, and human verification needs somebody to look at the pack.
            # Listed undifferentiated they all read as "chase the product
            # team", which is wrong for half of them.
            items = "".join(
                f'<li><span class="tick open">&#9675;</span><span>'
                f"{html.escape(item.item)}"
                f"<small>{html.escape(open_item_label(item))} &middot; "
                f"{html.escape(item.owner)}</small></span></li>"
                for item in brief.open_items
            )
            st.markdown(f'<ul class="rail-list">{items}</ul>', unsafe_allow_html=True)
        else:
            st.caption("Nothing left open.")



def show_finalise(state) -> None:
    section_head(4, "Sign it off", "When every row has a decision, export the brief for the agency.")
    unreviewed = state.unreviewed_rows()
    blocking = [q for q in state.questions if q.state == "open" and q.blocks_rows]

    if unreviewed:
        st.warning(
            f"{len(unreviewed)} row(s) still need a decision "
            f"({', '.join(r.id for r in unreviewed)}). Sign off, edit or drop each one."
        )
    if blocking and not st.session_state.get("continue_with_open"):
        st.info(
            f"{len(blocking)} question(s) still open. Answer them, or tick "
            f"'Continue to the brief with these questions still open' above."
        )

    can_finalise = not unreviewed and (
        not blocking or st.session_state.get("continue_with_open")
    )

    if st.button("Finalise and export", type="primary", disabled=not can_finalise):
        brief = build_brief(
            state, approved_reflow=st.session_state["approved_reflow"]
        )
        paths = export_all(brief)
        st.session_state["finalised"] = {k: str(v) for k, v in paths.items()}
        state.log("user", "finalise", detail=f"{len(brief.rows)} rows exported")
        queue_toast(
            f"Brief finalised - {len(brief.rows)} rows exported in 4 formats",
            ":material/task_alt:",
            tone="ok",
        )
        st.rerun()

    finalised = st.session_state.get("finalised")
    if finalised:
        st.success("The brief is ready for the agency.", title="Done")
        brief = build_brief(state, approved_reflow=st.session_state["approved_reflow"])
        # The brief's own confidence, stated before the table rather than
        # discovered afterwards: how much was asked for, how much we inferred,
        # and how much nobody has verified against the pack.
        st.caption(evidence_line(brief))
        st.dataframe(rows_to_records(brief), width="stretch", hide_index=True)

        with st.expander("Evidence for each row", expanded=False):
            st.caption(
                "Explicit rows were asked for in the email. Implied rows follow "
                "from those changes and are ours to justify. "
                f"\u201c{NEEDS_VISUAL_VERIFICATION}\u201d means the current value "
                "could not be matched in text read from the artwork file - check it "
                "against the pack before working from it."
            )
            st.dataframe(
                evidence_to_dataframe(brief), width="stretch", hide_index=True
            )

        cols = st.columns(len(finalised))
        for index, (kind, path) in enumerate(finalised.items()):
            with open(path, "rb") as handle:
                cols[index].download_button(
                    f"Download {kind.upper()}",
                    data=handle.read(),
                    file_name=path.rsplit("/", 1)[-1],
                    width="stretch",
                )

        if state.rejected_rows():
            with st.expander(f"Changes you dropped ({len(state.rejected_rows())})"):
                st.dataframe(
                    [
                        {"row": r.id, "element": r.element, "current": r.current_value}
                        for r in state.rejected_rows()
                    ],
                    width="stretch",
                    hide_index=True,
                )



# --------------------------------------------------------------------------
# 8. Check the agency's revision
# --------------------------------------------------------------------------
#
# Once the brief is out, the agency sends back a revised artwork. This section
# checks it against the brief with plain text matching (no model call, no API
# key): every row done or missed, every "Do not change" item left alone.

# Verdicts that need the user's attention, and the ink that marks them.
ATTENTION_MARK = {"missed": "pending", "partly_done": "pending", "changed": "implied"}


def run_revision_check(state, data: bytes, name: str) -> None:
    """Read the revised artwork, check it against the finalised brief, remember the result."""
    try:
        revised = load_artwork_bytes(data, name)
    except Exception as exc:  # noqa: BLE001 - a bad upload gets a message, not a trace
        st.session_state["revision_error"] = f"Could not read {name}: {exc}"
        return

    brief = build_brief(state, approved_reflow=st.session_state["approved_reflow"])
    report = check_revision(brief, state.artwork, revised)
    st.session_state["revision_report"] = report
    # Every check is one round; keep them all so round N can be compared with N-1.
    rounds = st.session_state.get("revision_rounds") or []
    rounds.append({"name": name, "report": report})
    st.session_state["revision_rounds"] = rounds
    st.session_state["revised_artwork"] = revised
    st.session_state["revision_name"] = name
    st.session_state["revision_highlight"] = None
    st.session_state["revision_error"] = None
    state.log("user", "check_revision", detail=f"{name}: {summary_line(report)}")

    # Unrequested text changes need the user's eye as much as a missed row.
    problems = len(report.problems()) + len(report.unrequested)
    if problems:
        queue_toast(f"Revision checked - {problems} item(s) need attention", ":material/warning:")
    else:
        queue_toast("Revision checked - it matches the brief", ":material/task_alt:")


def show_revised_page(revised, highlight: dict | None) -> None:
    """The revised artwork, with the selected leftover text boxed in red."""
    page_number = highlight["page"] if highlight else revised.pages[0].number
    page = next((p for p in revised.pages if p.number == page_number), revised.pages[0])
    image_bytes = _decode_page(page.png_base64)
    if highlight and page.width_pt and page.height_pt:
        image_bytes = _highlight_cached(
            image_bytes, page.width_pt, page.height_pt, tuple(highlight["bbox"])
        )
        alt = f"Revised artwork, page {page.number}, with {highlight['label']} boxed in red"
    else:
        alt = f"Revised artwork, page {page.number}"
    st.image(image_bytes, width="stretch", alt=alt)


def show_unrequested(report) -> None:
    """Text the agency added or removed although no brief row asked for it."""
    changes = report.unrequested
    label = "Changes nobody asked for - " + (f"{len(changes)} found" if changes else "none")
    with st.expander(label, expanded=bool(changes), icon=":material/difference:"):
        st.caption(
            "Every word added or removed in the revision that no brief row, and no "
            "Do-not-change item, explains. Line breaks are ignored."
        )
        if not changes:
            st.success("Every text change in the revision is explained by the brief.")
        for index, change in enumerate(changes):
            with st.container(border=True):
                st.markdown(
                    f'<span class="mark implied">{change.kind}</span>'
                    f'<span class="row-ref">page {change.page}</span>',
                    unsafe_allow_html=True,
                )
                st.markdown(
                    f'<div class="evidence">{html.escape(change.context or change.text)}</div>',
                    unsafe_allow_html=True,
                )
                # Added text is on the revision, so it can be boxed there.
                if change.kind == "added" and change.bbox and st.button(
                    "Show on revision", icon=":material/my_location:", key=f"unrequested_show_{index}"
                ):
                    st.session_state["revision_highlight"] = {
                        "page": change.page,
                        "bbox": change.bbox,
                        "label": f"added text {change.text!r}",
                    }
                    queue_toast(f"Added text boxed on page {change.page} of the revision", ":material/my_location:")
                    st.rerun()


def show_picture_changes(report) -> None:
    """Areas outside the text whose pixels changed: pictures, barcode bars."""
    if not report.pictures_compared:
        st.caption(
            "Pictures were not compared: the two files cannot be matched pixel for pixel "
            "(different page sizes or a missing render)."
        )
        return
    changes = report.picture_changes
    label = "Picture changes - " + (f"{len(changes)} area(s)" if changes else "none")
    with st.expander(label, expanded=bool(changes), icon=":material/image:"):
        st.caption(
            "Areas outside all text where the revision's pixels differ from the original's. "
            "This says where something changed, not what - look at each one."
        )
        if not changes:
            st.success("No picture changed anywhere outside the text.")
        for index, change in enumerate(changes):
            if st.button(
                f"Show area {index + 1} (page {change.page})",
                icon=":material/my_location:",
                key=f"picture_show_{index}",
            ):
                st.session_state["revision_highlight"] = {
                    "page": change.page,
                    "bbox": change.bbox,
                    "label": f"picture area {index + 1}",
                }
                queue_toast(f"Picture area {index + 1} boxed on the revision", ":material/my_location:")
                st.rerun()


def show_round_comparison(previous: dict, current: dict, number: int) -> None:
    """What this round fixed, left open and broke, compared with the last one."""
    comparison = compare_rounds(previous["report"], current["report"])
    with st.container(border=True):
        st.markdown(f"**Round {number} compared with round {number - 1}** ({previous['name']})")
        fixed, still, new = st.columns(3)
        for column, title, labels, icon in (
            (fixed, "Fixed", comparison.fixed, ":material/check_circle:"),
            (still, "Still open", comparison.still_open, ":material/pending:"),
            (new, "New this round", comparison.new_problems, ":material/error:"),
        ):
            with column:
                st.markdown(f"{icon} **{title} ({len(labels)})**")
                for label in labels:
                    st.caption(label)


def show_revision_check(state) -> None:
    """Section 8: upload the agency's revision and check it against the brief."""
    if not st.session_state.get("finalised"):
        return

    section_head(
        5,
        "Check what the agency sent back",
        "Drop in the revised artwork and we'll check it against this brief, line by "
        "line.",
    )

    upload = st.file_uploader(
        "Revised artwork from the agency",
        type=["pdf", "png", "jpg", "jpeg"],
        key="revised_upload",
    )
    if st.button(
        "Check the revision",
        type="primary",
        icon=":material/fact_check:",
        disabled=upload is None,
        key="check_revision",
    ):
        if upload is not None:
            run_revision_check(state, upload.getvalue(), upload.name)
            st.rerun()

    if st.session_state.get("revision_error"):
        st.error(st.session_state["revision_error"])

    report = st.session_state.get("revision_report")
    if report is None:
        return

    rounds = st.session_state.get("revision_rounds") or []
    st.markdown(f"**Round {len(rounds)}:** {st.session_state.get('revision_name', '')}")
    if len(rounds) > 1:
        show_round_comparison(rounds[-2], rounds[-1], len(rounds))
    counts = report.counts()
    tiles(
        [
            ("lime", f"{counts.get('done', 0)} done", "Done as asked"),
            ("violet", f"{len(report.problems())}", "Needs attention"),
            ("open", f"{counts.get('waiting', 0)} waiting", "No value yet"),
            ("plain", f"{counts.get('check_by_eye', 0) + counts.get('not_found', 0)}", "Check by eye"),
        ]
    )
    st.caption(summary_line(report))
    if not report.revised_has_live_text:
        st.warning(
            "This file is a flat image, so we couldn't read its text "
            "automatically. Please check every item by eye.",
            title="Flat image",
        )

    problems = report.problems()
    if problems:
        st.warning(
            "These don't match the brief. Send them back to the agency.",
            title=f"{len(problems)} item(s) need attention",
        )
        for index, check in enumerate(problems):
            label = getattr(check, "row_id", "") or "Do not change"
            with st.container(border=True):
                mark = ATTENTION_MARK.get(check.verdict, "quiet")
                st.markdown(
                    f'<div class="ink-strip {"open" if mark == "pending" else "implied"}"></div>'
                    f'<span class="mark {mark}">{html.escape(VERDICT_LABELS[check.verdict])}</span>'
                    f'<span class="row-head"><span class="row-ref">{html.escape(label)}</span>'
                    f"{html.escape(check.element)}</span>",
                    unsafe_allow_html=True,
                )
                st.markdown(
                    f'<div class="evidence">{html.escape(check.evidence)}</div>',
                    unsafe_allow_html=True,
                )
                leftovers = getattr(check, "old_value_hits", [])
                if leftovers and st.button(
                    "Show on revision",
                    icon=":material/my_location:",
                    key=f"revision_show_{index}",
                ):
                    hit = leftovers[0]
                    st.session_state["revision_highlight"] = {
                        "page": hit.page,
                        "bbox": hit.bbox,
                        "label": f"{label} {check.element}",
                    }
                    queue_toast(
                        f"{label}: leftover text boxed on page {hit.page} of the revision",
                        ":material/my_location:",
                    )
                    st.rerun()
    elif report.unrequested:
        st.info(
            "Every brief item that can be checked as text matches, but the agency "
            "also changed text nobody asked for - see below.",
            title="The brief items match",
        )
    else:
        st.success(
            "Every item that can be checked as text matches the brief.",
            title="The revision matches the brief",
        )

    show_unrequested(report)
    show_picture_changes(report)
    show_pack_checks(report.pack_checks, "the revision")

    st.dataframe(
        to_revision_dataframe(report),
        hide_index=True,
        alt="Every brief row and protected item with its verdict against the revised artwork",
    )
    st.download_button(
        "Download the check (CSV)",
        data=to_revision_dataframe(report).to_csv(index=False),
        file_name="revision_check.csv",
        mime="text/csv",
        icon=":material/download:",
        key="download_revision_check",
    )

    revised = st.session_state.get("revised_artwork")
    if revised is not None:
        with st.expander("Revised artwork", expanded=bool(st.session_state.get("revision_highlight"))):
            show_revised_page(revised, st.session_state.get("revision_highlight"))


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# Styling - "studio sheet"
# --------------------------------------------------------------------------
#
# A near-black sheet, oversized grotesk type, numbered sections on hairline
# rules. Two loud colours, each with ONE job:
#
#   lime    done, signed off, the main action
#   violet  found on the pack (a change the email never mentioned - the point
#           of the tool) and anything that needs attention
#
# Asked-for-in-the-email is a plain outline, and still-open is dashed: not
# filled in yet. Every colour sits next to a word, so nothing is colour-only.
# Colours and fonts live in .streamlit/config.toml; this sheet only does what
# the theme cannot (dark text on lime buttons, the hero, tags, tiles).
#
# Every rule is cosmetic and defensive: if a selector stops matching after a
# Streamlit upgrade, the app still works, it just looks plainer.

CUSTOM_CSS = """
<style>
:root {
    /* Two loud colours, each with one job (see .streamlit/config.toml). */
    --lime: #D4FF3A;          /* done, signed off, the main action */
    --lime-ink: #1C2400;      /* text on lime */
    --violet: #8C70FF;        /* found on the pack; needs attention */
    --violet-ink: #170F33;    /* text on violet */
    --drop: #FF8A7A;          /* dropped from the brief - text only, never a fill */
    --paper: #F2F2EC;         /* off-white text */
    --muted: #A8A8A2;         /* supporting text, 7:1 on the sheet */
    --rule: #2A2A27;          /* hairlines */
    --card: #161615;
    --mono: 'JetBrains Mono', ui-monospace, monospace;
}

/* --- Hero: oversized grotesk, second line in outline --------------------- */
.hero {
    font-size: clamp(2.8rem, 6.5vw, 5.2rem) !important;
    line-height: 0.92 !important; letter-spacing: -0.035em !important;
    font-weight: 500 !important; margin: 0.2rem 0 0.4rem !important; padding: 0 !important;
}
.hero .outline { color: transparent; -webkit-text-stroke: 1.2px #9A9A94; }
.hero.compact { font-size: clamp(1.8rem, 3.6vw, 2.8rem) !important; }
.hero-bar { height: 4px; width: 7rem; background: var(--lime); margin: 0.9rem 0 1.1rem; }
.hero-lede {
    max-width: 56ch; font-size: 1.08rem; line-height: 1.55; color: var(--muted);
}
.hero-lede strong { color: var(--paper); font-weight: 500; }

/* --- Slug line: the small mono tag above everything ---------------------- */
.proof-slug {
    display: flex; justify-content: space-between; gap: 1rem; flex-wrap: wrap;
    font-family: var(--mono); font-size: 0.72rem; color: var(--muted);
    letter-spacing: 0.01em; padding-bottom: 0.4rem;
}

/* --- Numbered section rows on hairline rules ----------------------------- */
.section-head {
    display: grid; grid-template-columns: 3.2rem minmax(0, 1.1fr) minmax(0, 1fr);
    gap: 1rem; align-items: start;
    border-top: 1px solid var(--rule); padding: 1.4rem 0 0.6rem; margin-top: 1.6rem;
}
.section-no { font-size: 1.6rem; line-height: 1.1; letter-spacing: -0.02em; }
.section-title {
    font-size: 1.6rem !important; line-height: 1.1 !important; font-weight: 500 !important;
    letter-spacing: -0.02em !important; margin: 0 !important; padding: 0 !important;
}
.section-blurb { color: var(--muted); font-size: 0.9rem; line-height: 1.5; margin: 0.15rem 0 0; }
/* Stack the blurb under the title when the column itself is narrow - the
   brief shares the page with the artwork, so viewport width says little. */
.section-wrap { container-type: inline-size; }
@container (max-width: 640px) {
    .section-head { grid-template-columns: 2.6rem minmax(0, 1fr); }
    .section-blurb { grid-column: 2; }
}

/* --- Count tiles, like palette cards -------------------------------------- */
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); gap: 0.6rem; margin: 0.6rem 0 1rem; }
.tile {
    border-radius: 16px; padding: 0.8rem 1rem; min-height: 6.2rem;
    display: flex; flex-direction: column; justify-content: space-between;
}
.tile .tile-label { font-size: 0.75rem; }
.tile .tile-count { font-size: 2rem; line-height: 1; letter-spacing: -0.03em; }
.tile.lime   { background: var(--lime); color: var(--lime-ink); }
.tile.violet { background: var(--violet); color: var(--violet-ink); }
.tile.open   { border: 1px dashed #5A5A55; color: var(--paper); }
.tile.plain  { background: var(--card); border: 1px solid var(--rule); color: var(--paper); }

/* --- Progress strip: one patch per brief row ------------------------------ */
.colour-bar { display: flex; gap: 2px; margin: 0.2rem 0 0.3rem; height: 6px; }
.bar-key { display: flex; flex-wrap: wrap; gap: 0.9rem; font-size: 0.7rem; color: var(--muted); margin: 0.1rem 0 0.7rem; }
.bar-key span { display: inline-flex; align-items: center; gap: 0.35rem; }
.bar-key .sw { display: inline-block; width: 14px; height: 6px; border-radius: 2px; }
.bar-key .sw.lime { background: var(--lime); }
.bar-key .sw.violet { background: var(--violet); }
.bar-key .sw.open { border: 1px dashed #6A6A64; }

/* --- What the email asks for: one compact table ------------------------- */
.changes-table { width: 100%; border-collapse: collapse; font-size: 0.86rem; margin: 0.2rem 0 0.6rem; }
.changes-table th {
    text-align: left; font-weight: 500; font-size: 0.72rem; color: var(--muted);
    padding: 0.35rem 0.6rem; border-bottom: 1px solid var(--rule);
}
.changes-table td { padding: 0.55rem 0.6rem; border-bottom: 1px solid var(--rule); vertical-align: top; line-height: 1.4; }
.changes-table td.n { font-family: var(--mono); font-size: 0.72rem; color: var(--muted); width: 2rem; }
.changes-table td.q { color: var(--muted); font-size: 0.8rem; }
.changes-table td.s { width: 1%; white-space: nowrap; text-align: right; }
.changes-table .tick { margin-right: 0; }
@container (max-width: 560px) { .changes-table td.q { display: none; } }
.colour-bar .patch {
    flex: 1 1 0; min-width: 3px; border-radius: 2px;
    border: 1px dashed #4A4A45; background: transparent;
    transition: background-color 140ms ease;
}
.colour-bar .patch.done { border: none; background: var(--lime); }
.colour-bar .patch.done.implied { background: var(--violet); }
.colour-bar .patch.dropped { border: 1px solid var(--drop); opacity: 0.5; }
.bar-caption { display: flex; justify-content: space-between; font-size: 0.75rem; color: var(--muted); margin-bottom: 0.2rem; }
.bar-caption .tally { font-family: var(--mono); font-size: 0.72rem; }

/* --- Tags: where a change came from, and what state it is in -------------- */
.mark {
    display: inline-block; font-size: 0.72rem; line-height: 1.4;
    padding: 0.12rem 0.6rem; border-radius: 999px; margin: 0 0.3rem 0.2rem 0; white-space: nowrap;
}
.mark.email   { border: 1px solid #6A6A64; color: var(--paper); }
.mark.implied { background: var(--violet); color: var(--violet-ink); }
.mark.pending { border: 1px dashed #6A6A64; color: var(--paper); }
.mark.done    { background: var(--lime); color: var(--lime-ink); }
.mark.quiet   { color: var(--muted); padding-left: 0; padding-right: 0.4rem; }

/* The strip across the top of a card: where the change came from. */
.ink-strip { height: 3px; width: 2.5rem; border-radius: 2px; margin: 0 0 0.6rem; }
.ink-strip.email   { background: #6A6A64; }
.ink-strip.implied { background: var(--violet); }
.ink-strip.open    { background: transparent; border-top: 2px dashed #6A6A64; }
div[data-testid="stVerticalBlock"]:has(> div .ink-strip) { gap: 0.45rem; }

/* The decision on a row. */
.stamp { display: inline-block; white-space: nowrap; font-size: 0.75rem; padding: 0.15rem 0.6rem; border-radius: 999px; }
.stamp.signed  { background: var(--lime); color: var(--lime-ink); }
.stamp.amended { border: 1px solid var(--lime); color: var(--lime); }
.stamp.dropped { border: 1px solid var(--drop); color: var(--drop); }
.stamp.waiting { border: 1px dashed #5A5A55; color: var(--muted); }

.row-head { font-size: 1.15rem; font-weight: 500; letter-spacing: -0.01em; }
.row-ref { font-family: var(--mono); font-size: 0.72rem; color: var(--muted); margin-right: 0.6rem; vertical-align: 0.15em; }

/* Text read off the pack is set in mono: it is a quotation, not prose. */
div[data-testid="stTextArea"] textarea { font-family: var(--mono); font-size: 0.82rem; line-height: 1.5; }
.evidence {
    font-family: var(--mono); font-size: 0.8rem; line-height: 1.55; color: #D8D8D2;
    padding: 0.55rem 0.8rem; margin: 0.15rem 0 0.5rem;
    border-left: 2px solid var(--violet); border-radius: 0; background: #121211;
    white-space: pre-wrap; word-break: break-word;
}

/* --- Buttons ------------------------------------------------------------- */
/* Primary buttons are lime, so their text must be dark. */
button[data-testid="stBaseButton-primary"],
button[data-testid="stBaseButton-primary"] p { color: var(--lime-ink) !important; font-weight: 500; }
button[data-testid="stBaseButton-primary"]:disabled p { color: var(--muted) !important; }
button[data-testid="stBaseButton-secondary"] { border-color: #3A3A36 !important; }

/* Sign off is the decision the review turns on: lime, like a primary. */
[class*="st-key-acc_"] button { background: var(--lime) !important; border: none !important; }
[class*="st-key-acc_"] button p { color: var(--lime-ink) !important; font-weight: 500; }
[class*="st-key-acc_"] button:hover { filter: brightness(0.92); }
/* Drop is quiet until you mean it. */
[class*="st-key-rej_"] button p { color: var(--drop) !important; }
[class*="st-key-rej_"] button:hover { border-color: var(--drop) !important; }
[class*="st-key-acc_"] button:focus-visible,
[class*="st-key-rej_"] button:focus-visible { outline: 2px solid var(--paper) !important; outline-offset: 2px; }
div[data-testid="stHorizontalBlock"] button { white-space: nowrap; }

/* A decided row says so with its border; a dropped one is struck through. */
[class*="st-key-rowcard_accepted_"],
[class*="st-key-rowcard_edited_"] { border-color: color-mix(in srgb, var(--lime) 55%, transparent) !important; }
[class*="st-key-rowcard_rejected_"] { border-color: color-mix(in srgb, var(--drop) 45%, transparent) !important; }
[class*="st-key-rowcard_rejected_"] .row-head { text-decoration: line-through; opacity: 0.6; }

/* --- Sidebar / input panel: the job ---------------------------------------- */
.docket-head {
    display: flex; align-items: baseline; justify-content: space-between; gap: 0.5rem;
    padding-bottom: 0.5rem; margin-bottom: 1rem; border-bottom: 1px solid var(--rule);
}
.docket-title { font-weight: 500; font-size: 1.25rem; letter-spacing: -0.02em; }
.docket-sub { font-family: var(--mono); font-size: 0.68rem; color: var(--muted); text-align: right; }
.step { display: flex; align-items: center; gap: 0.6rem; margin: 0.3rem 0 0.15rem; flex-wrap: wrap; }
.step-no { font-family: var(--mono); font-size: 0.72rem; color: var(--muted); }
.step-label { font-weight: 500; font-size: 1rem; }
.step .mark { margin-left: auto; margin-right: 0; }
.docket-rule { height: 0; border-top: 1px solid var(--rule); margin: 1.1rem 0 0.9rem; }
.docket-note { font-family: var(--mono); font-size: 0.68rem; color: var(--muted); text-align: center; margin: 0.4rem 0 0.2rem; }

section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] { padding: 0.55rem 0.7rem; min-height: 0; }
section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzoneInstructions"] { font-size: 0.72rem; }
section[data-testid="stSidebar"] textarea { font-size: 0.78rem; line-height: 1.45; }

/* --- Chrome ---------------------------------------------------------------- */
div[data-testid="stToastContainer"] { top: auto !important; bottom: 1.25rem !important; right: 1.25rem !important; left: auto !important; }
div[data-testid="stAlertContainer"] { border-radius: 12px; }
h1, h2, h3 { letter-spacing: -0.02em; }

/* Keep the artwork and its rail in view while the brief scrolls past.
   Keyed to our own container (st-key-artrail), not to Streamlit's column
   test ids: those changed between versions, and matched every inner column. */
@media (min-width: 1100px) {
    /* Sticky goes on the wrapper Streamlit puts round our container: the
       container itself fills that wrapper exactly, so it has no room to stick. */
    div:has(> .st-key-artrail) { position: sticky; top: 3.5rem; z-index: 1; }
    .st-key-artrail { max-height: calc(100vh - 4.5rem); overflow-y: auto; overflow-x: hidden; }
}
/* --- Tick cards: the email's changes, two to a row ------------------------ */
.tick {
    display: inline-flex; align-items: center; justify-content: center; flex: 0 0 auto;
    width: 1.35rem; height: 1.35rem; border-radius: 50%; font-size: 0.75rem; margin-right: 0.55rem;
}
.tick.ok   { background: var(--lime); color: var(--lime-ink); }
.tick.warn { background: var(--violet); color: var(--violet-ink); }
.tick.open { border: 1px dashed #6A6A64; color: var(--muted); font-size: 0.6rem; }
.tick-head { display: flex; align-items: center; flex-wrap: wrap; gap: 0.1rem; margin-bottom: 0.45rem; }
.tick-title { font-weight: 500; font-size: 1rem; line-height: 1.3; }
.tick-quote { font-size: 0.86rem; line-height: 1.45; color: #D8D8D2; margin-bottom: 0.4rem; }
.tick-meta { font-family: var(--mono); font-size: 0.68rem; color: var(--muted); margin-bottom: 0.3rem; }

/* --- The deck: a strip of dots above one row card -------------------------- */
.deck-strip { display: flex; align-items: center; justify-content: space-between; gap: 1rem; margin: 0.6rem 0 0.5rem; }
.deck-dots { display: flex; flex-wrap: wrap; gap: 5px; }
.deck-dots .dot { width: 11px; height: 11px; border-radius: 50%; border: 1.5px solid #77776F; }
.deck-dots .dot.accepted, .deck-dots .dot.edited { background: var(--lime); border: none; }
.deck-dots .dot.rejected { border: 1px solid var(--drop); opacity: 0.6; }
.deck-dots .dot.here { outline: 2px solid var(--paper); outline-offset: 2px; }
.deck-count { font-family: var(--mono); font-size: 0.75rem; color: var(--muted); white-space: nowrap; }

/* --- Side rail: small boxes under the artwork ------------------------------ */
.rail-title { font-weight: 500; font-size: 1rem; display: flex; justify-content: space-between; align-items: baseline; }
.rail-count { font-family: var(--mono); font-size: 0.75rem; color: var(--muted); }
.rail-list { list-style: none; padding: 0; margin: 0.5rem 0 0; }
.rail-list li {
    display: flex; align-items: flex-start; gap: 0.1rem;
    padding: 0.45rem 0; border-top: 1px solid var(--rule); font-size: 0.86rem; line-height: 1.35;
}
.rail-list li:first-child { border-top: none; }
.rail-list li small { display: block; color: var(--muted); font-size: 0.72rem; margin-top: 0.1rem; }

@media (prefers-reduced-motion: reduce) { .colour-bar .patch { transition: none; } }
</style>
"""


def proof_slug(state) -> None:
    """The technical marks a pack carries in its trim area, as a page header.

    Real artwork prints a slug line - job, SKU, version, "do not scale" - in
    the area that gets trimmed off. Reusing it here tells a production person
    what they are looking at, in a form they already read every day.
    """
    from datetime import date

    pack = state.pack_size or "pack size tbc"
    from src.brief import describe_product

    product = (state.product or describe_product(state)).split(" - ")[-1]
    st.markdown(
        f'<div class="proof-slug">'
        f'<span class="job">(brief) {product} &nbsp;·&nbsp; {pack} &nbsp;·&nbsp; revision brief v1</span>'
        f"<span>{date.today():%d.%m.%Y} &nbsp;·&nbsp; for the agency, not for print</span>"
        f"</div>",
        unsafe_allow_html=True,
    )


def colour_bar(state) -> None:
    """A press colour-control strip standing in for a progress bar.

    One patch per brief row, inked when the row is signed off and tinted by
    where the change came from, so progress and provenance read at once.
    """
    patches = []
    for row in state.rows:
        classes = ["patch"]
        if row.status == "rejected":
            classes.append("dropped")
        elif row.status in ("accepted", "edited"):
            classes += ["done", row.origin]
        patches.append(f'<span class="{" ".join(classes)}"></span>')

    reviewed = len(state.rows) - len(state.unreviewed_rows())
    total = len(state.rows)
    open_questions = len([q for q in state.questions if q.state == "open"])

    left = (
        "Every change signed off"
        if total and reviewed == total
        else f"{reviewed} of {total} changes signed off"
    )
    tally = [f"{len(state.unchanged)} protected"]
    if open_questions:
        tally.insert(0, f"{open_questions} question{'s' if open_questions != 1 else ''} open")

    # The strip, its caption and a one-line key, kept small: it sits inside
    # section 03, above the rows it summarises.
    st.markdown(
        f'<div class="colour-bar">{"".join(patches)}</div>'
        f'<div class="bar-caption"><span>{left}</span>'
        f'<span class="tally">{" · ".join(tally)}</span></div>'
        '<div class="bar-key">'
        '<span><i class="sw lime"></i>signed off (from the email)</span>'
        '<span><i class="sw violet"></i>signed off (found on the pack)</span>'
        '<span><i class="sw open"></i>not decided yet</span>'
        "</div>",
        unsafe_allow_html=True,
    )


def hero(compact: bool) -> None:
    """The page title, set big: the first line solid, the second in outline.

    Full size with a short plain-spoken intro before anything is loaded;
    smaller once there is a brief, so the work gets the space.
    """
    st.markdown(
        f'<h1 class="hero{" compact" if compact else ""}">Briefora<br>'
        f'<span class="outline">revision brief</span></h1>',
        unsafe_allow_html=True,
    )
    if compact:
        return
    st.markdown(
        '<div class="hero-bar"></div>'
        '<p class="hero-lede"><strong>Briefora.</strong> '
        "Drop in the pack and the email from the product team. "
        "We'll read both, find <strong>everything that has to change</strong> - "
        "including the things the email forgot - ask you when we're not sure, and "
        "write a brief the design agency can work from. Every line says where it "
        "came from.</p>",
        unsafe_allow_html=True,
    )


def main() -> None:
    init_state()
    refresh_after_code_reload()
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)
    # Show anything queued by the action that caused this rerun.
    flush_toasts()

    analysed = st.session_state.get("state") is not None
    hero(compact=analysed)
    (
        artwork_bytes,
        artwork_name,
        email_text,
        analyse_clicked,
        spec_text,
        spec_name,
    ) = input_panel(analysed)

    if st.session_state.get("error"):
        # A plain sentence for the user; any technical detail is tucked away
        # for whoever supports the app.
        st.error(st.session_state["error"])
        detail = st.session_state.get("error_detail")
        if detail:
            with st.expander("Details for support"):
                st.code(detail)

    if analyse_clicked:
        st.session_state["error_detail"] = None
        if not setup_ready():
            st.session_state["error"] = SETUP_MESSAGE
        elif artwork_bytes is None:
            st.session_state["error"] = "Add the pack artwork first."
        elif not email_text.strip():
            st.session_state["error"] = "Paste the email from the product team first."
        else:
            _run_analysis(artwork_bytes, artwork_name, email_text, spec_text, spec_name)

    state = st.session_state["state"]
    if state is None:
        # The job bag above is the whole first screen; nothing else to show yet.
        return

    proof_slug(state)

    table_col, art_col = st.columns([3, 2], gap="medium")
    with art_col:
        st.markdown('<div class="proof-slug"><span>(pack) the artwork</span></div>', unsafe_allow_html=True)
        with st.container(key="artrail"):
            show_artwork(state)
            show_side_rail(state)
    with table_col:
        show_changes(state)
        show_questions(state)
        show_review_table(state)
        show_finalise(state)
        show_revision_check(state)


def _run_analysis(
    artwork_bytes: bytes,
    name: str,
    email_text: str,
    spec_text: str = "",
    spec_name: str = "",
) -> None:
    progress_bar = st.progress(0.0, text="Starting")
    order = ["ingest", "changes", "inventory", "impact", "questions", "done"]

    def progress(stage: str, message: str) -> None:
        step = order.index(stage) + 1 if stage in order else 1
        progress_bar.progress(step / len(order), text=message)

    try:
        artwork = load_artwork_bytes(artwork_bytes, name)
        st.session_state["state"] = analyse(
            artwork.path,
            email_text,
            progress=progress,
            artwork=artwork,
            spec_text=spec_text or None,
            spec_name=spec_name,
        )
        st.session_state["error"] = None
    except LLMError as exc:
        # The AI service failed (busy, rate-limited, bad reply). The reason is
        # technical, so it goes behind "Details for support".
        st.session_state["error"] = (
            "We couldn't get an answer from the AI service just now. Please wait "
            "a minute and press Create the brief again."
        )
        st.session_state["error_detail"] = str(exc)
    except (EmptyRequest, NoChangesRequested, NotPackagingArtwork) as exc:
        # Bad input, not a bug: say what is wrong with the file or the email.
        st.session_state["error"] = str(exc)
    except (BlankArtwork, UnreadableArtwork, UnsupportedArtwork) as exc:
        st.session_state["error"] = str(exc)
    except MissingAPIKey as exc:
        # Not a bug - just an unconfigured key.
        st.session_state["error"] = SETUP_MESSAGE
        st.session_state["error_detail"] = str(exc)
    except Exception as exc:  # noqa: BLE001 - friendly message, detail in expander
        st.session_state["error"] = (
            "Something went wrong while creating the brief. Please try again. "
            "If it keeps happening, send the details below to whoever looks "
            "after this app."
        )
        st.session_state["error_detail"] = (
            f"{type(exc).__name__}: {exc}\n\n{traceback.format_exc(limit=3)}"
        )
    finally:
        progress_bar.empty()
    st.rerun()


if __name__ == "__main__":
    main()
