"""ContentFacts: what may be kept between requests about saved quotes, and for how long (#429)."""
from __future__ import annotations

import threading
import unittest

from webapp.content_facts import MISSING, ContentFacts

FIRST, SECOND = "a" * 64, "b" * 64


class ContentFactsTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.facts = ContentFacts(max_bytes=2000, idle_seconds=60, clock=lambda: self.now)

    def test_a_result_is_found_only_with_the_fingerprint_workspace_record_and_kind_it_was_kept_under(self):
        self.facts.keep("quote", "workspace-a", "quote-1", FIRST, {"name": "first"})
        self.assertEqual(self.facts.get("quote", "workspace-a", "quote-1", FIRST), {"name": "first"})
        for name, key in {"a changed text": ("quote", "workspace-a", "quote-1", SECOND),
                          "no fingerprint": ("quote", "workspace-a", "quote-1", ""),
                          "another workspace": ("quote", "workspace-b", "quote-1", FIRST),
                          "another record": ("quote", "workspace-a", "quote-2", FIRST),
                          "another kind": ("version", "workspace-a", "quote-1", FIRST)}.items():
            with self.subTest(name):
                self.assertIs(self.facts.get(*key), MISSING)

    def test_a_newer_text_takes_the_place_of_the_older_one(self):
        self.facts.keep("quote", "w", "q", FIRST, "first")
        self.facts.keep("quote", "w", "q", SECOND, "second")
        self.assertEqual((self.facts.get("quote", "w", "q", FIRST), self.facts.get("quote", "w", "q", SECOND), len(self.facts)),
                         (MISSING, "second", 1))

    def test_a_result_of_nothing_is_a_result_and_a_missing_fingerprint_keeps_nothing(self):
        self.facts.keep("quote", "w", "q", FIRST, None)
        self.assertIsNone(self.facts.get("quote", "w", "q", FIRST))
        self.facts.keep("quote", "w", "other", "", "text without a fingerprint")
        self.assertEqual(len(self.facts), 1)

    def test_a_caller_that_changes_its_copy_changes_nobody_elses(self):
        result = {"rows": [1]}
        self.facts.keep("quote", "w", "q", FIRST, result)
        result["rows"].append(2)
        taken = self.facts.get("quote", "w", "q", FIRST)
        self.assertEqual(taken, {"rows": [1]})
        taken["rows"].clear()
        self.assertEqual(self.facts.get("quote", "w", "q", FIRST), {"rows": [1]})

    def test_the_size_limit_drops_what_was_used_longest_ago(self):
        for record in ("a", "b", "c"):
            self.facts.keep("quote", "w", record, FIRST, "x" * 500)
        self.facts.get("quote", "w", "a", FIRST)
        self.facts.keep("quote", "w", "d", FIRST, "x" * 500)
        self.assertEqual([self.facts.get("quote", "w", record, FIRST) is not MISSING for record in "abcd"], [True, False, True, True])
        self.assertLessEqual(self.facts.size_bytes, 2000)
        self.facts.keep("quote", "w", "a", SECOND, "x" * 5000)  # larger than all of the memory: not kept, nothing else dropped
        self.assertEqual([self.facts.get("quote", "w", record, SECOND if record == "a" else FIRST) is not MISSING for record in "acd"],
                         [False, True, True])

    def test_what_was_not_used_for_the_time_limit_is_gone(self):
        self.facts.keep("quote", "w", "old", FIRST, "words of a deleted quote")
        self.now = 50
        self.facts.keep("quote", "w", "new", FIRST, "words")
        self.now = 61
        self.assertEqual(self.facts.get("quote", "w", "new", FIRST), "words")
        self.assertEqual(len(self.facts), 1)
        self.now = 122
        self.assertIs(self.facts.get("quote", "w", "new", FIRST), MISSING)
        self.assertEqual((len(self.facts), self.facts.size_bytes), (0, 0))

    def test_a_lasting_result_stays_without_use_but_not_past_the_size_limit(self):
        self.facts.keep("price-list", "w", "list", FIRST, "digest", lasting=True)
        self.facts.keep("quote", "w", "q", FIRST, "words")
        self.now = 10_000
        self.assertEqual((self.facts.get("quote", "w", "q", FIRST), self.facts.get("price-list", "w", "list", FIRST)), (MISSING, "digest"))
        for record in ("a", "b", "c", "d"):
            self.facts.keep("quote", "w", record, FIRST, "x" * 500)
        self.assertIs(self.facts.get("price-list", "w", "list", FIRST), MISSING)
        self.assertLessEqual(self.facts.size_bytes, 2000)

    def test_a_result_that_took_the_place_of_a_lasting_one_follows_its_own_limit(self):
        self.facts.keep("quote", "w", "q", FIRST, "first", lasting=True)
        self.facts.keep("quote", "w", "q", SECOND, "second")
        self.now = 61
        self.assertIs(self.facts.get("quote", "w", "q", SECOND), MISSING)

    def test_a_deleted_quote_takes_everything_kept_about_it_along(self):
        for workspace, kind, record, quote, lasting in (("w", "quote", "q1", "q1", False), ("w", "version", "run-1", "q1", False),
                                                        ("w", "run-profile", "run-1", "q1", True), ("w", "version", "run-2", "q2", False),
                                                        ("w", "price-list", "list", "", True), ("other", "quote", "q1", "q1", False)):
            self.facts.keep(kind, workspace, record, FIRST, "x", quote_id=quote, lasting=lasting)
        self.facts.forget_quote("w", "q1")
        self.assertEqual([key[:3] for key in self.facts._entries],
                         [("version", "w", "run-2"), ("price-list", "w", "list"), ("quote", "other", "q1")])

    def test_a_result_read_before_a_quote_was_deleted_is_not_kept_after_it(self):
        before = self.facts.deletions
        self.facts.keep("quote", "w", "q2", FIRST, "kept before", quote_id="q2", deletions_seen=before)
        self.facts.forget_quote("w", "q1")
        for kind, record, lasting in (("quote", "q1", False), ("version", "run-1", False), ("run-profile", "run-1", True)):
            self.facts.keep(kind, "w", record, FIRST, "late", quote_id="q1", deletions_seen=before, lasting=lasting)
        self.facts.keep("price-list", "w", "list", FIRST, "digest", lasting=True)  # of no quote
        self.facts.keep("quote", "w", "q3", FIRST, "read after it", quote_id="q3", deletions_seen=self.facts.deletions)
        self.assertEqual([key[2] for key in self.facts._entries], ["q2", "list", "q3"])
        self.assertEqual(self.facts.get("quote", "w", "q2", FIRST), "kept before")

    def test_what_was_not_used_for_the_time_limit_goes_without_a_question(self):
        self.facts.keep("quote", "w", "q", FIRST, "words")
        self.facts.keep("price-list", "w", "list", FIRST, "digest", lasting=True)
        for self.now, left in ((60, 2), (61, 1)):
            self.facts.drop_unused()
            self.assertEqual(len(self.facts), left)

    def test_clear_and_use_by_several_threads_leave_the_size_right(self):
        failures = []

        def work(record):
            try:
                for step in range(200):
                    self.facts.keep("quote", "w", record, FIRST if step % 2 else SECOND, "x" * (step % 90))
                    self.facts.get("quote", "w", record, FIRST)
            except Exception as error:  # pragma: no cover - reported below
                failures.append(error)
        threads = [threading.Thread(target=work, args=(f"q{number}",)) for number in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual((failures, self.facts.size_bytes <= 2000), ([], True))
        self.facts.clear()
        self.assertEqual((len(self.facts), self.facts.size_bytes), (0, 0))


if __name__ == "__main__":
    unittest.main()
