// Per-ATS field recogniser (#290 survey). Run on an ATS application page:
//   await (<this file's text>)('ashby')
// Returns one entry per question: {question, kind, options, required, control, how}.
//   kind: text | textarea | number | email | phone | url | date | file | select | multiselect
//         | boolean | checkbox | typeahead (options come only from typing: location, school)
//   how:  the pattern that recognised it (documented in docs/ats_field_patterns.md)
// Reads only: dropdowns are opened and closed again (Escape), nothing is chosen or typed.
async (ats) => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const clean = (s) => (s || '').replace(/[✱*]+\s*$/, '').replace(/\s+/g, ' ').trim();
  const text = (e) => clean(e ? (e.innerText || e.textContent) : '');
  const shown = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const byIds = (ids) => clean((ids || '').split(/\s+/).map((i) => text(document.getElementById(i))).join(' '));
  const press = (x) => { for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'])
    x.dispatchEvent(new MouseEvent(t, { bubbles: true, cancelable: true, button: 0 })); };
  const deep = (root, out = []) => { for (const e of root.querySelectorAll('*')) { out.push(e); if (e.shadowRoot) deep(e.shadowRoot, out); } return out; };
  const optsNow = () => deep(document).filter((o) => o.matches('[role=option]') && shown(o));
  // A dropdown drawn by script: open it as a click does, read the options that appear, close it.
  // None appear: it is a typeahead (its options come from what is typed).
  const peek = async (ctl, opener) => {
    const before = new Set(optsNow());
    const tries = [() => press(opener || ctl),  // react-select, Workable, SmartRecruiters
      () => { ctl.focus(); ctl.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', code: 'ArrowDown', keyCode: 40, bubbles: true })); },  // Ashby
      () => { const b = ctl.parentElement && ctl.parentElement.querySelector('button'); if (b) press(b); }];  // a toggle button beside it
    let got = [];
    for (const go of tries) {
      go();
      for (let i = 0; i < 8 && !got.length; i++) { await sleep(100); got = optsNow().filter((o) => !before.has(o)); }
      if (got.length) break;
    }
    ctl.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', keyCode: 27, bubbles: true }));
    if (ctl.blur) ctl.blur();
    await sleep(100);
    return got.map(text).filter(Boolean);
  };
  const inputKind = (i) => ({ email: 'email', tel: 'phone', url: 'url', number: 'number', date: 'date', file: 'file' })[i.type] || 'text';
  const out = [];
  const add = (f) => { if (f.question || f.kind === 'file') out.push({ options: [], required: false, ...f }); };

  if (ats === 'greenhouse') {
    // One block per question. Title: its <label> (or a fieldset's <legend>); "*" in a span = required.
    //   .input-wrapper      > label + input.input / textarea.input   (text, phone with .iti flag picker)
    //   .select__container  > label.select__label + react-select: input.select__input[role=combobox]
    //                         options: press .select__control -> div.select__option[role=option]
    //                         in div.select__menu-list[role=listbox]; none = typeahead (location)
    //   fieldset            > legend + input[type=checkbox] each with label[for]  (multi-select)
    //   .checkbox__wrapper  > input[type=checkbox] + label[for]   (one box: consent)
    //   fieldset holding its own wrappers (phone: country react-select + tel box): each wrapper is a question
    const composite = (fs) => !!(fs && fs.querySelector('.select__container, .input-wrapper'));
    for (const b of document.querySelectorAll('.input-wrapper, .select__container, fieldset, .checkbox__wrapper')) {
      if (b.tagName === 'FIELDSET' && composite(b)) continue;
      const fs = b.parentElement && b.parentElement.closest('fieldset');
      if (fs && !composite(fs)) continue;
      const lab = b.querySelector(':scope > label, :scope > legend, legend');
      const q = text(lab);
      const req = !!(lab && lab.querySelector('span[aria-hidden="true"]')) || !!b.querySelector('[aria-required="true"], [required]');
      const sel = b.querySelector('input.select__input');
      if (sel) {
        const multi = !!b.querySelector('.select__value-container--is-multi');
        const opts = await peek(sel, b.querySelector('.select__control'));
        add({ question: q, kind: opts.length ? (multi ? 'multiselect' : (opts.length === 2 && /^yes$/i.test(opts[0]) && /^no$/i.test(opts[1]) ? 'boolean' : 'select')) : 'typeahead',
          options: opts, required: req, control: '#' + sel.id, how: 'greenhouse react-select' });
        continue;
      }
      const boxes = [...b.querySelectorAll('input[type=checkbox]')];
      if (boxes.length) {
        const lbl = (x) => text(document.querySelector(`label[for="${CSS.escape(x.id)}"]`));
        add({ question: b.tagName === 'FIELDSET' ? q : lbl(boxes[0]), kind: boxes.length > 1 ? 'multiselect' : 'checkbox',
          options: boxes.length > 1 ? boxes.map(lbl) : [], required: req, control: '#' + boxes[0].id, how: 'greenhouse checkbox' });
        continue;
      }
      const ta = b.querySelector('textarea'), inp = b.querySelector('input:not([type=hidden]):not(.iti__search-input)');
      const c = ta || inp;
      if (c) add({ question: q, kind: ta ? 'textarea' : (c.closest('.iti') ? 'phone' : inputKind(c)), required: req, control: '#' + c.id, how: 'greenhouse input' });
    }
  } else if (ats === 'lever') {
    // Server-drawn. Block: li.application-question (standard fields, cards, EEO).
    //   title: .application-label (custom cards: .application-label .text); "✱" span.required = required
    //   select (native) | ul > li > label > input[type=radio] + span.application-answer-alternative
    //   | input[type=checkbox] (one = consent, many = multi) | textarea.card-field-input | input
    //   location: input.location-input (typeahead, options in .dropdown-results)
    for (const b of document.querySelectorAll('li.application-question, .application-additional')) {
      const lab = b.querySelector('.application-label .text, .application-label');
      let q = text(lab);
      const req = !!b.querySelector('.required') || !!b.querySelector('[required]');
      const sel = b.querySelector('select'), radios = [...b.querySelectorAll('input[type=radio]')];
      const boxes = [...b.querySelectorAll('input[type=checkbox]')], ta = b.querySelector('textarea');
      const inp = b.querySelector('input[type=text], input[type=email], input[type=tel], input[type=url], input[type=number], input:not([type])');
      const alt = (x) => text(x.closest('label') && x.closest('label').querySelector('.application-answer-alternative')) || x.value;
      if (b.classList.contains('application-additional') && !q) q = text(b.querySelector('label, .application-label'));
      if (sel) {
        const opts = [...sel.options].filter((o) => o.value).map((o) => clean(o.text));
        add({ question: q, kind: 'select', options: opts, required: req, control: `select[name="${sel.name}"]`, how: 'lever select' });
      } else if (radios.length) {
        const opts = radios.map(alt);
        add({ question: q, kind: opts.length === 2 && /^yes$/i.test(opts[0]) && /^no$/i.test(opts[1]) ? 'boolean' : 'select', options: opts,
          required: req, control: `input[name="${radios[0].name}"]`, how: 'lever radios' });
      } else if (boxes.length) {
        add({ question: q || alt(boxes[0]), kind: boxes.length > 1 ? 'multiselect' : 'checkbox', options: boxes.length > 1 ? boxes.map(alt) : [],
          required: req, control: `input[name="${boxes[0].name}"]`, how: 'lever checkboxes' });
      } else if (b.querySelector('input[type=file]')) {
        add({ question: q, kind: 'file', control: 'input[type=file]', how: 'lever file' });
      } else if (ta) {
        add({ question: q, kind: 'textarea', required: req, control: `textarea[name="${ta.name}"]`, how: 'lever textarea' });
      } else if (inp) {
        add({ question: q, kind: inp.classList.contains('location-input') ? 'typeahead' : inputKind(inp), required: req,
          control: `input[name="${inp.name}"]`, how: 'lever input' });
      }
    }
  } else if (ats === 'ashby') {
    // Block: .ashby-application-form-field-entry[data-field-path]; title: label.ashby-application-form-question-title
    // (its for= is the field path, which a combobox does not carry as id: read the block's title).
    //   ._required_ class on the title = required
    //   .ashby-application-form-input-yesno > button[data-option=yes|no][aria-pressed]   (boolean)
    //   .ashby-application-form-input-radio-group-option > input[type=radio] + label     (select)
    //   .ashby-application-form-input-checkbox-group-option > input[type=checkbox] + label (multiselect)
    //   input.ashby-application-form-input-autocomplete[role=combobox]  location: typeahead
    //   other [role=combobox]: press -> [role=option]                       (select)
    //   input.ashby-application-form-input-text[type=...] / textarea.ashby-application-form-input-textarea
    //   a long pick-list: fieldset._fieldEntry_ > title + the same autocomplete; ArrowDown opens it
    //   (.ashby-application-form-input-autocomplete-popup-result[role=option])
    const blocks = [...document.querySelectorAll('.ashby-application-form-field-entry, fieldset')]
      .filter((b) => b.querySelector(':scope > .ashby-application-form-question-title'));
    for (const b of blocks) {
      const lab = b.querySelector('.ashby-application-form-question-title');
      const q = text(lab);
      const req = !!(lab && /_required_/.test(lab.className)) || !!b.querySelector('[required]');
      const path = b.getAttribute('data-field-path') || (lab && lab.getAttribute('for'));
      const at = b.getAttribute('data-field-path') ? `[data-field-path="${path}"]` : `fieldset:has(> label[for="${path}"])`;
      const yn = b.querySelector('.ashby-application-form-input-yesno');
      const radios = [...b.querySelectorAll('.ashby-application-form-input-radio-group-option')];
      const boxes = [...b.querySelectorAll('.ashby-application-form-input-checkbox-group-option')];
      const combo = b.querySelector('[role=combobox]');
      const lbl = (o) => text(o.querySelector('label'));
      if (yn) add({ question: q, kind: 'boolean', options: [...yn.querySelectorAll('button[data-option]')].map(text), required: req,
        control: `${at} button[data-option]`, how: 'ashby yesno buttons' });
      else if (radios.length) add({ question: q, kind: 'select', options: radios.map(lbl), required: req,
        control: `${at} input[type=radio]`, how: 'ashby radio group' });
      else if (boxes.length) add({ question: q, kind: 'multiselect', options: boxes.map(lbl), required: req,
        control: `${at} input[type=checkbox]`, how: 'ashby checkbox group' });
      else if (combo) {
        const opts = /location/i.test(path || '') ? [] : await peek(combo);
        add({ question: q, kind: opts.length ? 'select' : 'typeahead', options: opts, required: req,
          control: `${at} [role=combobox]`, how: opts.length ? 'ashby pick-list (autocomplete, ArrowDown)' : 'ashby location autocomplete' });
      } else if (b.querySelector('input[type=file]')) add({ question: q, kind: 'file', control: `${at} input[type=file]`, how: 'ashby file' });
      else {
        const c = b.querySelector('textarea, input:not([type=hidden])');
        if (c && c.type === 'checkbox') add({ question: q || text(b), kind: 'checkbox', required: req, control: `${at} input`, how: 'ashby one checkbox' });
        else if (c) add({ question: q, kind: c.tagName === 'TEXTAREA' ? 'textarea' : inputKind(c), required: req, control: `${at} ${c.tagName.toLowerCase()}`, how: 'ashby input' });
      }
    }
  } else if (ats === 'workable') {
    // Every control names its title with aria-labelledby="<id>_label ..." (first id = the question).
    //   input/textarea[data-ui][aria-labelledby]                         text kinds
    //   div[data-input-type=select] input[role=combobox][readonly]       select: press -> li[role=option]
    //                                                                   in ul#<aria-controls>[role=listbox]
    //   fieldset[role=radiogroup][aria-labelledby] > div[role=radio] (span text)   select / boolean
    //   div[role=group][aria-labelledby] > div[role=checkbox]            multiselect
    //   div[role=checkbox] alone                                         checkbox (consent)
    //   input[type=tel].iti__tel-input                                    phone with country picker
    const done = new Set();
    for (const g of document.querySelectorAll('fieldset[role=radiogroup], [role=radiogroup]')) {
      const rs = [...g.querySelectorAll('[role=radio]')];
      rs.forEach((r) => done.add(r));
      const opts = rs.map((r) => text(r));
      const q = byIds((g.getAttribute('aria-labelledby') || '').split(/\s+/)[0]) || byIds((rs[0] && rs[0].getAttribute('aria-labelledby') || '').split(/\s+/)[0]);
      add({ question: q, kind: opts.length === 2 && opts.every((o) => /^(yes|no)$/i.test(o)) ? 'boolean' : 'select', options: opts,
        required: rs.some((r) => r.getAttribute('aria-required') === 'true'), control: 'fieldset[role=radiogroup] [role=radio]', how: 'workable radiogroup' });
    }
    for (const g of document.querySelectorAll('[role=group]')) {
      const cs = [...g.querySelectorAll('[role=checkbox]')];
      if (!cs.length) continue;
      cs.forEach((c) => done.add(c));
      const opts = cs.map((c) => byIds((c.getAttribute('aria-labelledby') || '').split(/\s+/).slice(1).join(' ')) || text(c));
      const q = byIds((g.getAttribute('aria-labelledby') || '').split(/\s+/)[0]) || byIds((cs[0].getAttribute('aria-labelledby') || '').split(/\s+/)[0]);
      add({ question: q, kind: 'multiselect', options: opts, required: cs.some((c) => c.getAttribute('aria-required') === 'true'),
        control: '[role=group] [role=checkbox]', how: 'workable checkbox group' });
    }
    for (const c of document.querySelectorAll('[role=checkbox]')) {
      if (done.has(c)) continue;
      add({ question: byIds(c.getAttribute('aria-labelledby')) || text(c.parentElement), kind: 'checkbox',
        required: c.getAttribute('aria-required') === 'true', control: '#' + c.id, how: 'workable one checkbox' });
    }
    for (const c of document.querySelectorAll('input[aria-labelledby], textarea[aria-labelledby]')) {
      if (c.type === 'radio' || c.type === 'checkbox' || c.getAttribute('aria-hidden') === 'true') continue;
      const q = byIds(c.getAttribute('aria-labelledby').split(/\s+/)[0]);
      const req = c.getAttribute('aria-required') === 'true' || c.required;
      if (c.getAttribute('role') === 'combobox') {
        const opts = await peek(c, c.closest('[data-role=illustrated-input]') || c);
        add({ question: q, kind: !opts.length ? 'typeahead' : (opts.length === 2 && opts.every((o) => /^(yes|no)$/i.test(o)) ? 'boolean' : 'select'),
          options: opts, required: req, control: '#' + c.id, how: 'workable combobox' });
      } else add({ question: q, kind: c.tagName === 'TEXTAREA' ? 'textarea' : (c.type === 'file' ? 'file' : inputKind(c)), required: req,
        control: '#' + c.id, how: 'workable input' });
    }
  } else if (ats === 'smartrecruiters') {
    // Web components (open shadow roots): spl-internal-form-field > label.c-spl-form-field-label[for]
    //   (".c-spl-form-field-required-mark" = required) or the control's own aria-label.
    //   input.c-spl-input / textarea.c-spl-textarea                 text kinds
    //   button.c-spl-select-field[role=combobox] in spl-dropdown    select: press -> .c-spl-dropdown-item[role=option]
    //   input.c-spl-input[role=combobox]                            typeahead (city)
    for (const ff of deep(document).filter((e) => e.tagName === 'SPL-INTERNAL-FORM-FIELD')) {
      const lab = ff.querySelector('label.c-spl-form-field-label');
      const c = ff.querySelector('button[role=combobox], input:not([type=hidden]), textarea');
      if (!c) continue;
      const q = clean(lab ? (text(lab.querySelector('.c-spl-form-field-label-required-group')) || text(lab)) : c.getAttribute('aria-label'));
      const req = !!(lab && lab.querySelector('.c-spl-form-field-required-mark')) || c.getAttribute('aria-required') === 'true';
      if (c.tagName === 'BUTTON') {
        const opts = await peek(c);
        add({ question: q, kind: 'select', options: opts, required: req, control: '#' + c.id, how: 'smartrecruiters spl-dropdown' });
      } else if (c.getAttribute('role') === 'combobox') add({ question: q, kind: 'typeahead', required: req, control: '#' + c.id, how: 'smartrecruiters autocomplete' });
      else add({ question: q, kind: c.tagName === 'TEXTAREA' ? 'textarea' : inputKind(c), required: req, control: '#' + c.id, how: 'smartrecruiters input' });
    }
  }
  return out;
}
