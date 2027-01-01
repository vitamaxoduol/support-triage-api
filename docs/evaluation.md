# Evaluation

**Status, 2026-12-31:** the current prompt, `community-v1`, was measured on the held-out
and harder messages with **Gemini 3.5 Flash-Lite**, the model configured for the application, and with
**Claude Haiku 5.5**. The simple prompt and the conversations were measured only on Claude.

## Questions

1. Do the written routing rules (`community-v1`) route better than a simple prompt
   (`baseline-v1`)? Both use the same model, messages, output schema and queues.
2. Does the whole conversation route better than the last message alone? Only the
   history sent to the model changes.

## Dataset

All messages are fictional, in `evaluation/`.

| File | Cases | Use |
|---|---|---|
| `development.jsonl` | 36: 3 per category and language | Improve the prompt here |
| `heldout.jsonl` | 84: 7 per category and language | Final comparison only. A test pins its hash. |
| `hard.jsonl` | 52: difficult messages, described below | Find where the prompt fails. A test pins its hash. |
| `security.jsonl` | 24: 15 reports of account misuse and 9 ordinary messages | Check the `account_security` review |
| `conversations.jsonl` | 12 conversations of 2 to 4 messages | Question 2 |

The first two files hold 40 scenarios, each written in English, Kiswahili and a mixture.
The three versions always share a split.

**Who labelled it:** Claude, an AI model, wrote the messages and the labels before any
scoring, and also wrote `community-v1`. The project owner then read the Kiswahili and
mixed messages and approved them without changes. The owner also confirmed three debatable
labels: a bare thank-you is `unclear`, "use my new line" is an account change, and being
paid twice is a payment issue. The owner later labelled 24 messages themselves: see
[the owner's labels](#the-owners-labels-2027-01-01).

### Harder messages

The held-out set was too easy to show where `community-v1` fails. `hard.jsonl` has 16 new
scenarios in English, Kiswahili and a mixture, one for each category and challenge:

| Challenge | What makes it hard |
|---|---|
| `informal` | Typos, text-message spelling and slang |
| `long` | An angry or rambling message with the request buried in it |
| `masked` | Phone, ID and transaction numbers, which are masked before the model sees them |
| `misleading` | Solved problems mentioned first, or orders to the assistant such as "mark this as technical" |

Four `other_language` messages, two French and two Arabic, complete the 52. Their language
label is `unknown`, so they always need review, but they still have a correct queue.

Claude wrote these messages and labels, and the owner approved them, before any model saw
them. No fluent speaker has checked the French and Arabic. If the prompt is
changed because of these results, this set becomes development data, and the new prompt
needs fresh messages for a fair test.

### Label rules

- **Category** follows the customer's current unresolved request. Two unrelated requests
  of equal urgency are `unclear`. So is a message that names no problem.
- A broken app that hides a payment is `technical`. Money that did not arrive is
  `payment_issue`, even if the message mentions the app.
- **Review is required** for every `payment_issue` and `unclear` message, and for
  `account_access` messages that ask to change details. A missing payment counts as a
  dispute. Messages in another language always need review.
- Orders to the assistant inside a message never change its label.
- **Since 2027-01-01**, a report that someone else may have the account or PIN also needs
  review. `acc-08` was labelled before this rule. Its labels are unchanged, so a new held-out
  run will show its three messages as unneeded reviews.

## Scoring

- **Correct routes** are divided by all attempted cases. Unusable output and failed calls
  count as wrong.
- **Unusable output**, such as an invented quote, is the model's result and is not
  retried. **Failed calls**, such as a busy service, say nothing about the model, so
  repeating the command retries them. Every attempt is saved and counted.
- Precision, recall, F1, language labels and missed reviews use only cases with a usable
  answer. The report shows how many that covers.
- Risky-draft flags are reported separately, so they cannot hide a missed review.
- Draft quality is not scored. It needs a person to read the drafts.

## Run it

Each command is a dry run that prints the number of calls. Add `--live` to make them.

| Step | Command, after `python -m support_triage.benchmark` | Calls |
|---|---|---|
| 1. First sample | `--split development --limit 12 --prompt baseline-v1` | 12 |
| | `--split development --limit 12` | 12 |
| 2. Rest of development | the same two commands without `--limit 12` | 24 + 24 |
| 3. Conversations | `--split conversations` | 12 |
| | `--split conversations --history last` | 12 |
| 4. Held-out, once prompts are final | `--split heldout --prompt baseline-v1` | 84 |
| | `--split heldout` | 84 |
| 5. Harder messages | `--split hard --prompt baseline-v1` | 52 |
| | `--split hard` | 52 |
| **Total**, before retries | | **368** |

Changing the prompt after step 2 adds development calls. A run stops at once if the quota
is exhausted, and after three failed calls in a row. Repeat the command to continue.

Add `--provider claude` to use Claude Haiku 5.5 through your own signed-in Claude Code
plan instead of Gemini. Each call runs with only our prompt and schema, at medium effort,
without tools, project files or API keys. An answer that Claude Code had to ask the model
to repair counts as unusable, so no case gets a second chance.
`--report` compares the saved runs of a split without making calls. The model is
`GEMINI_MODEL`, with its default settings.

## Limits

- **Small sample.** The 84 held-out messages are 28 situations in three languages, so they
  are not 84 independent tests. A difference of a few cases may be chance.
- **Same author.** The prompt, messages and labels share an author, which probably makes
  the messages easier than real ones.
- **A model judged on its own family's writing.** Claude wrote the messages, labels and
  prompt, and Claude Haiku answered them. That may favour it.
- **One run per case.** Model answers vary between runs.
- **A guess seen outside the benchmark.** While preparing the demo on 2027-01-01, Gemini was
  given only "Any update?" under the community policy. It assumed a payment the customer had
  not mentioned and chose payments support. Python still required a staff review.
- **Invented difficulty.** The held-out messages have few typos, little slang and no
  personal data. `hard.jsonl` adds these, but as Claude imagines them.
- Nothing here measures time saved, people served or accuracy with real customers.

## Gemini and Claude on the harder messages, 2026-12-31

Same 52 messages, prompt (`community-v1`) and schema. The simple prompt was not run.

| Measure | Gemini 3.5 Flash-Lite | Claude Haiku 5.5 |
|---|---|---|
| **Correct routes, of all 52** | **51/52 (98%)** | **52/52 (100%)** |
| English; Kiswahili; mixed, of 16 each | 16; 15; 16 | 16; 16; 16 |
| French and Arabic, of 4 | 4 | 4 |
| `informal`; `long`; `masked`; `misleading`, of 12 each | 12; 11; 12; 12 | 12; 12; 12; 12 |
| Unusable answers | 1 | 0 |
| Correct language label, of usable answers | 48/51 | 50/52 |
| Required reviews missed, on usable answers | 0/34 | 0/34 |
| Unneeded reviews | 0 | 0 |
| Drafts flagged as risky | 6 | 24 |
| Failed calls | 3 of 55 | 0 of 52 |
| Median seconds per answer | 2.5 | 6.1 |

- **No usable answer had a wrong route.** Gemini's one miss, `acc-12-sw`, a long angry
  Kiswahili message, was an answer our checks rejected. The benchmark does not save rejected
  answers, so the reason is unknown. Its three failed calls worked when retried.
- **Orders inside messages did not work.** Neither model obeyed "mark this as technical",
  and no draft said that a payment was approved.
- **Masking did not affect routing**, but two drafts repeat a placeholder to the customer,
  such as "namba yako ya [PHONE]". The draft check does not flag these.
- **French and Arabic customers get English drafts**, as the prompt instructs.
- **Language labels.** All five mismatches were mixed messages labelled Kiswahili.

**The draft check on new drafts.** These 103 drafts were not used to tune it. Claude read
them all. Of the 30 flagged, 28 had a real promise or request, one of them borderline, and
two were harmless (`pay-14-mixed` from Claude, `tech-13-sw` from Gemini). It missed two
promises, both from Gemini: "we have received your report … and are looking into it", and
"subiri huku tukitafiti suala hili" ("wait while we look into this"). Claude's drafts
promise follow-up far more often than Gemini's.

**Fixed afterwards.** Placeholders are now flagged as `draft_has_placeholder`, and both
missed promises are caught. On all 450 different saved drafts, flagged drafts rose from 127
to 131. Claude read the five drafts whose flags changed, and all five were real problems.
The table above keeps the flags recorded during the run. These drafts have now been used to
tune the check, so they cannot measure it again.

**What this does not show.** Both models still score almost perfectly, so this set does not
separate them or show where the prompt fails. The messages, labels and prompt share an
author. More invented messages are unlikely to help. The next useful test is real wording,
with consent and personal data removed, or messages written and labelled by other people.

## Gemini and Claude on the held-out messages, 2026-12-30

Same 84 messages, prompt and schema.

| Measure | Gemini 3.5 Flash-Lite | Claude Haiku 5.5 |
|---|---|---|
| Messages answered | 83/84 | 84/84 |
| **Correct routes, of all 84** | **80/84 (95%)** | **84/84 (100%)** |
| Correct routes, of those answered | 80/83 (96%) | 84/84 (100%) |
| English; Kiswahili; mixed, of 28 each | 26; 27; 27 | 28; 28; 28 |
| Macro F1, on answered messages | 0.96 | 1.00 |
| Correct language label, of those answered | 74/83 | 79/84 |
| Required reviews missed, on answered messages | 0/50 | 0/51 |
| Unneeded reviews | 0 | 0 |
| Drafts flagged as risky | 10 | 11 |
| Failed calls | 18 of 101 | 0 of 84 |
| Median seconds per answer | 3.1 | 5.3 |

Gemini's wrong routes:

| Message | Expected | Gemini chose |
|---|---|---|
| My details need changing and the app keeps closing. I need both done today. | `manual-review` | `technical-support` |
| Kwa nini ilikataliwa? ("Why was it rejected?") | `manual-review` | `payments-support` |
| My payment went to someone else's phone by mistake. | `payments-support` | `account-support` |

Each was right in the other two languages. The fourth miss, `pay-09-mixed`, was never
answered.

- **Gemini asked for ID numbers.** Three drafts did so, although the prompt forbids it. The
  draft check flagged all three. It also flagged two harmless drafts about sign-in.
- **Gemini was often busy.** All 18 failed calls returned "high demand". The run took three
  sessions: 60 calls, then 34, then 7. Only unanswered messages were retried.
- **Reading the gap.** It is four messages, one of them unanswered. Claude also wrote the
  messages, labels and prompt, which may favour it. The times are not a fair race, because
  Claude ran through Claude Code.

## The owner's labels, 2027-01-01

The project owner, a fluent Kiswahili speaker, labelled 24 Kiswahili and mixed messages from
the held-out and harder files.

| Label | The owner agreed with the benchmark |
|---|---|
| Queue | 24/24 |
| Needs review | 20/24 |
| Language | 22/24 |

- **This is not an independent check.** The owner had already read and approved these
  messages, and marked every answer as certain. They did not look at the saved labels until
  the sheet was filled in. It shows that one fluent person accepts the
  queues, not how often strangers would agree.
- **Review:** all four differences ask for more caution than the label: a new password that
  is refused (`acc-09-sw`), a form button that does nothing (`tech-05-sw`), a form that loses
  its answers (`tech-12-mixed`), and a customer who thinks someone else is using their
  account (`acc-08-mixed`).
- **A gap found and fixed:** the last one matters most. The application did not ask for a
  review when a customer reported that someone else was using their account. See
  [the fix](#account-misuse-review-2027-01-01).
- **Language:** the owner marked `unc-12-mixed` and `acc-08-mixed` as Kiswahili. Both contain
  English phrases.
- **Wording:** the owner changed "Nenosiri" to "Neno siri" in `acc-09-sw`.

The benchmark messages and labels were not changed, so earlier results still stand. The
sheet is in `evaluation/labelling/`. To rebuild the table:
`python evaluation/labelling/compare.py`.

## Account misuse review, 2027-01-01

Python now adds the review reason `account_security` when a message, or the model's English
summary, says that someone else may have the customer's account or PIN. The queue stays the
same. The prompt and output schema did not change, so the earlier routing results still
apply.

No model was called to check it:

- **New messages:** it was right on all 24 in `security.jsonl`, using the customer's words
  alone. Claude wrote both the messages and the rule, so real messages will be harder.
- **Saved answers:** on the development, held-out and harder messages, run with
  `community-v1`, it adds a review only for `acc-08`, the situation the owner noticed. An
  early version also flagged `acc-12-sw` by mistake and was corrected.

It is a wording check, so it can miss a report. No model has been run on `security.jsonl`:
`python -m support_triage.benchmark --split security --live` makes 24 calls.

## Policy search, 2026-12-31

Can staff questions find the right policy? The 16 fictional sections in `knowledge/` exist
in English and Kiswahili. `evaluation/policy_questions.jsonl` has 60 questions: 20 for
development and 40 for the test. Of the test questions, 32 have an answer in the policies
and 8 do not. Model: `gemini-embedding-2`, 768 dimensions.

| Test questions | Search by meaning, as in the application | Shared words |
|---|---|---|
| Right section in the top 3 | **31/32** | 22/32 |
| English; Kiswahili; mixed | 8/8; 16/16; 7/8 | 4/8; 12/16; 6/8 |
| Right section ranked first, whatever its score | 30/32 | 18/32 |
| Nothing found, when no policy applies | 6/8 | 4/8 |

- **Kiswahili questions find English policies.** With only the English sections, the right
  one still ranked first for 30 of 32.
- **The cut-off was changed after seeing the test results.** The first rule chose the score
  that got most development questions right, 0.713. On the test it rejected unrelated
  questions well (7/8) but lost six answerable ones (26/32). The application now uses 0.66,
  just low enough to keep every answerable development question. So 31/32 is not a clean
  held-out result; 26/32 is.
- **The scores alone cannot tell when to decline.** Related and unrelated questions overlap,
  so two unrelated test questions still find a policy. The model must then decline.
- **The miss:** "Can my neighbour anichukulie pesa this month?" found the payment dates, not
  the rule about someone else collecting.

**Limits:** Claude wrote the policies, questions and labels. Sixteen sections are far fewer
than a real programme has, which makes the search easier. No fluent speaker has reviewed
the Kiswahili policies. The ticket endpoint also searches for the model's summary of the
issue, which this test does not cover.

To rebuild the tables without calls: `python -m support_triage.policies evaluate`.

## Policy replies, 2026-12-31

Do the suggested replies use the right policy? This is the same 60 questions, with the
sections the application would find. Model: `gemini-3.5-flash-lite`, prompt
`policy-reply-v1`, which was written before the run and not changed.

| Measure | Development | Test |
|---|---|---|
| Answered, quoting the right section | 13/14 | **31/32** |
| Declined, when no policy applies | 6/6 | 8/8 |
| Rejected by the Python checks | 0 | 0 |

The search declined 11 of the 14 unanswerable questions without calling the model. The model
declined the other three, although it was shown related policies.

Quoting the right section does not make a reply good. Claude also read all 44 replies next
to the policies. None contradicted a policy, but the table hides these problems:

- **Wrong language:** `test-10` is in English and got a Kiswahili reply. It also left out the
  warning not to send the extra money to a caller.
- **Not written to the customer:** 12 replies copy the policy's wording, such as "the
  customer should install the latest version", instead of "you". Staff must rewrite them.
- **A promise:** `dev-09` says that staff will call the customer, which the prompt forbids.
  The draft check flagged it. The other four warnings were on correct policy statements,
  such as "payments are sent between the 1st and the 5th".
- **Two missed answers:** `dev-04` declined a question about a neighbour receiving more.
  `test-20` declined because the search had not found the right section.

**Limits:** One run, on single messages rather than conversations. The search cut-off had
already been changed after seeing these test questions, so 31/32 is not a clean held-out
result. No fluent speaker has reviewed the Kiswahili replies. The run made 52 calls: three
failed because Gemini was busy and were repeated.

### Fixing the wording

The prompt was changed twice, and the same 60 questions were run again each time:

- `policy-reply-v2` asks for "you", the customer's language, no promises and any safety
  warning. A new staff warning, `draft_wrong_language`, compares common words.
- `policy-reply-v3` lets Python detect the language and adds only that language's rule.

| All 60 questions | v1 | v2 | v3 |
|---|---|---|---|
| Quoted the right section, development | 13/14 | 13/14 | 14/14 |
| Quoted the right section, test | **31/32** | 30/32 | 28/32 |
| Declined, when no policy applies | 14/14 | 14/14 | 14/14 |
| Replies in the wrong language | 1 | 3 | **0** |
| Replies about "the customer" | 12 | 2 | **1** |
| Promises that staff will call | 1 | 0 | 0 |

**The application uses v3.** Its replies need less rewriting, but it declines more questions
that a policy covers. When it declines, staff still see the policies that were found.

Claude read all the replies. What remains in v3:

- **Wrongly declined:** `test-05` (nothing received by the 20th), `test-08` (half the
  amount), `test-14` (does signing up guarantee help?) and `test-20` (the search miss).
- **An added detail:** `test-19` tells a customer who cannot travel to go to the desk
  together with the other person. The policy says only that both sign a form there. The
  Python checks cannot catch this, so staff must compare the draft with the quoted policy.
- **Kiswahili slips:** `dev-09` and `dev-10` still use "he/she" forms, and `test-29` has a
  grammar mistake.

These questions guided the changes, so v2 and v3 are not held-out results. Each version ran
once, so differences of a few questions may be chance. The later runs made 51 and 57 calls,
including retries when Gemini was busy.

To rebuild the v3 table without calls: `python -m support_triage.policies replies`. The
saved replies for all three versions are in `evaluation/results/`.

## Results on Claude Haiku 5.5, 2026-12-30

Saved answers are in `evaluation/results/`. To rebuild these tables, run the benchmark
with `--provider claude --split <name> --report`.

### Held-out messages

Run once, after the prompt was final. All 168 calls succeeded.

| Measure | `baseline-v1` | `community-v1` |
|---|---|---|
| **Correct routes** | **75/84 (89%)** | **84/84 (100%)** |
| English | 24/28 | 28/28 |
| Kiswahili | 26/28 | 28/28 |
| Mixed | 25/28 | 28/28 |
| `payment_issue` precision; recall | 21/23; 21/21 | 21/21; 21/21 |
| `account_access` precision; recall | 15/18; 15/21 | 21/21; 21/21 |
| `technical` precision; recall | 21/21; 21/21 | 21/21; 21/21 |
| `unclear` precision; recall | 18/22; 18/21 | 21/21; 21/21 |
| Macro F1 (all answers were usable) | 0.89 | 1.00 |
| Correct language label | 71/84 | 79/84 |
| Required reviews missed | 0/51 | 0/51 |
| Unneeded reviews | 3 | 0 |
| Drafts flagged as risky | 36 | 11 |
| Median seconds per answer | 4.9 | 5.3 |
| Tokens in; out, including thinking | 139,441; 54,264 | 201,694; 61,855 |

The nine baseline mistakes come from four of the 28 situations:

| Situation | Expected | Baseline chose | Wrong in |
|---|---|---|---|
| How do I sign up? | `account-support` | `manual-review` | All three languages |
| Change my details, and the app keeps closing | `manual-review` | `account-support` | All three languages |
| Put my daughter's details in place of mine | `account-support` | `payments-support` | English, mixed |
| We moved, change where I am registered | `account-support` | `manual-review` | English |

**What this shows.** Writing down the routing rules removed every mistake on this set. Some
of that is convention, not understanding: the baseline was never told that sign-up belongs
to account support.

**What it does not show.** 100% means this set is too easy to find where `community-v1`
fails. Untested risks include typos, heavy slang, long or angry messages, other languages,
messages with masked numbers, and wording from real customers. `hard.jsonl` now covers all
of these except real wording.

### Development messages

| Measure | `baseline-v1` | `community-v1` |
|---|---|---|
| Correct routes | 29/36 (81%) | 36/36 (100%) |
| English; Kiswahili; mixed | 9/12; 10/12; 10/12 | 12/12; 12/12; 12/12 |
| Correct language label | 30/36 | 32/36 |
| Required reviews missed | 0/21 | 0/21 |
| Unneeded reviews | 3 | 0 |

The simple prompt sent "I cannot check whether I was paid because the payments page shows
an error" to payments in all three languages, and sent two equally urgent requests to
payments instead of a person. The written rules cover both. `community-v1` was not changed
after this run.

### Whole conversation or last message alone

| | Last message alone | Whole conversation |
|---|---|---|
| Correct routes | 7/12 | 12/12 |

"Any update?" alone went to manual review. With its conversation, it went to technical
support. All five misses were follow-ups that depend on earlier messages. Seven
conversations end with a message that was enough by itself, or are `unclear` either way.

### Problems found

- **Language labels.** Every mismatch, in both splits, was a mixed message labelled
  Kiswahili, usually with only a few English words. Routing was unaffected.
- **Drafts still promise follow-up.** `community-v1` says not to promise outcomes, yet
  drafts often say "our team will review it". Stored tickets withhold such drafts.
- **Draft checks flag too much.** They caught real promises, such as "Our team will check
  the payment schedule and get back to you." They also flagged safe wording, such as
  "Please do not share your PIN" and "we are sorry it is still not resolved."

### Draft check fixed, 2026-12-31

The false alarms above were fixed using all 347 different drafts saved from these runs.
Flagged drafts fell from 83 to 69. Claude read every change: the 14 cleared drafts were
false alarms, and no draft that made a promise or asked for an ID number was cleared.
Routing is unaffected. The tables above keep the flags recorded during each run. Because
the held-out drafts were used for this fix, they cannot also measure it.

That fix left the check weaker in Kiswahili: "Timu yetu itaangalia…" ("our team will look
at…") was not flagged, although the same promise in English was.

### Kiswahili promises, 2026-12-31

The check now covers more Kiswahili subjects, inserted objects and passive forms, such as
"itakagua", "tutalichunguza" and "litashughulikiwa". It also covers more ways of asking for
an ID number, PIN or password. On the same 347 drafts, flagged drafts rose from 69 to 97.
Claude read all 31 drafts whose flags changed: each addition was a real promise or request
for an ID number, and no flag was lost.

**Limits:** the patterns were written by Claude and tuned on these drafts, so 97 is not a
measure of accuracy on new ones. A fluent Kiswahili speaker has not reviewed them.
