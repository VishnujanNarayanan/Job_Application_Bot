# ATS application forms: fields, kinds and patterns (#290)

Made by `python -m tools.ats_survey report` from a survey of real application forms
(`tools/ats_survey.py`). Ground truth is each ATS's own form schema (Greenhouse, Ashby and
Workable APIs; Lever's server-drawn page); SmartRecruiters has none, so its live page is used.
Raw data: `data/ats_survey/` (not in git).

| ATS | Forms (schema) | Forms (live) | Userscript today: seen / kind right / options read | Recogniser: seen / kind right / options read |
|---|---|---|---|---|
| Greenhouse | 74 | 25 | 100% / 94% / 0% | 100% / 100% / 100% |
| Lever | 69 | 25 | 97% / 97% / 94% | 100% / 100% / 100% |
| Ashby | 65 | 25 | 88% / 87% / 97% | 100% / 100% / 100% |
| Workable | 66 | 25 | 95% / 92% / 69% | 100% / 100% / 100% |
| Smartrecruiters | 0 | 20 | 100% / 100% / – | – / – / – |

## How to recognise each field, per ATS

`tools/ats_fields.js` puts these rules into code: a function that, run on an application
page, returns every question with its kind, options and required flag, and a selector for its
control. It only reads: a dropdown is opened, read and shut (Escape), and nothing is chosen.
The test tables further down score it, and the userscript as it is today, against each
ATS's own form schema.

Kinds: text, textarea, number, email, phone, url, date, file; **select** (one of a list),
**multiselect** (any of a list), **boolean** (Yes/No), **checkbox** (one box: consent), and
**typeahead**: a box whose options come only from what is typed (location, school).

### Greenhouse (job-boards.greenhouse.io, React)
| Kind | Block → title | Control | Options |
|---|---|---|---|
| text / phone | `.input-wrapper > label` (`*` span = required) | `input.input.input__single-line`; phone: `.iti` + `input[type=tel]` | – |
| textarea | `.input-wrapper.input-wrapper__multi-line > label` | `textarea.input.input__multi-line` | – |
| select / boolean | `.select__container > label.select__label` | react-select: `input.select__input[role=combobox]` in `.select__control` | **only after opening**: press `.select__control` (pointerdown, mousedown, pointerup, mouseup, click) → `div.select__option[role=option]` in `div.select__menu-list[role=listbox]`; Escape shuts it |
| multiselect | same; `.select__value-container--is-multi` | same | same |
| typeahead | `.select__container` whose menu opens empty (Location) | same | from typing |
| checkbox | `.checkbox__wrapper`: `input[type=checkbox]` + `label[for]` | | |
| multiselect (boxes) | `fieldset > legend` | `input[type=checkbox]` + `label[for]` each | the labels |

Phone is a `fieldset` legended "Phone" holding two questions: a country react-select and the
number box. Yes/No questions are react-selects with two options, never radios. The
userscript reads **no** options here today (0%): it reads options only from `<select>`.

### Lever (jobs.lever.co, drawn on the server)
| Kind | Block → title | Control | Options |
|---|---|---|---|
| any | `li.application-question` → `.application-label` (cards: `.application-label .text`); `span.required` "✱" = required | | |
| select | | native `<select>` (also EEO `eeo[gender]` …) | `<option value≠"">` |
| boolean / select | | `ul > li > label > input[type=radio]` | `span.application-answer-alternative` |
| multiselect / checkbox | | `input[type=checkbox]` (one = consent) | `.application-answer-alternative` |
| textarea | | `textarea.card-field-input` | |
| typeahead | | `input.location-input` (results in `.dropdown-results`; a late response can wipe a pick: userscript 1.9.9 waits 2.5 s) | from typing |

Custom questions have names `cards[<uuid>][fieldN]`. A follow-up ("If yes, please describe…")
is often hidden until its Yes is picked: it is not on the page at first.

### Ashby (jobs.ashbyhq.com, React, hashed classes: use the `ashby-*` ones)
| Kind | Block → title | Control | Options |
|---|---|---|---|
| any | `.ashby-application-form-field-entry[data-field-path]` → `label.ashby-application-form-question-title` (`_required_` in its class = required) | | |
| boolean | | `.ashby-application-form-input-yesno > button[data-option=yes/no][aria-pressed]` (+ a hidden checkbox) | Yes / No |
| select (short) | | `.ashby-application-form-input-radio-group-option > input[type=radio] + label` | the labels |
| multiselect | | `.ashby-application-form-input-checkbox-group-option > input[type=checkbox] + label` | the labels |
| select (long) | `fieldset` → the same title | `input.ashby-application-form-input-autocomplete[role=combobox]` | **ArrowDown** keydown on it (a press does nothing) → `.ashby-application-form-input-autocomplete-popup-result[role=option]` |
| typeahead | `data-field-path="_systemfield_location"` | the same autocomplete | from typing |
| text kinds | | `input.ashby-application-form-input-text[type=text/email/tel/url/number]`, `textarea.ashby-application-form-input-textarea` | |

The title's `for=` is the field path, which the combobox and the Yes/No buttons do not carry as
an id. So `label[for=id]` finds nothing, and the userscript today falls back to the
placeholder ("Start typing...") or to nothing (Yes/No buttons: empty question).

### Workable (apply.workable.com, React)
| Kind | Block → title | Control | Options |
|---|---|---|---|
| any | the control's `aria-labelledby` — its **first** id is the question (`<id>_label`) | | |
| text kinds | | `input[data-ui][aria-labelledby]`, `textarea` | |
| phone | | `input[type=tel].iti__tel-input` (+ country picker `button.iti__selected-country`) | |
| select / boolean (dropdown) | `div[data-input-type=select]` | `input[role=combobox][readonly]` (placeholder "Select an option…") | press it → `li[role=option]` in `ul[role=listbox]#<aria-controls>` |
| select / boolean (radios) | `fieldset[role=radiogroup][aria-labelledby]` | `div[role=radio]` (hidden `input[type=radio]` inside) | each radio's text; Yes/No come as "YES"/"NO" |
| multiselect | `div[role=group][aria-labelledby]` | `div[role=checkbox]` | the label id after the first in each box's `aria-labelledby` |
| checkbox | | a lone `div[role=checkbox]` | |

The API's `boolean` is drawn as radios *or* as a Yes/No dropdown, depending on the company.
Its `multiple` with `singleOption: true` is one-of-a-list. Education and experience entries
are drawn only after "Add", so their fields are not on the page at first.

### SmartRecruiters (jobs.smartrecruiters.com/oneclick-ui, web components, open shadow roots)
| Kind | Block → title | Control | Options |
|---|---|---|---|
| any | `spl-internal-form-field > label.c-spl-form-field-label` (`.c-spl-form-field-required-mark` = required), or the control's `aria-label` | | |
| text kinds | | `input.c-spl-input`, `textarea.c-spl-textarea` | |
| select | `spl-dropdown.c-spl-select` | `button.c-spl-select-field[role=combobox]` | press → `div.c-spl-dropdown-item[role=option]` |
| typeahead | | `input.c-spl-input[role=combobox]` (City) | from typing |
| file | `.c-spl-dropzone` | `input[type=file]` | |

The first page holds only the personal details. Screening questions come on a later step,
reached only with the required fields filled, so this survey does not cover them.
SmartRecruiters sits behind **DataDome**: about 20 forms opened in a few minutes brought a
CAPTCHA (`captcha-delivery.com`) on every page. A bot there must go slowly.

### The userscript today, and what to change (#290)
1. **Read dropdown options before matching.** Greenhouse 0%, Workable 58%: it reads options only from
   `<select>` and `role=radio`, so react-select and listbox questions reach the matcher with no
   choices. Use the peek above: press, else ArrowDown, else the toggle button; read the new
   visible `[role=option]`; Escape.
2. **Read the question from the field's block before the placeholder.** Ashby: "Start typing..."
   became the question of Location; Yes/No buttons got no question; a radio group took its
   first option as the question.
3. **Kinds:** a react-select with two options Yes/No is a boolean; a combobox that opens empty is
   a typeahead (location), not a choice.

## Survey data, per ATS

## Greenhouse

Forms read: 74 from the ATS's own form schema, 25 on the live page.

**Field kinds (ground truth)**

| Kind | Fields | The ATS calls it |
|---|---|---|
| text | 677 | `input_text` |
| boolean | 167 | `multi_value_single_select` |
| select | 162 | `multi_value_single_select` |
| file | 130 | `input_file` |
| hidden | 98 | `input_hidden` |
| textarea | 69 | `textarea` |
| multiselect | 32 | `multi_value_multi_select` |

**Questions that repeat** (in at least 5% of 74 forms)

| Question | Forms | Kind | Usual options | Required |
|---|---|---|---|---|
| First Name | 74 (100%) | text |  | 100% |
| Last Name | 74 (100%) | text |  | 100% |
| Email | 74 (100%) | text |  | 100% |
| Phone | 74 (100%) | text |  | 92% |
| Resume/CV | 74 (100%) | file |  | 84% |
| LinkedIn Profile | 57 (77%) | text 56, textarea 1 |  | 21% |
| Cover Letter | 56 (76%) | file |  | 0% |
| Longitude | 49 (66%) | hidden |  | 94% |
| Latitude | 49 (66%) | hidden |  | 94% |
| Location | 49 (66%) | text |  | 92% |
| Preferred First Name | 31 (42%) | text |  | 19% |
| Website | 23 (31%) | text |  | 0% |
| Race | 18 (24%) | select 17, multiselect 1 | Decline To Self Identify / Two or More Races / Native Hawaiian or Other Pacific Islander / White / Hispanic or Latino /  | 11% |
| Gender | 18 (24%) | select | Decline To Self Identify / Female / Male | 11% |
| VeteranStatus | 17 (23%) | select | I don't wish to answer / I identify as one or more of the classifications of a protected veteran / I am not a protected  | 6% |
| How did you hear about this job? | 7 (9%) | select 2, text 5 | Contacted by Agero Recruiting team - I was actively looking / Contacted by Agero Recruiting team - I was not actively lo | 57% |
| How did you hear about us? | 5 (7%) | select | Company Website / LinkedIn / Indeed / BuiltIn / Referred by current employee | 80% |
| Current Company | 5 (7%) | text |  | 80% |
| What is your notice period? | 4 (5%) | select 1, text 3 | 0-15Days / 16-30 Days / 31-45 Days / 45 days & Above | 100% |
| What is your Current Notice period? | 4 (5%) | select 2, text 2 | 0-15 days / 30 days / 45 days / 60 days / 90 days | 100% |
| Are you legally authorized to work in the United States? | 4 (5%) | boolean | Yes / No | 100% |
| Country | 4 (5%) | select | Argentina / Australia / Austria / Bangladesh / Belgium / Brazil / Canada / Chile / … | 75% |
| City | 4 (5%) | text |  | 100% |
| How would you describe your gender identity? (mark all that apply) | 4 (5%) | multiselect | Man / Non-binary / Woman / I prefer to self-describe / I don't wish to answer | 0% |
| What is your expected CTC? | 4 (5%) | text |  | 100% |

**How each kind is drawn** (live page: element, then its two wrappers)

| Kind | Element | Wrappers | Dropdown: how it opens → option element in list |
|---|---|---|---|
| text | `input[type=text].input.input__single-line` ×188<br>`input` ×22<br>`input[type=text][role=combobox].select__input` ×18<br>`input[type=text].input.input--outside-label` ×7 | `div.input-wrapper < div.text-input-wrapper`<br>`div.select-shell < div.select__container`<br>`div.select__input-container < div.select__value-container.remix-css-hlgwow` | `nothing -> - in -` ×18 |
| boolean | `input[type=text][role=combobox].select__input` ×69 | `div.select__input-container < div.select__value-container.remix-css-hlgwow` | `press -> div.select__option.select__option--is-focused[role=option] in div.select__menu-list[role=listbox]` ×69 |
| textarea | `textarea.input.input__multi-line` ×16 | `div.input-wrapper.input-wrapper__multi-line < div.text-input-wrapper` |  |
| select | `input[type=text][role=combobox].select__input` ×46 | `div.select__input-container < div.select__value-container.remix-css-hlgwow` | `press -> div.select__option.select__option--is-focused[role=option] in div.select__menu-list[role=listbox]` ×45<br>`press -> div.select__option.select__option--is-focused.remix-css-ihtxxi-option[role=option] in div.select__menu-list[role=listbox]` ×1 |
| multiselect | `input[type=text][role=combobox].select__input` ×3<br>`input[type=checkbox]` ×1 | `div.select__input-container < div.select__value-container.select__value-container--is-multi.remix-css-hlgwow`<br>`div.checkbox__input < div.checkbox__wrapper` | `press -> div.select__option.select__option--is-focused[role=option] in div.select__menu-list.select__menu-list--is-multi[role=listbox]` ×3 |

**Userscript test (its scan today)**, against the ground truth

- Fields: 373; seen: 100%; kind right: 94%; options read, of the fields that have them: 0% (0/107)

| Miss | Truth | Saw | Times | Example |
|---|---|---|---|---|
| no options | boolean | combobox | 69 | Have you personally designed, built, and deployed LLM-based applications, RAG sy |
| no options | select | combobox | 35 | 1. What is your nationality? |
| wrong kind | text | combobox | 18 | Location |
| wrong kind | multiselect | combobox | 3 | How would you describe your gender identity (mark all that apply)? |
| no options | multiselect | combobox | 3 | How would you describe your gender identity (mark all that apply)? |
| wrong kind | text | checkbox_group | 1 | Email |

**Recogniser test (tools/ats_fields.js)**, against the ground truth

- Fields: 373; seen: 100%; kind right: 100%; options read, of the fields that have them: 100% (107/107)


## Lever

Forms read: 69 from the ATS's own form schema, 25 on the live page.

**Field kinds (ground truth)**

| Kind | Fields | The ATS calls it |
|---|---|---|
| text | 524 | `text` |
| select | 182 | `radio`, `select` |
| boolean | 138 | `radio` |
| textarea | 122 | `textarea` |
| file | 86 | `file` |
| email | 69 | `email` |
| location | 69 | `text` |
| multiselect | 43 | `checkbox` |
| checkbox | 18 | `checkbox` |

**Questions that repeat** (in at least 5% of 69 forms)

| Question | Forms | Kind | Usual options | Required |
|---|---|---|---|---|
| Resume/CV  ATTACH RESUME/CV Couldn't auto-read resume. Analyzing resume... Success! | 69 (100%) | file |  | 96% |
| Full name | 69 (100%) | text |  | 100% |
| Email | 69 (100%) | email |  | 100% |
| Phone | 69 (100%) | text |  | 88% |
| Current location  No location found. Try entering a different location Loading | 69 (100%) | location |  | 45% |
| Current company | 69 (100%) | text |  | 16% |
| LinkedIn URL | 59 (86%) | text |  | 32% |
| Portfolio URL | 45 (65%) | text |  | 0% |
| GitHub URL | 41 (59%) | text |  | 0% |
| Other website | 39 (57%) | text |  | 0% |
| Twitter URL | 31 (45%) | text |  | 0% |
| Pronouns | 17 (25%) | multiselect | He/him / She/her / They/them / Xe/xem / Ze/hir / Ey/em / Hir/hir / Fae/faer / … | 0% |
| Will you now or in the future require sponsorship for employment visa status (e.g., H-1B visa status | 14 (20%) | boolean 13, select 1 | Yes / No | 100% |
| Are you authorized to work in the United States? | 10 (14%) | boolean 9, select 1 | Yes / No | 100% |
| How did you hear about us? | 10 (14%) | select | Referral / Company Website / Job Board / Social Media / Other | 100% |
| Yes, Xpansiv can contact me about future job opportunities for up to 1 year | 9 (13%) | checkbox | 1 | 0% |
| Do you have a Department of Defense (DOD) Recognized Security Clearance? | 9 (13%) | boolean | Yes / No | 100% |
| What level of DOD clearance do you have? | 9 (13%) | select | Interim Secret / Secret / Interim Top Secret / Top Secret / Top Secret SCI / CI Polygraph / FSC Polygraph / N/A | 100% |
| What is your full street address? (Street, City, State, Zip) | 9 (13%) | text |  | 100% |
| Are you open to relocating for this position, or another position with Agile Defense? | 9 (13%) | select | Yes, I am willing to relocate / No, I am not willing to relocate / I am open to relocation under certain conditions / I  | 100% |
| What is your desired salary? | 9 (13%) | text |  | 100% |
| Are you a current employee of Agile Defense or any of its subsidiaries, affiliates, or acquired comp | 9 (13%) | boolean | Yes / No | 100% |
| Have you ever been employed by Agile Defense or any of its subsidiaries, affiliates, or acquired com | 9 (13%) | boolean | Yes / No | 100% |
| If you were referred, please list the referrer's name and any other details here: | 9 (13%) | textarea |  | 0% |
| Do you have a higher education degree? | 9 (13%) | boolean | Yes / No | 100% |
| What is your highest level of education? | 9 (13%) | select | Some High School / High School / Associate / Bachelor / Master / Doctoral / Other | 100% |
| Do you have any active industry related certifications? | 9 (13%) | boolean | Yes / No | 100% |
| What active industry related certifications do you have? | 9 (13%) | textarea |  | 100% |
| Please upload a copy of your certification(s) if applicable | 9 (13%) | file |  | 0% |
| Are you a current or former U.S. Government employee or U.S. armed forces? | 9 (13%) | boolean | Yes / No | 100% |
| Are you currently subject to any post-employment obligations from a current or former employer that  | 9 (13%) | boolean | Yes / No | 100% |
| If yes, please briefly describe the type of obligation and its duration (you may exclude employer na | 9 (13%) | textarea |  | 100% |
| If hired, would you have any ongoing outside employment, consulting, or business activities that cou | 9 (13%) | textarea |  | 100% |
| If yes, please briefly describe. If no, please respond with "N/A". | 9 (13%) | textarea |  | 100% |
| I certify that the information provided is accurate to the best of my knowledge and understand that  | 9 (13%) | select | Yes | 100% |
| What is your age range? | 9 (13%) | select | 17 or younger / 18-20 / 21-29 / 30-39 / 40-49 / 50-59 / 60 or older | 0% |
| What gender do you identify as? | 9 (13%) | select | Female / Male / Non-binary | 0% |
| Shift Availability (Required) ✅ | 7 (10%) | select | Yes / No | 100% |
| Please list all of the shifts that you would be willing to work. | 7 (10%) | multiselect | Day Shift - Weekend: Thursday – Sunday, from 8am – 6pm / Night Shift - Weekend: Thursday through Sunday,12 AM–10 AM / Sw | 100% |
| Is there anything else we need to know about your work shift preferences? | 7 (10%) | textarea |  | 100% |
| I identify my ethnicity as Select all that apply | 7 (10%) | multiselect | White / Caucasian / Hispanic, Latino, or Spanish origin / Black or African American / Asian / Native Hawaiian or other P | 0% |
| What is your Notice Period? | 6 (9%) | textarea 1, text 2, select 3 | Immediately available / 15 days (or less) / 30 days / 60 days / 90 days / More than 90 days / 45 days | 50% |
| What is your current CTC? (Split it in Fixed + variable + stocks) | 5 (7%) | text 2, textarea 3 |  | 100% |
| What is your Expected CTC? | 5 (7%) | text 2, textarea 3 |  | 100% |
| What is your current location? | 5 (7%) | text 4, select 1 | Delhi NCR / Bangalore / Pune / Hyderabad / Mumbai / Any Other | 100% |
| What is your current notice period? | 5 (7%) | select 4, multiselect 1 | Under 30 days / 31 - 59 days / 60 - 89 days / 90+ days | 80% |
| What is your preferred name? | 4 (6%) | text |  | 100% |
| How did you learn about this position? | 4 (6%) | select | Naukri / Careers Page / Indeed / LinkedIn / Entrata Employee referral / Facebook / Twitter / Instagram / … | 100% |
| Total Years of Relevant Work Experience | 4 (6%) | text |  | 100% |
| If you live outside Pune, are you willing to relocate? | 4 (6%) | select | Yes / No / I live in Pune | 100% |
| Are you willing to work from our Pune office 3 days per week? | 4 (6%) | boolean | Yes / No | 100% |
| Please upload a recent photo | 4 (6%) | file |  | 0% |
| Please share your 10-digit PAN number | 4 (6%) | text |  | 0% |
| What is your current yearly compensation? (INR) | 4 (6%) | text |  | 100% |
| What is your expected yearly compensation? (INR) | 4 (6%) | text |  | 100% |
| Do you have any relatives currently employed by Entrata? Relatives would include a spouse or civil u | 4 (6%) | boolean | Yes / No | 100% |
| If you answered "Yes" to having a relative currently employed at Entrata, please share the name and  | 4 (6%) | textarea |  | 0% |
| Current Compensation | 3 (4%) | text 2, textarea 1 |  | 100% |
| Notice Period | 3 (4%) | select 2, text 1 | 90 days or less / 60 days or less / 45 days or less / 30 days or less / 15 days or less / Immediately available | 100% |
| What’s your current salary? (in lakhs per annum) | 3 (4%) | text |  | 0% |

**How each kind is drawn** (live page: element, then its two wrappers)

| Kind | Element | Wrappers | Dropdown: how it opens → option element in list |
|---|---|---|---|
| text | `input[type=text]` ×157<br>`input[type=text].card-field-input` ×29<br>`input[type=text].location-input` ×1 | `div.application-field < label`<br>`div.application-field.full-width.required-field < div`<br>`div.application-field.full-width < div` |  |
| email | `input[type=email]` ×25 | `div.application-field < label` |  |
| location | `input[type=text].location-input` ×25 | `div.application-field < label` |  |
| checkbox | `input[type=checkbox]` ×2 | `label < li` |  |
| textarea | `textarea.card-field-input` ×43 | `div.application-field.full-width.required-field < div`<br>`div.application-field.full-width < div` |  |
| boolean | `textarea.card-field-input` ×1 | `div.application-field.full-width.required-field < div` |  |
| select | `select` ×14<br>`input[type=checkbox]` ×1<br>`input[type=text].location-input` ×1<br>`input[type=radio]` ×1 | `div.application-dropdown < div.application-field.full-width.required-field`<br>`div.application-dropdown < div.application-field.full-width`<br>`label < li` |  |

**Userscript test (its scan today)**, against the ground truth

- Fields: 301; seen: 97%; kind right: 97%; options read, of the fields that have them: 94% (17/18)

| Miss | Truth | Saw | Times | Example |
|---|---|---|---|---|
| not seen | textarea | (not seen) | 7 | If yes, please briefly describe the type of obligation and its duration (you may |
| wrong kind | boolean | textarea | 1 | Do you have any active industry related certifications? |
| no options | boolean | textarea | 1 | Do you have any active industry related certifications? |
| not seen | select | (not seen) | 1 | I acknowledge that I do not have permission from JumpCloud or any individual Jum |
| not seen | text | (not seen) | 1 | How many years of hands-on experience do you have designing, developing, and imp |

**Recogniser test (tools/ats_fields.js)**, against the ground truth

- Fields: 301; seen: 100%; kind right: 100%; options read, of the fields that have them: 100% (19/19)


## Ashby

Forms read: 65 from the ATS's own form schema, 25 on the live page.

**Field kinds (ground truth)**

| Kind | Fields | The ATS calls it |
|---|---|---|
| text | 221 | `String` |
| boolean | 132 | `Boolean`, `ValueSelect` |
| file | 78 | `File` |
| textarea | 71 | `LongText` |
| email | 65 | `Email` |
| select | 51 | `ValueSelect` |
| location | 41 | `Location` |
| phone | 35 | `Phone` |
| url | 20 | `Url` |
| multiselect | 14 | `MultiValueSelect` |
| number | 6 | `Number` |
| date | 3 | `Date` |
| educationhistory | 1 | `EducationHistory` |

**Questions that repeat** (in at least 5% of 65 forms)

| Question | Forms | Kind | Usual options | Required |
|---|---|---|---|---|
| Resume | 63 (97%) | file |  | 92% |
| Email | 62 (95%) | email |  | 100% |
| Name | 37 (57%) | text |  | 100% |
| Phone Number | 29 (45%) | phone 26, text 3 |  | 90% |
| Location | 23 (35%) | location |  | 96% |
| LinkedIn Profile | 23 (35%) | text 16, url 5, textarea 2 |  | 74% |
| LinkedIn | 13 (20%) | url 3, text 10 |  | 54% |
| Full Name | 12 (18%) | text |  | 100% |
| Cover Letter | 10 (15%) | file 9, textarea 1 |  | 0% |
| Phone | 8 (12%) | phone 7, text 1 |  | 75% |
| Preferred Name | 8 (12%) | text |  | 12% |
| Current location | 6 (9%) | location 5, select 1 | Pune / Other | 100% |
| Are you legally authorized to work in the United States? * | 5 (8%) | boolean 4, textarea 1 | Yes / No | 100% |
| GitHub | 4 (6%) | url 2, text 2 |  | 25% |
| Pronouns | 4 (6%) | text 3, select 1 | He/him / She/her / They/them / Xe/xem / Ze/hir / Ey/em / Hir/hir / Fae/faer / … | 0% |
| Preferred First Name | 4 (6%) | text |  | 50% |
| LinkedIn Profile URL | 4 (6%) | url 2, text 2 |  | 100% |
| What is your notice period? | 4 (6%) | text 1, select 1, textarea 2 | Available immediately / 1-2 weeks / 3-4 weeks / 5+ weeks | 100% |
| Will you now or in the future require sponsorship for employment visa status? | 4 (6%) | boolean | Yes / No | 100% |
| Full Legal Name | 4 (6%) | text |  | 100% |
| LinkedIn URL | 3 (5%) | text |  | 67% |
| Legal Name | 3 (5%) | text |  | 100% |
| First Name | 3 (5%) | text |  | 100% |
| Last Name | 3 (5%) | text |  | 100% |
| Current Company | 3 (5%) | text |  | 67% |
| Email Address | 3 (5%) | email |  | 100% |
| Where are you currently located? | 3 (5%) | location |  | 100% |

**How each kind is drawn** (live page: element, then its two wrappers)

| Kind | Element | Wrappers | Dropdown: how it opens → option element in list |
|---|---|---|---|
| text | `input[type=text].ashby-application-form-input-text` ×56<br>`input[type=file]` ×23 | `div < div.ashby-application-form-field-entry`<br>`div[role=presentation] < div.ashby-application-form-autofill-pane`<br>`div[role=presentation] < div` |  |
| email | `input[type=email].ashby-application-form-input-text` ×25 | `div < div.ashby-application-form-field-entry` |  |
| phone | `input[type=tel].ashby-application-form-input-text` ×15 | `div.ashby-application-form-field-entry < div` |  |
| url | `input[type=url].ashby-application-form-input-text` ×5 | `div < div.ashby-application-form-field-entry` |  |
| textarea | `textarea.ashby-application-form-input-textarea` ×27 | `div.ashby-application-form-field-entry < div` |  |
| location | `input[role=combobox]` ×15 | `div < div.ashby-application-form-field-entry` | `nothing -> - in -` ×15 |
| number | `input[type=number].ashby-application-form-input-text` ×3 | `div.ashby-application-form-field-entry < div` |  |
| date | `input[type=text].ashby-application-form-input-date` ×1 | `div.react-datepicker__input-container < div.react-datepicker-wrapper` |  |
| boolean | `input[type=text].ashby-application-form-input-text` ×1 | `div < div.ashby-application-form-field-entry` |  |
| select | `input[role=combobox]` ×1<br>`input[type=text].ashby-application-form-input-text` ×1 | `div < fieldset`<br>`div < div.ashby-application-form-field-entry` | `nothing -> - in -` ×1 |

**Userscript test (its scan today)**, against the ground truth

- Fields: 213; seen: 88%; kind right: 87%; options read, of the fields that have them: 97% (32/33)

| Miss | Truth | Saw | Times | Example |
|---|---|---|---|---|
| not seen | location | (not seen) | 15 | Location |
| not seen | boolean | (not seen) | 9 | Do you have hands-on experience validating at least one significant data or plat |
| not seen | date | (not seen) | 1 | If you are on a visa, when does this expire? |
| not seen | select | (not seen) | 1 | How did you hear about this oppportunity? |
| wrong kind | select | text | 1 | Where did you find our job posting? |
| no options | select | text | 1 | Where did you find our job posting? |

**Recogniser test (tools/ats_fields.js)**, against the ground truth

- Fields: 213; seen: 100%; kind right: 100%; options read, of the fields that have them: 100% (43/43)


## Workable

Forms read: 66 from the ATS's own form schema, 25 on the live page.

**Field kinds (ground truth)**

| Kind | Fields | The ATS calls it |
|---|---|---|
| text | 351 | `text` |
| textarea | 89 | `paragraph` |
| boolean | 89 | `boolean`, `dropdown` |
| number | 88 | `number` |
| date | 85 | `date` |
| file | 73 | `file` |
| email | 66 | `email` |
| phone | 64 | `phone` |
| select | 22 | `multiple/single`, `dropdown` |
| multiselect | 10 | `multiple/many` |

**Questions that repeat** (in at least 5% of 66 forms)

| Question | Forms | Kind | Usual options | Required |
|---|---|---|---|---|
| First name | 66 (100%) | text |  | 100% |
| Last name | 66 (100%) | text |  | 100% |
| Email | 66 (100%) | email |  | 100% |
| Resume | 66 (100%) | file |  | 100% |
| Phone | 64 (97%) | phone |  | 94% |
| What’s your current salary? (in lakhs per annum) | 32 (48%) | number |  | 100% |
| How many days is your notice period? | 32 (48%) | number |  | 100% |
| Address | 25 (38%) | text |  | 56% |
| Summary | 23 (35%) | textarea |  | 0% |
| Start date | 22 (33%) | date |  | 0% |
| End date | 22 (33%) | date |  | 0% |
| Title | 22 (33%) | text |  | 100% |
| Company | 22 (33%) | text |  | 0% |
| Industry | 22 (33%) | text |  | 0% |
| I currently work here | 22 (33%) | boolean |  | 0% |
| School | 20 (30%) | text |  | 100% |
| Field of study | 20 (30%) | text |  | 0% |
| Degree | 20 (30%) | text |  | 0% |
| Cover letter | 13 (20%) | textarea |  | 0% |
| Headline | 9 (14%) | text |  | 33% |
| Photo | 7 (11%) | file |  | 14% |
| What is your notice period (in Weeks)? | 6 (9%) | number 1, text 4, select 1 | 0-2 weeks / 30 days / 60 days / 60+ days | 100% |
| Current salary | 4 (6%) | number 3, text 1 |  | 100% |
| Notice period ? | 4 (6%) | textarea 1, number 1, select 1, text 1 | 0-15 Days / 1 Month / 2 Months / >2 Months | 100% |
| Expected Salary Range | 4 (6%) | text |  | 0% |
| Expected CTC | 3 (5%) | number 2, textarea 1 |  | 100% |
| Expected Salary | 3 (5%) | number 1, text 2 |  | 100% |

**How each kind is drawn** (live page: element, then its two wrappers)

| Kind | Element | Wrappers | Dropdown: how it opens → option element in list |
|---|---|---|---|
| text | `input[type=text]` ×131 | `div < div` |  |
| email | `input[type=email]` ×25 | `div < div` |  |
| phone | `input[type=tel].iti__tel-input` ×24 | `div.iti.iti--input-container.iti--has-country-selector.iti--show-flags < div` |  |
| textarea | `textarea[type=text]` ×66<br>`input[type=text]` ×1 | `div < div` |  |
| select | `div[role=radio].styles--fxWsq` ×13<br>`input[type=text][role=combobox]` ×9 | `label.styles---EZXP[role=presentation] < fieldset.styles--VaIjV[role=radiogroup]`<br>`div < div` | `press -> li[role=option] in ul[role=listbox]` ×9 |
| boolean | `div[role=radio].styles---EZXP` ×53<br>`input[type=text][role=combobox]` ×11 | `fieldset.styles--VaIjV[role=radiogroup] < div.styles--Bnumk`<br>`div < div` | `press -> li[role=option] in ul[role=listbox]` ×11 |
| number | `input[type=text]` ×19 | `div < div` |  |
| date | `input[type=text]` ×1 | `div < div` |  |
| multiselect | `div[role=checkbox]` ×10 | `label.styles---EZXP < div[role=group]` |  |

**Userscript test (its scan today)**, against the ground truth

- Fields: 363; seen: 95%; kind right: 92%; options read, of the fields that have them: 69% (66/96)

| Miss | Truth | Saw | Times | Example |
|---|---|---|---|---|
| not seen | text | (not seen) | 19 | Address |
| no options | boolean | combobox | 11 | Are you a citizen of the United States? |
| wrong kind | multiselect | checkbox | 10 | Which analytical deliverables have you created or reviewed professionally? Selec |
| no options | multiselect | checkbox | 10 | Which analytical deliverables have you created or reviewed professionally? Selec |
| no options | select | combobox | 9 | If selected when can you join BestEx Research? |

**Recogniser test (tools/ats_fields.js)**, against the ground truth

- Fields: 363; seen: 100%; kind right: 100%; options read, of the fields that have them: 100% (96/96)


## Smartrecruiters

Forms read: 0 from the ATS's own form schema, 20 on the live page.

**Questions that repeat** (in at least 5% of 20 forms)

| Question | Forms | Kind | Usual options | Required |
|---|---|---|---|---|
| Choose a file or drop it here | 20 (100%) | file |  | 0% |
| First name* | 20 (100%) | text |  | 100% |
| Last name* | 20 (100%) | text |  | 100% |
| Email* | 20 (100%) | text |  | 100% |
| Confirm your email* | 20 (100%) | text |  | 100% |
| Country code | 20 (100%) | select |  | 0% |
| Phone number | 20 (100%) | text |  | 75% |
| City* | 19 (95%) | select |  | 63% |
| Let the company know about your interest working there | 19 (95%) | textarea |  | 0% |
| LinkedIn | 18 (90%) | text |  | 6% |
| Website | 16 (80%) | text |  | 0% |
| Facebook | 15 (75%) | text |  | 0% |
| X (fka Twitter) | 15 (75%) | text |  | 0% |

**How each kind is drawn** (live page: element, then its two wrappers)

| Kind | Element | Wrappers | Dropdown: how it opens → option element in list |
|---|---|---|---|
| text | `input[type=text].c-spl-input` ×104<br>`input[type=email].c-spl-input` ×40<br>`input[type=tel].c-spl-input` ×20 | `div.c-spl-input-wrapper < div.c-spl-input-grid` |  |
| select | `input[type=text][role=combobox].c-spl-input` ×20<br>`button[role=combobox].c-spl-select-field` ×20 | `div.c-spl-input-wrapper < div.c-spl-input-grid`<br>`spl-dropdown.c-spl-select < spl-internal-form-field` | `nothing -> - in -` ×20<br>`press -> div.c-spl-dropdown-item[role=option] in -` ×20 |
| textarea | `textarea.c-spl-textarea.c-spl-textarea--none` ×19 | `div.c-spl-textarea-wrapper < spl-internal-form-field` |  |

**Userscript test (its scan today)**, against the ground truth

- Fields: 223; seen: 100%; kind right: 100%; options read, of the fields that have them: – (0/0)

