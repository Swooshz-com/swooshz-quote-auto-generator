"""The slow-answer report covers requests answered at the same time (#575)."""
import sys
import tempfile
import time
import unittest
from unittest import mock

from tests.local_answer_times import SlowAnswers


class SlowAnswersTest(unittest.TestCase):
    def test_a_request_that_outlasts_another_still_gets_its_stacks(self):
        """faulthandler has one timer: the first request to finish must not take the other one's away."""
        answers = SlowAnswers(limit_seconds=0.5)
        with tempfile.TemporaryFile("w+", encoding="utf-8") as log, mock.patch.object(sys, "__stderr__", log):
            quick = answers.started()
            slow = answers.started()
            answers.finished(quick, "GET", "/quick")
            time.sleep(1)
            answers.finished(slow, "POST", "/slow?private=value")
            log.seek(0)
            report = log.read()
        stacks, found, waited = report.partition("Waited ")
        self.assertIn("test_a_request_that_outlasts_another_still_gets_its_stacks", stacks)
        self.assertTrue(found, report)
        self.assertIn("to answer POST /slow;", waited)
        self.assertNotIn("private", report)


if __name__ == "__main__":
    unittest.main()
