# How a form's questions get their answers (#443)

For anyone writing code that fills forms, the universal form filler (#444) first of all. State of 28 December 2026.

## What to do in the form filler

1. **Get answers through `_forward_ats`** (`src/atsapply/apply.py`): a `POST {ENDPOINT}/autofill/match` request with the
   fields and the `job_id`. A request sent straight to the endpoint gets the rules' answers only: it misses this job's AI
   answers, the "If yes, please explain" link and, once switched on, the order below.
2. **Send a page's boxes in one request**, not one per box. `forms/fill.py` calls `answer(question, type, options, box)` box by
   box: let that function look the box up in the page's reply. The new wordings of one request are read by the AI together;
   one at a time, each could cost AI calls of its own and up to 25 seconds.
3. **Send the whole question, the box's type and all its options.** Readings are kept by wording and options, so a cut
   question or a half-read list is another question, read again.
4. **An `unknown` decision has no answer.** Don't guess one and don't call the AI from the filler: it goes the way
   `apply.py` already sends unanswered questions (`src/autoapply/reader.py`, then the questions bot). The answer comes back with
   the next match request for that job.
5. **"Is a bot or an AI filling this in?" is never answered by code.** That application goes to the operator.

## Who answers, in order

Live now (#452, #453; `read_questions`):

1. Rules and saved answers (`src/autofill/matcher.py`).
2. What they can't answer: the AI says which saved fact is asked for, a second look confirms it, and code works the answer out
   (`reading.py`, `answering.py`). The AI never sees a fact's value.
3. No such fact: the AI answers for this job only, and the operator is asked once. Private matters and declarations are
   never made up: the job waits.

Built and switched off (#454; `read_first: false`, `src/autoapply/order.py`):

1. The operator's saved answer to that wording or a similar one.
2. The reading, as in 2 above.
3. The rules, unless their answer is about something else than the question ("Which email platforms have you used?"
   answered with the email address). That one is taken back and counts as unanswered.

Work permit questions stay with the rules. With no AI, or none within 25 seconds, the rules' answers stand. The endpoint itself
always answers by rule, at once: the order is applied in the bots, in `_forward_ats` and in LinkedIn's `_forward_job`.

## What the study showed

1,110 real questions not used while building, judged by hand where the two ways differ:

| | Questions |
|---|---|
| Same answer | 873 |
| Only the reading has one (live already, as 2 above) | 79 |
| Neither | 126 |
| They differ | 32 |

Of the 32: reading better 9, rules better 7, no clear winner 16 (both wrong in 2). Two exceptions, saved similar answers and
work permits, bring the 7 to 4. They were chosen from these same questions, so that is not proven yet: about 690 unseen questions
are left to check it on. The operator decides after that. Don't switch `read_first` on.

Mistakes seen, worth a look in any filler:

- A country in an example ("e.g. U.S. H-1B") was taken for the job's country (fixed in #453).
- A start date split into day, month and year boxes: both ways put the whole answer in each box.
- A currency list beside a salary box got the amount.
- A single checkbox whose label is one option ("Immediate", "Azure") was sent without the question above it: send the group's
  question with it.

## Working side by side

- `filler-2` (#448) has neither #452 nor #453 yet. A trial merge of it with #454, which holds both, has no conflicts. Both change
  `src/atsapply/apply.py`; keep `put_first` and `heard` in `_forward_ats`.
- `filler-2`'s own rules in `matcher.py` (country of citizenship, the phone's country, Walmart's local last name) are approved: keep them.
- Every question a bot meets is recorded on the laptop: `python -m tools.form_questions summary | open | find "words"`.
- The free AI limits are shared by the bots and every agent. Don't use the paid key: it is close to its monthly cap.
