"""A Re message is found again instead of sent again: after a server error, the status limit, a refresh or a new sign-in
(#209). The second group of scripts/playwright-analysis-kept.mjs, in a file of its own for the time budget.
Synthetic data and the mock AI only, no paid AI."""
import unittest

from tests.test_analysis_kept_browser import run_group

CHECKS = (
    'reKeepsItsJob:serverError500',
    'reKeepsItsJob:gateway502',
    'reKeepsItsJob:proxyPage200',
    'reKeepsItsJob:lostStartAnswer',
    'reAtTheLimitWithTheChatClosed:carryOnThenRe',
    'reAtTheLimitWithTheChatClosed:refreshedAndStillNoAnswer',
    'reAtTheLimitWithTheChatClosed:lineChanged',
    'reAtTheLimitWithTheChatClosed:reAnalysed',
    'reAtTheLimitWithTheChatClosed:anotherLine',
    'signInKeepsTheReply:whileItIsAnswered',
    'signInKeepsTheReply:refreshedPage',
    'signInKeepsTheReply:startRefused',
    'signInKeepsTheReply:anotherPerson',
    'signInKeepsTheReply:arrivedNotApplied',
    'signInKeepsTheReply:arrivedWithAQuestion',
    'signInKeepsTheReply:arrivedAnotherPerson',
    'reKeepsItsJob:atTheLimitThenRefresh',
    'reKeepsItsJob:lookupAfterRefresh',
    'savesStayUnderTheLimit',
)


class AnalysisKeptMessagesBrowserTest(unittest.TestCase):
    def test_a_kept_re_message_is_found_again(self):
        run_group(self, 'messages', CHECKS)


if __name__ == '__main__':
    unittest.main()
