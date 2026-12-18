"""How much of a draft model's input the rest of a draft request may use (#446).

Owner (14 Dec 2026, INT-SQAG-202612140001): the pricing reference size stop follows the draft route's own input
size in tokens (OPENROUTER_DRAFT_INPUT_TOKENS, OPENROUTER_DRAFT_HIGH_QUALITY_INPUT_TOKENS): the catalogue may use
(input size - DRAFT_INPUT_RESERVE_TOKENS) * DRAFT_CHARS_PER_TOKEN characters. Each estimate errs towards stopping
early rather than overflowing the model. Kept apart from the server so `scripts/check_release_settings.py` checks a
recorded input size against the same reserve without loading the app.
"""

from __future__ import annotations


# The most one draft request may carry.
MAX_REFERENCE_IMAGES = 8
MAX_RENDERED_PDF_PAGES = 12
MAX_PROMPT_CATALOG_VISUAL_IMAGES = 8
MAX_DRAFT_BATCH_CALLS = 18
MAX_DRAFT_BATCH_RESULT_CHARS = 16_000

# Prompt text counts 2 characters a token; tokenisers average about 3 to 4 on this JSON and English text, so this
# over-counts.
DRAFT_CHARS_PER_TOKEN = 2
# One high-detail image, rendered PDF page or attached PDF page.
DRAFT_IMAGE_TOKENS = 2_000
# The instructions and quote context other than the catalogue (about 14,000 characters for the synthetic test quote,
# plus the trade know-how pack: at most trade_know_how.MAX_PACK_PROMPT_CHARS, about 3,300 for the exhibition pack).
DRAFT_PROMPT_TEXT_RESERVE_CHARS = 64_000
# The rest of the largest request that carries the catalogue, whichever is larger: a single send (text, reference
# images, rendered PDF pages with their attached PDF pages, catalogue images) or a batched synthesis (text, every
# batch's observations, catalogue images).
DRAFT_INPUT_RESERVE_TOKENS = max(
    DRAFT_PROMPT_TEXT_RESERVE_CHARS // DRAFT_CHARS_PER_TOKEN
    + (MAX_REFERENCE_IMAGES + 2 * MAX_RENDERED_PDF_PAGES + MAX_PROMPT_CATALOG_VISUAL_IMAGES) * DRAFT_IMAGE_TOKENS,
    (DRAFT_PROMPT_TEXT_RESERVE_CHARS + MAX_DRAFT_BATCH_CALLS * MAX_DRAFT_BATCH_RESULT_CHARS) // DRAFT_CHARS_PER_TOKEN
    + MAX_PROMPT_CATALOG_VISUAL_IMAGES * DRAFT_IMAGE_TOKENS,
)
