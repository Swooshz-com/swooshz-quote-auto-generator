# Scoring AI quotes against a person's labels

`scripts/score_quote_engine.py` compares the quotes a draft engine produced with labels a person made, per
job and per engine. It runs offline: no database, no AI call. Labels, quotes and links can hold customer
content, so they stay in the private store or on the rehearsal copy, never in this repository. The report
holds ids, counts, digests, percentages, and AI cost and time only.

    python scripts/score_quote_engine.py --labels scope.json mapped.json confirmed.json \
      --results results.json --reference pricing-reference.json --links links.json --out score.json

## Making the labels in three stages

Each stage is its own file and is not changed once the next one starts. It names the file before it by sha256
digest (`previous_digest`), and the scorer refuses a file that does not fit the one before. Keep all three
files together.

1. **`scope`: what must be quoted.** An estimator who has not seen the AI's answer, the staff quote or the
   pricing reference gets the renders and the brief only. They list every object the quote should price, once
   each, however many views show it, with its size when the renders or the brief give one.
   `all_scope_listed` is `true` only when nothing is left unlisted.
2. **`mapped`: what the reference holds for it.** Each listed object, no more and no fewer, is looked up in
   the whole pricing reference (the saved copy the quotes were made from) and given a `mapping` and its `rows`.
3. **`confirmed`: reconciled with staff's final quote.** The list is compared with what staff quoted. Objects
   can be added, corrected or marked `excluded` (deliberately kept out of the quote), but none may be dropped.
   The owner then confirms each job (`owner_confirmed`). The report counts how many labels were added or changed.

The scorer takes the first file, the first two or all three, in order, and says which stage the labels reached.
A `confirmed` file alone is also accepted, for labels copied from staff's final quote. Those cannot show scope
that quote lacks, so what was left out then stays `partly_measured`.

Every file has `schema` (`sqag-quote-labels/v1`), `stage`, `previous_digest` (`null` in the first file) and
`jobs`. Each job has a `job_id` (`job-<number>`, or the app's own `quote-<24 hex digits>`; never a name) and
`labels`, plus `all_scope_listed` in `scope`, `reference_digest` (`pricing_reference_catalog_digest`) in the
other two, and `owner_confirmed` in `confirmed`. Each label has:

| Field | Stage | Meaning |
| --- | --- | --- |
| `label_id` | all | `label-<number>`, the same in every stage |
| `quantity`, `unit` | `scope`, `confirmed` | the size; left out when the renders and brief give none |
| `seen_as` | `scope`, `confirmed` | the person's own words, to find the object again; never reported |
| `mapping`, `rows` | `mapped`, `confirmed` | what the reference holds, as below |
| `excluded` | `confirmed` | `true` for an object staff deliberately keep out of the quote |

| `mapping` | `rows` | In the score |
| --- | --- | --- |
| `direct` | its one row | covered: that row is right, any other is wrong |
| `alternatives` | every row that is valid, two or more | covered: any of them is right |
| `derivation_only` | the rows a price could be worked out from | not covered: the quote should leave it unpriced, and a plain match to those rows is wrong |
| `no_row` | none | the quote should list it and leave it unpriced |
| `uncertain` | any found, or none | judges nothing, and is counted |

## Linking quote lines to labels

`results.json` (`sqag-quote-results/v1`) holds `results`: `job_id`, `engine` (`one_stage` or `two_stage`),
`reference_digest`, `outcome` (the quote outcome from `webapp/quote_outcome.py`, or `null` when the draft
failed), and when known `ai` (`cost_usd`, `seconds`) and `staff_final` (`outcome` of staff's final quote, and
`same_draft`: whether staff edited it from this very draft).

Once both files are final, a person says which label each quote line stands for. `links.json`
(`sqag-quote-links/v1`) holds the digest of the last label file and of the results and, per quote, every
`line_id` with its `label_id`, or `null` when nothing in the renders matches the line. `staff_lines` does the
same for staff's final quote when it came from another draft and its value is to be compared line by line.
A changed label or quote file makes the links invalid, so labels cannot be adjusted after seeing the answers.

Without links the scorer can only compare the matched rows as a set. Two swapped rows then look right, so
those figures read `partly_measured` and prove no target.

## What is reported

Each figure has a `status`, a `count` out of `of`, and a percentage rounded down. `not_measured` means
unknown and holds nulls, never zero. `partly_measured` covers only some jobs, some labels, or a score without
links. A failed draft (`failed`), or a job an engine has no result for (`missing`), is scored as a quote with
nothing in it: it counts against that engine and is shown by name.

| Figure | Counts |
| --- | --- |
| `covered_matched`, `missed` | covered labels that got, or did not get, a right row |
| `left_out_with_match` | covered labels with no line in the quote; part of `missed` |
| `unpriced_with_match` | covered labels whose line the quote left unpriced; part of `missed` |
| `wrong_matches` | matched lines with a row that is not right for their label, or for nothing in the renders (only when all scope is listed) |
| `unjudged_matches` | matched lines the labels cannot judge; while there are any, zero wrong matches is not shown |
| `left_out` | all labels with no line in the quote, covered or not |
| `abstained`, `derivation_unpriced` | `no_row` and `derivation_only` labels that the quote listed and left unpriced |
| `uncertain_labels` | labels the person could not settle |
| `duplicated_lines` | lines after the first for one label |
| `excluded_scope_matches` | right rows for excluded objects |
| `quantity_agrees`, `unit_agrees` | sizes equal to the label's; the same number in another unit is not equal |
| `staff_corrections` | what staff changed, only when their quote was edited from this draft; staff correcting nothing is not proof of no wrong matches |
| `value_difference` | the engine's priced lines against staff's final total, as a signed percentage; opposite errors cancel |
| `line_value_difference` | every line's absolute difference added up, as a percentage of the same total, so nothing cancels; lines pair by id in the same draft, else by label |
| `ai_cost`, `ai_time` | US dollars and seconds, when the results carry them |

`paired_runs` lists every job with each engine's draft state, cost and time, and the command prints the times.
Read those: with fewer than 20 jobs the nearest-rank p95 is simply the slowest one. `to_check` lists the wrong,
unjudged, unpriced and left-out cases by label id and the line's place in the outcome.
