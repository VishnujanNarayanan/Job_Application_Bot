# ATS auto-apply (#290)

Applies to matched jobs on company career sites, in its own Edge, beside the
LinkedIn bot (`docs/autoapply.md`). Code: `src/atsapply`, settings: `atsapply:`
in `config/config.yaml`.

## Rules (operator)

- **A separate runner.** It has its own process, Edge profile (`JobBot\AtsProfile`), ports (9225, relay 9226) and
  state (`data/atsapply/state.json`), so it never uses the LinkedIn Edge. Both apply at once.
- **The userscript fills every form**, in auto mode over the whole page, and uploads the job's tailored PDF.
- **No guesses.** An unknown question makes the job wait and is asked on the questions bot. A CAPTCHA, an emailed code
  or a login wall stops the job, and you get a screenshot.
- **No gaps, no cap, no daily plan.** It applies non-stop while the laptop is on and waits `idle_minutes` only when
  nothing is left.
- **Recent matches only:** built in the last `max_match_age_hours` (48). Older ones are taken as closed.
- **Sites with no login only.** A site is added to `sites` once its zoo page (`tests/e2e/zoo`) and live dry runs
  pass.

| Site | Status |
|---|---|
| Greenhouse, Lever, Ashby, Workable | on: live dry runs filled correctly |
| Keka | off: every form has a text CAPTCHA |
| BambooHR | off: every form has an "I'm not a robot" box |
| SmartRecruiters | to do: the form is drawn in web components, and Experience/Education open in dialogs |

- **The resume is always that job's.** Each bot uploads `/resume/<job_id>.pdf` for the job it is applying to,
  straight from the endpoint, never from a folder. The Downloads copy is only for applications made by hand, and the
  bots never write it.
- **Telegram:** the same bots as LinkedIn for now (#289 splits them).

## Commands

```bash
python -m src.cli.atsapply queue                 # what it would apply to next
python -m src.cli.atsapply run --limit 3         # dry run (atsapply.dry_run: true): fill, screenshot, no Submit
python -m src.cli.atsapply run --job <job_id>    # one job
python -m src.cli.atsapply run --live --limit 1  # really submit one
python -m src.cli.atsapply loop                  # non-stop (tmux window bot:atsapply)
python -m src.cli.atsapply status
```

The first `run` creates the ATS Edge profile. It needs no login.

## Outcomes

| Status | Meaning | Tried again |
|---|---|---|
| applied | submitted, and the site confirmed it | — |
| dry_run | filled, stopped before Submit | dry runs keep their own list |
| waiting | unknown questions, asked on the questions bot | yes, once every answer is in |
| closed | the site says the job is gone | no (not reported) |
| login / captcha / email_code | a person has to step in: apply by hand | no |
| unconfirmed | Submit was pressed but no confirmation was seen: check your email | no (never sent twice) |
| skipped / error | something the bot should handle better; nothing was sent | 3 tries within 24 h |

Failures are kept in `data/atsapply/failures/<time>-<job>-<tag>/` (full-page screenshot, page HTML with the Job Bot's
marks, `failure.json`), with one line each in `index.jsonl`. When a site breaks: failure folder → zoo page → test →
fix, as with LinkedIn.

## Later

- Parallel (phase 2): one application at a time *per ATS*, so a batch finishes before the next poll.
- More sites: Lever, Ashby, Workable, SmartRecruiters, Keka, … each with its own zoo page.
- Laptop off: options are in #290.
