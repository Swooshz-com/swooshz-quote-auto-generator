"""How much of a draft model's input the rest of a draft request may use (#446).

Owner (14 Dec 2026, INT-SQAG-202612140001): the pricing reference size stop follows the draft route's own input
size in tokens (OPENROUTER_DRAFT_INPUT_TOKENS, OPENROUTER_DRAFT_HIGH_QUALITY_INPUT_TOKENS): the catalogue may use
(input size - DRAFT_INPUT_RESERVE_TOKENS) * DRAFT_CHARS_PER_TOKEN characters. Each estimate errs towards stopping
early rather than overflowing the model. Kept apart from the server so the release check under `scripts/` tests a
recorded input size against the same reserve without loading the app.
"""

from __future__ import annotations

from webapp import plan_limits


# The most one draft request may carry.
MAX_REFERENCE_IMAGES = plan_limits.limit("files_per_quote").most
MAX_RENDERED_PDF_PAGES = 12
MAX_PROMPT_CATALOG_VISUAL_IMAGES = 8
MAX_DRAFT_BATCH_CALLS = 18
MAX_DRAFT_BATCH_RESULT_CHARS = 16_000

# Plain prompt text counts 2 characters a token. Tokenisers average about 3 to 4 on this JSON and English text: an
# estimate, which only the input tokens of real drafts can confirm.
DRAFT_CHARS_PER_TOKEN = 2
# One high-detail image: a reference image, a rendered PDF page, or the page image the provider makes itself of an
# attached PDF (`auto` detail reads it at high). OpenAI's image guide (developers.openai.com/api/docs/guides/images-vision,
# read 21 Dec 2026) scales a high-detail image to at most 2,500 patches of 32 x 32 pixels and charges 1.2 tokens a patch,
# for every current model family it lists. A square image at the app's 1,600 pixel edge is exactly that. Catalogue
# pictures go at low detail and cost less.
DRAFT_IMAGE_TOKENS = 3_000
# The text the provider also reads out of each page of an attached PDF: about twice a closely printed A4 page.
DRAFT_PDF_PAGE_TEXT_CHARS = 8_000
# The instructions and quote context other than the catalogue (about 17,000 characters for a first analysis, the trade
# know-how pack included; that pack is at most trade_know_how.MAX_PACK_PROMPT_CHARS). A re-analysis also sends the quote's
# own lines, so what passes this is taken from the catalogue's room (PromptCatalog.require_fits).
DRAFT_PROMPT_TEXT_RESERVE_CHARS = 64_000
# The part of that text which is added after the prompt is built: the synthesis rules and the catalogue pictures' index.
DRAFT_ADDED_TEXT_CHARS = 12_000
# The rest of the largest request that carries the catalogue, whichever is larger: a single send (text, reference
# images, rendered PDF pages with their attached PDF pages and those pages' text, catalogue images) or a batched
# synthesis (text, every batch's observations, catalogue images).
DRAFT_INPUT_RESERVE_TOKENS = max(
    (DRAFT_PROMPT_TEXT_RESERVE_CHARS + MAX_RENDERED_PDF_PAGES * DRAFT_PDF_PAGE_TEXT_CHARS) // DRAFT_CHARS_PER_TOKEN
    + (MAX_REFERENCE_IMAGES + 2 * MAX_RENDERED_PDF_PAGES + MAX_PROMPT_CATALOG_VISUAL_IMAGES) * DRAFT_IMAGE_TOKENS,
    (DRAFT_PROMPT_TEXT_RESERVE_CHARS + MAX_DRAFT_BATCH_CALLS * MAX_DRAFT_BATCH_RESULT_CHARS) // DRAFT_CHARS_PER_TOKEN
    + MAX_PROMPT_CATALOG_VISUAL_IMAGES * DRAFT_IMAGE_TOKENS,
)


def draft_prompt_chars(text: str) -> int:
    """How many characters of the input size some JSON text uses. A character outside ASCII is sent as a 6-character
    escape (`\\u5c55`) whose digits can each be a token of their own, so an escape counts one token for each."""
    return len(text) + 6 * (DRAFT_CHARS_PER_TOKEN - 1) * text.count("\\u")
