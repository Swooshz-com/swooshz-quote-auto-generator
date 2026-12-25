"""A Quote Basis section may have any name a booth's part has, also a word such as cookie, token, secret or password
(#445). The check for secret-looking names is for a section's or a line's own fields, and still refuses those there.
Page and server are asked the same and give the same answers. Synthetic data only: no server, provider or paid AI."""
import copy
import json
import subprocess
import unittest

from tests import test_known_details as known_details
from tests import test_long_quotes as long_quotes
from tests import test_webapp as existing

webapp = existing.webapp
NAMES = ("Cookie Counter", "Token Desk", "Password", "Secret Garden", "Nonce Wall", "Credential Check", "Bearer Post", "State", "Stdout",
         "Download URL", "Authorization", "Private Key")
FIELDS = ("token", "api-token", "client_secret", "cookie", "password", "credential", "private-key", "authorization", "auth-header", "bearer", "state")
UNSAFE = "Quote basis contains unsafe metadata."

PAGE_SCRIPT = known_details.PAGE_APPLY_SCRIPT.split("// The Known details Apply family")[0] + """
eval(withDependencies(["quoteBasisIsTooLong", "canonicalQuoteBasisSections", "quoteBasisFromSections"], ["QuoteBasisTooLarge", "state", "elements", "source"]));
var QuoteBasisTooLarge = eval("(" + /\\nclass QuoteBasisTooLarge [^\\n]+/.exec(source)[0].trim() + ")");
const { payloads, sizes } = JSON.parse(fs.readFileSync(0, "utf8"));
const answer = (payload) => { try { return canonicalQuoteBasisSections(payload); } catch (error) { return error.message; } };
process.stdout.write(JSON.stringify({ answers: payloads.map(answer), tooLong: sizes.map((sections) => quoteBasisIsTooLong(sections)) }));
"""


def section(title, **fields):
    return {"id": webapp.safe_section_id(title, ""), "title": title, "lines": [{"id": "line-1", "tag": "Confirm", "text": f"{title} in white, password 1234", "quantity": 2}], **fields}


def with_text(sections):
    """The two keys of an analysis reply, a save and an Excel request: the sections, and the same lines as text."""
    return {"quote_basis_sections": sections, "quote_basis": webapp.quote_basis_from_sections(sections)}


class BasisSectionNamesTest(unittest.TestCase):
    def page(self, payloads=(), sizes=()):
        done = subprocess.run([existing.require_node(self), "-e", PAGE_SCRIPT], cwd=existing.ROOT, input=json.dumps({"payloads": list(payloads), "sizes": list(sizes)}),
                              text=True, encoding="utf-8", capture_output=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def server(self, payload):
        try:
            return webapp.canonical_quote_basis_sections(copy.deepcopy(payload))
        except ValueError as error:
            return str(error)

    def test_a_section_may_be_named_with_a_word_for_a_secret(self):
        payloads = [with_text([section(name)]) for name in NAMES] + [with_text([section(name) for name in NAMES])]
        expected = [payload["quote_basis_sections"] for payload in payloads]
        self.assertEqual([self.server(payload) for payload in payloads], expected)
        self.assertEqual(self.page(payloads)["answers"], expected)

    def test_a_field_named_like_a_secret_is_refused_wherever_it_is(self):
        def held(where, name):
            sections = [section("Cookie Counter")]
            {"section": sections[0], "line": sections[0]["lines"][0], "deeper": sections[0]["lines"][0].setdefault("meta", {"list": [{}]})["list"][0]}[where][name] = "synthetic-value"
            return with_text(sections)

        payloads = [held(where, name) for where in ("section", "line", "deeper") for name in FIELDS]
        # In the text copy too: one no section stands behind, one that is no text, and a copy that comes without sections.
        sections = [section("Cookie Counter")]
        text = webapp.quote_basis_from_sections(sections)
        unbacked = [{"quote_basis_sections": sections, "quote_basis": {**text, "api-token": "synthetic-value"}}]
        no_text = [{"quote_basis_sections": sections, "quote_basis": {"cookie-counter": {"token": "synthetic-value"}}}]
        alone = [{"quote_basis": {"api-token": "synthetic-value"}}, {"quote_basis_sections": [], "quote_basis": {"api-token": "synthetic-value"}}]
        disagree = "Quote basis sections do not agree with quote basis."
        expected = [UNSAFE] * len(payloads) + [disagree] + [UNSAFE] * 3
        payloads += unbacked + no_text + alone
        self.assertEqual([self.server(payload) for payload in payloads], expected)
        self.assertEqual(self.page(payloads)["answers"], expected)

    def test_an_analysis_gives_a_section_of_any_name_an_id_the_quote_can_hold(self):
        # A name the page's own language uses, two over the length of an id, and names without a letter an id can hold.
        tiles, lights = "\u5730\u677f", "\u706f\u5149"
        long_names = [f"{'Reception counter and storage behind it ' * 3}{side}" for side in ("left", "right")]
        fixture = existing.WebappServerTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        for names in (["Prototype"], ["Constructor", "Prototype", "Section Prototype"], long_names, ["Section 2", tiles, "Flooring", lights]):
            with self.subTest(names=names):
                _request, draft = fixture._ledger_analysis(
                    [(f"row-{number}", name, f"nos. synthetic item {number}", 1, "nos", None) for number, name in enumerate(names)])
                payload = {key: draft[key] for key in ("quote_basis_sections", "quote_basis")}
                held = self.server(payload)
                self.assertIsInstance(held, list, held)
                self.assertEqual(held, self.page([payload])["answers"][0])
                self.assertEqual([(section["title"], section["lines"][0]["id"]) for section in held],
                                 [(name, f"row-{number}") for number, name in enumerate(names)])
                self.assertEqual(len({section["id"] for section in held}), len(names))
                self.assertEqual([(row["source_basis_line_id"], row["section"]) for row in draft["line_items"]],
                                 [(f"row-{number}", name) for number, name in enumerate(names)])
                # The same analysis again gives the same ids, so a reopened quote and its rows still find each other.
                self.assertEqual(webapp.normalize_quote_basis_sections({"quote_basis_sections": [
                    {**section, "id": ""} for section in held]}), held)
        # Ids quotes already have are not changed.
        self.assertEqual([webapp.quote_basis_section_id(name) for name in ("Coffee Counter", "section", "flooring-2")],
                         ["coffee-counter", "section", "flooring-2"])

    def test_a_name_no_quote_can_hold_is_still_refused(self):
        payloads = [with_text([section(name)]) for name in ("Prototype", "Constructor")]
        payloads += [{"quote_basis_sections": [section("Counter")], "quote_basis": json.loads('{"%s": "x"}' % name)} for name in ("__proto__", "constructor", "prototype")]
        for payload, server, page in zip(payloads, [self.server(payload) for payload in payloads], self.page(payloads)["answers"]):
            with self.subTest(payload=payload):
                self.assertIsInstance(server, str)
                self.assertIsInstance(page, str)

    def test_the_size_limits_count_a_section_named_like_a_secret_as_any_other(self):
        # A too long quote is refused on save, with its own message; the limits also hold for the copy as text.
        def named(name, words):
            sections = long_quotes.basis_of(100, words)
            sections[0].update(id=webapp.safe_section_id(name, ""), title=name)
            return sections

        def words_that_fit(name):
            return long_quotes.most_that_fits(webapp.AUTHORITATIVE_BASIS_MAX_STRING_BYTES // 800, lambda words: named(name, words))

        plain, secret = words_that_fit("Coffee Counter"), words_that_fit("Cookie Counter")
        self.assertEqual(secret, plain)
        quotes = [named(name, plain + more) for name in ("Coffee Counter", "Cookie Counter") for more in (0, 1)]
        self.assertEqual([webapp.quote_basis_is_too_large({"quote_basis_sections": quote}) for quote in quotes], [False, True, False, True])
        self.assertEqual(self.page(sizes=quotes)["tooLong"], [False, True, False, True])


if __name__ == "__main__":
    unittest.main()
