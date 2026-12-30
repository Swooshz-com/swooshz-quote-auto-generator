# Scoring AI quotes against a person's labels

`scripts/score_quote_engine.py` compares the quotes a draft engine produced with labels a person made, per
job and per engine. It runs offline: no database, no AI call. Labels, quotes and links can hold customer
content, so they stay in the private store or on the rehearsal copy, never in this repository. The report
holds ids, counts, digests, percentages, and AI cost and time only.

Making the labels takes someone who knows booths, not code. [Step by step](#step-by-step) goes through it
with the made-up jobs in [examples/quote-engine-score](examples/quote-engine-score/).

## Step by step

You need Python 3.12 or later, a copy of this repository, and a text editor for the `.json` files (VS Code or
Notepad, not Word). Open a terminal in the repository folder and go to the example:

    cd docs/examples/quote-engine-score

Run the commands below there first, as they are. For real jobs, copy the example files to a folder in the
private store, change them step by step, and write the full path of this repository in place of `../../..`.

A command that says `These files can be used` found no mistake it can see. Otherwise it says which place in which
file to correct: `scope labels.jobs[0].labels[2]` is the third object of the first job, since it counts from 0. When
a comma, quote or bracket is wrong, it says the line and column instead, counted from 1 as editors do. So it does for a
field typed twice in the same `{ }`, such as a second `quantity` or `labels`: a file read that way would keep only the
last of the two.

A **digest** is a fingerprint of a file (`sha256:` and 64 characters). Any change to the file, even saving it
again in another editor, gives it another digest. So once a step is done, leave its file alone.

**1. Get the pricing reference the quotes will use.** Whoever prepares the rehearsal copy gives you
`pricing-reference.json`: the `payload_json` of that reference's row in `sqag_pricing_references`, saved
unchanged. To look rows up by eye, use Settings > Pricing Reference > Export Selected in the app: the workbook's
`id` column holds the row ids the labels need. This command shows the file's `reference_digest`, which
`mapped.json` and `confirmed.json` need:

    python ../../../scripts/score_quote_engine.py --reference pricing-reference.json

**2. List what must be quoted, in `scope.json`.** Look at the renders and the brief only: not the AI's answer,
the staff quote or the pricing reference. List every object the quote should price, once each, however many views show it.

- Describe it in `seen_as` in your own words, so you can find it again.
- Give a `quantity` and `unit` wherever the renders or the brief allow: 18 `sqm` of wall, 4 `nos` chairs, 1 `nos`
  for a single counter. Leave both out when nobody can tell, but first read
  [Objects nobody can size or settle](#objects-nobody-can-size-or-settle). Write a unit as you like: `sq. m`, `SQM` and
  `square metres` are all `sqm`; `each` and `pcs` are `nos`; `m`, `metre`, `m run` and `m length` are one length.
- Two like objects can be one label of 2 or two labels of 1: either is fine, and so is a quote with one row of 2
  or two rows. Use two labels when they might be told apart, such as a left and a right counter.
- Set `all_scope_listed` to `true` only when nothing is left unlisted.

Then check the file, which also shows its digest for `previous_digest` in the next one:

    python ../../../scripts/score_quote_engine.py --reference pricing-reference.json --labels scope.json

**3. Look each object up, in `mapped.json`.** Search the whole reference for every object of `scope.json`, no more
and no fewer, and give it a `mapping` and its `rows` ([table below](#the-label-files)). Use `uncertain` when you
cannot settle it: a guess makes the score wrong, while an undecided object only makes it partial. Then:

    python ../../../scripts/score_quote_engine.py --reference pricing-reference.json --labels scope.json mapped.json

**4. Compare with staff's final quote, in `confirmed.json`.** Add what was missed, correct what was wrong, and mark
what staff deliberately kept out of the quote `"excluded": true`. Nothing may be dropped. The owner then goes
through each job, and only their yes turns its `owner_confirmed` to `true`. Then:

    python ../../../scripts/score_quote_engine.py --reference pricing-reference.json --labels scope.json mapped.json confirmed.json

If it prints a line that starts `Still open`, `Nobody could size these` or `No object to be quoted has a row`, go
through [those places](#objects-nobody-can-size-or-settle) before step 5.

**5. Post the digest, then run the engines.** Post the `confirmed labels` digest the last command showed as a
comment on this repository's GitHub issue "Better price-reference matching in the AI analysis, with exhibition trade know-how (curved from straight)",
**before** any engine drafts these jobs. That comment is the proof that the labels were final first. Keep all
three files as they are. After the run, whoever ran it gives you `results.json`. Check it and note its digest:

    python ../../../scripts/score_quote_engine.py --reference pricing-reference.json --labels scope.json mapped.json confirmed.json --results results.json

**6. Link each quote line to its object, in `links.json`, and score.** Put in the digests of `confirmed.json`
and `results.json`, then every line of every quote by its `line_id`, with the object it stands for in `label_id`:

- one object: `"label-1"`;
- like objects that you cannot tell apart, or that the line is for together: a list, such as
  `["label-2", "label-3"]`, on every line for any of them. The scorer works out from the sizes which line holds
  which object ([how](#how-lines-are-shared-out)). When you can tell which object a line is for, name only that one;
- nothing in the renders: `null`.

Where the sizes do not settle it, the scorer refuses the file and names the line instead of choosing. You then settle it
in one of two ways. Name the one object the line is for, or say that it is for exactly the objects it names, all of them:
`{"line_id": "back-wall", "label_id": ["label-2", "label-3"], "only_these": true}`. Every other line that names one of
those objects then has to be settled the same way.

The scorer also refuses a line that is linked to one object but quotes exactly enough for a like one that has no line:
one row of 2 for two like counters belongs to both. If the line really is for the one object, only quoted too large,
say so: `{"line_id": "back-wall", "label_id": "label-1", "only_these": true}`.

Judge what the line is for, not whether its row or price is right: the scorer does that. Take the digest after
`--posted-digest` from the comment on the issue, not from your file:

    python ../../../scripts/score_quote_engine.py --reference pricing-reference.json --labels scope.json mapped.json confirmed.json --posted-digest sha256:b4f37632e584ced5fc8fac0c5ae1c8b50c200f302c5468a8582476b525448bfa --results results.json --links links.json --out score.json

For the example it prints, among other lines:

    one_stage: 2 jobs, 0 failed, 0 missing; covered lines matched 4 of 5; left out though a row exists 0 of 5; unpriced though a row exists 0 of 5; wrong matches 1 of 5; quantities right 5 of 7; units right 6 of 7; duplicated lines 0 of 7; invented lines left unpriced 1 of 7; labels not settled 0 of 8
    two_stage: 2 jobs, 0 failed, 0 missing; covered lines matched 5 of 5; left out though a row exists 0 of 5; unpriced though a row exists 0 of 5; wrong matches 0 of 4; quantities right 7 of 7; units right 7 of 7; duplicated lines 0 of 6; invented lines left unpriced 0 of 6; labels not settled 0 of 8

Here `one_stage` priced the low chairs as bar stools (the wrong match), quoted 10 sqm of a 12 sqm wall, left
out the curved counter, and listed a ceiling sign that is not in the renders. The two like counters are right in
both quotes: two rows in one, one row of 2 in the other.
`score.json` names each of these places under `to_check`. A report is never overwritten: delete the example's
`score.json` to run the command again.

## Objects nobody can size or settle

Checking or scoring prints what the labels leave open. Settle it while they can still change, before the digest is posted.

**No size.** Look in the brief, the floor plan and the other views, and in step 4 in staff's final quote. A thing that is
counted always has a size: how many there are, in `nos`. An object that nobody can size after that stays in the labels
without one (the owner's decision INT-SQAG-202612170001):

- it is left out of the quantity figures for both engines alike, whatever either of them quotes for it: out of
  `quantity_agrees` without a quantity, and out of `unit_agrees` without a unit. Both stay `measured`, and a job where
  nothing has a size adds nothing to them (`quotes` beside each figure says how many jobs it covers);
- it still counts in every figure that needs no size, such as `covered_matched` and `left_out`;
- it is named, in a line that starts `Nobody could size these` and under `unsized` in the report (`missing`: `quantity`,
  `unit` or `quantity_and_unit`).

That list is final once the digest is posted: it comes from the label file alone, and the digest covers the file.

**Undecided, or not everything listed.** A line that starts `Still open` names each `uncertain` object and each job
whose scope is not fully listed (`open_points` in the report: `undecided`, `scope_not_listed`). One of them keeps
`covered_matched` or the figures that rest on a full list `partly_measured`, for both engines and all the jobs. Such a
figure answers no gate, so the paid run could end without an answer. Go through the reference again with someone who
prices from it: when no row fits, the answer is `no_row`, not `uncertain`. If it stays open, do not post the digest
yet. Ask the owner how that object is to be read, and write down the answer with the digest. The scorer does not
choose.

**No row for anything in a job.** A line that starts `No object to be quoted has a row of its own` names the jobs where
every object is listed and settled, and none of them is `direct` or `alternatives`. Such a job adds nothing to
`covered_matched`, `missed`, `left_out_with_match` and `unpriced_with_match`, for either engine: they stay `measured`
over the other jobs, and `quotes` beside each says how many those are. The same holds for `abstained` without a `no_row`
object, and for `derivation_unpriced` without a `derivation_only` one. The job still counts in the figures about every
object, such as `left_out` and the sizes. With none in any job the figure is `not_measured`.

An object staff kept out (`"excluded": true`) needs no size and no settled row, unless one line could be for it and a like object to be
quoted: then give both a size.

## The label files

Each stage is its own file and is not changed once the next one starts. It names the file before it by digest
(`previous_digest`), and the scorer refuses a file that does not fit the one before.

| `stage` | Made from | Holds |
| --- | --- | --- |
| `scope` | the renders and the brief only | every object to be quoted, with its size |
| `mapped` | the whole pricing reference | what it holds for each of those objects |
| `confirmed` | staff's final quote, then the owner | the list as corrected, with what was kept out; the report counts labels added or changed |

The scorer takes the first file, the first two or all three, in order, and says which stage the labels reached.
A `confirmed` file alone is also accepted, for labels copied from staff's final quote. Those cannot show scope
that quote lacks, so the figures that rest on a full list of objects then stay `partly_measured`.

Every file has `schema` (`sqag-quote-labels/v1`), `stage`, `previous_digest` (`null` in the first file) and
`jobs`. Each job has a `job_id` (`job-<number>`, or the app's own `quote-<24 hex digits>`; never a name) and
`labels`, plus `all_scope_listed` in `scope`, `reference_digest` in the other two, and `owner_confirmed` in
`confirmed`. Each label has:

| Field | Stage | Meaning |
| --- | --- | --- |
| `label_id` | all | `label-<number>`, the same in every stage |
| `quantity`, `unit` | `scope`, `confirmed` | the size, 0.000001 or more; left out when nobody can tell: the object is then in no quantity or unit figure |
| `seen_as` | `scope`, `confirmed` | the person's own words, to find the object again; never reported |
| `mapping`, `rows` | `mapped`, `confirmed` | what the reference holds, as below |
| `excluded` | `confirmed` | `true` for an object staff deliberately keep out of the quote |

| `mapping` | `rows` | In the score |
| --- | --- | --- |
| `direct` | its one row | covered: that row is right, any other is wrong |
| `alternatives` | every row that is valid, two or more | covered: any of them is right |
| `derivation_only` | the rows a price could be worked out from | not covered: the quote should leave it unpriced, and a plain match to those rows is wrong |
| `no_row` | none | the quote should list it and leave it unpriced |
| `uncertain` | any found, or none | judges nothing, is counted, and keeps the figures it could change `partly_measured` |

**Labels final before the run.** The digests in the files only show that they fit together: all of them could
still be made again after someone saw the answers. What rules that out is the digest posted on the issue before
the run. With `--posted-digest` the scorer refuses labels that do not match it and the report says
`labels_frozen: matches_posted_digest`. Without it the report says `not_checked`, and such a score cannot decide
anything. Whoever reads the report checks that the digest and the comment's time are the ones on the issue.

## Results and links

`results.json` (`sqag-quote-results/v1`) holds `results`, one entry per job and engine:

- `job_id`, `engine` (`one_stage` or `two_stage`) and `reference_digest`;
- `outcome`: the quote outcome from `webapp/quote_outcome.py`, or `null` when the draft failed;
- `ai`, when known: `cost_usd` and `seconds` for the whole draft, every AI call, retry and local step included.
  Leave out a figure nobody measured: a finished draft with 0 is refused;
- `staff_final`, when there is one: the `outcome` of staff's final quote, and `same_draft`, whether staff edited
  it from this very draft.

`links.json` (`sqag-quote-links/v1`) holds `labels_digest`, `results_digest` and, per quote, every `line_id` with its
`label_id`, and `only_these` where a line is for exactly the objects it names, all of them. `staff_lines` names the
lines and labels of staff's final quote when it came from another draft and its value is to be compared line by line.
A changed label or quote file makes the links invalid.

Without links the scorer can only compare the matched rows as a set. Two swapped rows then look right, so
those figures read `partly_measured` and prove no target.

## What is reported

Each figure has a `status`, a `count` out of `of`, and a percentage rounded down.

- `measured`: every label the figure rests on is settled, and every job is in it that has something to count: for
  `quantity_agrees` and `unit_agrees` a size to compare, and for `covered_matched` and the other figures about one kind
  of label such a label ([which jobs are not in them](#objects-nobody-can-size-or-settle)).
- `partly_measured`: some labels are undecided or unlisted, some jobs are not in it, or there are no links. It
  proves no target.
- `not_measured`: unknown. It holds nulls, never zero.

A failed draft (`failed`), or a job an engine has no result for (`missing`), is scored as a quote with nothing in
it: every object of that job counts as left out, for its match and its size. An engine with no result at all is
still named, with `no_results` true and every job missing.

| Figure | Counts |
| --- | --- |
| `covered_matched`, `missed` | covered labels that got, or did not get, a right row |
| `left_out_with_match` | covered labels with no line in the quote; part of `missed` |
| `unpriced_with_match` | covered labels whose line the quote left unpriced; part of `missed` |
| `wrong_matches` | quote lines with a row that is not right for their label, or for nothing in the renders (only when all scope is listed) |
| `unjudged_matches` | quote lines with a row the labels cannot judge; while there are any, `wrong_matches` is partial |
| `left_out` | all labels with no line in the quote, covered or not |
| `abstained`, `derivation_unpriced` | `no_row` and `derivation_only` labels that the quote listed and left unpriced |
| `uncertain_labels` | labels the person could not settle |
| `duplicated_lines` | lines charged on top of everything their objects need |
| `invented_unpriced` | lines with no reference row for nothing in the renders, notes not counted; one with a row is in `wrong_matches` |
| `excluded_scope_matches` | right rows for excluded objects |
| `quantity_agrees`, `unit_agrees` | labels with a quantity, or with a unit, that were quoted at it ([how](#how-lines-are-shared-out)); one left out does not agree, and neither does the same number in another unit |
| `staff_corrections` | what staff changed, only when their quote was edited from this draft |
| `value_difference` | the engine's priced lines against staff's final total, as a signed percentage; opposite errors cancel |
| `line_value_difference` | every line's absolute difference added up, as a percentage of the same total, so nothing cancels; lines pair by id in the same draft, else by label |
| `ai_cost`, `ai_time` | an engine's own US dollars and seconds: means and p95 over the drafts it finished; `usd_total` includes failed ones |
| `paired_cost`, `paired_time` | the same for both engines, over only the jobs both of them drafted |
| `priced_from_reference` | per quote, lines priced from a reference row |

Figures about matches and lines count quote lines; the others count labels. So the bases of two engines differ for
`wrong_matches`, `duplicated_lines` and `invented_unpriced`, and are the same for the rest.

<a id="how-lines-are-shared-out"></a>**How lines are shared out.** A line linked to one object is for that object.
When lines are linked to a list of objects, the sizes say which line holds which object. All the lines of the list are
weighed together, and the order of the labels and lines never matters.

A line is for one object. Only sizes that fit exactly say otherwise:

- one line of exactly several objects' size together is for them all: one line of 36 for walls of 24 and 12, or a row
  of 2 for two counters;
- several lines that are all right for an object and add up to exactly its size are that object: 14 and 10 for a wall
  of 24;
- lines that are all right, and together hold exactly what all their objects need, are right in total: 20 and 16 for
  walls of 24 and 12.

Of all the ways that are left, the scorer takes the one with the most objects that get a line right for them, then the
most that get any line, then the fewest lines of a wrong size, then the fewest lines left over. An object staff want
in the quote goes before one they kept out, also before one of the same size. There is one exception: a single line of
exactly the size of one object kept out, and of no wanted one, is for that object. So walls of 60 and 8 with lines of
65 and 8 get a line each, whether or not the 8 has a price.

A right quote scores the same with a line per object, with some objects together in one line or with one object in
several lines, or else the scorer asks. What staff kept out makes no difference to that.

**When the scorer asks.** A guess could make the quote look better or worse than it is. So the scorer also reads the
lines in every other way, those that a person linked to one object included. A line is out of place in a reading when it
is left over, or when it has not the size of its object although it has the size of one, or could make one up with
others. (A size that fits nowhere is as wrong on one object as on another.) When another reading has no more lines out of
place and gives another figure, only a person knows which is true: the scorer refuses the lines of that list that name
several objects. For example:

- one line of 36 for walls of 36, 24 and 12 is the first, or the other two together, and lines of 24 and 12 could be the
  36 in two lines;
- 16 that you linked to a wall of 24, beside 8 linked to that wall and another of 8: the 24 in two lines, or the 24 read
  as 16 and the 8;
- one line of 26 for walls of 24 and 12 could be the 24 read too large, or both read short; 14 and 10 for two walls of
  24 could be one wall in two lines, or two walls read short;
- 16 and 8 for a wall of 24 and a like one kept out could be either;
- 36 and 5 for walls of 24 and 12: both walls and a line too many, or a wrong size for each;
- 8, 20 and 8 for walls of 24, 12 and 30: three walls of a wrong size, or exactly the 24 and the 12 in three lines, with
  the 30 left out;
- 30 and 15 for a wall of 30 and one of 60 kept out, where the row of the 15 is right for the 30, or may be because the
  30 is `uncertain`, and not for the 60: the 30 charged twice, or the 60 quoted with a wrong row;
- objects with different rows that nobody sized could have their rows the wrong way round.

A line left over that has the size of an object it names, in that object's unit, is on top of that object: 12, 12, 10 and
10 for walls of 12 and 10 charge both walls twice. Any other line left over could be on top of every object it names, so
the scorer asks unless the same number of sizes, and of units, is right whichever it is, and unless it is the same whether
the list then holds a row on an `uncertain` object, which nobody can judge: with 13 instead of the second 10, one wall is
charged three times or both twice. Where it is the same, the line goes on the first of those objects in an order
of the scorer's own, never the order you listed them in. Which one can move `duplicated_lines`, `unpriced_with_match`,
`excluded_scope_matches`, `abstained`, `derivation_unpriced` and `unjudged_matches`, and which object, and which of its
lines, a `to_check` entry such as `wrong_size` names. It never changes a gate figure that is `measured`, or whether one is.
Where one of those objects is `uncertain` and `wrong_matches` is not `measured`, it can decide whether that is partly measured
or not measured, and how many rows it is out of; neither answers a gate. For a wall of 10 and one nobody sized, quoted 10
with its right row and 13 and 12 with wrong ones, the line too many is a duplicate on the wall of 10 and only a
`possible_duplicate` on the other. Name its object to settle it. A 12 lot has no wall's size, so beside 10 sqm and 13 lot for walls of 12 and
10 sqm it is asked about too. It also asks where a line beside it that names other objects too could take its place. And it refuses a list
that holds too many different sizes to try them all. About twelve that all differ and fit take a few seconds; round
numbers that also add up to each other reach the limit sooner.

Where each line names one object, the scorer takes your word for it, apart from a line that quotes enough for a like
object too (step 6). Naming one object per line, with `only_these` where a line is for several, always works.
The scorer picks without asking in eight places only:

- a like object staff want goes before one they kept out;
- of two lines of an object's size, the one with a right row goes first;
- a line left over that has an object's size, in its unit, is on top of that object, even when it could be another one read wrong;
- a line of an object's size goes on an object of that size before a line that fits nothing: 5, 5 and 6 for two walls of 5
  are both walls with the 6 on top of one, not one wall charged twice and the other quoted as 6;
- a line that fits nothing goes on an object staff kept out that has no line, not on top of one they want, unless its row is
  right for one they want, or may be because that one is `uncertain`, and not for that object (then the scorer asks). 30
  and 15 for a wall of 30 and a like one of 60 kept out are the 30 right and the 60 quoted as 15, not the 30 charged twice.
  Such a line changes no figure of the wall staff want; with a right row it counts in `excluded_scope_matches`, so where that
  is above 0, look at those lines in the quote;
- lines that fit nothing but together are exactly some of their objects, not all, and no fewer objects than lines, keep a
  wrong size each: 20, 16 and 9 for walls of 24, 12 and 30 are three wrong sizes, although the 20 and the 16 are the 24 and
  the 12 in total. Read as that total, the quote would leave no more objects out, and sizes that add up by chance are
  common in a long list;
- a line left over that could be on top of several objects, where no size or unit depends on which, goes on the first of
  them in the scorer's own order: `duplicated_lines`, `unpriced_with_match`, `excluded_scope_matches`, `abstained`,
  `derivation_unpriced` and `unjudged_matches` can depend on that, and so can which object, and which of its lines, a
  `to_check` entry names; a gate figure that is `measured` does not, nor whether one is. With an `uncertain` object it can
  decide whether a `wrong_matches` that is not `measured` is partly measured or not measured, and how many rows it is out of;
- without links the rows are compared as a set, which never counts for a gate.

**Sizes.** A size is right when the lines that are right for the object hold exactly it; when none is right, when all
its lines do. Lines without a price or with a wrong row do not add up: 14 with a price and 10 without are no wall of
24. An object in one line with others (`only_these`) is right only when the line holds exactly what they all need.
Beside an object without a size nobody can check that, so the size then reads as wrong. A size below 0.000001 is refused,
in the labels and in the results.

Nothing that makes a quote worse gives it a better `covered_matched` or `left_out`: not a price left out, a wrong row, a
size that fits nothing, a line dropped or one too many. The same holds for `quantity_agrees` and `unit_agrees`, except
where an object has two lines and one of them loses its price or its right row, or goes. The other line's size is then the
only one left, and it can be the right one:

- the object was charged twice (`duplicated_lines` counted it), and the customer now pays once. When the line that goes
  was the only one with a right row, `covered_matched` falls at the same time;
- a person said one of the two is for several objects (`only_these`) and the other is for one of those;
- the two together were an object staff kept out, and the other has the size of one they want: of 30, 30 and 15 for a wall
  of 30 and one of 60 kept out, a 30.

An object with a size but no unit is no exception: where a line that gets worse could move off it, to one that has a unit,
the scorer asks.

A line added for an object that had none is not one too many. The object is no longer left out, and a right unit counts
in `unit_agrees`. A line with the right row, for an object no line had it for, raises `covered_matched`. Both hold even when
the line's size is wrong; `quantity_agrees` does not get better by that.

**Duplicates.** When the lines already cover every object, a further line is a duplicate: of 24, 12 and 40 for walls
of 24 and 12, the 40. With a right row it also makes the size of an object wrong, because the customer would pay for
both. With a wrong row it is a wrong match, and without a row it charges nothing: neither changes the size the right
line has. Where a label has no size, or the lines are in another unit, nobody can tell a split row from a double
charge: `to_check` then says `possible_duplicate`. It keeps `duplicated_lines` partial only where the object has a
size.

**Staff corrections.** `row_replaced`, `row_added` and `row_removed` are about the reference row.
`priced_by_hand`, `marked_included` and `left_to_price_later` are what staff did with a line that has no row.
`quantity_changed`, `unit_changed`, `line_removed` and `line_added` are the rest. `lines_corrected` counts
each line once, out of `quote_lines`. Lines the app never sends to Output and that hold no row, price or size are
notes or bare suggestions: they are counted as `note_lines`, not as corrections. Staff correcting nothing is not
proof of no wrong matches.

`to_check` lists, by label id and the line's place in the outcome: `wrong_match`, `unjudged_match`,
`unpriced_with_match`, `left_out`, `duplicated_line`, `possible_duplicate`, `invented_line` and `wrong_size`. `paired_runs`
lists every job with each engine's draft state, cost and time, and the command prints them. Read those: with
fewer than 20 jobs the nearest-rank p95 is simply the slowest one.

## Which figure answers which gate

The owner's decisions (INT-SQAG-202612130011 and INT-SQAG-202612130012) read these figures. A figure
answers a gate only when its status is `measured`, `labels_frozen` is `matches_posted_digest`, every job is
confirmed by the owner, and both engines ran the same jobs.

| Gate | Figure |
| --- | --- |
| At least 95% of covered lines matched, and `two_stage` at least as good as `one_stage` | `covered_matched` |
| Zero wrong matches | `wrong_matches` is 0 |
| No quantity or unit regressions | `quantity_agrees` and `unit_agrees` of `two_stage` against `one_stage`, then `wrong_size` in `to_check`: an equal total can hide one job better and one worse |
| Cost per job at or below `one_stage` | `paired_cost` |
| p95 draft time at most 1.25 times `one_stage` | `paired_time` |

`paired_cost` and `paired_time` leave out a job that either engine failed. Such a job already counts against that
engine in the first three rows, and `paired_runs` names it.
