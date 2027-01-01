<h1 align="center">Job Application Bot</h1>

<p align="center">
  Finds new jobs, scores each one against your profile, and builds a tailored resume for every good match.<br>
  You get the job and the resume on your phone. It can also fill in the application for you.
</p>

<p align="center">
  <a href="#set-it-up">Set it up</a> ·
  <a href="#every-day">Every day</a> ·
  <a href="#extras">Extras</a> ·
  <a href="#when-something-goes-wrong">Problems</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

---

## What it does

1. **Finds jobs** on LinkedIn and Naukri, and on companies' own career sites (Greenhouse, Lever, Ashby,
   Workday, SmartRecruiters, SuccessFactors, Oracle and more).
2. **Scores each job against your profile**: which of the skills it asks for do your own bullets prove?
3. **Builds a resume for each good match**, as PDF and Word, from bullets **you** wrote. The AI never writes
   resume text.
4. **Shows you the matches** on a dashboard on your computer, and on Telegram if you want.
5. **Optional:** fills in application forms in your browser, or applies by itself. Applying by itself is
   **off** until you switch it on.

It is free to run: the AI key and the database both have free plans.

## Set it up

Allow about an hour. Most of it is writing your profile.

### 1. Install the basics

You need **Linux, macOS, or Windows with WSL**. On Windows, open PowerShell, run `wsl --install`, restart,
open **Ubuntu** from the Start menu, and do everything below in that window.

| What | Ubuntu / WSL | macOS |
|---|---|---|
| Git | `sudo apt update && sudo apt install -y git curl` | `brew install git` |
| Docker (runs the database) | [Docker Desktop](https://www.docker.com/products/docker-desktop/), started | the same |

On Windows, also switch on Ubuntu in Docker Desktop under **Settings → Resources → WSL integration**.

> **No Docker?** Make a free database at [neon.tech](https://neon.tech) instead. You paste its address in
> step 3.

The setup script installs the rest and asks you first: LibreOffice (makes the PDF), the right Python, and the
Python libraries in `requirements.txt`.

### Which accounts do I need?

To find jobs and make resumes, only the first one. **No LinkedIn or Naukri login is needed.**

| Account | Needed for |
|---|---|
| [Groq](https://console.groq.com/keys) (free) | Reading job adverts. **The only one you must have** |
| [Neon](https://neon.tech) (free) | The database, only if you don't use Docker |
| Telegram | Matches on your phone |
| LinkedIn | Only the LinkedIn apply bot. You log in by hand, once, in its own Edge window. It never asks for your password |
| Workday, SuccessFactors, Oracle | Only the career-site apply bot, at those companies: see [docs/atsapply.md](docs/atsapply.md) |
| GitHub, AWS | Only for runs with your computer off |

### 2. Get the code and run the setup

```bash
git clone https://github.com/VishnujanNarayanan/Job_Application_Bot.git
cd Job_Application_Bot
./scripts/setup.sh
```

This downloads about 2 GB, makes the database, and creates the files you fill in next. It ends with a list of
what is still missing. That list is normal at this point.

If you use Neon, the script stops and asks for the address. Do step 3, then run it again.

### 3. Fill in your three files

They are already there; you only edit them. Git ignores them, so they are never uploaded with the code.

**`.env`: your keys**

| Line | What to put there |
|---|---|
| `GROQ_API_KEY` | A free key from [console.groq.com/keys](https://console.groq.com/keys). No card needed |
| `DATABASE_URL` | Only with Neon: the connection string it shows you. With Docker it is filled in already |

**`config/config.local.yaml`: what you are looking for**

Your name, your years of experience, and the job titles to search for (`search_terms`). The rest can stay.

**`master_profile.yaml`: your experience**

This is the one that matters: a resume can only contain what is written here. Fill in each `REPLACE_ME`: your
contact details, jobs, projects and education. The comments in the file explain each part.

> **Shortcut:** give this file and your current resume to an AI chat, and say *"Fill in this file from my
> resume. Keep the format. Invent nothing."* Then read every line yourself.

Good bullets name the tools: *"Wrote REST APIs in Java and Spring Boot, so the mobile app loads an order in
under a second."* A skill that is in no bullet counts as a skill you don't have.

**Later: `data/ats_answers.yaml`, your answers for application forms**

Only for [form filling](#forms-filled-in-for-you) and the [apply bots](#applying-automatically): notice period,
salary, address, and common questions. You can leave it blank until then.

### 4. Run the setup again

```bash
./scripts/setup.sh
```

This time it loads your profile and makes your resume template. Repeat steps 3 and 4 until it says
**All set**. Then open `resumes/templates/headless_v2.docx` once in Word or LibreOffice to check your name,
contact line and education.

### 5. Try it

```bash
source .venv/bin/activate          # once in every new terminal
python -m src.main --dry-run       # a full run that sends no messages
```

Then start the dashboard and open <http://localhost:8000/dashboard>:

```bash
uvicorn src.endpoint.app:app --port 8000
```

To see a resume for one job you already know, paste its text:

```bash
python -m src.cli.tailor --company "Acme" --role "Backend Engineer"
```

## Every day

```bash
source .venv/bin/activate
python -m src.main                          # asks which job title to search, then runs
python -m src.main --term "data engineer"   # or say it here
uvicorn src.endpoint.app:app --port 8000    # the dashboard; it has a Run button too
```

| You changed | Do this |
|---|---|
| `master_profile.yaml` | `python -m src.cli.reparse` |
| Your name, contact line or education | Also `python tools/personalize_template.py --force` |
| `.env` or `config/config.local.yaml` | Restart the dashboard |
| Nothing, but want the newest version | `git pull`, then `./scripts/setup.sh` |

**Too few matches?** Lower `apply_threshold` in `config/config.local.yaml` a little (0.65 to 0.60), or add
bullets for skills you have but didn't write down. **Too many?** Raise it.

Every other setting is in `config/config.yaml`, with an explanation. Don't edit that file: copy the block you
want to change into `config/config.local.yaml` and keep only the lines you change.

## Extras

Each is optional. Get the basics working first.

### Matches on your phone (Telegram)

1. In Telegram, message **@BotFather**, send `/newbot`, and copy the token into `.env` as `TELEGRAM_BOT_TOKEN`.
2. Send your new bot any message.
3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser. Copy the number after `"chat":{"id":`
   into `.env` as `TELEGRAM_CHAT_ID`.

Each match now arrives with its resume and buttons to apply, dismiss, or mark as applied. The buttons work
while the dashboard is running.

### Forms filled in for you

A small browser script fills a company's application form with your details and attaches that job's resume. You
check it and press Submit. Fill in `data/ats_answers.yaml` first. Setup: [docs/autofill.md](docs/autofill.md).

### Applying automatically

Two bots can fill in **and submit** applications: one for LinkedIn Easy Apply
([docs/autoapply.md](docs/autoapply.md)) and one for company career sites
([docs/atsapply.md](docs/atsapply.md)). They need Windows with WSL and Microsoft Edge.

Read this before you switch one on:

- **LinkedIn forbids automated applying** and can restrict your account.
- **They answer questions in your name.** Some answers are built in: "do you have experience with ...?" is
  answered Yes, "were you referred?" is answered No, and required consent boxes are ticked. Check that you
  agree with the rules in the two guides.
- **Start with a dry run** (`enabled: true`, `dry_run: true`): the bot fills the form and stops before Submit.
  Look at a few before you set `dry_run: false`.
- **Fill in `data/ats_answers.yaml` first.** A question the bot has no answer for is sent to you on Telegram, and the job waits.

### Companies' own career sites

`python -m src.ats_pipeline` reads career sites directly. The list of companies starts empty:

```bash
python -m tools.ats_discover --help     # find companies' career sites and add them
python -m src.ats_pipeline --dry-run
```

It looks for data, DevOps and cloud jobs unless you change `ats_poll.focus_titles` and `target_jobs`
(`config/config.yaml`) and the skills in `config/core_skills.yaml`.

### The dashboard on your phone (Tailscale)

The dashboard has **no login**, so never put it on the open internet. [Tailscale](https://tailscale.com) makes
it reachable from your own devices only:

```bash
tailscale up
tailscale serve --bg 8000      # prints the address; never use "tailscale funnel"
```

Put the address in `config/config.local.yaml` as `endpoint.base_url`.

### Running with your computer off (GitHub Actions)

GitHub can do the runs. This needs a Neon database (GitHub can't reach one on your computer) and an AWS S3
bucket, which carries your private files there.

1. Push the code to a **private** repository of your own.
2. `pip install -r requirements-aws.txt`, then fill in the `AWS_` lines in `.env`.
3. `python -m src.cli.assets push` uploads your profile, settings and template to your bucket. Repeat it after
   every change to them.
4. Add the values from `.env` as repository secrets (Settings → Secrets and variables → Actions).
5. Start **pipeline** from the Actions tab.

### Everything in Docker

```bash
cp .env.example .env
cp config/config.local.example.yaml config/config.local.yaml
cp master_profile.example.yaml master_profile.yaml
touch master_profile.json
# fill in the first three (step 3 above; DATABASE_URL must be reachable from a container), then:
docker compose build
docker compose run --rm pipeline alembic upgrade head
docker compose run --rm pipeline python -m src.cli.reparse
docker compose run --rm pipeline python tools/personalize_template.py
docker compose up -d endpoint               # the dashboard
docker compose run --rm pipeline            # one run
```

## When something goes wrong

Start with this. It names each problem and how to fix it:

```bash
python -m src.cli.check
```

| What you see | What to do |
|---|---|
| `Python 3.11 or 3.12 is needed` | Delete the `.venv` folder, run `./scripts/setup.sh` again, and say yes when it offers uv |
| `can't reach the database` or `Can't set up the database` | Start Docker Desktop, then `docker start jobbot-db`. With Neon, copy the address again |
| `A bullet proves a keyword that has no phrase` | Something in `keyword_lines`. Remove that block from your profile, or see [docs/profile_edits.md](docs/profile_edits.md) |
| The database's port is taken | `JOBBOT_DB_PORT=5433 ./scripts/setup.sh` |
| The AI key doesn't work | `python -m src.cli.llm_check groq` makes one real call and shows the error |
| No jobs from LinkedIn (error 429) | LinkedIn is limiting you. Wait an hour and search less often |
| A run says another one is running | Wait for it to finish. Two can't run at once |

## Your files

All of these are private: git ignores them. Never send them to anyone, and never use someone else's.

| You fill in | What it holds |
|---|---|
| `.env` | Keys and passwords |
| `config/config.local.yaml` | Your name, what jobs to search for, your settings |
| `master_profile.yaml` | Your contact details, jobs, projects, bullets, education, certificates |
| `data/ats_answers.yaml` | Answers for application forms (only for form filling and the apply bots) |

| The bot makes | What it holds |
|---|---|
| `resumes/templates/headless_v2.docx` | Your resume template |
| `master_profile.json` | Your profile, in the form the bot reads |
| `data/own_facts.yaml` | Facts from your replies on Telegram |
| `data/ats_learned.yaml` | Answers learned from the forms you submit |
| `data/question_labels.json` | What each form question means |

## How it works

```
job titles → LinkedIn, Naukri ─┐
                               ├→ filters → read the advert → skills → score → match?
companies' career sites ───────┘                                               ├─ no  → listed as skipped
                                                                               └─ yes → resume → dashboard, Telegram
```

- **Reading an advert:** word lists first; the AI only when they aren't enough.
- **Skills** come from reviewed lists in `config/`, never from a guess. `skills_registry.yaml` says what is a
  skill, `keyword_families.yaml` which skill proves another (PostgreSQL proves SQL, not the other way round),
  and `comparable_tools.yaml` which tools are close enough for half credit (GitHub and GitLab).
- **Jobs, scores and your profile** are in your own Postgres database.

| Command | What it does |
|---|---|
| `python -m src.cli.check` | What is missing, and how to fix it |
| `python -m src.cli.inspect --job-id ID` | Everything about one job, and why it did or didn't match |
| `python -m src.cli.tailor` | A resume for an advert you paste |
| `python -m src.cli.report` | The monthly report |
| `python -m src.cli.llm_check groq` | Tests an AI key |
| `pip install -r requirements-dev.txt && pytest` | Runs the tests |

More detail is in [`docs/`](docs/).

## Limits

- Made for jobs in **India**: the place names, salaries in LPA, and Naukri.
- The skills lists are strongest for software, data and cloud work.
- One person per install. There are no accounts.
- Indeed and Glassdoor are switched off.

---

<p align="center">No licence file is included; all rights reserved.</p>
