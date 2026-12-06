# Tests document the expected behavior without changing the implementation.
"""UI tests, driven through Streamlit's AppTest harness.

The review UI had no tests at all, which is how a silently-dead button
("Show on artwork" doing nothing when an element had no coordinates) survived.
These run the real app in-process with a real analysed session, so they catch
a UI that throws, a button that does nothing, and feedback that never reaches
the user.

No API key and no network: the pipeline is run first with the recorded
replies, and the finished state is injected into the app.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_PATH = str(REPO_ROOT / "app.py")

pytest.importorskip("streamlit", reason="streamlit is needed for the UI tests")
from streamlit.testing.v1 import AppTest  # noqa: E402


@pytest.fixture(scope="module")
def analysed_state():
    """A full Berry Crunch session, built from the recorded replies."""
    import json

    from src import llm
    from src.ingest import load_email
    from src.stages import artwork_inventory, conflicts, email_changes, impact

    recorded = json.loads(
        (REPO_ROOT / "samples" / "recorded_responses.json").read_text(encoding="utf-8")
    )

    class Replay:
        def __call__(self, **kwargs):
            payload = recorded[kwargs["tool_name"]]
            if isinstance(payload, list):
                payload = payload[0]
            return kwargs["schema_model"].model_validate(copy.deepcopy(payload))

    replay = Replay()
    originals = {}
    for module in (llm, email_changes, artwork_inventory, impact, conflicts):
        originals[module] = module.forced_tool_call
        module.forced_tool_call = replay
    try:
        from src.pipeline import analyse

        state = analyse(
            str(REPO_ROOT / "samples" / "example_artwork.pdf"),
            load_email(REPO_ROOT / "samples" / "email.txt"),
        )
    finally:
        for module, original in originals.items():
            module.forced_tool_call = original
    return state


@pytest.fixture
def app(analysed_state):
    """The app, already showing an analysed session."""
    at = AppTest.from_file(APP_PATH, default_timeout=120)
    at.session_state["state"] = analysed_state.model_copy(deep=True)
    at.session_state["approved_reflow"] = False
    at.run()
    assert not at.exception, at.exception
    return at


class TestRenders:
    def test_the_app_renders_without_an_exception(self, app):
        assert not app.exception

    def test_the_proof_slug_names_the_job(self, app):
        """The header reuses a pack's trim-area slug line, so a production
        person can tell at a glance what they are looking at."""
        markdown = " ".join(block.value for block in app.markdown)
        assert "proof-slug" in markdown
        assert "revision brief" in markdown
        assert "Berry Crunch" in markdown

    def test_the_colour_bar_has_one_patch_per_row_and_a_tally(self, app):
        """Progress is drawn as a press colour-control strip: one patch per
        brief row, inked when signed off."""
        state = app.session_state["state"]
        markdown = " ".join(block.value for block in app.markdown)
        assert markdown.count('class="patch') == len(state.rows)
        assert f"0 of {len(state.rows)} changes signed off" in markdown
        assert f"{len(state.unchanged)} protected" in markdown

    def test_the_colour_bar_inks_a_patch_once_a_row_is_signed_off(self, app):
        [b for b in app.button if b.label == "Sign off"][0].click().run()
        markdown = " ".join(block.value for block in app.markdown)
        assert "patch done" in markdown
        assert "1 of" in markdown

    def test_the_ink_key_explains_what_the_colours_mean(self, app):
        markdown = " ".join(block.value for block in app.markdown)
        assert "from the email" in markdown
        assert "found on the pack" in markdown

    def test_each_row_is_inked_by_where_the_change_came_from(self, app):
        """Cyan for what the email asked for, magenta for what the assistant
        found on the pack. That distinction is the product."""
        state = app.session_state["state"]
        app.toggle(key="deck_show_all").set_value(True).run()   # every row, not the deck
        markdown = " ".join(block.value for block in app.markdown)
        implied = sum(1 for r in state.rows if r.origin == "implied")
        from_email = sum(1 for r in state.rows if r.origin == "email")
        assert implied and from_email, "fixture should contain both origins"
        assert markdown.count('class="prov-implied"') == implied
        assert markdown.count('class="prov-email"') == from_email
        assert "not in the email" in markdown

    def test_rows_carry_a_proof_stamp_in_production_language(self, app):
        markdown = " ".join(block.value for block in app.markdown)
        assert "Not signed off" in markdown

    def test_the_stamp_changes_when_a_row_is_signed_off(self, app):
        [b for b in app.button if b.label == "Sign off"][0].click().run()
        markdown = " ".join(block.value for block in app.markdown)
        assert "Signed off" in markdown

    def test_every_row_offers_the_four_actions(self, app):
        labels = [button.label for button in app.button]
        for action in ("Sign off", "Save edits", "Drop", "Show on artwork"):
            assert action in labels, f"missing row action: {action}"


class TestFeedback:
    """Every action must say what it did. Silence is what made the UI feel broken."""

    def test_accepting_a_row_shows_a_toast_and_updates_the_row(self, app):
        accept = [b for b in app.button if b.label == "Sign off"][0]
        accept.click().run()

        assert not app.exception
        assert [t for t in app.toast if "signed off" in t.value]
        assert app.session_state["state"].row("R1").status == "accepted"

    def test_rejecting_a_row_says_it_is_excluded(self, app):
        reject = [b for b in app.button if b.label == "Drop"][0]
        reject.click().run()

        assert any("dropped" in t.value for t in app.toast)
        assert app.session_state["state"].row("R1").status == "rejected"

    def test_accept_all_reports_how_many(self, app):
        bulk = [b for b in app.button if b.label == "Sign off all"][0]
        total = len(app.session_state["state"].rows)
        bulk.click().run()

        assert any(str(total) in t.value and "signed off" in t.value for t in app.toast)
        assert not app.session_state["state"].unreviewed_rows()

    def test_saving_with_no_change_says_nothing_changed(self, app):
        save = [b for b in app.button if b.label == "Save edits"][0]
        save.click().run()
        assert any("nothing changed" in t.value for t in app.toast)


class TestShowOnArtwork:
    """The button that used to do nothing visible."""

    def test_it_selects_the_row_and_reports_what_happened(self, app):
        show = [b for b in app.button if b.label == "Show on artwork"][0]
        show.click().run()

        assert not app.exception
        assert app.session_state["selected_row"] == "R1"
        # Whatever the outcome, the user is told something.
        assert app.toast, "Show on artwork gave no feedback at all"

    def test_it_switches_the_artwork_pane_to_the_element_page(self, app, analysed_state):
        show = [b for b in app.button if b.label == "Show on artwork"][0]
        show.click().run()

        row = app.session_state["state"].row("R1")
        element = app.session_state["state"].inventory.by_id(row.element_id)
        assert app.session_state["artwork_page"] == element.page

    def test_a_clear_button_appears_once_something_is_highlighted(self, app):
        show = [b for b in app.button if b.label == "Show on artwork"][0]
        show.click().run()
        assert "Clear" in [b.label for b in app.button]

    def test_clearing_removes_the_highlight(self, app):
        [b for b in app.button if b.label == "Show on artwork"][0].click().run()
        [b for b in app.button if b.label == "Clear"][0].click().run()
        assert app.session_state["selected_row"] is None

    def test_an_element_without_coordinates_still_gives_feedback(self, app):
        """An illustration has no text to match, so no box can be drawn - the
        old code just did nothing at all and looked broken."""
        state = app.session_state["state"]
        no_box = next(
            (
                r
                for r in state.rows
                if (e := state.inventory.by_id(r.element_id)) is not None and not e.bbox
            ),
            None,
        )
        assert no_box is not None, "fixture should contain an illustration row"

        # The deck shows one row at a time: bring that row up first, then
        # drive the real button, by its key, inside the app runtime.
        app.session_state["deck_index"] = state.rows.index(no_box)
        app.run()
        app.button(key=f"loc2_{no_box.id}").click().run()

        assert not app.exception
        assert app.toast, "no feedback for an element with no coordinates"
        message = " ".join(t.value for t in app.toast)
        assert no_box.element.lower() in message
        assert "exact spot" in message and "Look here" in message


class TestToastQueue:
    """Toasts are queued rather than shown directly, because a toast emitted
    just before st.rerun() never reaches the browser."""

    def test_a_queued_toast_survives_the_rerun_that_follows(self, app):
        [b for b in app.button if b.label == "Sign off"][0].click().run()
        assert app.toast, "the toast was lost across the rerun"

    def test_the_queue_is_emptied_once_shown(self, app):
        [b for b in app.button if b.label == "Sign off"][0].click().run()
        assert not app.session_state.get("_toasts")


class TestSidebar:
    """The sidebar is the job bag: the artwork, the request, and the spec.

    These assert the parts that are easy to break silently - a status mark
    that stops reflecting what is loaded, or a step label that drifts away
    from the input it heads.
    """

    def test_the_docket_header_is_present(self, app):
        markdown = " ".join(block.value for block in app.markdown)
        assert "The job" in markdown
        assert "the pack + the email" in markdown

    def test_all_input_steps_are_numbered_and_labelled(self, app):
        markdown = " ".join(block.value for block in app.markdown)
        assert "The pack artwork" in markdown
        assert "The email" in markdown
        assert "Product spec sheet" in markdown
        assert 'class="step-no"' in markdown

    def test_the_email_box_starts_empty_with_no_sample(self, app):
        """No sample email is pre-filled: the user pastes their own."""
        box = app.text_area(key="email_text_input")
        assert box.value in ("", None)
        assert "Paste the email" in (box.placeholder or "")
        assert not [c for c in app.checkbox if c.key == "use_sample_email"]

    def test_a_missing_artwork_is_marked_rather_than_left_blank(self, app):
        """Nothing is uploaded in a test run, so step 1 must say so."""
        markdown = " ".join(block.value for block in app.markdown)
        assert "PDF or image" in markdown

    def test_no_technical_settings_in_the_panel(self, app):
        labels = [e.label for e in app.expander]
        assert "Brief settings" not in labels
        assert not [n for n in app.number_input if n.key == "change_count"]

    def test_create_sits_in_the_sidebar_once_there_is_a_brief(self, app):
        """Once there is a brief, the inputs have moved to the sidebar and the
        action is labelled for re-running rather than starting."""
        labels = [button.label for button in app.sidebar.button]
        assert "Create the brief again" in labels
        assert "Start over" in labels


class TestRevisionCheck:
    """Section 8: after the brief is out, check the agency's revised artwork."""

    @pytest.fixture
    def finalised(self, app):
        """The app with every row signed off and the brief finalised."""
        app.checkbox(key="continue_with_open").check().run()
        [b for b in app.button if b.label == "Sign off all"][0].click().run()
        [b for b in app.button if b.label == "Finalise and export"][0].click().run()
        assert not app.exception, app.exception
        assert app.session_state["finalised"]
        return app

    @staticmethod
    def check(at, filename: str):
        """Upload one of the generated revisions and press the check button."""
        data = (REPO_ROOT / "samples" / filename).read_bytes()
        at.file_uploader(key="revised_upload").upload(filename, data)
        at.run()
        at.button(key="check_revision").click().run()
        assert not at.exception, at.exception
        return at

    def test_the_section_is_hidden_until_the_brief_is_finalised(self, app):
        assert "Check what the agency sent back" not in " ".join(m.value for m in app.markdown)

    def test_the_section_appears_once_finalised_with_the_button_disabled(self, finalised):
        assert "Check what the agency sent back" in " ".join(m.value for m in finalised.markdown)
        assert finalised.button(key="check_revision").disabled

    def test_a_good_revision_is_reported_as_matching(self, finalised):
        at = self.check(finalised, "example_artwork_v2_good.pdf")
        assert at.session_state["revision_report"].problems() == []
        assert [s for s in at.success if "matches the brief" in s.value]
        assert any("matches the brief" in t.value for t in at.toast)

    def test_a_careless_revision_lists_each_problem(self, finalised):
        at = self.check(finalised, "example_artwork_v2_mistakes.pdf")
        report = at.session_state["revision_report"]
        assert len(report.problems()) == 3
        assert any("3 item(s) need attention" in t.value for t in at.toast)
        # One "Show on revision" button per problem that has leftover text to box.
        shows = [b for b in at.button if b.label == "Show on revision"]
        assert len(shows) == 2

    def test_show_on_revision_boxes_the_leftover_text(self, finalised):
        at = self.check(finalised, "example_artwork_v2_mistakes.pdf")
        [b for b in at.button if b.label == "Show on revision"][0].click().run()
        assert not at.exception
        highlight = at.session_state["revision_highlight"]
        assert highlight["page"] == 1 and len(highlight["bbox"]) == 4
        assert any("leftover text boxed" in t.value for t in at.toast)

    def test_the_report_table_and_csv_download_are_offered(self, finalised):
        at = self.check(finalised, "example_artwork_v2_mistakes.pdf")
        table = next(d.value for d in at.dataframe if "Verdict" in d.value.columns)
        assert "Verdict" in table.columns
        assert (table["Verdict"] == "Missed").sum() == 2
        assert at.get("download_button")

    def test_the_check_is_recorded_in_the_audit_log(self, finalised):
        at = self.check(finalised, "example_artwork_v2_good.pdf")
        assert any(e.action == "check_revision" for e in at.session_state["state"].audit)


class TestPackChecksPanel:
    """The pack checks show for the analysed pack, and open when something is wrong."""

    def test_a_clean_pack_shows_a_closed_panel(self, app):
        labels = [e.label for e in app.expander]
        assert "Pack checks on the pack - everything adds up" in labels

    def test_a_finding_opens_the_panel_and_shows_its_numbers(self, analysed_state):
        from src.models import PackFinding

        state = analysed_state.model_copy(deep=True)
        state.pack_checks.findings = [
            PackFinding(check="barcode", title="Barcode check digit is wrong", detail="ends in 1, should be 0")
        ]
        at = AppTest.from_file(APP_PATH, default_timeout=120)
        at.session_state["state"] = state
        at.session_state["approved_reflow"] = False
        at.run()
        assert not at.exception
        assert "Pack checks on the pack - 1 thing(s) do not add up" in [e.label for e in at.expander]
        assert any("ends in 1, should be 0" in w.value for w in at.warning)


class TestUnrequestedPanel:
    def test_the_good_revision_shows_none(self, analysed_state):
        at = AppTest.from_file(APP_PATH, default_timeout=120)
        at.session_state["state"] = analysed_state.model_copy(deep=True)
        at.session_state["approved_reflow"] = False
        at.run()
        at.checkbox(key="continue_with_open").check().run()
        [b for b in at.button if b.label == "Sign off all"][0].click().run()
        [b for b in at.button if b.label == "Finalise and export"][0].click().run()
        data = (REPO_ROOT / "samples" / "example_artwork_v2_good.pdf").read_bytes()
        at.file_uploader(key="revised_upload").upload("example_artwork_v2_good.pdf", data)
        at.run()
        at.button(key="check_revision").click().run()
        assert not at.exception
        assert "Changes nobody asked for - none" in [e.label for e in at.expander]


class TestPicturePanel:
    def test_the_good_revision_lists_two_picture_areas_with_buttons(self, analysed_state):
        at = AppTest.from_file(APP_PATH, default_timeout=120)
        at.session_state["state"] = analysed_state.model_copy(deep=True)
        at.session_state["approved_reflow"] = False
        at.run()
        at.checkbox(key="continue_with_open").check().run()
        [b for b in at.button if b.label == "Sign off all"][0].click().run()
        [b for b in at.button if b.label == "Finalise and export"][0].click().run()
        data = (REPO_ROOT / "samples" / "example_artwork_v2_good.pdf").read_bytes()
        at.file_uploader(key="revised_upload").upload("example_artwork_v2_good.pdf", data)
        at.run()
        at.button(key="check_revision").click().run()
        assert "Picture changes - 2 area(s)" in [e.label for e in at.expander]

        at.button(key="picture_show_0").click().run()
        assert not at.exception
        assert at.session_state["revision_highlight"]["label"] == "picture area 1"


class TestRevisionRounds:
    def test_a_second_check_is_round_2_and_compared_with_round_1(self, analysed_state):
        at = AppTest.from_file(APP_PATH, default_timeout=120)
        at.session_state["state"] = analysed_state.model_copy(deep=True)
        at.session_state["approved_reflow"] = False
        at.run()
        at.checkbox(key="continue_with_open").check().run()
        [b for b in at.button if b.label == "Sign off all"][0].click().run()
        [b for b in at.button if b.label == "Finalise and export"][0].click().run()
        for name in ("example_artwork_v2_mistakes.pdf", "example_artwork_v2_good.pdf"):
            at.file_uploader(key="revised_upload").upload(name, (REPO_ROOT / "samples" / name).read_bytes())
            at.run()
            at.button(key="check_revision").click().run()
        assert not at.exception
        assert len(at.session_state["revision_rounds"]) == 2
        text = " ".join(m.value for m in at.markdown)
        assert "Round 2:" in text and "Round 2 compared with round 1" in text
        assert "Fixed (4)" in text


class TestSwipeDeck:
    """The brief rows are reviewed one card at a time."""

    def test_one_row_card_at_a_time_with_a_counter(self, app):
        state = app.session_state["state"]
        sign_offs = [b for b in app.button if b.label == "Sign off"]
        assert len(sign_offs) == 1
        markdown = " ".join(m.value for m in app.markdown)
        assert f"1 of {len(state.rows)}" in markdown
        assert markdown.count('class="dot') == len(state.rows)

    def test_signing_off_moves_to_the_next_undecided_row(self, app):
        [b for b in app.button if b.label == "Sign off"][0].click().run()
        assert app.session_state["deck_index"] == 1
        # And Previous still goes back to the row just signed off.
        app.button(key="deck_prev").click().run()
        assert app.session_state["deck_index"] == 0

    def test_next_and_previous_move_one_row(self, app):
        app.button(key="deck_next").click().run()
        app.button(key="deck_next").click().run()
        assert app.session_state["deck_index"] == 2
        app.button(key="deck_prev").click().run()
        assert app.session_state["deck_index"] == 1
        assert app.button(key="deck_prev").disabled is False

    def test_the_first_card_cannot_go_back(self, app):
        assert app.button(key="deck_prev").disabled

    def test_show_all_lists_every_row(self, app):
        app.toggle(key="deck_show_all").set_value(True).run()
        state = app.session_state["state"]
        assert len([b for b in app.button if b.label == "Sign off"]) == len(state.rows)


class TestSideRail:
    def test_the_rail_lists_what_to_leave_alone_and_what_is_open(self, app):
        markdown = " ".join(m.value for m in app.markdown)
        assert "Leave these alone" in markdown and "Still open" in markdown
        assert 'class="rail-list"' in markdown

    def test_run_configuration_is_gone(self, app):
        assert "Run configuration" not in [e.label for e in app.expander]


class TestBadInputReachesTheScreen:
    """A bad upload must arrive as a sentence, not a stack trace.

    The pipeline raises a clear exception for an empty, corrupt or wrong file,
    but an exception nobody renders is an exception nobody sees: the demo
    would show a red Streamlit crash box, or worse, a spinner that stops.
    These run the real app's analyse path with real bad bytes.
    """

    def _app_after_upload(self, data: bytes, name: str, email: str = ""):
        """Run the app's analyse handler on bytes, as the upload button does."""
        at = AppTest.from_file(APP_PATH, default_timeout=120)
        at.session_state["state"] = None
        at.run()
        assert not at.exception, at.exception

        # Drive the handler directly: AppTest cannot operate a file uploader.
        import app as app_module

        errors: dict[str, str] = {}

        class Session(dict):
            def get(self, key, default=None):
                return super().get(key, default)

        session = Session()
        real_session = app_module.st.session_state
        try:
            app_module.st.session_state = session
            try:
                app_module._run_analysis(data, name, email or "Change the weight.", 0)
            except Exception as exc:  # the app must not let this escape
                errors["escaped"] = f"{type(exc).__name__}: {exc}"
        finally:
            app_module.st.session_state = real_session
        return session.get("error", ""), errors

    def test_an_empty_pdf_is_reported_as_empty_and_names_the_file(self):
        message, escaped = self._app_after_upload(b"", "Berry_Crunch_v3.pdf")
        assert not escaped, escaped
        assert "empty" in message.lower()
        assert "Berry_Crunch_v3.pdf" in message
        assert "Traceback" not in message

    def test_a_corrupt_pdf_says_so_rather_than_crashing(self):
        message, escaped = self._app_after_upload(
            b"%PDF-1.4 truncated half way through", "half_download.pdf"
        )
        assert not escaped, escaped
        assert "half_download.pdf" in message
        assert "corrupt" in message.lower() or "could not be opened" in message.lower()
        assert "Traceback" not in message

    def test_a_file_that_is_not_artwork_lists_what_is_accepted(self):
        message, escaped = self._app_after_upload(b"just some notes", "notes.txt")
        assert not escaped, escaped
        assert "notes.txt" in message
        assert ".pdf" in message
        assert "Traceback" not in message

    def test_an_empty_email_is_reported_before_any_model_call(self, tmp_path):
        from reportlab.pdfgen import canvas

        path = tmp_path / "pack.pdf"
        c = canvas.Canvas(str(path))
        c.drawString(60, 760, "SOMETHING PRINTED")
        c.showPage()
        c.save()

        message, escaped = self._app_after_upload(
            path.read_bytes(), "pack.pdf", email="   \n  "
        )
        assert not escaped, escaped
        assert message
        assert "Traceback" not in message


class TestTheScreenSaysWhatTheBriefSays:
    """The badges a reviewer reads must match the brief they export.

    Classification and verification exist in the exports; if the screen
    words them differently, or drops one, the person signing off is deciding
    on less information than the brief claims to carry.
    """

    @pytest.fixture
    def all_rows(self, analysed_state):
        at = AppTest.from_file(APP_PATH, default_timeout=180)
        at.session_state["state"] = analysed_state.model_copy(deep=True)
        at.session_state["approved_reflow"] = False
        at.session_state["deck_show_all"] = True
        at.run()
        assert not at.exception, at.exception
        return at

    def test_every_row_is_rendered_in_the_show_all_view(self, all_rows):
        import re

        markdown = " ".join(b.value for b in all_rows.markdown)
        shown = set(re.findall(r'row-ref">(R\d+)<', markdown))
        assert len(shown) == len(all_rows.session_state["state"].rows)

    def test_both_classifications_are_on_screen_in_the_graded_words(self, all_rows):
        markdown = " ".join(b.value for b in all_rows.markdown)
        assert "Explicit" in markdown
        assert "Implied" in markdown

    def test_an_unverified_row_says_so_on_screen(self, all_rows):
        from src.brief import NEEDS_VISUAL_VERIFICATION

        markdown = " ".join(b.value for b in all_rows.markdown)
        state = all_rows.session_state["state"]
        if any(not r.verified_on_artwork for r in state.rows):
            assert NEEDS_VISUAL_VERIFICATION in markdown

    def test_the_pending_badge_names_whoever_the_email_named(self, all_rows):
        """Not a hardcoded "GS1": another email names another supplier."""
        from src.brief import pending_owner

        markdown = " ".join(b.value for b in all_rows.markdown)
        state = all_rows.session_state["state"]
        for row in state.rows:
            if row.pending_item:
                assert f"awaiting {pending_owner(state, row)}" in markdown

    def test_the_product_is_named_in_the_hero(self, all_rows):
        """The page heading carries the app's name. Checked by structure, not
        by the literal brand, so renaming the app does not break CI."""
        import re

        markdown = " ".join(b.value for b in all_rows.markdown)
        match = re.search(r'<h1 class="hero[^"]*">\s*([^<]+?)\s*<br>', markdown)
        assert match, "no hero heading on the page"
        assert match.group(1).strip(), "the hero heading has no name in it"


class TestCodeReload:
    """Streamlit re-imports edited source files on the next run, creating new
    classes, while session state still holds objects of the old ones. That
    used to crash with "Input should be a valid dictionary or instance of
    BriefRow". The app must rebuild the saved objects and carry on."""

    def test_a_code_reload_mid_session_does_not_crash(self, analysed_state):
        import sys

        at = AppTest.from_file(APP_PATH, default_timeout=120)
        at.session_state["state"] = analysed_state.model_copy(deep=True)
        at.session_state["approved_reflow"] = False
        at.run()
        at.checkbox(key="continue_with_open").check().run()
        [b for b in at.button if b.label == "Sign off all"][0].click().run()
        [b for b in at.button if b.label == "Finalise and export"][0].click().run()
        rows_before = len(at.session_state["state"].rows)

        # What Streamlit does when it sees a changed file under the app.
        saved = {n: m for n, m in sys.modules.items() if n == "src" or n.startswith("src.")}
        for name in saved:
            del sys.modules[name]
        try:
            name = "example_artwork_v2_good.pdf"
            at.file_uploader(key="revised_upload").upload(
                name, (REPO_ROOT / "samples" / name).read_bytes()
            )
            at.run()
            at.button(key="check_revision").click().run()
            assert not at.exception, at.exception
            assert len(at.session_state["state"].rows) == rows_before
            assert at.session_state["revision_report"] is not None
        finally:
            # Put the originals back so later tests share one set of classes.
            for name in [n for n in sys.modules if n == "src" or n.startswith("src.")]:
                del sys.modules[name]
            sys.modules.update(saved)


class TestSimplerLayout:
    def test_the_email_changes_are_one_table(self, app):
        markdown = " ".join(m.value for m in app.markdown)
        state = app.session_state["state"]
        assert markdown.count('class="changes-table"') == 1
        for change in state.changes.changes:
            assert html_escape(change.summary) in markdown
        assert 'class="tick-head"' not in markdown

    def test_no_grouping_note(self, app):
        assert not [i for i in app.info if "How we grouped" in str(getattr(i, "title", ""))]

    def test_the_colour_bar_sits_inside_section_03(self, app):
        markdown = [m.value for m in app.markdown]
        heads = [i for i, v in enumerate(markdown) if "The brief, row by row" in v]
        bars = [i for i, v in enumerate(markdown) if 'class="colour-bar"' in v]
        assert len(bars) == 1 and heads and bars[0] > heads[0]


def html_escape(text: str) -> str:
    import html

    return html.escape(text)
