# Error codes and where staff see a failure

Every failure a person can see says three things: a plain message, the code of its kind, and, where the server or the
page logged it, the reference of that one occurrence.

> Failed. Please try again. Contact support if this keeps happening. Reference: ERR-1234ABCD. Code: ANALYSIS_FAILED.

- **Code:** the same kind of failure always shows the same code. `webapp/error_codes.py` is the one list. The Quotation
  API ([Stable errors](quotation-api-v1.md#stable-errors)) uses its first 20 codes with the HTTP statuses fixed there; the
  staff page uses the same codes and five of its own.
- **Reference:** `ERR-` and eight characters, different every time. It finds the log entry.
- **Never shown:** secrets, file paths, AI provider text, exception names or customer data. A code that is not on the list
  is never shown either; the page falls back to the code of the step that failed.

## The codes

| Code | HTTP status | Used by | Meaning |
| --- | --- | --- | --- |
| INVALID_REQUEST | 400 | API and staff page | The request was not accepted as it was sent. |
| AUTH_REQUIRED | 401 | API and staff page | Nobody is signed in, or the sign-in was not accepted or has ended. |
| SCOPE_DENIED | 403 | API and staff page | The signed-in person or caller may not do this. |
| CSRF_INVALID | 403 | API and staff page | The request could not be tied to this signed-in page. |
| NOT_FOUND | 404 | API and staff page | The item does not exist, or is not visible to this person or caller. |
| BASIS_STALE | 409 | API and staff page | The quote changed since this page or caller read it. |
| IDEMPOTENCY_CONFLICT | 409 | API and staff page | The same request was already accepted. |
| RESULT_NOT_READY | 409 | API and staff page | The work is done or running, but its result cannot be read yet. |
| STATE_CONFLICT | 409 | API and staff page | The item is in a state that does not allow this now. |
| RESULT_EXPIRED | 410 | API and staff page | The result was kept for its agreed time and is gone. |
| UPLOAD_LIMIT_EXCEEDED | 413 | API and staff page | A file, or all files together, is over a size, count or page limit. |
| UNSUPPORTED_MEDIA | 415 | API and staff page | The file is of a type that is not accepted here. |
| DESIGN_REQUIRED | 422 | API and staff page | There is no booth design to quote from. |
| NEEDS_INPUT | 422 | API and staff page | A detail or decision from a person is missing or not usable. |
| PRICING_REFERENCE_UNAVAILABLE | 422 | API and staff page | The quote's pricing reference is missing, changed or needs review. |
| RATE_LIMITED | 429 | API and staff page | Too many requests in a short time. |
| QUOTA_EXCEEDED | 429 | API and staff page | The agreed amount of use is spent. |
| ANALYSIS_FAILED | 502 | API and staff page | The AI did not give a usable answer. |
| CAPACITY_UNAVAILABLE | 503 | API and staff page | Storage or another part of the service is not available now. |
| RECOVERY_REQUIRED | 503 | API and staff page | Saved work must be recovered by support before this can go on. |
| CONNECTION_LOST | none | Staff page | The browser got no answer: offline, or the connection dropped. |
| FILE_UNREADABLE | 422 | Staff page | The chosen file could not be read. |
| PROFILE_UNAVAILABLE | 404 | Staff page | The quote's company profile was deleted or is not available. |
| EXPORT_FAILED | 500 | Staff page | The Excel or PDF could not be made. |
| INTERNAL_ERROR | 500 | Staff page | An unexpected failure in the app; the reference finds it in the log. |

The HTTP status of a staff-page code is what its cause usually answers with; staff routes keep the statuses they had.

## Own words or general

A failure staff can fix says what is wrong and what to do. A failure they cannot fix keeps the general words ("Failed.
Please try again. Contact support if this keeps happening.") with its reference and code. Every code is in one of the two:

| Code | Staff read | What to do, or why the words are general |
| --- | --- | --- |
| INVALID_REQUEST | General | The page sent something the server does not accept. The server's own sentence shows where there is one; a refused Settings change with a known reason has its own words. |
| AUTH_REQUIRED | Own words | Sign in, then try again. |
| SCOPE_DENIED | Own words | Ask an admin. |
| CSRF_INVALID | Own words | Refresh the page. |
| NOT_FOUND | Own words | Refresh the page to see the current list. For a run that is gone, or its quote: open the quote again and start it again. For a quote deleted while its file was made: save the work on the page as a new quote. |
| BASIS_STALE | Own words | Reopen the quote, or save the work as a new quote. |
| IDEMPOTENCY_CONFLICT | Own words | An Excel or PDF: open the quote again to see its result. An analysis: start it again, as a new AI run that is charged. A Re message only looks for the reply it asked for, so it keeps general words. |
| RESULT_NOT_READY | General | Usually passes by itself. Messages about a save, delete or analysis that could not be read say what to press. |
| STATE_CONFLICT | General | The page cannot tell which state. A changed or taken pricing reference or company profile has its own words, by its reason. |
| RESULT_EXPIRED | General | Only the API sends it. |
| UPLOAD_LIMIT_EXCEEDED | Own words | The limit that was met, else use a smaller file or fewer files. |
| UNSUPPORTED_MEDIA | Own words | The file types that are accepted. |
| DESIGN_REQUIRED | Own words | Add booth renders. |
| NEEDS_INPUT | Own words | The field, row or decision that is missing or not usable. An Excel row that does not fit is named by its number and words, with its quantity when that is too long. A quote too long to save: split it into two quotes. |
| PRICING_REFERENCE_UNAVAILABLE | Own words | The steps for a changed or deleted pricing reference. A review for any other reason, or no known reason, keeps general words. |
| RATE_LIMITED | Own words | Wait a minute, then try again. |
| QUOTA_EXCEEDED | General | Only the API sends it. |
| ANALYSIS_FAILED | General | The AI's answer; trying again is all staff can do. |
| CAPACITY_UNAVAILABLE | General | Storage or a service on our side. |
| RECOVERY_REQUIRED | General | Support must recover the work. |
| CONNECTION_LOST | Own words | Check the internet connection, then try again. |
| FILE_UNREADABLE | Own words | The file, and the format to save it in. |
| PROFILE_UNAVAILABLE | Own words | Choose another company profile, or save a new one. |
| EXPORT_FAILED | General | The Excel or PDF maker. |
| INTERNAL_ERROR | General | Unexpected; the reference finds it in the log. |

The page picks the words in `genericFailureMessage` (`app.js`), in this order: the server's sentence on a size limit, the
reason in the answer (`FAILURE_REASON_MESSAGES`), the code (`FAILURE_CODE_MESSAGES`), else the general words. A place with
words of its own says those. For a changed or missing pricing reference `quoteCommercialReviewText` gives the steps; the
server's sentence for it never says why. A row the Excel cannot hold is refused by the Excel maker
(`scripts/quote_line_refusal.py`), and `refused_quote_line_message` in `server.py` names the row. A full sign-in table is
logged as `login_capacity`; staff read the same words as for any fault on our side.

## Where the code comes from

1. **Server:** every staff answer leaves through `send_json`, which adds `error_code` to any answer that says something
   failed, from its typed cause first (`REASON_CODES`), then the job it ran, then the HTTP status. The API's own errors
   keep their `error` object unchanged.
2. **Page:** `errorCodeFrom` reads it; `withErrorCode` writes it after the message. `renderMessages` and the
   "Quote not saved" dialog add it themselves, so a message cannot reach them without one.
3. **Tests:** `tests/test_error_codes.py` fails when the page's list or this page differs from the Python list, when a
   failing server answer has no code, when an event logged with a reference is not one the log keeps, and when the page
   gains a failure text that neither carries a code nor is listed under [Texts without a code](#texts-without-a-code).
   `tests/test_fixable_failures.py` fails when a code is missing from [Own words or general](#own-words-or-general), and
   when the page has no words of its own for a code marked Own words there.

## Why a reference price was not used

At Confirm the server can refuse the reference price of one row. The rest of the quote goes on, and Output says why
beside the row, without an error code. `selections` in the answer has the reason; the page has its words in
`pricingSelectionReviewMessage`.

| Reason | When |
| --- | --- |
| `unit_review_required` | The size is in another unit than the reference. |
| `unit_missing` | Nobody gave the size a unit: neither the AI's line nor its price row. Staff enter the price. |
| `contradiction` | The reference does not match the row's details. |
| `not_in_catalogue` | The reference is not in the list, or has no price there. |
| `reference_changed` | The pricing reference changed. |
| `ineligible` | Any other row that needs pricing review. |

A page takes only the reasons it knows and holds the quote at any other. So `selections` gives `ineligible` for
`unit_missing`, and `selection_reasons` beside it has `unit_missing` by row id. A page opened before an update then says
"This item needs pricing review." A new reason goes the same way.

A line ticked back in is refused as a whole Confirm instead, on Quote Basis (NEEDS_INPUT), with the same reasons. For
`contradiction`, `clashing_words` beside `selections` has by row id the item and the words of the line that do not fit it,
and the message names them. The words come from asking the check that refused the line again, one word at a time
(`words_that_contradict_item` in `webapp/quote_engine.py`), never from a list. They are the customer's text: they are in
the answer and on the page only, never in a log. A line none can be named for is left out, and the message is the one
without words, as it is for the other reasons. A word that only joins others, or is the item's own in another form, is never
named. One limit on the time covers all lines of a Confirm; a line not done by then has no words either.

## Inventory of visible failures

"Before" is what main showed at 962fa15: **coded** (code plus message), **message only**, **unmapped** (nothing, or raw
technical text) or **log only**. Every row now shows a code and a message.

| Where | Failure | Before | Codes now |
| --- | --- | --- | --- |
| Sign-in page | Wrong email or password (never says which), form open too long or cut short, too many tries, a fault on our side, sent from another page, opened outside the workspace | Message only | AUTH_REQUIRED, RATE_LIMITED, CAPACITY_UNAVAILABLE, CSRF_INVALID |
| Any page | Session ended while work is unsaved | Message only | AUTH_REQUIRED |
| Logout | Logout refused or offline | Unmapped (nothing shown) | By answer, CONNECTION_LOST |
| Logout | The last save before signing out failed, was refused or had no answer in time | Unmapped (nothing shown) | By answer, BASIS_STALE, CONNECTION_LOST |
| Any page | The server gave no answer, or its answer stopped part way | Message only (a cut answer showed INTERNAL_ERROR on most calls) | CONNECTION_LOST, on every call |
| Any page | The server refused for permission, rate or an unexpected error | Message only | SCOPE_DENIED, CSRF_INVALID, RATE_LIMITED, INTERNAL_ERROR |
| Upload | Wrong file type, too many, too large, too many pages | Message only, small text in the step | UNSUPPORTED_MEDIA, UPLOAD_LIMIT_EXCEEDED |
| Upload | Some of the chosen files were left out | Message only, small text in the step | UNSUPPORTED_MEDIA, UPLOAD_LIMIT_EXCEEDED |
| Upload | A file could not be checked | Message only, small text in the step | FILE_UNREADABLE |
| Start Analysis | No booth renders, or files with no booth in them; also a picture asked for by name that is not saved on the quote (`stored_files_missing`) | Message only | DESIGN_REQUIRED |
| Start Analysis, any save of a large quote | A picture or PDF could not be read; the message names it and asks for another format, or for a PDF without a password | Message only (a PDF got the general words) | FILE_UNREADABLE |
| Quote Basis | Confirm when no analysis has given the quote a basis | Message only (asked for decisions on rows that are not there) | NEEDS_INPUT |
| Upload | Start Analysis or Next pressed with something missing: a pricing reference, a currency or an exchange rate | Message only | NEEDS_INPUT |
| Start Analysis, Excel, PDF, any save | A file of another type; one named as a PDF or picture that is none (it is named, as damaged); a second 3D file, one over 128 MiB, or one with which the files are too many or too large together; one that is not saved with the quote; one that could not be read | Unmapped (the file was left out without a word) | UNSUPPORTED_MEDIA, UPLOAD_LIMIT_EXCEEDED, DESIGN_REQUIRED, FILE_UNREADABLE |
| Start Analysis | The analysis could not read the quote's 3D file, so it ended before the AI was asked: the file is damaged, too large, too complex or shows nothing (FILE_UNREADABLE, UPLOAD_LIMIT_EXCEEDED); the 3D converter is busy or failed (CAPACITY_UNAVAILABLE) or is not set up (UNSUPPORTED_MEDIA); a design package has no pictures and there is none beside it, or the quote no longer holds the file (DESIGN_REQUIRED). For a `.glb` on its own the message also says that a picture or PDF of the booth is enough | Unmapped (such an analysis was refused) | FILE_UNREADABLE, UPLOAD_LIMIT_EXCEEDED, CAPACITY_UNAVAILABLE, UNSUPPORTED_MEDIA, DESIGN_REQUIRED, with a reference |
| Start Analysis | AI failed, unusable answer, reading limit, or its activity record would be refused | Message only | ANALYSIS_FAILED, UPLOAD_LIMIT_EXCEEDED, CAPACITY_UNAVAILABLE |
| Start Analysis | The analysis's status could not be read, so it is kept and may still be running | Message only | CONNECTION_LOST with no answer, else by answer or RESULT_NOT_READY |
| Quote Basis | Confirm refused, by the page or the server: lines to decide, a question without an answer, a quantity missing, no lines, a price choice that could not be saved, changed price, refused old price, typed prices in another currency | Message only | NEEDS_INPUT, BASIS_STALE |
| Quote Basis | Confirm pressed after a quote's first analysis failed (a quote with lines keeps them, and Confirm works on them) | Message only (that its placeholder line needed a decision) | ANALYSIS_FAILED with the failure's reference, on every press and in Next's tooltip |
| Upload, Customer, Quote Company | Next pressed while blocked | Unmapped (said only on Quote Basis, which is hidden there; Customer's Next was switched off) | DESIGN_REQUIRED, NEEDS_INPUT, PRICING_REFERENCE_UNAVAILABLE, on every press |
| View-only quote | Next pressed where the next step has nothing yet (no Quote Basis or no Output) | Unmapped (only the tooltip said why) | STATE_CONFLICT, on every press |
| Quote Basis | Confirm pressed again while blocked | Unmapped ("AI analysis blocked. This step is not ready yet.") | The first press's reason and code |
| Output | Download Excel or View PDF pressed while off | Unmapped (only rows to price were said) | NEEDS_INPUT, PRICING_REFERENCE_UNAVAILABLE, SCOPE_DENIED |
| Quote Basis, any step after it | The quote is too long to save: after an analysis, at the change that made it too long, at a step tab, at Confirm, on Duplicate and after a refresh; and, when the browser has no room for it either, that a refresh loses it | Unmapped (the page stopped without a word) | NEEDS_INPUT |
| Any step | Pricing review needed: the message says whether the pricing reference changed or is gone, and the steps to go on | Message only | PRICING_REFERENCE_UNAVAILABLE |
| Revise basis line | AI failed, refused message, or its activity record would be refused. An answer Re cannot use is no error: Re says what is wrong in the chat, with a reference | Message only | ANALYSIS_FAILED, NEEDS_INPUT, CAPACITY_UNAVAILABLE |
| Revise basis line | The reply's status could not be read, so the message is kept and may still be running: in the chat, or in the popup when the chat is closed | Message only (said as an unusable reply, and the message was dropped) | CONNECTION_LOST with no answer, else by answer or RESULT_NOT_READY |
| Revise basis line | The quote is too long to save, so Re does not ask the AI: the change could not be kept | Unmapped (no answer, or "thinking" without end) | NEEDS_INPUT |
| Quote Basis | Start Analysis or Re-Analyse on a quote too long to save: refused before the AI is asked, in the "Quote not saved" dialog; its Continue on this page lets staff shorten the quote | Message only (said as a failed analysis) | NEEDS_INPUT |
| Quote Basis, Output | A request that may have saved the quote (Confirm, Reset Draft and Use reference price on Output) got no answer or the server failed: the step says so, the quote stays open for changes, and the next save goes on from it | Message only (said that another tab had changed the quote) | CONNECTION_LOST, INTERNAL_ERROR |
| Quote Basis, Output | The same request went through, but the page cannot read the answer: the "Quote not saved" dialog says that it cannot tell, with its two ways out | Message only (said that another tab had changed the quote) | INTERNAL_ERROR |
| Quote Basis, Output | The same request was refused and saved nothing (signed out, not found, not valid, too many requests, too long): the step gives that reason and the quote stays open for changes | Message only (said that another tab had changed the quote) | AUTH_REQUIRED, NOT_FOUND, INVALID_REQUEST, RATE_LIMITED, NEEDS_INPUT |
| Quote Basis | Confirm when staff deleted every row in Output and touched no line since: nothing is sent, and the page says how to bring a row back | Unmapped (every deleted row came back) | NEEDS_INPUT |
| Revise basis line | Re pressed on another line while a message's reply is not read yet | Unmapped (the first message was dropped without a word) | RESULT_NOT_READY |
| Output | Use reference price refused | Message only | NEEDS_INPUT, BASIS_STALE, PRICING_REFERENCE_UNAVAILABLE |
| Output | Excel or PDF refused: a picture asked for by name is not saved on the quote (`stored_files_missing`) | Unmapped (the file was made, and an empty picture noted) | DESIGN_REQUIRED |
| Output | Enter, Download Excel, View PDF, Back or Back to Dashboard while a price that cannot be taken is open | Unmapped (only the box said why, on hover) | NEEDS_INPUT |
| Output | Excel or PDF not saved: the quote was deleted while its file was made (`quote_gone`) | Unmapped (it named a newer Excel) | NOT_FOUND |
| Output | Excel or PDF refused: company profile deleted | Message only | PROFILE_UNAVAILABLE |
| Output | Excel or PDF refused: details, pricing reference, newer run, changed quote | Message only | NEEDS_INPUT, PRICING_REFERENCE_UNAVAILABLE, STATE_CONFLICT, BASIS_STALE |
| Output | Excel or PDF refused: a quantity too long for its column, or a row too tall for a page; the message names the row | Message only (the general words) | NEEDS_INPUT |
| Output | Excel or PDF failed; PDF could not be made; a run that ended without its file | Message only; a PDF failure could carry exception text | EXPORT_FAILED |
| Output | Made, but the session view could not refresh | Message only | RESULT_NOT_READY |
| Output, Dashboard | A saved Excel or PDF cannot be downloaded: its link is refused, or its file is gone (a newer file, a changed pricing reference, a deleted quote) | Unmapped (an Excel link said nothing; the PDF tab showed the raw answer) | NOT_FOUND, SCOPE_DENIED, CAPACITY_UNAVAILABLE, CONNECTION_LOST, in the popup; a View PDF tab reads the same words |
| Any step | Quote could not be saved (Next, Dashboard, Download), offline included | Message only | By cause: CONNECTION_LOST, BASIS_STALE, NEEDS_INPUT, UPLOAD_LIMIT_EXCEEDED and the rest of the list |
| Any step | Duplicate Quote made the copy, but its last save, the one with its prices, failed: the copy opens from the page with all of its work, and the "Quote not saved" dialog says what the saved copy may lack | Message only (said on the Dashboard, without a way to the copy) | By cause: CONNECTION_LOST, RATE_LIMITED and the rest of the list |
| Any step | A save went through without the files or logo staff changed, because the quote's saved files could not be read | Unmapped (nothing was said until Dashboard or Logout, and then only that the quote could not be saved) | By cause: CONNECTION_LOST, INTERNAL_ERROR and the rest of the list |
| Upload, Customer, Quote Company | Next not saved over a slow, lost connection while an autosave waits | Unmapped ("Preparing Output" closed and nothing was said) | CONNECTION_LOST |
| Any step | Save as a new quote made, without the files that its deleted quote no longer has | Unmapped (nothing was said) | NOT_FOUND |
| Any step | Quote changed elsewhere ("Quote not saved"), or its Save as a new quote not done | Message only | BASIS_STALE, STATE_CONFLICT; PRICING_REFERENCE_UNAVAILABLE when the pricing references could not be read |
| Any step | A quote opened again after a refresh was deleted, or this person can no longer open it, and the tab holds changes: the "Quote not saved" dialog, with Save as a new quote, and Back to Dashboard asks before it leaves. Without changes the Dashboard opens | Unmapped (nothing was said until the next save, and then a wrong reason) | NOT_FOUND |
| Any step | Something typed in Output or as a quantity was not a usable amount when the page was refreshed, closed or left: said once when the page or the quote is opened again, with what was typed | Unmapped (it was gone without a word) | NEEDS_INPUT |
| Dashboard | List or quote could not be opened, copied or read | Message only | By answer, STATE_CONFLICT, INTERNAL_ERROR; PRICING_REFERENCE_UNAVAILABLE for a copy when its pricing reference changed currency, is gone or could not be read; the message says which |
| Dashboard | Delete not done or not confirmed | Message only | By answer, NOT_FOUND, CONNECTION_LOST |
| Any step | Back to Dashboard deletes an unfinished quote: refused, or its answer could not be read | Message only (an unread answer was called "not deleted") | By answer, NOT_FOUND; unread: CONNECTION_LOST or RESULT_NOT_READY |
| Company profile | Save, delete or export failed | Message only | By answer, PROFILE_UNAVAILABLE, NOT_FOUND |
| Company profile, Pricing Reference | A save or delete may have been done: its answer, and then the list, could not be read | Message only (said as failed) | By answer, CONNECTION_LOST |
| Company profile | A chosen file is not a profile | Unmapped (the browser's own parse error) | FILE_UNREADABLE |
| Company profile | Logo of the wrong type or size, or not checked | Message only, small text in the menu | UNSUPPORTED_MEDIA, UPLOAD_LIMIT_EXCEEDED, FILE_UNREADABLE |
| Pricing Reference | Import failed: wrong type, too large, no rows, missing columns, AI failed | Message only, in the preview; missing columns by their internal names | UNSUPPORTED_MEDIA, UPLOAD_LIMIT_EXCEEDED, NEEDS_INPUT, ANALYSIS_FAILED, CAPACITY_UNAVAILABLE |
| Pricing Reference | Import failed: the file could not be read, or a CSV is not saved as UTF-8 | Unmapped (the file reader's own words) | FILE_UNREADABLE |
| Pricing Reference | Import failed: more than 64 columns, or more than 2,000 different texts | Message only | UPLOAD_LIMIT_EXCEEDED |
| Pricing Reference | Load, save, delete or template tag failed | Message only | By answer, PRICING_REFERENCE_UNAVAILABLE, RESULT_NOT_READY, STATE_CONFLICT |
| Quote Templates | List, save, preview or delete failed | Message only (the reference was called a code) | By answer, NOT_FOUND, STATE_CONFLICT, INVALID_REQUEST, EXPORT_FAILED, RATE_LIMITED, CAPACITY_UNAVAILABLE |
| What's new | Updates could not be loaded | Message only | By answer, CONNECTION_LOST |
| Feedback | Not submitted | Message only | By answer, CONNECTION_LOST |
| Opening the app | Pricing references could not be loaded | Message only | PRICING_REFERENCE_UNAVAILABLE |
| Opening the app | The session could not be read | Unmapped (nothing shown) | By answer, CONNECTION_LOST |

Shown in the step message popup (bottom right) for steps, uploads, imports, exports and Logout, so it is in view on every
step; in the dialog or panel the person is in for the rest. Each try says its own outcome, also when the person closed the
last one's, and a blocked step's message goes when its reason does.

### Log only, on purpose

Staff lose nothing they asked for, so these are written to the log and not shown: a failed write of the page's own error
log, a failed read of the browser's recovery copy, a failed health check, a discarded empty draft that could not be
deleted, and server work that runs without a person (retention, telemetry, maintenance). The quote link that feedback
could not check says so in words and the report is still sent.

## Texts without a code

These read like a failure but are not one on their own: a button's reason for being off, a field to fill in, a title or
state beside a message that has its code, or a text whose code is added where it is shown. `...` stands for a value, and
"Times" is how often the page has the text.

| Text in `webapp/static/app.js` | Times | Why |
| --- | --- | --- |
| `- file unavailable` | 1 | Information; nothing failed |
| `... ... deleted. The other ... could not be confirmed as deleted` | 1 | Its code is added where it is shown |
| `... ... not deleted.` | 1 | Its code is added where it is shown |
| `... ... not fit "..."` | 1 | Its code is added where it is shown |
| `... because the quote list could not be read. ...` | 1 | Its code is added where it is shown |
| `... cannot sit beside the item table or totals. Move it below another block.` | 1 | A field to correct, marked where it is |
| `... could not be confirmed as deleted. ... no longer in the list: ....` | 1 | Its code is added where it is shown |
| `... file... skipped because the maximum is ....` | 1 | Its code is added where it is shown |
| `... sits beside the block above it, so it cannot come first below the top section. Move it down.` | 1 | A field to correct, marked where it is |
| `... this quote's pricing reference is no longer available. ... This clears the Quote Basis and Output, so analyse again after it.` | 1 | Its code is added where it is shown |
| `... unavailable` | 1 | A title, step state or short label; the message beside it has the code |
| `..., so its old price was not put back. Change the line with Re, exclude it, or confirm again and enter its price in Output.` | 1 | Its code is added where it is shown |
| `..., so their old prices were not put back. Change the lines with Re, exclude them, or confirm again and enter their prices in Output.` | 1 | Its code is added where it is shown |
| `<div class="basis-empty-state basis-empty-state-error"> <strong>AI analysis did not complete</strong> <p>...</p> </div>` | 2 | A title, step state or short label; the message beside it has the code |
| `This is no longer the same catalogue item, so its catalogue price will not be kept....` | 1 | Information; nothing failed |
| `A newer version of this pricing reference was saved after you opened it, and it could not be loaded. Your changes are still here. Press Save to try again.` | 1 | Its code is added where it is shown |
| `A quote in another tab was deleted, or you can no longer open it. Its last changes may not be saved and may be lost.` | 1 | A question before logging out |
| `AI analysis failed. ...` | 1 | Its code is added where it is shown |
| `AI failed` | 1 | A title, step state or short label; the message beside it has the code |
| `Add JPG, PNG, WebP, PDF or 3D files (.blend, .fbx, .3ds, .obj, .glb, .zip) only.` | 1 | Its code is added where it is shown |
| `Any files or logo you added, replaced or removed may not be saved yet, because the files already saved with this quote could not be read. Your other changes are saved. Keep this page open and try again.` | 1 | Its code is added where it is shown |
| `Built in, so it cannot be changed. Copy it to make your own.` | 1 | Why a button is off, or what to do next; nothing was tried |
| `Cannot delete "..."` | 1 | A title, step state or short label; the message beside it has the code |
| `Connection interrupted` | 1 | A title, step state or short label; the message beside it has the code |
| `Default pricing references cannot be deleted.` | 1 | Why a button is off, or what to do next; nothing was tried |
| `Excel stopped` | 1 | A title, step state or short label; the message beside it has the code |
| `Failed. Please try again. Contact support if this keeps happening.` | 1 | Its code is added where it is shown |
| `Files from this saved quote are unavailable in this browser. Upload the reference files again before re-analysing.` | 1 | Why a button is off, or what to do next; nothing was tried |
| `Hidden (does not print)` | 1 | Information; nothing failed |
| `I could not use that question any more. Please send the full change in one message.` | 1 | Its code is added where it is shown |
| `Import error` | 1 | A title, step state or short label; the message beside it has the code |
| `It is also too long for this browser to keep: refreshing or closing this page loses it.` | 1 | Its code is added where it is shown |
| `It may still be running. Press Re on that line to check it again. This does not send your message again. If you change or leave this quote first, the reply is not used.` | 1 | Its code is added where it is shown |
| `Local session unavailable` | 1 | A title, step state or short label; the message beside it has the code |
| `Maximum reference files added` | 1 | Why a button is off, or what to do next; nothing was tried |
| `Not available` | 2 | A title, step state or short label; the message beside it has the code |
| `Not deleted: a newer version of this pricing reference was saved after you opened it, and it could not be loaded. Press Delete to try again.` | 1 | Its code is added where it is shown |
| `Not deleted: a newer version of this pricing reference was saved after you opened it. The newest version is now loaded. Check it, then press Delete again if it should still go.` | 1 | Its code is added where it is shown |
| `Not deleted: a newer version of this pricing reference was saved after you pressed Delete. Press Delete again if it should still go.` | 1 | Its code is added where it is shown |
| `Not found in pricing reference` | 1 | A line that needs a decision, marked on its row |
| `Not saved. Your changes are still here.` | 1 | A title, step state or short label; the message beside it has the code |
| `Not saved: ......` | 1 | A field to correct, marked where it is |
| `Not saved: a newer version of this company profile was saved after you loaded it, and it could not be read. Your changes are still here. Press Save to try again.` | 1 | Its code is added where it is shown |
| `Not saved: a newer version of this company profile was saved after you loaded it. Quote Company now shows the newest version, with your changes put back on top.` | 1 | Its code is added where it is shown |
| `Not saved: someone changed this company profile while this question was open. Your changes are still here. Press Save to be asked again.` | 1 | Its code is added where it is shown |
| `Not saved` | 1 | A title, step state or short label; the message beside it has the code |
| `PDF unavailable` | 1 | A title, step state or short label; the message beside it has the code |
| `Pricing reference unavailable` | 1 | A title, step state or short label; the message beside it has the code |
| `Quote context could not be verified. This report will be submitted without an automatic link.` | 1 | Information; nothing failed |
| `Quote could not be saved because the request is too large. Reference files can be up to 48 MiB each, a 3D file up to 128 MiB, with up to 128 MiB in total and 96 pages across PDFs. Reduce reference files, or split a very long quote into two, and try again.` | 1 | Its code is added where it is shown |
| `Quote could not be saved because there were too many requests. Wait a moment and try again.` | 1 | Its code is added where it is shown |
| `Quote could not be saved with a verified acknowledgement. Reopen the saved quote before trying again.` | 1 | Its code is added where it is shown |
| `Quote could not be saved. ...` | 1 | Its code is added where it is shown |
| `Quote could not be saved. Check the quote details and try again.` | 1 | Its code is added where it is shown |
| `Quote could not be saved. Check your permission to save quotes and try again.` | 1 | Its code is added where it is shown |
| `Quote could not be saved. Enter an exchange rate above 0 on the Upload step.` | 1 | Its code is added where it is shown |
| `Quote could not be saved. The exchange rate on the Upload step is for the pricing reference picked there. Press ... there to use that one, or choose this quote's own pricing reference again and enter its rate.` | 1 | Its code is added where it is shown |
| `Quote could not be saved. Please sign in again and try again.` | 1 | Its code is added where it is shown |
| `Quote could not be saved. Please try again before generating the quote.` | 1 | Its code is added where it is shown |
| `Quote templates are not available on this server.` | 1 | Information; nothing failed |
| `Quote templates could not be loaded.` | 1 | A title, step state or short label; the message beside it has the code |
| `Reference files from this quote are unavailable in this browser. Upload the reference files again before starting analysis.` | 1 | Why a button is off, or what to do next; nothing was tried |
| `Reference price could not be confirmed. ...` | 1 | Its code is added where it is shown |
| `Reference price could not be confirmed. Reopen the saved quote before trying again.` | 1 | Its code is added where it is shown |
| `Reference price could not be confirmed. Review this row before exporting.` | 1 | Its code is added where it is shown |
| `Reference save failed` | 1 | A title, step state or short label; the message beside it has the code |
| `Reference unavailable` | 1 | A title, step state or short label; the message beside it has the code |
| `Remove one reference to add another. Maximum ... reference files.` | 1 | Why a button is off, or what to do next; nothing was tried |
| `Sessions could not be loaded.` | 1 | A title, step state or short label; the message beside it has the code |
| `Some changes to the quote you copied are not saved, so the copy does not have them. They are in another tab. If that tab is closed, press Modify quote on that quote in the Dashboard.` | 1 | Information; nothing failed |
| `Some prices could not be confirmed. Reopen the saved quote and review those matches before trying again.` | 1 | Its code is added where it is shown |
| `Template not saved.` | 1 | A title, step state or short label; the message beside it has the code |
| `The ... column heading is too long.` | 1 | A field to correct, marked where it is |
| `The analysis result could not be read. It may still be running. Press Re-Analyse to check it again. This does not start a new analysis while the files and details stay the same.` | 1 | Its code is added where it is shown |
| `The company profile was deleted or is not available. Choose another company profile, or save a new one, then try again.` | 1 | Its code is added where it is shown |
| `The connection was interrupted, so this page cannot tell whether your last change was saved. Please try again.` | 1 | Its code is added where it is shown |
| `The connection was interrupted. Check your internet connection, then try again.` | 1 | Its code is added where it is shown |
| `The export completed but did not return a PDF file.` | 1 | Its code is added where it is shown |
| `The analysis did not start, or its result is no longer there. Press Re-Analyse to start it.` | 1 | Its code is added where it is shown |
| `The logo of this company profile cannot be kept. Use a PNG or JPEG logo of 2 MB or less, then save again.` | 1 | Its code is added where it is shown |
| `The new quote was not made: the pricing reference changed and could not be read again. Nothing was changed. Try again.` | 1 | Its code is added where it is shown |
| `The new quote was not made: the pricing references could not be read. Nothing was changed. Try again.` | 1 | Its code is added where it is shown |
| `The new quote was not made: this quote's pricing reference is no longer available. Nothing was changed. Ask an admin to add a pricing reference, then start a new quote in a new tab.` | 1 | Its code is added where it is shown |
| `The new quote was not made: this quote's pricing reference is no longer available. Nothing was changed. Start a new quote with another pricing reference instead.` | 1 | Its code is added where it is shown |
| `The old price could not be restored for .... Exclude the line, or confirm again and enter its price in Output.` | 1 | Its code is added where it is shown |
| `This is the last saved version. Another tab holds changes to this quote that are not saved. Finish or save them there first.` | 1 | Information; nothing failed |
| `This quote no longer uses the currency of the price typed in Output for ..., so it no longer counts. Confirm again to go on, then enter its price in Output.` | 1 | Its code is added where it is shown |
| `This quote no longer uses the currency of the prices typed in Output for ..., so they no longer count. Confirm again to go on, then enter their prices in Output.` | 1 | Its code is added where it is shown |
| `The pricing reference may have been deleted, but the list could not be read to check. Press Delete to check again.` | 1 | Its code is added where it is shown |
| `The pricing reference may have been saved, but the list could not be read to check. Press Save to check again.` | 1 | Its code is added where it is shown |
| `The pricing selection could not be saved. Reopen the saved quote and try again.` | 1 | Its code is added where it is shown |
| `The profile may have been deleted, but the profile list could not be read to check. Press Delete to check again.` | 1 | Its code is added where it is shown |
| `The profile may have been saved, but the profile list could not be read to check. Press Save to check again.` | 1 | Its code is added where it is shown |
| `The quote is copied and open here, but its last save did not go through: the saved copy may not have its catalogue prices yet. Press Dashboard to save it again.` | 1 | Its code is added where it is shown |
| `The quote template was not saved.` | 1 | A title, step state or short label; the message beside it has the code |
| `The selected file could not be securely verified. Please try adding it again.` | 1 | Its code is added where it is shown |
| `The server did not answer, so this page cannot tell whether your last change was saved. Reopen the quote and make that change again, or save your work as a new quote. Reopen drops the changes on this page. Save as a new quote keeps them and leaves the other quote as it is.` | 1 | Its code is added where it is shown |
| `The selected logo could not be securely verified. Please try adding it again.` | 1 | Its code is added where it is shown |
| `The selected reference does not match this item's details. Review the item and choose another reference or enter a price manually.` | 1 | A line that needs a decision, marked on its row |
| `The selected reference is unavailable. Choose another reference or enter a price manually.` | 1 | A line that needs a decision, marked on its row |
| `This column is hidden, so it does not print. Its width is kept for when it is shown again.` | 1 | Information; nothing failed |
| `This company profile was deleted or is no longer shared with you. Refresh the page to see the current list.` | 1 | Its code is added where it is shown |
| `This deletes the selected quote sessions and their saved exports from the workspace. This cannot be undone.` | 1 | A question before deleting |
| `This deletes this quote session and its saved exports from the workspace. This cannot be undone.` | 1 | A question before deleting |
| `This is no longer there, or you do not have access to it. Refresh the page to see the current list.` | 1 | Its code is added where it is shown |
| `This is the default pricing reference, so it cannot be deleted.` | 1 | Its code is added where it is shown |
| `This page is out of date. Refresh it, then try again.` | 1 | Its code is added where it is shown |
| `This pricing reference could not be read, so it was not deleted. Press Delete to try again.` | 1 | Its code is added where it is shown |
| `This pricing reference was deleted or is not available. Refresh the page to see the current list.` | 1 | Its code is added where it is shown |
| `This quote changed in another tab or session. Reopen it to see the latest version, then try again.` | 1 | Its code is added where it is shown |
| `This quote could not be confirmed as deleted` | 1 | Its code is added where it is shown |
| `This quote is no longer in the Dashboard: it was deleted, or you can no longer open it. Your work is still on this page. Save as a new quote to keep it.` | 1 | Its code is added where it is shown |
| `This quote is too long to save: its Quote Basis is over the size one quote can hold. Split it into two quotes.` | 1 | Its code is added where it is shown |
| `This quote was deleted, or you can no longer open it. Your last changes to it will be lost.` | 1 | A question before going to the Dashboard; the reason beside it has the code |
| `This quote was not deleted.` | 1 | Its code is added where it is shown |
| `This removes the local dashboard record and any saved local exports for this quote session. This cannot be undone.` | 1 | A question before deleting |
| `This removes the selected local dashboard records and any saved local exports for those quote sessions. This cannot be undone.` | 1 | A question before deleting |
| `This run or its quote is no longer there. Open the quote again from the Dashboard, then start it again.` | 1 | Its code is added where it is shown |
| `This upload is too large. Use a smaller file, or fewer files, then try again.` | 1 | Its code is added where it is shown |
| `This workspace cannot keep saved templates.` | 1 | Why a button is off, or what to do next; nothing was tried |
| `Too many requests in a short time. Wait a minute, then try again.` | 1 | Its code is added where it is shown |
| `Updates could not be loaded.` | 1 | A title, step state or short label; the message beside it has the code |
| `Work in another tab is not saved and may be lost.` | 1 | A question before logging out |
| `Workbook PDF export was unavailable, so no PDF was created.` | 1 | Its code is added where it is shown |
| `Workspace unavailable` | 1 | A title, step state or short label; the message beside it has the code |
| `You are signed out. Sign in, then try again.` | 1 | Its code is added where it is shown |
| `Your Re message was not sent, or its reply is no longer there. Send it again.` | 1 | Its code is added where it is shown |
| `Your changes in Settings are not saved and will be lost.` | 1 | A question before logging out |
| `Your last changes to this quote are not saved and will be lost.` | 1 | A question before logging out; the reason beside it has the code |
| `disabled title="Catalogue price unavailable"` | 1 | Why a button is off, or what to do next; nothing was tried |
| `not available` | 1 | A title, step state or short label; the message beside it has the code |
| `Its last save did not go through: the saved quote may not have its catalogue prices yet. Press Dashboard to save it again. The other quote was not changed.` | 1 | Its code is added where it is shown |
