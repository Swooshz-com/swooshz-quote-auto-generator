"""Finds the failure texts in the page's JavaScript that no code goes with (#250). It reads strings and templates as the
browser does, also over several lines, and looks at the call around each text, so a coded text on the same line does not
cover an uncoded one. Used by tests/test_error_codes.py."""
import re
from collections import Counter

# A text reads like a failure when it says something did not work.
FAILURE_WORDS = re.compile(
    r"could not|couldn't|cannot|can't|can not|\bfailed\b|failure|try again|unavailable|not available|interrupted|expired"
    r"|larger than|too (?:many|long|large|big)|not (?:saved|deleted|found|accepted|allowed|supported|recogni[sz]ed|valid|fit|put back)"
    r"|did not|didn't|does not|doesn't|refused|rejected|denied|already deleted|no longer|incompatible|stopped|unreadable"
    r"|files (?:\([^)]*\) )?only|still signed|maximum|went wrong|not be verified|unable to|\binvalid\b|\berror\b|\bproblem\b"
    r"|unsuccessful|\bcorrupt|timed out", re.I)

# The calls that put a code after the text they are given, and the ones whose text never reaches the page (thrown, logged
# or only compared).
CODING_CALLS = {
    "withErrorCode", "withErrorCodes", "failureMessage", "failureWith", "refuseReferenceFiles", "showFileRefusal",
    "refuseOutputReferencePricing", "showBlockedAction", "showBlockedBasisAction", "showAiBlockedBanner",
    "showAiFailureBanner", "dashboardRestoreError", "showQuoteNotSavedModal",
}
UNSEEN_CALLS = {"Error", "TypeError", "RangeError", "logClientEvent", "has", "includes"}

# An error's own words, or a list the server sent, put on the page as they are.
RAW_ERROR = re.compile(r"\b(?:error|err|exc|exception|failure)\??\.(?:message|stack)\b|\.errors\??(?:\.join\(|\.map\(|\[0\])")

_WORD = re.compile(r"[A-Za-z_$][\w$]*")
_REGEX_AFTER = set("(,=:[!&|?{};+-*%<>~^") | {""}
_REGEX_WORDS = {"return", "typeof", "case", "in", "of", "delete", "void", "throw", "new", "else", "do"}


class PageTexts:
    """The texts of one JavaScript source, each with the calls around it."""

    def __init__(self, source):
        self.source = source
        # (text, names of the calls around it, start of each object literal around it)
        self.texts = []
        self.raw_errors = []
        self._coded_objects = set()
        self._scan(0, [], None)

    def without_code(self):
        found = Counter(text for text, calls, objects in self.texts
                        if not CODING_CALLS.intersection(calls) and not UNSEEN_CALLS.intersection(calls)
                        and not self._coded_objects.intersection(objects) and self._reads_like_a_failure(text))
        found.update(self.raw_errors)
        return found

    @staticmethod
    def _reads_like_a_failure(text):
        words = re.sub(r"<[^<>]*>", " ", text)
        return " " in words.strip() and bool(FAILURE_WORDS.search(words))

    def _scan(self, at, stack, closer):
        """Reads from `at` to the end, or past the `closer` that ends a template value. `stack` holds (bracket, call or start)."""
        source, depth, last, word = self.source, len(stack), "", ""
        while at < len(source):
            char = source[at]
            if source.startswith("//", at):
                at = source.find("\n", at) % (len(source) + 1)
                continue
            if source.startswith("/*", at):
                at = source.index("*/", at) + 2
                continue
            if char.isspace():
                at += 1
                continue
            if char in "\"'":
                end = at + 1
                while source[end] != char:
                    end += 2 if source[end] == "\\" else 1
                if not re.search(r"[=!]==\s*$", source[max(0, at - 8):at]):
                    self._add(source[at + 1:end], stack)
                at, last, word = end + 1, char, ""
                continue
            if char == "`":
                at, last, word = self._template(at + 1, stack), char, ""
                continue
            if char == "/" and (last in _REGEX_AFTER or word in _REGEX_WORDS):
                at, last, word = self._regex(at + 1), char, ""
                continue
            name = _WORD.match(source, at)
            if name:
                self._raw(at, stack)
                if name.group() == "error_code" and re.match(r"\s*:\s*\"[A-Z_]+\"", source[name.end():]) and stack:
                    self._coded_objects.add(stack[-1][1])
                at, last, word = name.end(), name.group()[-1], name.group()
                continue
            if char in "([{":
                stack.append((char, word if char == "(" else at))
            elif char in ")]}":
                if char == closer and len(stack) == depth:
                    return at + 1
                stack.pop()
            elif char == ".":
                self._raw(at, stack)
            at, last, word = at + 1, char, ""
        return at

    def _raw(self, at, stack):
        calls = {name for bracket, name in stack if bracket == "("}
        match = RAW_ERROR.match(self.source, at)
        if match and not calls & (CODING_CALLS | UNSEEN_CALLS):
            self.raw_errors.append("raw: " + match.group())

    def _template(self, at, stack):
        parts = []
        while self.source[at] != "`":
            if self.source.startswith("${", at):
                parts.append("...")
                at = self._scan(at + 2, list(stack), "}")
            elif self.source[at] == "\\":
                parts.append(self.source[at:at + 2])
                at += 2
            else:
                parts.append(self.source[at])
                at += 1
        self._add("".join(parts), stack)
        return at + 1

    def _regex(self, at):
        in_class = False
        while in_class or self.source[at] != "/":
            if self.source[at] == "\\":
                at += 1
            elif self.source[at] in "[]":
                in_class = self.source[at] == "["
            at += 1
        return at + 1

    def _add(self, text, stack):
        self.texts.append((re.sub(r"\s+", " ", text).strip(), [name for bracket, name in stack if bracket == "("],
                           [start for bracket, start in stack if bracket == "{"]))


def failure_texts_without_code(source):
    """Each failure text no code goes with, and how often the page has it."""
    return PageTexts(source).without_code()
