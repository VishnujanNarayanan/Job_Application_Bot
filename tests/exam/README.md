# The form exam (#444)

Pages a form filler has to fill, and a judge that looks at what the page holds, not at what the filler says.

| File | What it is |
|---|---|
| `cases.py` | the parts a box can have, the pages met on real forms, and mixtures that cover every pair |
| `evidence.json` | how many real forms and libraries showed each kind of list (counts only) |
| `widgets.js` | draws a page; keeps what each box truly holds out of the filler's sight |
| `libs/` | 35 real components from 11 libraries; build with `npm install && npm run build` there (its pages are left out when not built) |
| `judge.py` | pass or fail; shares no code with a filler |
| `ours.py` | the filler of `src/atsapply/forms` put to the exam |
| `reach.py` | from a job page to its form: right end, nothing wrong pressed |
| `test_seen.py` | what real forms taught, one small test for each fault found |
| `reference.py` | a filler that is told how the page is built: proves each page can be done, and is broken on purpose in many ways to test the judge |

- **fill**: seen on a real form or standard in common libraries. Has to be filled correctly.
- **stop**: other mixtures. Filled correctly, or stopped with the reason.
- **halt**: stopping is the only right result (CAPTCHA, no true answer, a control that cannot be confirmed).

A wrong answer, or "filled" when it is not, fails in every group.

    python -m tests.exam.run                          # all pages, reference filler
    python -m tests.exam.run --variants plain,slow,small
    python -m tests.exam.run --faults                 # every broken filler must be caught
    python -m tests.exam.run --filler tests.exam.ours:fill  # score our filler
    python -m tests.exam.reach                        # job page to form
