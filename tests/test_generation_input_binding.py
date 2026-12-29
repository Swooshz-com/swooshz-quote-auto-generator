"""Every generation records the exact resources it used, by id and digest only (#209 row 5, second half).

The binding is built on the server from the files the generator was handed, never from the browser
payload, and is written into the run's generation record and the quote's publication proof. Later
admin edits never change what an earlier run recorded.
"""
import contextlib
import copy
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import quote_template
from tests import publication_storage_support as journeys
from tests import test_webapp as existing
from webapp import forensics

s = existing.webapp

HEX64 = re.compile(r"[0-9a-f]{64}")


class GenerationInputBindingTest(unittest.TestCase):
    """SQLite database storage set up as the shared publication journey does, without its HTTP server."""

    reopen = journeys.PublicationStorageCases.reopen
    metadata = journeys.PublicationStorageCases.metadata

    @contextlib.contextmanager
    def case(self, adapter):
        fixture = existing.WebappServerTest()
        fixture.setUp()
        with contextlib.ExitStack() as stack:
            stack.callback(fixture.doCleanups)
            self.root = Path(stack.enter_context(tempfile.TemporaryDirectory(
                prefix="binding-", dir=existing.test_temp_root())))
            self.session_id = "quote-binding-" + adapter
            self.auth = fixture.platform_auth_session("workspace-binding-" + self.root.name)
            database_url = "sqlite:///" + (self.root / "db.sqlite3").as_posix()
            env = existing.isolated_env(**{
                **fixture.platform_launch_env(),
                **fixture.hosted_storage_env(SQAG_DATABASE_URL=database_url),
                "QUOTE_DATA_ROOT": str(self.root / "data"),
                "QUOTE_OUTPUT_ROOT": str(self.root / "out"),
                "QUOTE_TMP_ROOT": str(self.root / "scratch"),
                "QUOTE_LOG_ROOT": str(existing.ROOT / "_logs" / "app" / "generation-input-binding" / self.root.name),
            })
            stack.enter_context(mock.patch.dict(os.environ, env, clear=True))
            stack.enter_context(mock.patch.dict(s.JOBS, {}, clear=True))
            stack.enter_context(mock.patch.object(s, "read_dotenv_value", side_effect=existing.env_only_dotenv_value))
            stack.enter_context(mock.patch.object(s, "configured_object_storage_backend",
                                                  return_value=s.InMemoryObjectStorageBackend()))
            stack.enter_context(mock.patch.object(s, "validated_platform_auth_session", side_effect=lambda value: value))
            stack.enter_context(mock.patch.object(s.urllib.request, "urlopen", side_effect=AssertionError("External transport denied")))
            s.apply_sqag_storage_migrations(database_url)
            self.storage = s.app_storage_for_auth_session(self.auth)
            self.payload = fixture._run466_payload(self.session_id, "Synthetic binding row", 0, quote_generated=False)
            existing.bind_database_publication_authority(self.storage, self.payload, suffix=adapter)
            self.storage.create_or_update_quote_session(copy.deepcopy(self.payload))
            self.outputs = {}
            self.generator = stack.enter_context(mock.patch.object(
                s.subprocess, "run", side_effect=fixture._run466_fake_generator(self.outputs)))
            yield

    def generate(self, payload, suffix):
        """One staff Excel run through create_job and its worker; returns the job and what the generator read."""
        job_id = "job-binding-" + suffix
        self.outputs[job_id] = (("PK-synthetic-binding-" + suffix).encode(), None)
        consumed = {}
        stub = self.generator.side_effect

        def generator(command, **kwargs):
            consumed["catalogue"] = Path(command[command.index("--template") + 1]).read_bytes()
            consumed["template"] = json.loads(Path(command[command.index("--quote-template") + 1]).read_text(encoding="utf-8"))
            return stub(command, **kwargs)

        with mock.patch.object(s.threading, "Thread") as thread:
            queued = s.create_job("generate", copy.deepcopy(payload), auth_session=self.auth, requested_job_id=job_id)
            self.assertEqual(queued["status"], "running", queued)
            dispatch = thread.call_args.kwargs
        with mock.patch.object(s.subprocess, "run", side_effect=generator):
            dispatch["target"](*dispatch["args"])
        job = s.get_job(job_id, self.auth)
        self.assertEqual(job["status"], "completed", job)
        return job, consumed

    def evidence(self, run_id):
        with contextlib.closing(sqlite3.connect(self.root / "db.sqlite3")) as connection:
            rows = connection.execute(
                "select evidence_type, evidence_json from sqag_generation_evidence where run_id = ? order by rowid",
                (run_id,),
            ).fetchall()
        return {evidence_type: raw for evidence_type, raw in rows}

    def binding(self, run_id):
        manifest = json.loads(self.evidence(run_id)["generation_manifest"])
        self.assertIn("input_binding", manifest, "the run record names no resources")
        return manifest["input_binding"]

    def draft_version(self):
        """The version the browser holds for the saved draft (what it sends as expected_draft_version)."""
        storage = self.reopen()
        return s.quote_session_draft_version(
            s.normalized_quote_session_metadata(self.metadata()), s.pricing_ledger_scope_for_storage(storage))

    def expected_binding(self, consumed, *, draft_version, checked):
        """What the generator was given, read back from the stored resources and the handed files."""
        authority = s.database_publication_authority_for_payload(self.reopen(), self.payload)
        pricing = self.reopen().pricing_reference_detail(self.payload["pricing_reference_id"], source="company")
        template = consumed["template"]
        return {
            "schema": forensics.GENERATION_INPUT_BINDING_SCHEMA,
            "profile": dict(authority["profile"]),
            "pricing_reference": {
                **authority["pricing_reference"],
                "currency": pricing["currency"],
                "catalogue_file_sha256": hashlib.sha256(consumed["catalogue"]).hexdigest(),
            },
            "quote_template": {
                "id": "standard", "source": "workspace_default", "save_number": 0, "builtin": True,
                "digest": quote_template.quote_template_fingerprint(template),
            },
            "commercial_state_digest": self.metadata()["publication"]["proof"]["commercial_state_digest"],
            "admitted_draft_version": draft_version,
            "draft_version_checked": checked,
        }

    def test_an_excel_run_records_the_ids_and_digests_the_generator_consumed(self):
        with self.case("memory"):
            version = self.draft_version()
            job, consumed = self.generate({**copy.deepcopy(self.payload), "expected_draft_version": version}, "checked")
            binding = self.binding(job["generation_run_id"])
            self.assertEqual(binding, self.expected_binding(consumed, draft_version=version, checked=True))
            # The quote's publication proof binds the same template and draft version.
            proof = self.metadata()["publication"]["proof"]
            self.assertEqual(proof["quote_template"], {
                key: binding["quote_template"][key] for key in ("id", "source", "save_number", "builtin", "digest")})
            self.assertEqual(proof["admitted_draft_version"], version)
            self.assertEqual(proof["pricing_reference"]["digest"], binding["pricing_reference"]["digest"])
            self.assertEqual(proof["profile"], binding["profile"])

            # A run without a draft version records the version it was admitted on, marked unchecked.
            version = self.draft_version()
            job, consumed = self.generate(copy.deepcopy(self.payload), "unchecked")
            self.assertEqual(self.binding(job["generation_run_id"]),
                             self.expected_binding(consumed, draft_version=version, checked=False))

    def test_a_tagged_template_is_bound_by_its_id_save_number_and_digest(self):
        with self.case("memory"):
            store = s.QuoteTemplateStore(self.storage)
            template = copy.deepcopy(quote_template.load_standard_quote_template())
            template["name"] = "Synthetic tagged look"
            saved = store.create(template)
            self.storage.set_pricing_reference_quote_template(self.payload["pricing_reference_id"], saved["id"])
            job, consumed = self.generate(copy.deepcopy(self.payload), "tagged")
            binding = self.binding(job["generation_run_id"])
            self.assertEqual(binding["quote_template"], {
                "id": saved["id"], "source": "pricing_reference", "save_number": 1, "builtin": False,
                "digest": saved["fingerprint"]})
            self.assertEqual(consumed["template"], saved["definition"])
            self.assertNotIn("Synthetic tagged look", json.dumps(binding))

    def test_later_admin_edits_leave_the_recorded_binding_and_proof_unchanged(self):
        with self.case("memory"):
            job, _ = self.generate(copy.deepcopy(self.payload), "before-edits")
            run_id = job["generation_run_id"]
            recorded = self.evidence(run_id)
            proof = copy.deepcopy(self.metadata()["publication"]["proof"])
            binding = self.binding(run_id)

            # Same ids, new content: the pricing reference's prices, a new tagged template and the profile.
            pricing_id = self.payload["pricing_reference_id"]
            self.storage.save_pricing_reference(s.normalize_pricing_reference_payload({
                "id": pricing_id, "label": "Workspace Pricing",
                "items": [existing.with_required_pricing_metadata({
                    "id": "workspace-row", "section": "Graphics", "description": "Workspace printed graphics",
                    "unit_hint": "sqm", "internal_cost": 10, "markup_multiplier": 3})],
            }))
            template = {**quote_template.load_standard_quote_template(), "name": "Synthetic later look"}
            saved = s.QuoteTemplateStore(self.storage).create(template)
            self.storage.set_pricing_reference_quote_template(pricing_id, saved["id"])
            profile_id = self.payload["profile_id"]
            stored_profile = self.storage._read_payload("sqag_profiles", "profile_id", profile_id)
            renamed = existing.workspace_profile_with_layout(profile_id)
            renamed["defaults"]["company"]["name"] = "Synthetic Renamed Company"
            self.storage.save_profile(s.normalize_profile_payload(renamed), operation="update",
                                      revision=stored_profile["_revision"])
            current = s.database_publication_authority_for_payload(self.reopen(), self.payload)
            self.assertNotEqual(current["pricing_reference"]["digest"], binding["pricing_reference"]["digest"])
            self.assertNotEqual(current["profile"]["digest"], binding["profile"]["digest"])

            self.assertEqual(self.evidence(run_id), recorded)
            self.assertEqual(self.metadata()["publication"]["proof"], proof)

    def test_browser_fields_cannot_change_the_binding(self):
        with self.case("memory"):
            clean_job, clean_consumed = self.generate(copy.deepcopy(self.payload), "clean")
            clean = self.binding(clean_job["generation_run_id"])
            poisoned = copy.deepcopy(self.payload)
            poisoned.update({
                "input_binding": {"profile": {"id": "company:forged"}},
                "_publication_authority": {"pricing_reference": {"id": "forged"}},
                "_pricing_reference_snapshot": {"digest": "f" * 64},
                "quote_template_id": "forged-template",
                "admitted_draft_version": "0" * 64,
                "commercial_state_digest": "e" * 64,
                "pricing_reference_digest": "d" * 64,
                "profile_digest": "c" * 64,
            })
            version = self.draft_version()
            job, consumed = self.generate(poisoned, "poisoned")
            binding = self.binding(job["generation_run_id"])
            self.assertEqual(consumed, clean_consumed)
            self.assertEqual(
                {key: value for key, value in binding.items() if key not in {"admitted_draft_version", "commercial_state_digest"}},
                {key: value for key, value in clean.items() if key not in {"admitted_draft_version", "commercial_state_digest"}},
            )
            self.assertEqual(binding["admitted_draft_version"], version)
            self.assertNotIn("forged", json.dumps(binding))
            for value in ("0" * 64, "e" * 64, "d" * 64, "c" * 64, "f" * 64):
                self.assertNotIn(value, json.dumps(binding))

    def test_a_run_whose_generator_crashed_still_records_what_it_was_handed(self):
        with self.case("memory"):
            clean_job, _ = self.generate(copy.deepcopy(self.payload), "before-crash")
            clean = self.binding(clean_job["generation_run_id"])
            job_id = "job-binding-crash"
            with mock.patch.object(s.threading, "Thread") as thread:
                s.create_job("generate", copy.deepcopy(self.payload), auth_session=self.auth, requested_job_id=job_id)
                dispatch = thread.call_args.kwargs
            with mock.patch.object(s.subprocess, "run", side_effect=OSError("synthetic generator crash")):
                dispatch["target"](*dispatch["args"])
            job = s.get_job(job_id, self.auth)
            self.assertEqual(job["status"], "failed", job)
            manifest = json.loads(self.evidence(job["generation_run_id"])["generation_manifest"])
            self.assertEqual(manifest["error_category"], "generator_execution_failed")
            binding = manifest["input_binding"]
            for section in ("profile", "pricing_reference", "quote_template"):
                self.assertEqual(binding[section], clean[section])

    def test_the_binding_holds_ids_and_digests_only(self):
        with self.case("memory"):
            job, _ = self.generate(copy.deepcopy(self.payload), "privacy")
            binding = self.binding(job["generation_run_id"])
            text = json.dumps(binding)
            for content in ("Synthetic", "Floor Design", "sqm", "Standard", self.payload["client"]["name"]):
                self.assertNotIn(content, text)

            def leaves(value, path=()):
                if isinstance(value, dict):
                    for key, item in value.items():
                        yield from leaves(item, (*path, key))
                else:
                    yield path, value

            for path, value in leaves(binding):
                with self.subTest(field=".".join(path)):
                    if isinstance(value, bool) or isinstance(value, int):
                        continue
                    self.assertIsInstance(value, str)
                    self.assertLessEqual(len(value), 160)
                    self.assertRegex(value, r"\A[A-Za-z0-9._:-]*\Z")


class LocalGenerationInputBindingTest(unittest.TestCase):
    """File storage with the synthetic local profile and pricing pack, and no quote session."""

    def test_a_local_run_binds_the_local_pack_and_profile_with_no_draft(self):
        with contextlib.ExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=str(existing.test_temp_root()))))
            stack.enter_context(mock.patch.dict(os.environ, existing.isolated_env(
                SQAG_DISABLE_DOTENV="1", QUOTE_DATA_ROOT=str(root / "data")), clear=True))
            empty_bundled = root / "empty-bundled-pricing"
            empty_bundled.mkdir()
            pricing_root = stack.enter_context(existing.local_pricing_fixture_root())
            for name, value in (("DEFAULT_PROFILE_ID", "synthetic-exhibition-fixture-template"),
                                ("DEFAULT_PRICING_REFERENCE_ID", "synthetic-exhibition-fixture-pricing"),
                                ("BUNDLED_DEFAULT_PROFILE_ID", "synthetic-exhibition-fixture-template"),
                                ("BUNDLED_DEFAULT_PRICING_REFERENCE_ID", "synthetic-exhibition-fixture-pricing")):
                stack.enter_context(mock.patch.object(s, name, value))
            stack.enter_context(mock.patch.object(
                s, "profiles_root", return_value=existing.QUOTE_GENERATOR_FIXTURE_ROOT / "profiles"))
            stack.enter_context(mock.patch.object(s, "pricing_references_root", return_value=pricing_root))
            stack.enter_context(mock.patch.object(s, "bundled_pricing_references_root", return_value=empty_bundled))
            finish = stack.enter_context(mock.patch.object(s, "finish_generation_forensics", wraps=s.finish_generation_forensics))
            consumed = {}

            def generator(command, **_kwargs):
                consumed["catalogue"] = Path(command[command.index("--template") + 1]).read_bytes()
                existing.write_generator_diagnostic_fixture(command)
                return s.subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")

            stack.enter_context(mock.patch.object(s.subprocess, "run", side_effect=generator))
            payload = existing.valid_payload()
            payload.pop("quote_session", None)
            result = s.run_quote_job(payload, output_root=root / "out", tmp_root=root / "tmp")
            self.assertEqual(result["status"], "completed", result)
            binding = finish.call_args.kwargs["canonical_manifest"]["input_binding"]
            self.assertEqual(binding["pricing_reference"]["id"], "synthetic-exhibition-fixture-pricing")
            self.assertEqual(binding["pricing_reference"]["source"], payload["pricing_reference"]["source"])
            self.assertEqual(binding["pricing_reference"]["catalogue_file_sha256"],
                             hashlib.sha256(consumed["catalogue"]).hexdigest())
            self.assertRegex(binding["pricing_reference"]["digest"], HEX64)
            self.assertEqual(binding["profile"]["id"].rsplit(":", 1)[-1], "synthetic-exhibition-fixture-template")
            for field in ("digest", "layout_digest", "layout_rules_digest"):
                self.assertRegex(binding["profile"][field], HEX64)
            self.assertEqual((binding["quote_template"]["id"], binding["quote_template"]["source"]),
                             ("standard", "workspace_default"))
            self.assertEqual((binding["commercial_state_digest"], binding["admitted_draft_version"],
                              binding["draft_version_checked"]), ("", "", False))


class GenerationInputBindingProjectionTest(unittest.TestCase):
    """The evidence owner keeps only known fields with id or digest grammar, whatever it is handed."""

    def test_the_projection_drops_names_content_and_unknown_fields(self):
        digest = "a" * 64
        raw = {
            "schema": "forged.schema",
            "profile": {"id": "company:synthetic-profile", "source": "company", "digest": digest,
                        "layout_digest": "sha256:" + digest, "layout_rules_digest": digest, "label": "Synthetic label"},
            "pricing_reference": {"id": "synthetic-pricing", "source": "company", "digest": digest, "currency": "SGD",
                                  "catalogue_file_sha256": digest, "rows": [{"description": "Synthetic row"}]},
            "quote_template": {"id": "tpl-synthetic", "source": "pricing_reference", "save_number": 3, "builtin": False,
                               "digest": digest, "name": "Synthetic template", "definition": {"labels": {}}},
            "commercial_state_digest": digest,
            "admitted_draft_version": "Synthetic draft text",
            "draft_version_checked": "yes",
            "client": {"name": "Synthetic client"},
        }
        projected = forensics.project_generation_input_binding(raw)
        self.assertEqual(projected, {
            "schema": forensics.GENERATION_INPUT_BINDING_SCHEMA,
            "profile": {"id": "company:synthetic-profile", "source": "company", "digest": digest,
                        "layout_digest": digest, "layout_rules_digest": digest},
            "pricing_reference": {"id": "synthetic-pricing", "source": "company", "digest": digest, "currency": "SGD",
                                  "catalogue_file_sha256": digest},
            "quote_template": {"id": "tpl-synthetic", "source": "pricing_reference", "save_number": 3, "builtin": False,
                               "digest": digest},
            "commercial_state_digest": digest,
            "admitted_draft_version": "",
            "draft_version_checked": False,
        })

    def test_resource_ids_keep_their_own_grammar_within_a_bound(self):
        for raw, kept in (("company:" + "a" * 200, True), ("_legacy-id", True), ("-legacy", True),
                          ("x" * 257, False), ("Synthetic name", False), ("id\n", False), ("id<script>", False)):
            with self.subTest(raw=raw[:20]):
                projected = forensics.project_generation_input_binding({"pricing_reference": {"id": raw}})
                self.assertEqual(projected["pricing_reference"]["id"], raw if kept else "")

    def test_an_oversized_run_record_keeps_its_binding(self):
        binding = forensics.project_generation_input_binding({"commercial_state_digest": "b" * 64})
        limit = s.MAX_GENERATION_MANIFEST_BYTES - s.FORENSIC_MANIFEST_ENVELOPE_RESERVE_BYTES
        manifest = {"generation_schema_version": 1, "job_id": "job-binding-compaction", "input_binding": binding,
                    "approved_basis": [], "output_rows": [], "artifacts": [], "artifacts_durable": False,
                    "unbounded": "x" * (limit + 10)}
        compacted = s.compact_generation_canonical_manifest(manifest)
        self.assertTrue(compacted["evidence_compaction"]["compacted"])
        self.assertEqual(compacted["input_binding"], binding)


class EarlierProofsStayReadableTest(unittest.TestCase):
    """Readers before writers: a proof written before the binding fields existed is still a full proof."""

    def test_a_proof_without_template_or_draft_version_keeps_its_structure(self):
        proof = {
            "schema": s.QUOTE_SESSION_PUBLICATION_PROOF_SCHEMA, "version": 2,
            "commercial_state_schema": s.QUOTE_SESSION_COMMERCIAL_STATE_SCHEMA,
            "commercial_state_digest": "a" * 64, "output_revision": 0,
            "publication": {"id": "run-x", "run_id": "run-x", "job_id": "job-x"},
            "subject": {"session_id": "quote-x", "scope": "workspace", "workspace_id": "workspace-x", "owner_id": "user-x"},
            "pricing_reference": {"id": "pricing-x", "source": "company", "digest": "b" * 64},
            "profile": {"id": "company:profile-x", "source": "company", "digest": "c" * 64,
                        "layout_digest": "d" * 64, "layout_rules_digest": "e" * 64},
            "artifacts": {},
        }
        self.assertTrue(s.quote_session_v2_proof_has_strict_structure(proof))


if __name__ == "__main__":
    unittest.main()
