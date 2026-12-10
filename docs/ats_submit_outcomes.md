# What a site does after Submit (#290)

The ATS bot (`src/atsapply/apply.py`, `_after_submit`) presses Submit once and then reads the
page for up to `CONFIRM_WAIT_S` (40 s). It reports one of:

| Outcome | Status | Retried? | What it is |
|---|---|---|---|
| **Applied** | `applied` | – | The site confirmed: its success words or address. Proof kept in `data/atsapply/applied/<time>-<job>-sent/` (`confirmation.png`, `confirmation.txt` with the address and page text). |
| **Refused** | `skipped` ("the site refused the form") | yes, once the cause is fixed | Still on the same form, its Submit button still there, **and** a reason on screen: a site error (banners of any length), a required field the userscript sees empty, or a visible field the browser marks invalid. The reasons are in the failure report's `questions`. |
| **CAPTCHA** | `captcha` | no (apply by hand) | A challenge a person must solve: reCAPTCHA / hCaptcha windows, an "I'm not a robot" box, Cloudflare's "Verify you are human" box. |
| **Emailed code** | `email_code` | no | The site sent a code to the operator's email to finish. |
| **Unsure** | `unconfirmed` | **never** (it may have gone: no double application) | None of the above within 40 s. Screenshot and page HTML in `data/atsapply/failures/<time>-<job>-no-confirm/`. |

## Per site

What success looks like (the bot's `Site.success` patterns, `src/atsapply/sites.py`):

| Site | Success address | Success words (any of) |
|---|---|---|
| Greenhouse | `…/confirmation` | "Thank you for applying", "application has been received" |
| Lever | `…/thanks` | "Application submitted", "Thanks for applying" |
| Ashby | (same address; the form is replaced) | "Thank you for applying", "application was successfully submitted" |
| Workable | (same address) | "Thank you for applying", "application has been submitted / received" |

Words count only when they are new after Submit, or the form has gone (an advert can say
"thank you for your interest" before anything is sent).

## Seen live, 2026-12-09 (first live run)

| Job | Site | Reported then | What really happened | Now |
|---|---|---|---|---|
| CUBE | Ashby | applied | confirmed | applied (proof now kept on disk; it wasn't then) |
| DataMark | Workable | unconfirmed | **refused**: a required Yes/No ("relatives working at …?") left empty, no message on screen (the bot did not tick it) | refused (empty required / invalid field): retried, and the empty question is named in the report |
| Snowflake | Ashby | unconfirmed | **refused**: red banner "Your form needs corrections · Missing entry for required field: <U.S. person question>" (over 200 characters, so the error reader skipped it) | refused (long banners read) |
| Weekday | Workable | unconfirmed | **not sent**: Cloudflare "Verify you are human" box after Submit, button stuck on "Submitting…" | CAPTCHA |
| Cred, Outreach | Lever | captcha | hCaptcha after Submit | CAPTCHA (unchanged) |

Tests: `tests/e2e/test_atsapply_zoo.py` reproduces each (`banner=1`, `refuse=1`, `turnstile=1`,
`silent=1`, `captcha=1`, `code=1` on the Greenhouse-shaped zoo form).
