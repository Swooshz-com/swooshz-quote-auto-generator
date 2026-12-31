"""The AI analysis is the second step of a quote, before Customer and Quote Company (#732): what the server asks for, what
reaches the AI provider, and which step a saved quote is at. All data is synthetic; the AI provider is a stub."""
from __future__ import annotations

import copy
import json
import os
import time
import unittest
from unittest import mock

from tests import quote_steps_support as steps_support
from tests import test_webapp as base
from tests.gateway_test_support import FixtureHttpResponse, responses_envelope
from webapp import server

CLIENT, CONTACT, TITLE = "Zanzibarre Holdings", "Quillon Vantongeren", "Marmalade Pavilion Proposal"
PDF_NAME = "Zanzibarre Holdings - booth.pdf"
PRIVATE_WORDS = (CLIENT, "Zanzibarre", CONTACT, TITLE)


def named_payload():
    payload = base.valid_payload()
    payload["client"].update(name=CLIENT, attention=CONTACT)
    payload["project"]["title"] = TITLE
    payload["images"] = [
        {"name": PDF_NAME, "type": "application/pdf", "data_url": base.synthetic_pdf()},
        *payload["images"],
        {"name": "Zanzibarre plan.pdf", "type": "application/pdf", "data_url": base.synthetic_pdf()},
    ]
    return payload


def unnamed_payload():
    payload = base.valid_payload()
    payload["client"] = {"name": "", "attention": "", "title": "", "address": ""}
    payload["company"] = {}
    payload["project"].pop("title")
    payload["project_number"] = ""
    return payload


class SentToTheAi:
    """Stands in for the AI provider and keeps every request body it was sent."""

    def __init__(self, draft=None):
        self.bodies = []
        self.draft = draft or {"quote_basis_sections": [{"title": "Structure", "lines": [
            {"tag": "Confirm", "text": "Synthetic fascia", "quantity": 1, "unit": "nos", "confidence_pct": 80}]}], "line_items": []}

    def __call__(self, request, **_kwargs):
        self.bodies.append(request.data.decode("utf-8"))
        return FixtureHttpResponse(responses_envelope(json.loads(request.data)["model"], json.dumps(self.draft)))

    @property
    def file_names(self):
        return [part["filename"] for body in self.bodies for part in json.loads(body)["input"][0]["content"]
                if part["type"] == "input_file"]


class AppCase(unittest.TestCase):
    """The app on the synthetic profiles and pricing references of tests/test_webapp.py."""

    def setUp(self):
        super().setUp()
        # A name that gets decodable catalogue pictures.
        self.app = base.WebappServerTest("test_ai_requests_send_pdf_references_as_input_files")
        self.app.setUp()
        self.addCleanup(self.app.doCleanups)


class PrivateDetailsStayHereTest(AppCase):
    """The client's name, the contact person, the quotation title and the uploaded file names never reach the AI."""

    def assert_nothing_private(self, sent):
        self.assertTrue(sent.bodies, "nothing was sent, so this proves nothing")
        for body in sent.bodies:
            for word in PRIVATE_WORDS:
                self.assertNotIn(word, body)

    def test_the_first_analysis_and_re_analyse(self):
        for name, extra in (("first", {}), ("re-analyse", {"user_feedback": "The carpet is red.", "analysis_mode": "reanalyse"})):
            with self.subTest(analysis=name):
                sent = SentToTheAi()
                with mock.patch.object(server.urllib.request, "urlopen", side_effect=sent):
                    server.request_openai_quote_basis({**named_payload(), **extra}, "sk-test-redacted")
                self.assert_nothing_private(sent)
                # Numbered by the place among all uploaded files, pictures too.
                self.assertEqual(sent.file_names, ["reference-1.pdf", "reference-3.pdf"])
                if extra:
                    self.assertIn("The carpet is red.", sent.bodies[0])

    def test_the_draft_route(self):
        sent = SentToTheAi()
        self.app.reset_rate_limit_state()
        with (mock.patch.dict(os.environ, {"APP_MODE": "local", "USER_TYPE": "user"}),
              mock.patch.object(server.urllib.request, "urlopen", side_effect=sent), base.LocalRunnerServer() as runner):
            session = self.app.http_json(runner, "GET", "/api/session")["body"]
            answer = self.app.http_json(runner, "POST", "/api/draft", body=named_payload(),
                                    headers={session["csrf_header"]: session["csrf_token"]})
        self.assertEqual(answer["status"], 200, answer["body"])
        self.assert_nothing_private(sent)

    def test_an_api_quote(self):
        sent = SentToTheAi()
        with steps_support.composed_world() as world, steps_support.real_provider_path(world, sent):
            world.details["client"].update(name=CLIENT, attention=CONTACT)
            world.details["project"]["title"] = TITLE
            world.create(design=steps_support.synthetic_pdf(1))
            self.assertTrue(world.runner.run_once())
        self.assert_nothing_private(sent)
        self.assertEqual(set(sent.file_names), {"reference-1.pdf"})

    def test_revising_a_line_holds_none_of_them_either(self):
        # A guard: this request never held them.
        sections = [{"id": "walls", "title": "Walls", "lines": [
            {"id": "fascia", "tag": "Include", "text": "Synthetic fascia", "quantity": 1, "unit": "nos"}]}]
        prompt = server.build_basis_chat_prompt({
            **named_payload(), "quote_basis_sections": sections, "quote_basis": server.quote_basis_from_sections(sections),
            "basis_chat": {"question": "Make it red", "field": "walls", "line_index": 0, "line": "Synthetic fascia"}})
        self.assertIn("Synthetic fascia", prompt)
        for word in PRIVATE_WORDS:
            self.assertNotIn(word, prompt)

    def test_the_quote_itself_keeps_them(self):
        # A guard: only the request to the AI loses them.
        brief = server.payload_to_brief(named_payload())
        self.assertEqual((brief["client"]["name"], brief["project"]["title"]), (CLIENT, TITLE))
        self.assertEqual(server.image_entries(named_payload())[0]["name"], PDF_NAME)


class DraftBeforeDetailsTest(AppCase):
    """An analysis asks for files, a pricing reference and a rate, and for nothing the later steps hold."""

    def test_the_draft_is_admitted_and_the_file_is_not(self):
        for job in ("draft", "basis_chat"):
            with self.subTest(job=job):
                self.assertIsNone(server.quote_job_admission(unnamed_payload(), job)[1])
        for job in ("generate", "generate_pdf"):
            with self.subTest(job=job):
                refusal = server.quote_job_admission(unnamed_payload(), job)[1]
                self.assertEqual(refusal.category, "quote_details_missing")
                self.assertIn("Client name", refusal.errors[0])

    def test_no_list_still_refuses_the_draft(self):
        # A guard: the pricing reference belongs to Upload, the step before the analysis. So does the exchange rate, which
        # tests/test_exchange_rate_refusal.py asks for on every route.
        no_list = {**unnamed_payload(), "pricing_reference_id": "synthetic-missing", "pricing_reference": {"id": "synthetic-missing", "source": "local"}}
        self.assertIn("pricing_reference", server.quote_job_admission(no_list, "draft")[1].category)

    def drafted(self, name, *, profile_id="", save=None, answer=None, api_key="sk-test-redacted"):
        """A draft in database storage with a booth area and no lines: where the starter lines would be read."""
        path = base.test_temp_root() / f"ai-first-{name}-{time.time_ns()}" / "sqag-storage.sqlite3"
        url = f"sqlite:///{path.as_posix()}"
        payload = {**unnamed_payload(), "profile_id": profile_id, "pricing_reference_id": "workspace-pricing",
                   "pricing_reference_source": "company", "pricing_reference": {"id": "workspace-pricing", "source": "company"}}
        payload.pop("line_items")
        payload.pop("quote_basis")
        env = base.isolated_env(SQAG_STORAGE_MODE="database", SQAG_DATABASE_URL=url, OPENROUTER_API_KEY=api_key)
        provider = {"side_effect": answer} if isinstance(answer, Exception) else {"return_value": answer}
        with (mock.patch.dict(os.environ, env, clear=True),
              mock.patch.object(server, "read_dotenv_value", side_effect=base.env_only_dotenv_value),
              mock.patch.object(server, "request_openai_quote_basis", **provider)):
            server.apply_sqag_storage_migrations(url)
            session = self.app.platform_auth_session("workspace-ai-first")
            storage = server.app_storage_for_auth_session(session)
            storage.save_pricing_reference(base.workspace_pricing_reference("workspace-pricing"))
            if save:
                save(server.app_storage_for_auth_session(self.app.platform_auth_session("workspace-ai-first", user_id="another-user")))
            return server.draft_quote_basis(payload, auth_session=session)

    ANSWER = {"quote_basis_sections": [{"title": "Structure", "lines": [
        {"tag": "Confirm", "text": "Synthetic fascia", "confidence_pct": 95}]}], "line_items": []}
    PROFILE = {"id": "hidden-profile", "label": "Hidden", "default_quote_basis": {"surfaces": "Confirm: Hidden walling."},
               "fallback_line_items": [{"section": "Hidden", "quantity_formula": "area", "unit": "sqm",
                                        "description": "Hidden starter item", "pricing_keyword": "hidden"}]}

    def test_no_profile_a_deleted_one_and_somebody_elses_give_no_starter_lines(self):
        for name, options in (("none", {}), ("deleted", {"profile_id": "gone-profile"}),
                              ("hidden", {"profile_id": "hidden-profile", "save": lambda storage: storage.save_profile(self.PROFILE)})):
            with self.subTest(profile=name):
                result = self.drafted(name, answer=copy.deepcopy(self.ANSWER), **options)
                self.assertEqual((result["status"], result["source"]), ("drafted", "openai"), result)
                self.assertNotIn("Hidden", json.dumps(result))
                self.assertEqual(result["line_items"], [])

    def test_a_failed_analysis_without_a_profile_says_so_and_not_that_a_profile_is_missing(self):
        for name, options in (("failed", {"answer": server.OpenAIAnalysisError("Synthetic failure")}), ("no key", {"api_key": ""})):
            with self.subTest(case=name):
                result = self.drafted(name.replace(" ", "-"), **options)
                self.assertNotIn(server.PROFILE_SELECTION_ERROR_MESSAGE, json.dumps(result))
                self.assertTrue(result.get("error_reference"), result)


LINES = {"lineItems": [{"description": "Synthetic wall"}]}
ROWS = {**LINES, "outputRows": [{"description": "Synthetic wall"}]}
FINISHED = {**ROWS, "images": [{}], "basisConfirmed": True, "workflowStage": "completed"}


class SavedStepTest(unittest.TestCase):
    """The step a saved quote is at, on the Dashboard card and for a reader: the first unfinished one, which the page saves.
    A page from before the new order saved the step staff stood on instead (activeSidePanel)."""

    CASES = (
        ("only files", {"images": [{}], "firstUnfinishedStep": "images", "workflowStage": "ready_to_analyze"}, "images"),
        ("saved while the analysis runs", {"images": [{}], "firstUnfinishedStep": "basis", "workflowStage": "ready_to_analyze"}, "images"),
        ("never analysed, left on Customer by a page from before", {"images": [{}], "activeSidePanel": "customer"}, "images"),
        ("never analysed, left on Quote Company", {"images": [{}], "activeSidePanel": "quote_company"}, "images"),
        ("the AI asks something", {"firstUnfinishedStep": "basis", "workflowStage": "ready_to_analyze",
                                   "blockingClarificationQuestions": [{"id": "q"}]}, "basis"),
        ("the analysis failed", {"firstUnfinishedStep": "basis", "workflowStage": "basis_review", "aiFailed": True}, "basis"),
        ("analysed, not confirmed", {**LINES, "activeSidePanel": "customer", "workflowStage": "basis_review"}, "basis"),
        ("changed after Output was made", {**ROWS, "firstUnfinishedStep": "basis", "basisConfirmed": False}, "basis"),
        ("its Confirm taken back by the server", {**FINISHED, "firstUnfinishedStep": "output", "basisConfirmed": False}, "basis"),
        ("confirmed, Customer open", {**FINISHED, "firstUnfinishedStep": "customer"}, "customer"),
        ("confirmed, Quote Company open", {**FINISHED, "firstUnfinishedStep": "quote_company"}, "quote_company"),
        ("finished", {**FINISHED, "firstUnfinishedStep": "output"}, "output"),
        ("finished, then Reset Draft on Upload", {**FINISHED, "images": [], "firstUnfinishedStep": "images"}, "images"),
        ("finished, then its exchange rate emptied", {**FINISHED, "firstUnfinishedStep": "images"}, "images"),
        ("finished before the new order", FINISHED, "output"),
        ("finished before the new order, left on Customer", {**FINISHED, "activeSidePanel": "customer"}, "output"),
        ("finished before the new order, left right after Next on Customer", {**FINISHED, "activeSidePanel": "quote_company"}, "output"),
        ("finished before the new order, its files taken out", {**FINISHED, "images": [], "activeSidePanel": "output"}, "images"),
    )
    LABELS = {"images": "Upload", "basis": "Quote Basis", "customer": "Customer", "quote_company": "Quote Company", "output": "Output"}

    def test_the_card_names_the_first_unfinished_step(self):
        for name, draft, step in self.CASES:
            with self.subTest(quote=name):
                progress = server.quote_session_draft_progress(draft)
                self.assertEqual((progress["active_side_panel"], progress["label"]), (step, self.LABELS[step]))
        self.assertEqual(server.quote_session_draft_progress({}), {})

    def test_an_admin_sees_every_analysed_quote_and_no_other_read_alone_and_in_the_list(self):
        path = base.test_temp_root() / f"ai-first-admin-{time.time_ns()}" / "sqag-storage.sqlite3"
        url = f"sqlite:///{path.as_posix()}"
        with mock.patch.dict(os.environ, {"SQAG_STORAGE_MODE": "database", "SQAG_ARTIFACT_STORAGE_MODE": "database", "SQAG_DATABASE_URL": url}):
            server.apply_sqag_storage_migrations(url)
            maker = server.DatabaseSqagStorage(url, "synthetic-workspace", user_id="synthetic-maker", role="operator")
            admin = server.DatabaseSqagStorage(url, "synthetic-workspace", user_id="synthetic-admin", role="admin")
            for number, (_name, draft, _step) in enumerate(self.CASES):
                # The step is asked, not whether so short a draft could be confirmed or priced.
                with (mock.patch.object(server, "require_confirmable_basis"),
                      mock.patch.object(server, "quote_commercial_persistence_preflight", return_value=None)):
                    maker.create_or_update_quote_session({"quote_session": {"session_id": f"quote-step-{number}", "draft_state": draft}})
            listed = {quote["session_id"] for quote in admin.list_quote_sessions()}
            for number, (name, draft, step) in enumerate(self.CASES):
                with self.subTest(quote=name):
                    session_id = f"quote-step-{number}"
                    # One that is back at Upload keeps what its analysis gave.
                    analysed = step != "images" or "outputRows" in draft
                    self.assertEqual((bool(admin.get_quote_session(session_id)), session_id in listed), (analysed,) * 2)


if __name__ == "__main__":
    unittest.main()
