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
