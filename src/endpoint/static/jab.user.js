// ==UserScript==
// @name         Job Bot autofill
// @namespace    job-application-bot
// @version      1.10.10
// @description  Fills ATS application forms from the job bot's answers (#154). Never submits.
// @match        *://*/*
// @grant        GM_xmlhttpRequest
// @grant        GM_registerMenuCommand
// @grant        GM_getValue
// @grant        GM_setValue
// @connect      __JAB_HOST__
// @run-at       document-start
// @downloadURL  __JAB_ENDPOINT__/autofill/jab.user.js
// @updateURL    __JAB_ENDPOINT__/autofill/jab.user.js
// ==/UserScript==

/*
 * How it works (docs/autofill.md):
 *  - The Telegram Apply button opens the posting with #jab=<job_id>. That tag
 *    starts autofill for this tab; without it, an "Autofill" button appears
 *    on pages with a form, and nothing happens until it is pressed.
 *  - It is installed for every site but acts only: on a tagged page (any
 *    site), on a known ATS, or on a page that looks like a job application
 *    (a resume upload, or "apply" and a form). Elsewhere it does nothing
 *    beyond its menu item, and sends nothing unless asked.
 *  - Every visible, still-empty field is described (label, surrounding text,
 *    type, options) and sent to the endpoint, which answers each one.
 *  - Known answers are typed in, the tailored resume PDF is attached, and
 *    anything unknown or worth checking is outlined. Pages that appear later
 *    (Workday's next step) are filled as they appear.
 *  - It never clicks a submit button, never presses Enter, never touches a
 *    field that already has a value.
 *  - Opened from Telegram on LinkedIn or Naukri, it only remembers the job
 *    (30 minutes) and has the endpoint save that job's resume to Downloads;
 *    the company site you reach from there is then filled for that job.
 *  - When you press Submit (or Next on a multi-page form), it reads what each
 *    field now holds and sends it to /autofill/learn, so an answer you typed
 *    or corrected is used next time. It doesn't delay or block the submit.
 */
(function () {
  'use strict';

  const ENDPOINT = '__JAB_ENDPOINT__';
  // Set by the auto-apply bot (src/autoapply) before it injects this script into
  // LinkedIn's Easy Apply dialog: { jobId, scope }. Only the dialog is read and
  // filled; the bot itself presses Next / Review / Submit.
  const AUTO = window.__jabAutoApply || null;
  // Auto-apply: LinkedIn pre-fills answers the operator gave before. Where an answer
  // is stored, it replaces LinkedIn's; where none is, LinkedIn's stays. The resume
  // is the bot's job (it uploads the tailored PDF through the file picker).
  const OVERWRITE = !!(AUTO && AUTO.overwrite);
  const NO_FILES = !!(AUTO && AUTO.noFiles);
  // Auto-apply, operator's rule: never skip a job over a question. A required
  // question with no stored answer gets a default (reported to the operator,
  // never learned): ability / willingness -> Yes; a declaration that would be
  // false if guessed (convictions, clearances, dismissals, relatives) -> No;
  // a "how many years" number -> total experience.
  const NEVER_SKIP = !!(AUTO && AUTO.neverSkip);
  window.__jabFallbacks = window.__jabFallbacks || [];
  window.__jabDoubts = window.__jabDoubts || [];
  // Embargoed countries ("Are you located in / a citizen of Cuba, Iran, North Korea...?"): No.
  // A non-compete or a past job at this company: No (a guessed Yes would be a false declaration).
  const RISKY = /\b(cuba|iran|north korea|dprk|syria|crimea|belarus)\b|embargo|export control|non.?compete|non.?solicit|agreement or obligation|previously (been )?(employed|worked)|(worked|employed) (here|for us|with us) before|former employee|ex.?employee|convict|criminal|felony|offen[cs]e|arrest|security clearance|clearance|terminat|dismiss|fired|debar|sanction|blacklist|conflict of interest|relative|related to|family member|disciplinary|lawsuit|litigation|bankrupt/i;
  const PRIVATE = /disab|veteran|ethnic|race|hispanic|latin[oax]|religio|sexual orientation|gender identity|pronoun/i;
  const PREFER_NOT = /prefer not|decline|don.?t wish|do not wish|rather not|not to (say|disclose|answer)/i;

  // Kept in step with matcher._SCALE_RANK / scale_pick.
  const SCALE_RANK = {
    'none': 0, 'no experience': 0, 'no knowledge': 0, 'no exposure': 0, 'not familiar': 0, 'never used': 0,
    'poor': 1, 'beginner': 1, 'novice': 1, 'basic': 1, 'elementary': 1, 'limited': 1, 'low': 1,
    'basic knowledge': 1, 'fundamental awareness': 1, 'awareness': 1,
    'fair': 2, 'average': 2, 'intermediate': 2, 'moderate': 2, 'medium': 2, 'working knowledge': 2,
    'conversational': 2, 'familiar': 2, 'satisfactory': 2,
    'good': 3, 'proficient': 3, 'competent': 3, 'advanced': 3, 'high': 3, 'professional': 3, 'strong': 3,
    'hands on experience': 3, 'hands on': 3, 'skilled': 3,
    'very good': 3.5, 'very strong': 3.5,
    'excellent': 4, 'expert': 4, 'master': 4, 'very high': 4, 'outstanding': 4, 'fluent': 4,
    'native': 4, 'native or bilingual': 4,
  };
  const MONEY = /\b(e?ctc|salary|compensation|package|pay|stipend|lpa|inr)\b/i;
  function scalePick(real) {
    if (real.length < 3) return null;
    const nums = real.map((o) => String(o).match(/^\s*(\d+)\s*(?:[-–:.]\s*\D.*)?$/));
    let ranked;
    if (nums.every(Boolean)) {
      const vals = nums.map((m) => parseInt(m[1], 10));
      if (new Set(vals).size !== vals.length || Math.max(...vals) - Math.min(...vals) !== vals.length - 1) return null;
      ranked = vals.map((v, i) => [v, real[i]]);
    } else {
      const key = (o) => String(o).toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
      const ranks = real.map((o) => SCALE_RANK[key(o)]);
      if (ranks.some((r) => r === undefined) || new Set(ranks).size !== ranks.length) return null;
      ranked = ranks.map((r, i) => [r, real[i]]);
    }
    ranked.sort((a, b) => a[0] - b[0]);
    return ranked[ranked.length - 2][1];
  }
  function yearsIn(option, years) {
    const o = String(option).toLowerCase();
    if (!/\b(years?|yrs?)\b|\d\s*\+/.test(o)) return false;
    let m;
    if ((m = o.match(/(\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(\d+(?:\.\d+)?)/))) return years >= +m[1] && years <= +m[2];
    if ((m = o.match(/(?:less than|under|below|fewer than)\s*(\d+(?:\.\d+)?)/))) return years < +m[1];
    if ((m = o.match(/(\d+(?:\.\d+)?)\s*\+|(?:more than|over|above|at least)\s*(\d+(?:\.\d+)?)/))) {
      return years >= +(m[1] || m[2]);
    }
    return false;
  }
  // No guess: the question goes to the operator as it is (its options as buttons), and the job
  // waits for the answer. Operator's rule (#290): guess only what is safe to guess.
  const ASK = { ask: true };
  // Yes is guessed only for willingness, ability and consent: a "Yes" to a question about a fact
  // ("Are you a current employee?", "Do you hold a certification?") would be a made-up claim.
  const WILLING = /^\s*(are you |would you be |will you be |would you |will you |do you |can you |could you )?(willing|open to|comfortable|ready to|able to|available to|happy to|okay with|ok with|agree|consent|acknowledge|accept|relocate|commute|join)\b|^\s*(can|could) you (join|start|work|relocate|commute)\b|^\s*(i )?(agree|consent|acknowledge|accept|confirm|declare)\b/i;
  // "Have you been employed by Yext in the past?": a past job at THIS company (No). Only when
  // the question names the job's company or "us" -- "worked with Spark before" is a skill.
  function pastEmployerHere(q) {
    const m = q.match(/\b(?:employed|worked)\s+(?:by|at|for)\s+([^?,]{1,60})/i);
    if (!m) return false;
    const who = m[1].toLowerCase();
    if (/^(us|this (company|organi[sz]ation|firm|employer))\b/.test(who)) return true;
    const words = String(window.__jabCompany || '').toLowerCase().split(/[^a-z0-9]+/)
      .filter((w) => w.length >= 3 && !/^(inc|ltd|llc|the|and|pvt|private|limited|technologies|solutions|group)$/.test(w));
    return words.some((w) => new RegExp('\\b' + w + '\\b').test(who));
  }

  function fallbackValue(question, kind, options, years) {
    const q = question || '';
    const real = (options || []).filter((o) => o && !PLACEHOLDER.test(o));
    const find = (re) => real.find((o) => re.test(o));
    // A follow-up ("If yes, which visa?", "If you answered yes above, explain"): its No-side
    // answer (N/A), never a Yes of its own.
    if (/^\s*if (yes|so|applicable)\b|^\s*if you (answered|selected|said|chose) ["']?yes/i.test(q)) {
      if (real.length) return find(/^(n\/?a|not applicable|none|no)\b/i) || ASK;
      return kind === 'textarea' || kind === 'text' || !kind ? 'N/A' : ASK;
    }
    // Visas and work rights depend on the country: the matcher's rule answers them; here, ask.
    if (/sponsor|authori[sz]|eligib|right to work|legally (able|permitted)|work permit|visa/i.test(q)) return ASK;
    // Private questions: "prefer not to say" (else No). Declarations that a guessed Yes would make
    // false (convictions, a non-compete, a past job here, embargoed countries...): No.
    if (PRIVATE.test(q)) return real.length ? (find(PREFER_NOT) || find(/^\s*no\b/i) || ASK) : ASK;
    if (RISKY.test(q) || pastEmployerHere(q)) return real.length ? (find(/^\s*no\b/i) || ASK) : (kind === 'checkbox' ? ASK : 'No');
    if (MONEY.test(q)) return ASK;  // a salary is never guessed (a 0 CTC was once sent)
    if (real.length) {
      // Year ranges ("Less than 1 yr / 1-3 yrs / 3-5 yrs"): the one holding the years.
      if (/\b(years?|yrs?|experience|experiece)\b/i.test(q)) {
        const span = real.find((o) => yearsIn(o, years));
        if (span) return span;
      }
      // A scale (1-5, Beginner-Expert): one below the top.
      const scale = scalePick(real);
      if (scale) return scale;
      if (WILLING.test(q)) return find(/^\s*yes\b/i) || find(/^(i )?(agree|accept|confirm|acknowledge)/i) || ASK;
      return ASK;
    }
    if (kind === 'checkbox') return WILLING.test(q) || /\b(agree|consent|acknowledg|accept|confirm|declare|privacy|terms|certify|attest|i understand|true and (correct|accurate|complete)|best of my knowledge)\b/i.test(q) ? true : ASK;
    if (/\b(how many|number of) years\b|\byears of (experience|exp)\b/i.test(q)) return String(years);
    if (WILLING.test(q)) return 'Yes';
    return ASK;  // a fact about you, or an essay: yours to answer
  }
  const scopeRoot = () => (AUTO && AUTO.scope && document.querySelector(AUTO.scope)) || document;
  const SESSION_KEY = 'jab-session';
  const SESSION_MS = 3 * 3600 * 1000;
  const TAG = /([#&])jab=([^&]*)/;
  const PENDING = 'jab-pending';   // the job last opened from Telegram, for the site LinkedIn sends you to
  const PENDING_MS = 30 * 60 * 1000;
  const BOARD_HOSTS = /(^|\.)(linkedin\.com|naukri\.com)$/;
  const ATS_HOSTS = new RegExp('(^|\\.)(' + [
    'greenhouse\\.io', 'lever\\.co', 'ashbyhq\\.com', 'myworkdayjobs\\.com', 'myworkdaysite\\.com',
    'smartrecruiters\\.com', 'workable\\.com', 'recruitee\\.com', 'rippling\\.com', 'bamboohr\\.com',
    'eightfold\\.ai', 'keka\\.com', 'oraclecloud\\.com', 'amazon\\.jobs', 'successfactors\\.(com|eu)',
    'sapsf\\.(com|eu)', 'icims\\.com', 'taleo\\.net', 'jobvite\\.com', 'darwinbox\\.in', 'zohorecruit\\.(com|in)',
    'freshteam\\.com', 'personio\\.(de|com)', 'teamtailor\\.com', 'breezy\\.hr', 'applytojob\\.com',
    'pinpointhq\\.com', 'avature\\.net', 'phenompeople\\.com', 'ultipro\\.com', 'ukg\\.net', 'adp\\.com',
    'paylocity\\.com', 'dayforcehcm\\.com', 'turbohire\\.co', 'hire\\.trakstar\\.com', 'workforcenow\\.adp\\.com',
  ].join('|') + ')$');

  // ------------------------------------------------------------------------
  // Session: which match this tab is applying to
  // ------------------------------------------------------------------------

  function takeTag() {
    const m = location.hash.match(TAG);
    if (!m) return null;
    const id = decodeURIComponent(m[2]);
    // Drop the tag so the page's own router and analytics never see it.
    let hash = location.hash.replace(TAG, (all, sep) => (sep === '#' ? '#' : '')).replace(/^#&/, '#');
    if (hash === '#') hash = '';
    history.replaceState(history.state, '', location.pathname + location.search + hash);
    return id;
  }

  function session(tagged) {
    if (tagged) {
      const s = { jobId: tagged, at: Date.now(), opened: false };
      sessionStorage.setItem(SESSION_KEY, JSON.stringify(s));
      return s;
    }
    try {
      const s = JSON.parse(sessionStorage.getItem(SESSION_KEY) || 'null');
      if (s && Date.now() - s.at < SESSION_MS) return s;
    } catch (e) { /* a bad value is no session */ }
    return null;
  }

  function saveSession(s) {
    if (s) sessionStorage.setItem(SESSION_KEY, JSON.stringify(s));
  }

  // ------------------------------------------------------------------------
  // Endpoint
  // ------------------------------------------------------------------------

  function request(method, url, opts) {
    return new Promise((resolve, reject) => {
      GM_xmlhttpRequest(Object.assign({
        method, url, timeout: 20000,
        onload: (r) => (r.status >= 200 && r.status < 300 ? resolve(r) : reject(new Error('HTTP ' + r.status))),
        onerror: () => reject(new Error('endpoint unreachable')),
        ontimeout: () => reject(new Error('endpoint timed out')),
      }, opts || {}));
    });
  }

  async function matchFields(body) {
    const r = await request('POST', ENDPOINT + '/autofill/match', {
      headers: { 'Content-Type': 'application/json', 'X-JAB': '1' },
      data: JSON.stringify(body),
    });
    return JSON.parse(r.responseText);
  }

  async function opened(jobId) {
    const r = await request('POST', ENDPOINT + '/autofill/opened', {
      headers: { 'Content-Type': 'application/json', 'X-JAB': '1' }, data: JSON.stringify({ job_id: jobId }),
    });
    return JSON.parse(r.responseText);
  }

  async function fetchResume(url) {
    const r = await request('GET', url, { responseType: 'blob' });
    return r.response;
  }

  // ------------------------------------------------------------------------
  // Reading the form
  // ------------------------------------------------------------------------

  // Whitespace only: a trailing * is how most forms mark a required field.
  const clean = (t) => (t || '').replace(/\s+/g, ' ').trim();
  const PANEL_ID = 'jab-panel';

  function visible(el) {
    if (!el || !el.isConnected) return false;
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden') return false;
    return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  }

  // Text of a node without the controls inside it (a <label> wrapping a <select>
  // would otherwise read as the select's two hundred country names).
  function textOf(node) {
    if (!node) return '';
    const copy = node.cloneNode(true);
    copy.querySelectorAll('input, select, textarea, option, script, style, svg, [role=listbox], [role=option]')
      .forEach((n) => n.remove());
    // Join text nodes with spaces: textContent runs "Resume" and "Upload" together.
    const parts = [];
    const walk = document.createTreeWalker(copy, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) parts.push(walk.currentNode.nodeValue);
    return clean(parts.join(' '));
  }

  // An option's words. Its own text, icons left out: Workable's radio box holds only an <svg> whose
  // <desc> says "SVGs not supported by this browser." (asked as every option, CoverGo 2026-12-11);
  // else what it names in aria-labelledby (not its group's question), its <label>, its aria-label.
  function optText(x) {
    if (!x) return '';
    const own = textOf(x);
    if (own) return own;
    const group = x.parentElement && x.parentElement.closest('[role=radiogroup], [role=group], fieldset');
    const groupIds = group ? (group.getAttribute('aria-labelledby') || '').split(/\s+/) : [];
    const named = (x.getAttribute('aria-labelledby') || '').split(/\s+/).filter((i) => i && !groupIds.includes(i))
      .map((i) => document.getElementById(i)).filter(Boolean).map(textOf).join(' ');
    if (clean(named)) return clean(named);
    const label = x.closest('label');
    return clean((label && textOf(label)) || x.getAttribute('aria-label') || '');
  }

  // The document or shadow root an element lives in: ids and labels are looked up there.
  const rootOf = (el) => (el && el.getRootNode ? el.getRootNode() : document);

  function byIds(ids, root) {
    const r = root && root.getElementById ? root : document;
    return clean((ids || '').split(/\s+/).map((i) => textOf(r.getElementById(i) || document.getElementById(i))).join(' '));
  }

  // Every element matching ``selector``, inside open web components (shadow DOM) too.
  function deepAll(selector, root) {
    const out = [];
    const visit = (r) => {
      out.push(...r.querySelectorAll(selector));
      for (const host of r.querySelectorAll('*')) if (host.shadowRoot) visit(host.shadowRoot);
    };
    visit(root || scopeRoot());
    return out;
  }

  // The text a person would read as this field's question when the page links
  // none to it: the nearest short text just above it, or just left of it.
  function labelNear(el) {
    const box = el.getBoundingClientRect();
    if (!box.width && !box.height) return '';
    // A label on the same row, to the left, beats text above: in a two-column table
    // the label column is as wide as its longest label, so "Country" can sit far
    // from its box while the row above ("Attach a Cover Letter") is close.
    let left = null;
    let above = null;
    let node = el.parentElement;
    for (let depth = 0; node && depth < 5 && !left; depth++, node = node.parentElement) {
      for (const t of node.querySelectorAll('label, legend, span, p, div, td, th, h1, h2, h3, h4, h5, h6, strong, b')) {
        if (t.contains(el) || t.closest('#' + PANEL_ID)) continue;
        const own = clean([...t.childNodes].filter((c) => c.nodeType === 3).map((c) => c.nodeValue).join(' '));
        // A lone required mark ("✱", "*") is not a question.
        if (!own || own.length > 160 || /^[*✱\s]+$/.test(own)) continue;
        const r = t.getBoundingClientRect();
        const sameRow = Math.abs((r.top + r.bottom) / 2 - (box.top + box.bottom) / 2) < Math.max(box.height, 24);
        if (sameRow && r.right <= box.left + 4 && box.left - r.right < 800) {
          const d = box.left - r.right;
          if (!left || d < left.d) left = { d, text: own };
        } else if (r.bottom <= box.top + 4 && box.top - r.bottom < 70 && r.left < box.right && r.right > box.left - 20) {
          const d = box.top - r.bottom;
          if (!above || d < above.d) above = { d, text: own };
        }
      }
    }
    return (left || above || { text: '' }).text;
  }

  // The question as each ATS draws it: the title of the field's own block (#290 survey,
  // docs/ats_field_patterns.md). These forms do not always tie the title to the box
  // (Lever's custom cards, Ashby's comboboxes), so the generic reading below could fall
  // back to a placeholder or to the "✱" beside it. Ticks keep their own label (an option,
  // or a consent line); their group's question is read with the group.
  const ATS_BLOCKS = [
    [/(^|\.)lever\.co$/, 'li.application-question, .application-additional', '.application-label .text, .application-label'],
    [/(^|\.)ashbyhq\.com$/, '.ashby-application-form-field-entry, fieldset', ':scope > .ashby-application-form-question-title'],
    [/(^|\.)greenhouse\.io$/, '.input-wrapper, .select__container', ':scope > label'],
  ];
  function atsQuestion(el) {
    if (el.tagName === 'INPUT' && (el.type === 'checkbox' || el.type === 'radio')) return '';
    for (const [host, block, title] of ATS_BLOCKS) {
      if (!host.test(location.hostname)) continue;
      const b = el.closest(block);
      const t = b && b.querySelector(title);
      const q = t ? textOf(t).replace(/\s*[*✱]+\s*$/, '').trim() : '';
      if (q) return q;
    }
    return '';
  }

  function labelOf(el) {
    const ats = atsQuestion(el);
    if (ats) return ats;
    const root = rootOf(el);
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { const t = byIds(lb, root); if (t) return t; }
    if (el.labels && el.labels.length) {
      const t = textOf(el.labels[0]);
      if (t) return t;
    }
    for (const ref of [el.id, el.name]) {
      if (!ref || !root.querySelector) continue;
      const l = root.querySelector(`label[for="${CSS.escape(ref)}"]`);
      if (l && textOf(l)) return textOf(l);
    }
    const aria = el.getAttribute('aria-label');
    // A dropdown button whose aria-label is its own value ("No Required", "Select One Required",
    // Workday): the question is the fieldset's legend, whatever is chosen (a draft's "No" read as
    // the question "No Required" was left alone, Accenture's work authorisation, 2026-12-18).
    const ownValue = aria && el.getAttribute('aria-haspopup') === 'listbox'
      && /\brequired\s*$/i.test(aria) && n(aria.replace(/\s*required\s*$/i, '')) === n(textOf(el));
    if (aria && !PLACEHOLDER.test(aria) && !ownValue) return clean(aria);
    // A placeholder for a name (Workday's questionnaire dropdowns: aria-label " Select One
    // Required"): the question is the legend of the fieldset around it, often longer than
    // labelNear takes (Accenture's run to 230 characters, 2026-12-18).
    // A box with no label of its own, alone in a fieldset (Workday's questions: "What are your
    // salary expectations? Please add the annual value in the currency ..." read as its last
    // sentence alone, and answered "INR", PUMA, 2026-12-18): the whole legend is its question.
    const ownFs = el.closest('fieldset');
    const alone = ownFs && [...ownFs.querySelectorAll('input:not([type=hidden]), select, textarea, button[aria-haspopup]')]
      .filter((x) => visible(x) && !(x.tagName === 'INPUT' && x.closest('div') && x.previousElementSibling && x.previousElementSibling.matches('button[aria-haspopup]'))).length === 1;
    const fs = (aria || alone) && ownFs;
    const legend = fs && fs.querySelector(':scope > legend');
    if (legend && textOf(legend)) return textOf(legend).replace(/\s*[*✱]+\s*$/, '').trim();
    if (aria) return clean(aria);
    // Not a tooltip this script wrote itself.
    const title = /^Job Bot/.test(el.getAttribute('title') || '') ? '' : el.getAttribute('title');
    const hint = clean(el.getAttribute('placeholder') || title || '');
    // "No Selection" / "- Select -" say nothing: the label beside the box does.
    if (hint && !PLACEHOLDER.test(hint)) return hint;
    return labelNear(el) || hint;
  }

  // The nearest enclosing text that is not the field's own: a question heading
  // beside "Attach", or above a group of radio buttons.
  function contextOf(el, exclude) {
    let node = el.parentElement;
    for (let depth = 0; node && depth < 7; depth++, node = node.parentElement) {
      if (node.tagName === 'FORM' || node === document.body) break;
      const legend = node.tagName === 'FIELDSET' && node.querySelector('legend');
      // Whole, not its first 300 letters: Abbott's question says what its options A, B and C mean after
      // that, and one was picked blind (2026-12-25). The server takes 2,000.
      if (legend && textOf(legend)) return textOf(legend).slice(0, 1900);
      const lb = node.getAttribute('aria-labelledby');
      if (lb && byIds(lb, rootOf(node))) return byIds(lb, rootOf(node)).slice(0, 1900);
      let t = textOf(node);
      for (const x of exclude || []) t = t.replace(x, ' ');
      t = clean(t);
      if (t.length >= 2) return t.slice(0, 300);
    }
    return '';
  }

  // The heading a field sits under, when it is a sibling above ("Resume/CV" over a drop zone).
  function headingBefore(el) {
    let node = el;
    for (let depth = 0; node && depth < 6; depth++, node = node.parentElement) {
      let sib = node.previousElementSibling;
      for (let i = 0; sib && i < 4; i++, sib = sib.previousElementSibling) {
        if (/^H[1-6]$/.test(sib.tagName) || sib.getAttribute('role') === 'heading') return textOf(sib);
        const h = sib.querySelector && sib.querySelector('h1, h2, h3, h4, h5, h6, [role="heading"]');
        if (h && !sib.querySelector('input, select, textarea, button')) return textOf(h);
      }
    }
    return '';
  }

  // The question written just before a field's block ("Please indicate your date of
  // birth" above boxes labelled only Month / Day / Year), skipping sibling fields.
  function textBefore(el, own) {
    let node = el;
    for (let depth = 0; node && depth < 4; depth++, node = node.parentElement) {
      let sib = node.previousElementSibling;
      for (let i = 0; sib && i < 4; i++, sib = sib.previousElementSibling) {
        if (sib.querySelector && sib.querySelector('input, select, textarea, [role="combobox"]')) continue;
        const t = textOf(sib);
        if (t === own || (sib.tagName === 'LABEL' && sib.htmlFor === el.id)) continue;  // its own label
        if (t.length >= 2 && t.length <= 300) return t;
      }
    }
    return '';
  }

  // The limit its character counter shows ("0/20", "1 of 20 characters"); 0 without one.
  function counterOf(el) {
    for (const id of (el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean)) {
      const e = rootOf(el).getElementById ? rootOf(el).getElementById(id) : document.getElementById(id);
      const m = e && (e.textContent || '').match(/(?:^|\D)\d+\s*(?:\/|of)\s*(\d+)(?:\D|$)/);
      if (m) return +m[1];
    }
    return 0;
  }

  function requiredOf(el, label) {
    return !!(el.required || el.getAttribute('aria-required') === 'true' || /[*✱]/.test(label || ''));
  }

  // Some forms mark "required" only with a class on the question's title.
  function isRequiredBox(el) {
    const entry = el.closest('fieldset, [class*="field"], [class*="question"]');
    return !!(entry && entry.querySelector('[class*="required" i]'));
  }

  // A group's own title (its legend, or a label / heading directly inside its box) marked required by class.
  function titleRequired(box) {
    if (!box || !box.querySelector) return false;
    const title = box.querySelector(':scope > legend, :scope > label, :scope > h1, :scope > h2, :scope > h3, :scope > h4, :scope > span');
    const cls = String((title && title.className) || '');
    return /required/i.test(cls) && !/not[-_ ]?required|optional/i.test(cls);
  }

  // Workday's search-and-pick boxes ("How did you hear", School, Skills).
  const promptBox = (el) => el.closest('[data-automation-id="multiselectInputContainer"]');
  // Also a box's own prompt ("Type your response" on Lever's questions, #290): the question is the text beside it.
  const PLACEHOLDER = /^\s*(?:(?:select( one| an option)?|choose( one| an option)?|please (select|choose)|none selected|no selection|search)\b|-+\s*(select|choose)?\s*-*\s*$|--|(?:type|write|enter) (?:your |an? )?(?:response|answer)(?: here)?\.*\s*$|your (?:response|answer)\.*\s*$)/i;

  // What a button-like widget shows, minus its own label ("Country Select an option" -> "Select an option").
  function shownText(el) {
    let t = clean(el.textContent);
    const lb = el.getAttribute('aria-labelledby') ? byIds(el.getAttribute('aria-labelledby'), rootOf(el)) : '';
    if (lb && t.startsWith(lb)) t = clean(t.slice(lb.length));
    return t;
  }

  function hasValue(el) {
    if (el.tagName === 'BUTTON' || !NATIVE.test(el.tagName)) { const t = shownText(el); return !!t && !PLACEHOLDER.test(t); }
    const box = promptBox(el);
    if (box) return !!box.querySelector('[data-automation-id="selectedItem"], [data-automation-id="selectedItemList"] li');
    if (el.type === 'file') return el.files && el.files.length > 0;
    if (el.tagName === 'SELECT') {
      const o = el.options[el.selectedIndex];
      return !!(o && o.value && !PLACEHOLDER.test(o.text));
    }
    return !!(el.value && el.value.trim());
  }

  // Everything that can hold an answer, whatever the design: native fields,
  // standard widget roles, rich-text editors.
  const CONTROLS = 'input, select, textarea, [role="combobox"], button[aria-haspopup="listbox"], '
    + '[contenteditable="true"], [contenteditable=""], [role="textbox"], [role="radiogroup"], '
    + '[role="checkbox"], [role="switch"], [aria-pressed]';
  const NATIVE = /^(INPUT|SELECT|TEXTAREA|BUTTON)$/;
  const SKIP_TYPES = ['hidden', 'submit', 'button', 'image', 'reset', 'password'];
  const OUTSIDE_FORM = 'header, nav, footer, [role="navigation"], [role="banner"], [role="contentinfo"]';

  // A read-only box that opens a list or calendar when clicked (Ant Design, date pickers).
  function looksPicker(el) {
    return !!(el.getAttribute('aria-haspopup') || el.getAttribute('role') === 'combobox' || el.getAttribute('aria-controls')
      || /date|picker|calendar|select|dropdown|combo/i.test((el.className || '') + ' ' + (el.id || '') + ' ' + (el.name || ''))
      || (el.parentElement && el.parentElement.querySelector('button, [role="button"]')));
  }

  // A native <select> hidden behind a styled widget (Select2, Chosen, Choices, bootstrap-select):
  // the widget follows the select's value, so the select is filled and the widget outlined.
  const WIDGET = /select2|chosen|selectize|choices|bootstrap-select|nice-select|ms-parent|custom-select|dropdown/i;
  function backingWidget(sel) {
    for (const c of [sel.nextElementSibling, sel.previousElementSibling, sel.parentElement]) {
      if (c && c !== sel && visible(c) && WIDGET.test((c.className && String(c.className)) || '')) return c;
    }
    return null;
  }

  // A hidden file input inside a visible area that talks about uploading a resume.
  function uploadArea(el) {
    let node = el.parentElement;
    for (let d = 0; node && d < 4; d++, node = node.parentElement) {
      if (visible(node) && /resume|cv|curriculum|upload|attach|drop|browse/i.test(textOf(node).slice(0, 300))) return node;
    }
    return null;
  }

  // A UI5 checkbox (SuccessFactors, HCLTech) is read by its own "checked": the role=checkbox box in
  // its shadow root takes aria-checked only on UI5's next render, a frame later, and a minimised
  // Edge leaves it stale for seconds (2026-12-17: ticked, read empty, every HCLTech job skipped once;
  // and pressed, read unticked, clicked again: untick).
  const ui5Box = (el) => { const h = rootOf(el).host; return h && /^UI5-CHECKBOX/.test(h.tagName) ? h : null; };
  const ariaChecked = (el) => { const h = ui5Box(el); if (h) return !!h.checked;
    return el.getAttribute('aria-checked') === 'true' || el.getAttribute('aria-pressed') === 'true'; };
  const richText = (el) => !NATIVE.test(el.tagName) && (el.isContentEditable || el.getAttribute('role') === 'textbox');

  let siteExtra = [];  // selectors of controls learned on this site (fields you filled that the scan missed)
  const handled = new WeakSet();
  const keptAsHad = [];  // fields left alone as already answered (see __jabRescan)
  const prefilled = new Set();  // labels of fields already answered (the phone code Workday pre-selects)
  let refSeq = 0;
  const refs = new Map();

  function remember(kind, els, extra) {
    const ref = 'f' + (++refSeq);
    els.forEach((e) => handled.add(e));
    refs.set(ref, Object.assign({ kind, els }, extra || {}));
    return ref;
  }

  // One number per box, the same in every pass (its ref changes): a box filled in a later pass is
  // no longer waiting for an answer (Dow's Degree, 2026-12-24: filled, and still asked).
  const fieldNos = new WeakMap();
  let fieldSeq = 0;
  function fieldNo(el) {
    if (!el) return 0;
    if (!fieldNos.has(el)) fieldNos.set(el, ++fieldSeq);
    return fieldNos.get(el);
  }
  function answeredNow(el) {
    const at = el && fieldNos.get(el);
    if (at) window.__jabFallbacks = window.__jabFallbacks.filter((x) => x.at !== at || x.answer !== null);
  }

  // Where a question sits, for the AI that answers it: the heading over it and the other questions
  // under that heading, with what a list there already shows. "OVERALL" alone was answered from the
  // years of experience; it was a language's level (Genpact, 2026-12-24).
  function sectionOf(el) {
    try {
      let node = el && el.parentElement;
      for (let depth = 0; node && node !== document.body && depth < 14; depth++, node = node.parentElement) {
        const h = node.querySelector(':scope > h2, :scope > h3, :scope > h4, :scope > h5, :scope > div > h2, :scope > div > h3, :scope > div > h4, :scope > div > h5');
        const title = h && !h.contains(el) ? clean(h.textContent) : '';
        if (!title || title.length > 80) continue;
        const near = [...node.querySelectorAll('select, input:not([type=hidden]):not([type=file]), textarea, button[aria-haspopup=listbox]')]
          .filter((c) => c !== el).slice(0, 12).map((c) => {
            const said = clean(labelOf(c) || '').slice(0, 60);
            const shown = c.tagName === 'BUTTON' ? clean(c.textContent).slice(0, 40)
              : c.tagName === 'SELECT' && c.value ? clean((c.selectedOptions[0] || {}).textContent || '').slice(0, 40) : '';
            return said && shown && shown !== said ? said + ' = ' + shown : said;
          }).filter((t, i, all) => t && all.indexOf(t) === i).slice(0, 6);
        return title + (near.length ? ' (also asked there: ' + near.join('; ') + ')' : '');
      }
    } catch (e) { /* only a hint */ }
    return '';
  }

  // "Work Experience 1", "Education 2": the repeated section a field sits in.
  const SECTION = /^(work (?:(?:or|and) other )?experience|experience|employment|education)\s*\d+/i;
  // A heading without a number ("Education", "Work experience"): its blocks are
  // numbered in the order they appear (an "Add another" repeats the block).
  const SECTION_BARE = /^(work (?:(?:or|and) other )?experience|professional experience|experience|employment( history)?|work history|education|academic( details| qualifications?)?|qualifications?)\b/i;
  // Greenhouse names an entry's boxes by kind and number: employment "company-name-0",
  // "start-date-month-0", "current-role-0"; education "school--0", "degree--0", "end-year--0".
  // No heading says which section dates belong to, so the name does (#290).
  const GH_WORK = /^(company-name|title|start-date-month|start-date-year|end-date-month|end-date-year|current-role)-(\d+)$/;
  const GH_EDU = /^(school|degree|discipline|start-month|start-year|end-month|end-year|start-date-month|start-date-year|end-date-month|end-date-year)--(\d+)$/;
  // The code box of a phone number ("Country" beside the number on Greenhouse, intl-tel-input's
  // flag list): the code, and the number then goes without it (#290).
  function phoneCodeBox(el, label) {
    if (el.type === 'tel') return false;
    const block = el.closest('.phone-input, .iti, [class*="phone-input"], [class*="phoneInput"], [class*="PhoneInput"]')
      || ((fs) => fs && /\b(phone|mobile)\b/i.test(clean((fs.querySelector('legend') || {}).textContent || '')) ? fs : null)(el.closest('fieldset'));
    return !!block && /\b(country|code|dial\w*|isd)\b/i.test(label + ' ' + (el.id || '') + ' ' + (el.name || ''));
  }

  // The two questions above a Workday box. Each box can be sent by itself, and "Please Enter Salary amount"
  // says which salary only by the question before it (NCR, 2026-12-25).
  // Boxes a saved application fills in by itself and got wrong: the nationality, the phone's kind ("Landline", Dow).
  const OWN_FACT = /^personalInfo\w*--(nationality|citizenship)|--phoneType$/i;
  const SOURCE_BOX = /^source--source$/i;
  const seenBoxes = new Set();  // questionnaire boxes this script has looked at on this page
  function questionsBefore(box) {
    if (!box) return [];
    const all = [...document.querySelectorAll('[data-automation-id^="formField-"]')];
    return all.slice(Math.max(0, all.indexOf(box) - 2), all.indexOf(box))
      .map((b) => { const q = b.querySelector('legend, label'); return q ? clean(textOf(q) || '').slice(0, 400) : ''; }).filter(Boolean);
  }

  function groupOf(el) {
    if (/(^|\.)greenhouse\.io$/.test(location.hostname) && el.id) {
      let m = el.id.match(GH_EDU);
      if (m) return 'Education ' + (+m[2] + 1);
      m = el.id.match(GH_WORK);
      if (m) return 'Work Experience ' + (+m[2] + 1);
    }
    // Up through shadow roots too: a date box inside a web component (Wipro's UI5 date pickers)
    // belongs to the section around the component (2026-12-16: read with no section, so "Start
    // Date" took the availability date).
    const up = (n) => n.parentElement || (n.getRootNode && n.getRootNode().host) || null;
    let node = up(el);
    for (let depth = 0; node && depth < 18; depth++, node = up(node)) {
      const lb = node.getAttribute && node.getAttribute('aria-labelledby');
      const t = (lb && byIds(lb)) || '';
      if (SECTION.test(t)) return t.match(SECTION)[0];
      const h = node.querySelector && node.querySelector(':scope > h2, :scope > h3, :scope > h4, :scope > h5, :scope > div > h3, :scope > div > h4, :scope > [role="heading"], :scope > legend');
      const ht = h ? clean(h.textContent) : '';
      if (SECTION.test(ht)) return ht.match(SECTION)[0];
      if (h && SECTION_BARE.test(ht) && ht.length < 60) {
        const kind = /educat|academ|qualif/i.test(ht) ? 'Education' : 'Work Experience';
        // The field's own block under the heading. Entries (blocks with several
        // fields; "Add another" repeats them) are numbered in order; a lone
        // question above them ("Do you have past experience?") belongs to entry 1.
        let block = el;
        while (up(block) && up(block) !== node) block = up(block);
        const isEntry = (b) => b.querySelectorAll
          && b.querySelectorAll('input:not([type=hidden]), select, textarea, [role="combobox"]').length >= 2;
        let index = 1;
        if (isEntry(block)) for (let sib = block.previousElementSibling; sib; sib = sib.previousElementSibling) if (isEntry(sib)) index++;
        return kind + ' ' + index;
      }
    }
    return entryOf(el);
  }

  // Whatever the headings look like: a date (or title, location...) in the same
  // small block as "University" / "Degree" is an education entry; next to
  // "Company" / "Position", a work entry. Repeated blocks ("Add another") are
  // numbered by their order among blocks of the same kind.
  const EDU_FIELDS = /\b(university|school|college|institute|institution|degree|qualification|field of study|major|gpa|cgpa|grade)\b/i;
  const WORK_FIELDS = /\b(company|employer|organi[sz]ation|position|job title|designation|role title|current position)\b/i;
  const CONTROL_SEL = 'input:not([type=hidden]):not([type=button]):not([type=submit]), select, textarea, [role="combobox"]';
  function blockKind(node) {
    const controls = [...node.querySelectorAll(CONTROL_SEL)];
    if (controls.length < 2 || controls.length > 14) return '';
    const labels = controls.map((c) => labelOf(c)).join(' | ');
    // A block holding the applicant's own details is the main form, not an entry.
    if (/\b(e-?mail|phone|mobile|first name|last name|full name|surname)\b/i.test(labels)) return '';
    const edu = EDU_FIELDS.test(labels);
    const work = WORK_FIELDS.test(labels);
    return edu && !work ? 'Education' : work && !edu ? 'Work Experience' : '';
  }
  function entryOf(el) {
    // "Earliest start date", "When can you join": availability, never an entry's date.
    if (/earliest|availab|join|notice|can you start|could you start/i.test(labelOf(el))) return '';
    let node = el.parentElement;
    for (let depth = 0; node && depth < 7; depth++, node = node.parentElement) {
      const kind = blockKind(node);
      if (!kind) continue;
      // Siblings of the same kind before it: earlier entries.
      let index = 1;
      for (let sib = node.previousElementSibling; sib; sib = sib.previousElementSibling) if (blockKind(sib) === kind) index++;
      return kind + ' ' + index;
    }
    return '';
  }

  // Workday splits a date into Month / Day / Year boxes under one label ("From").
  function datePart(el) {
    const m = (el.getAttribute('data-automation-id') || '').match(/dateSection(Month|Day|Year)/);
    if (!m) return null;
    const field = el.closest('[data-automation-id^="formField-"]');
    const lab = field && field.querySelector('label, legend');
    return { part: m[1].toLowerCase(), of: lab ? textOf(lab) : '' };
  }

  const inPopup = (el) => !!el.closest('[role="listbox"], [data-automation-id="activeListContainer"], '
    + '[data-automation-widget="wd-popup"], [data-automation-id="promptOption"], .select2-dropdown, .select2-search, '
    + '.chosen-drop, .choices__list--dropdown, [class*="dropdown-menu" i], [class*="menu-list" i]');

  function optionLabel(el) {
    const own = clean(labelOf(el) || '');
    // LinkedIn (2026) labels every radio of a group with the QUESTION (aria-label) and puts
    // "Yes" / "No" in a block beside it. A label all the group's options share names none of
    // them: take the text of the option's own block, the largest one holding no other option.
    const root = el.getRootNode ? el.getRootNode() : document;
    const group = el.name && root.querySelectorAll
      ? [...root.querySelectorAll('input[name="' + CSS.escape(el.name) + '"]')] : [];
    const shared = own && group.length > 1 && group.every((o) => o === el || clean(labelOf(o) || '') === own);
    if (!shared) {
      const near = own || (el.parentElement && clean(textOf(el.parentElement)));
      if (near) return clean(near);
      // LinkedIn (2026) puts a tick box's text ("I consent") in a block beside it, not in its label:
      // read the box's own block, never its internal value ("on").
    }
    let box = el.parentElement, best = '';
    // The option's own block: the largest holding no other option and no other form control.
    const others = (b) => group.some((o) => o !== el && b.contains(o))
      || [...b.querySelectorAll('input, select, textarea, [role=radio], [role=checkbox]')].some((o) => o !== el);
    while (box && !others(box)) {
      const t = clean(textOf(box));
      if (t) best = t;
      box = box.parentElement;
    }
    // The first option's block can hold the question too ("I am allowing ... Privacy Policy" above Yes, TTEC 2026-12-31).
    if (shared && best.length > own.length && best.startsWith(own)) best = clean(best.slice(own.length)) || best;
    if (best) return best;
    const v = clean(el.value || '');
    return /^(on|off|true|false|1|0)$/i.test(v) ? '' : (v || own);
  }

  const IMAGE_TYPE = /^(image\/.*|\.(bmp|gif|jfif|jpe?g|png|tiff?|webp|heic|svg))$/i;
  function photoBox(el) {
    const accept = (el.getAttribute('accept') || '').split(',').map((t) => t.trim()).filter(Boolean);
    if (accept.length && accept.every((t) => IMAGE_TYPE.test(t))) return true;
    return /\b(profile (image|photo|picture)|avatar|headshot|your photo)\b/i.test(labelOf(el) || '');
  }

  // A "fill the form from your resume" helper (Ashby's "Autofill from resume", above its real
  // Resume field): no question, when the page has another upload. Read as one, it took the
  // job's "Location" heading as its label and held 10 Ashby jobs on a question (#328).
  const AUTOFILL_HELPER = /\bauto-?fill\b|\bimport (your )?(resume|cv)\b|\bparse your (resume|cv)\b/i;
  function autofillHelper(el) {
    let box = el.parentElement;
    for (let d = 0; box && d < 4; d++, box = box.parentElement) {
      const t = textOf(box);
      if (t.length > 300) return false;
      if (AUTOFILL_HELPER.test(t)) {
        return deepAll('input[type="file"]').some((f) => f !== el && !box.contains(f));
      }
    }
    return false;
  }

  const boxKeys = new WeakMap();
  function boxKey(box) {
    if (!boxKeys.has(box)) boxKeys.set(box, 'box' + (boxKeys.n = (boxKeys.n || 0) + 1));
    return boxKeys.get(box);
  }

  // A trap's words speak to a robot or a human. "Leave blank if none" / "Do not fill this if you are a
  // fresher" are instructions to an applicant: the box is filled or asked.
  const HONEYPOT_WORDS = new RegExp([
    /\b(ro)?bots? only\b/,
    /\bif you.?re (an? )?human\b/,
    /\b(leave|ignore|skip|do not (fill|enter|complete)|don.?t (fill|enter|complete))\b.{0,80}\bif you (are|aren.?t) (not )?(an? )?(real )?(human|person|(ro)?bot)\b/,
    /\bif you (are|aren.?t) (not )?(an? )?(real )?(human|person|(ro)?bot)\b.{0,30}\b(leave|ignore|skip|do not (fill|enter|complete)|don.?t (fill|enter|complete))\b/,
    /\b(humans?|real (people|persons?|users?)|human (users?|applicants?|visitors?)) (should|must|please|do not|don.?t|leave|ignore|skip)\b/,
    /\b(leave|do not (fill|enter|complete)|don.?t (fill|enter|complete))\b.{0,80}\b(trap|catch|stop|prevent|detect|block|deter|fool)\w* .{0,20}\b((ro)?bots?|spam\w*)\b/,
    /\b(trap|catch|stop|prevent|detect|block|deter|fool)\w* .{0,20}\b((ro)?bots?|spam\w*)\b.{0,80}\b(leave|do not (fill|enter|complete)|don.?t (fill|enter|complete))\b/,
  ].map((r) => r.source).join('|'), 'i');
  // The whole label, with no condition: a box that asks for nothing.
  const HONEYPOT_BARE = /^\W*(please )?(leave|keep) (this )?(field |box |input )?(blank|empty)\W*$/i;
  function honeypot(el) {
    if (/beecatcher|honey-?pot|hpot/i.test((el.getAttribute('data-automation-id') || '') + ' ' + (el.className || '') + ' ' + (el.id || ''))) return true;
    // Only the field's own small box: a whole form holding the trap's words is not a trap.
    const box = el.closest('[data-automation-id^="formField"]') || el.parentElement;
    const own = box && textOf(box).length <= 250 ? textOf(box) : '';
    const said = [el.getAttribute('aria-label') || '', el.labels && el.labels[0] ? textOf(el.labels[0]) : '', own];
    return HONEYPOT_WORDS.test(said.join(' ')) || said.some((t) => HONEYPOT_BARE.test(t));
  }

  function scan() {
    const fields = [];
    const groups = new Map();
    const nodes = deepAll(CONTROLS + (siteExtra.length ? ', ' + siteExtra.join(', ') : ''));
    for (const el of nodes) {
      if (handled.has(el) || el.closest('#' + PANEL_ID) || inPopup(el)) continue;
      if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
      if (el.readOnly && !looksPicker(el)) continue;
      // The box inside a SuccessFactors value-help field (UI5-INPUT with a list behind its arrow:
      // HCLTech's Title, Country, Highest Education): never typed into here; the bot opens its
      // arrow and picks from the real list (operator, 2026-12-16: "it types values instead").
      const host = rootOf(el).host;
      if (host && /^UI5-INPUT/.test(host.tagName) && host.hasAttribute('show-suggestions')) continue;
      // SuccessFactors' own picklist (Wipro): the bot drives it, one at a time; typed into here and
      // left, it took its first suggestion ("British Indian Ocean Territory" for India, 2026-12-16).
      if (el.classList && el.classList.contains('rcmpaginatedselectinput')) continue;
      // The boxes of an emailed code (Oracle): the bot types it; the email had gone in here.
      if (/one-time-code/i.test(el.getAttribute('autocomplete') || '') || /\bpin-code-input/.test(el.className || '')) continue;
      // Oracle's lists: the bot opens and picks them, one at a time, when it applies.
      // Its phone number too, typed without the country code (that has a list of its own).
      if (window.__jabAutoApply && el.matches('input.cx-select-input, input.cx-multi-select-input, .input-row input[type="tel"]') && /oraclecloud\.com$/.test(location.hostname)) continue;
      const type = (el.getAttribute('type') || el.type || '').toLowerCase();
      // A listbox button (Workday's dropdowns) is a question, though its type is "button".
      if (NATIVE.test(el.tagName) && el.tagName !== 'BUTTON' && SKIP_TYPES.includes(type)) continue;
      if (/captcha/i.test((el.name || '') + (el.id || '') + (el.className || ''))) continue;
      // A trap for bots (a honeypot): never filled, or the application reads as a robot's.
      // Workday's "beecatcher" ("Enter website. This input is for robots only, do not enter if
      // you're human", PUMA's Create Account, 2026-12-18), and any box that says so.
      if (honeypot(el)) { handled.add(el); continue; }
      // A date picker's own parts are no question: its wrapper around the real box
      // (SmartRecruiters' trigger holds the From box, and its text is the month list
      // "Jan Feb Mar ... Dec"), and the calendar's month grid and year spinner (#290).
      if (el.closest('.flatpickr-calendar, [class*="calendar-popup" i]')) continue;
      if (!NATIVE.test(el.tagName) && /date|picker|calendar/i.test(String(el.className || ''))
          && el.querySelector('input:not([type="hidden"])')) continue;
      const isFile = type === 'file';
      if (isFile && NO_FILES) continue;
      // A profile photo (an upload that takes only pictures: SmartRecruiters' "Upload profile
      // image"): never the resume, never asked; left empty (#290).
      if (isFile && photoBox(el)) { handled.add(el); continue; }
      if (isFile && autofillHelper(el)) { handled.add(el); continue; }
      // A hidden box a custom dropdown keeps for the browser's "required" check (react-select's
      // requiredInput on Greenhouse): not a question of its own; the dropdown is (#290).
      if (!isFile && el.tagName === 'INPUT' && el.getAttribute('aria-hidden') === 'true' && el.tabIndex < 0) continue;
      const isTick = el.tagName === 'INPUT' && (type === 'radio' || type === 'checkbox');
      const widget = el.tagName === 'SELECT' && !visible(el) ? backingWidget(el) : null;
      if (widget && (widget.matches('[role="combobox"]') || widget.querySelector('[role="combobox"]'))) { handled.add(el); continue; }
      // Styled file inputs and ticks hide the real element: judge by its label.
      const shown = visible(el) || widget || ((isFile || isTick) && (
        (el.labels && [...el.labels].some(visible)) || visible(el.parentElement)))
        || (isFile && uploadArea(el));
      if (!shown) continue;

      // Custom radio group: <div role="radiogroup"> of <div role="radio">.
      if (el.getAttribute('role') === 'radiogroup') {
        const radios = [...el.querySelectorAll('[role="radio"]')].filter((x) => !NATIVE.test(x.tagName));
        if (!radios.length) continue;  // native radios inside: read as a group below
        if (radios.some(ariaChecked)) { radios.concat(el).forEach((x) => handled.add(x)); continue; }
        const question = labelOf(el) || contextOf(el, radios.map((x) => optText(x)));
        fields.push({
          ref: remember('ariaradio', [el], { radios }), label: question, context: question, name: '', id: el.id || '',
          automation_id: '', autocomplete: '', type: 'radio', options: radios.map((x) => optText(x)),
          // Workable puts its * beside the label, and marks each option aria-required (JoVE, #290).
          group: groupOf(el), required: requiredOf(el, question) || isRequiredBox(el) || radios.some(markedRequired),
        });
        radios.forEach((x) => handled.add(x));
        continue;
      }
      // A row of toggle buttons (aria-pressed) not tied to a hidden input: Yes/No, or chips.
      if (el.hasAttribute('aria-pressed') && !el.getAttribute('role') && el.parentElement) {
        const row = [...el.parentElement.children].filter((c) => c.hasAttribute('aria-pressed'));
        if (row.length < 2 || row.some((c) => handled.has(c))) { handled.add(el); continue; }
        row.forEach((c) => handled.add(c));
        if (row.some(ariaChecked)) continue;
        const question = labelOf(el.parentElement) || headingBefore(el.parentElement) || labelNear(el.parentElement)
          || contextOf(el.parentElement, row.map((c) => optText(c)));
        const yesNo = row.length === 2 && row.every((c) => /^(yes|no)$/i.test(optText(c)));
        fields.push({
          ref: remember(yesNo ? 'ariaradio' : 'ariachecks', [el.parentElement], yesNo ? { radios: row } : { chips: row }),
          label: question, context: question, name: '', id: '', automation_id: '', autocomplete: '',
          type: yesNo ? 'radio' : 'checkbox_group', options: row.map((c) => optText(c)),
          // Workable puts its * beside the label, and marks each option aria-required (JoVE, #290).
          group: groupOf(el), required: /[*✱]/.test(question) || row.some(markedRequired),
        });
        continue;
      }
      // A row of chips you tick several of ("Onsite / Hybrid / Remote"): one question.
      if (!NATIVE.test(el.tagName) && el.getAttribute('role') === 'checkbox' && el.parentElement) {
        const chips = [...el.parentElement.children].filter((c) => c.getAttribute('role') === 'checkbox');
        if (chips.length >= 2) {
          chips.forEach((c) => handled.add(c));
          if (chips.some(ariaChecked)) continue;
          const question = labelOf(el.parentElement) || headingBefore(el.parentElement) || labelNear(el.parentElement)
            || contextOf(el.parentElement, chips.map((c) => optText(c)));
          fields.push({
            ref: remember('ariachecks', [el.parentElement], { chips }), label: question, context: question, name: '',
            id: '', automation_id: '', autocomplete: '', type: 'checkbox_group', options: chips.map((c) => optText(c)),
            group: groupOf(el), required: /[*✱]/.test(question),
          });
          continue;
        }
      }
      // Custom checkbox / switch: <div role="checkbox" aria-checked>.
      if (!NATIVE.test(el.tagName) && /^(checkbox|switch)$/.test(el.getAttribute('role') || '')) {
        if (ariaChecked(el)) { handled.add(el); continue; }
        const own = labelOf(el) || clean(el.textContent) || contextOf(el, []);
        fields.push({
          ref: remember('ariacheck', [el]), label: own, context: contextOf(el, [own]), name: '', id: el.id || '',
          automation_id: '', autocomplete: '', type: 'checkbox', options: [], group: groupOf(el),
          required: requiredOf(el, own),
        });
        continue;
      }
      // Rich-text editor (contenteditable): the outermost one only.
      if (richText(el)) {
        if (el.parentElement && el.parentElement.closest('[contenteditable="true"], [contenteditable=""]')) continue;
        if (clean(el.textContent)) { handled.add(el); continue; }
        const label = labelOf(el) || contextOf(el, []);
        fields.push({
          ref: remember('richtext', [el]), label, context: contextOf(el, [label]), name: '', id: el.id || '',
          automation_id: '', autocomplete: '', type: 'textarea', options: [], group: groupOf(el),
          required: requiredOf(el, label) || isRequiredBox(el),
        });
        continue;
      }
      if (!NATIVE.test(el.tagName) && el.getAttribute('role') !== 'combobox' && !siteExtra.length) continue;

      const toggles = isTick && el.parentElement
        ? [...el.parentElement.querySelectorAll(':scope > button[aria-pressed], :scope > button[data-option]')] : [];
      if (toggles.length >= 2) {
        // Read once: through this hidden input, or already as a row of toggle buttons.
        if (toggles.some((b) => handled.has(b))) { handled.add(el); continue; }
        toggles.forEach((b) => handled.add(b));
        if (toggles.some((b) => b.getAttribute('aria-pressed') === 'true')) { handled.add(el); continue; }
        const label = labelOf(el) || contextOf(el, toggles.map((b) => optText(b)));
        fields.push({
          ref: remember('buttons', [el], { buttons: toggles }), label, context: label, name: el.name || '',
          id: el.id || '', automation_id: '', autocomplete: '', type: 'radio',
          options: toggles.map((b) => optText(b)), required: requiredOf(el, label) || isRequiredBox(el),
        });
        continue;
      }
      if (isTick) {
        const box = el.closest('[role="radiogroup"], [role="group"], fieldset');
        // Checkboxes that are one question's options share their box, not a name: Ashby names each
        // after its option ("Recruiter", "Referral"), so "Where did you hear about this job?" was
        // read as lone boxes and left empty (Silver, #328). A box holding only ticks is one group.
        const optionBox = type === 'checkbox' && box && !box.querySelector('input:not([type="checkbox"]):not([type="hidden"]), select, textarea')
          && box.querySelectorAll('input[type="checkbox"]').length > 1;
        const key = type + ':' + ((optionBox && boxKey(box)) || el.name || (box && (box.id || box.getAttribute('aria-labelledby'))) || Math.random());
        if (!groups.has(key)) groups.set(key, { type, els: [] });
        groups.get(key).els.push(el);
        continue;
      }
      // A Workday question's dropdown is answered again even when a saved application holds a value:
      // the draft can hold a wrong one (Accenture's work authorisation read "No", 2026-12-18).
      const redo = /myworkday(jobs|site)?\.com$/.test(location.hostname)
        && el.matches('button[aria-haspopup="listbox"]') && (!!el.closest('fieldset')
          // The nationality too, by the bots: drafts kept "British Indian Ocean Territory" (PwC, M&G, Medline 2026-12-25).
          || (!!AUTO && OWN_FACT.test(el.id || '')));
      const had = hasValue(el) && !isFile && !redo;
      // So is a box to type in, once, when the page first shows it filled: a draft kept "INR" as the
      // salary from before the rule was right (Bank of America, 2026-12-25). With no answer known it stays.
      // The bots only: by hand, what the box holds may be the operator's own typing. Noted only once it holds
      // something: Workday draws the box empty and puts the draft's text in later (Roche).
      const again = AUTO && had && !redo && /myworkday(jobs|site)?\.com$/.test(location.hostname) && (/Questionnaire--/.test(el.id || '') || SOURCE_BOX.test(el.id || ''))
        && !/dateSection/i.test((el.id || '') + (el.getAttribute('data-automation-id') || '')) && !seenBoxes.has(el.id);
      if (had && (/Questionnaire--/.test(el.id || '') || SOURCE_BOX.test(el.id || ''))) seenBoxes.add(el.id);
      if (had && !OVERWRITE && !again) { handled.add(el); prefilled.add(labelOf(el) || contextOf(el, []).slice(0, 300)); keptAsHad.push(el); continue; }
      if (isFile && hasValue(el)) { handled.add(el); continue; }

      let label = labelOf(el);
      const dp = datePart(el);
      // A whole statement over a date box asks for the date in its last sentence ("... Please enter
      // today's date on your acknowledgement.", PayPal 2026-12-24); cut short, it never got there.
      if (dp) {
        const last = dp.of.length > 150 ? (dp.of.match(/[^.!?]+[.!?]*[\s*]*$/) || [''])[0].trim() : '';
        label = clean((/\bdate\b/i.test(last) ? last : dp.of) + ' ' + dp.part);
      }
      const combo = el.getAttribute('role') === 'combobox' || el.getAttribute('aria-haspopup') === 'listbox'
        || el.getAttribute('aria-autocomplete') === 'list';
      let ftype = el.tagName === 'SELECT' ? (el.multiple ? 'multiselect' : 'select')
        : el.tagName === 'TEXTAREA' ? 'textarea' : combo ? 'combobox' : (type || 'text');
      if (el.tagName === 'BUTTON' || (el.readOnly && el.tagName === 'INPUT')) ftype = 'combobox';
      if (!NATIVE.test(el.tagName)) ftype = 'combobox';  // a learned custom control (site recipe)
      if (promptBox(el)) ftype = 'prompt';
      const options = el.tagName === 'SELECT' ? [...el.options].map((o) => clean(o.text)) : [];
      let context = contextOf(el, [label]);
      if (isFile) context = clean(headingBefore(el) + ' ' + context);
      // A label of one or two words ("Month", "Day") leans on the question written before it.
      if (label.split(' ').length <= 2 && (!context || context === label)) context = textBefore(el, label) || context;
      const fieldBox = el.closest('[data-automation-id^="formField-"]');
      const f = {
        ref: remember(ftype, [el], Object.assign(widget ? { markEl: widget } : {},
          // A draft's typed answer to a question no rule answers now is no answer either: asked anew
          // ("past supervisor" kept the operator's own name, Comcast 2026-12-25).
          had && !(again && /Questionnaire--/.test(el.id || '')) ? { had: true } : {}, again ? { again: true } : {})), label, context,
        name: el.name || '', id: el.id || '', automation_id: el.getAttribute('data-automation-id') || '',
        autocomplete: phoneCodeBox(el, label) ? 'tel-country-code' : (el.getAttribute('autocomplete') || ''), type: ftype, options,
        placeholder: el.getAttribute('placeholder') || '', group: groupOf(el),
        field_id: (fieldBox && fieldBox.getAttribute('data-automation-id')) || '', before: questionsBefore(fieldBox),
        // A drop zone's own label says nothing; the "*" sits on the heading above it.
        required: requiredOf(el, label) || (isFile && /[*✱]/.test(context)) || !!(fieldBox && isRequiredBox(el)),
        max_chars: counterOf(el),
      };
      fields.push(f);
    }

    const otherUpload = (box) => deepAll('input[type="file"]').some((f) => !box.contains(f) && !autofillHelper(f));
    for (const { el, box, about } of (NO_FILES ? [] : uploadButtons())) {
      if (AUTOFILL_HELPER.test(about) && otherUpload(box)) continue;  // the helper's own "Upload file" (#328)
      fields.push({
        ref: remember('uploadbutton', [el], { markEl: box, box }), label: about, context: about, name: '',
        id: el.id || '', automation_id: '', autocomplete: '', type: 'file', options: [], group: '',
        required: /[*✱]|required/i.test(about),
      });
    }

    for (const zone of (NO_FILES ? [] : dropZones())) {
      if (AUTOFILL_HELPER.test(textOf(zone.parentElement || zone).slice(0, 300)) && otherUpload(zone)) continue;
      const label = headingBefore(zone) || labelNear(zone) || contextOf(zone, []) || textOf(zone);
      const context = clean(headingBefore(zone) + ' ' + textOf(zone)).slice(0, 300);
      fields.push({
        ref: remember('dropzone', [zone]), label: 'Drop files here', context, name: '', id: zone.id || '',
        automation_id: '', autocomplete: '', type: 'file', options: [], group: '',
        required: /[*✱]/.test(label + ' ' + context),
      });
    }

    for (const g of groups.values()) {
      // A list of uploaded documents to pick from (LinkedIn's resume cards): no question.
      if (g.type === 'radio' && g.els.map(optionLabel).every((o) => /\.(pdf|docx?|rtf|odt|txt)\b/i.test(o))) {
        g.els.forEach((e) => handled.add(e));
        continue;
      }
      const groupHad = g.els.some((e) => e.checked);
      if (groupHad && !OVERWRITE) { g.els.forEach((e) => handled.add(e)); continue; }
      const opts = g.els.map(optionLabel);
      if (g.type === 'checkbox' && g.els.length === 1) {
        const el = g.els[0];
        const own = optionLabel(el);
        fields.push({
          ref: remember('checkbox', g.els), label: own, context: contextOf(el, [own]), name: el.name || '',
          id: el.id || '', automation_id: el.getAttribute('data-automation-id') || '', autocomplete: '',
          type: 'checkbox', options: [], group: groupOf(el), required: requiredOf(el, own),
        });
        continue;
      }
      // The question is the text around the whole group, minus the options.
      let box = g.els[0].parentElement;
      while (box && !g.els.every((e) => box.contains(e))) box = box.parentElement;
      const legend = box && box.tagName === 'FIELDSET' && box.querySelector('legend');
      const lb = box && box.getAttribute('aria-labelledby');
      let question = (legend && textOf(legend)) || (lb && byIds(lb)) || '';
      // Workday draws the boxes in a grid inside the question's own field: the question is that
      // field's legend (Dow's "Are you legally eligible to work ...", never seen, 2026-12-24).
      const owner = !question && box && box.closest('[data-automation-id^="formField-"]');
      const ownLegend = owner && owner.querySelector('legend');
      if (ownLegend && [...owner.querySelectorAll('input:not([type="hidden"]), select, textarea')].every((e) => g.els.includes(e))) question = textOf(ownLegend);
      // Oracle names the group on the row around the boxes; the nearest text was its error, "This info is
      // required.", and "Do you currently work at Cummins?" was answered Yes from that (2026-12-26).
      const named = !question && box && box.closest('[role="radiogroup"][aria-labelledby], [role="group"][aria-labelledby]');
      if (named && [...named.querySelectorAll('input:not([type="hidden"]), select, textarea')].every((e) => g.els.includes(e))) question = byIds(named.getAttribute('aria-labelledby'), rootOf(named)) || '';
      // Every option is labelled with the question itself (LinkedIn): that is the question.
      const said = !question && g.els.length > 1 ? clean(labelOf(g.els[0]) || '') : '';
      if (said && !opts.includes(said) && g.els.every((e) => clean(labelOf(e) || '') === said)) question = said;
      const around = box ? contextOf(g.els[0], opts) : '';
      if (!question) question = around;
      const ftype = g.type === 'radio' ? 'radio' : 'checkbox_group';
      fields.push({
        ref: remember(ftype, g.els, groupHad ? { had: true } : null), label: question, context: question, name: g.els[0].name || '',
        id: '', automation_id: '', autocomplete: '', type: ftype, options: opts, group: groupOf(g.els[0]),
        // Ashby marks a group required only with a class on its title (its "*" is drawn by CSS):
        // read as optional, "Which office is commutable" and "Where did you hear" were left
        // empty and the site refused the form (Lilt, Silver; #328).
        required: g.els.some((e) => e.required || e.getAttribute('aria-required') === 'true') || /[*✱]/.test(question) || (!!said && /[*✱]\s*$/.test(around)) || titleRequired(box),
      });
    }
    // A box inside a job's block (beside its Company / Title boxes): which job it is, so
    // its dates come from that job ("From: Month / Year" in LinkedIn's experience editor).
    for (const f of fields) {
      const r = refs.get(f.ref);
      const e = r && r.els && r.els[0] ? jobBlockOf(r.els[0]) : null;
      if (e) { f.entry_company = e.company; f.entry_title = e.title; }
    }
    return fields;
  }

  function copiedEntry(el) {
    let box = el.parentElement;
    for (let i = 0; i < 12 && box; i++, box = box.parentElement) {
      const dels = [...box.querySelectorAll('button')].filter((b) => /^\s*delete (experience|education)\s*$/i.test(b.innerText || ''));
      if (dels.length === 1) return true;
      if (dels.length > 1) return false;  // the list around several entries: not one entry
    }
    return false;
  }

  function jobBlockOf(el) {
    let box = el.parentElement;
    for (let i = 0; i < 10 && box; i++, box = box.parentElement) {
      const ins = [...box.querySelectorAll('input:not([type]), input[type=text]')];
      const comp = ins.find((x) => x !== el && /^(company|company name|employer|organi[sz]ation)\b/i.test(clean(labelOf(x) || '')));
      if (comp) {
        const tit = ins.find((x) => x !== el && /^(title|job title|position|designation|role)\b/i.test(clean(labelOf(x) || '')));
        return (comp.value || (tit && tit.value)) ? { company: comp.value || '', title: tit ? tit.value || '' : '' } : null;
      }
    }
    return null;
  }

  // ------------------------------------------------------------------------
  // Filling
  // ------------------------------------------------------------------------

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const fire = (el, type) => el.dispatchEvent(new Event(type, { bubbles: true }));

  // React and friends track the value on the prototype setter; assigning
  // el.value directly is overwritten on the next render.
  function setNative(el, value) {
    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype
      : el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
    setter.call(el, value);
  }

  const FORMS = new WeakMap();
  function formState(el, first, alts, question) {
    let fs = FORMS.get(el);
    if (!fs) {
      const forms = [first].concat((alts || []).map(String));
      const digits = (first.match(/^\s*(\d+(?:\.\d+)?)\b/) || [])[1];
      if (digits) forms.push(digits);  // "15 days" -> "15": number-only boxes
      fs = { forms: forms.filter((f, i) => f && forms.indexOf(f) === i), at: 0, question: question || '' };
      FORMS.set(el, fs);
    }
    return fs;
  }
  // The site says this box's answer is wrong ("Invalid input", "Enter a whole number" ...).
  function rejected(el) {
    if (el.getAttribute('aria-invalid') === 'true') return true;
    const ids = (el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean);
    const own = ids.map((id) => document.getElementById(id)).filter(Boolean);
    const said = own.map((e) => e.innerText || '').join(' ');
    const REFUSED = /invalid|enter a (valid|whole|number|decimal)|must be (a )?(number|numeric|whole|between)|only numbers|numeric value|whole number|field is required|please (select|make a selection|choose)/i;
    // The box has its own line for errors: what stands around it is another box's error, or the question's own
    // words ("(Only Whole Numbers Allowed)"), and a right answer was typed over for it (#472).
    if (own.length && /(^|\.)linkedin\.com$/.test(location.hostname)) return REFUSED.test(said);
    const box = el.tagName === 'FIELDSET' ? el.parentElement  // its error is drawn right after it
      : el.closest('[componentkey], [data-test-form-element], fieldset') || el.parentElement;
    const asks = el.matches('input, textarea') ? clean(labelOf(el) || '') : '';  // a group's nearest text can be the error itself
    const near = clean(box ? box.innerText || '' : '').replace(asks, ' ');
    return REFUSED.test(said + ' ' + near);
  }
  // Boxes the site rejected in every form we have: what to ask the operator.
  window.__jabStuck = () => {
    const out = [];
    for (const el of document.querySelectorAll('input, textarea')) {
      const fs = FORMS.get(el);
      if (!fs || !rejected(el)) continue;
      const ids = (el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean);
      // LinkedIn's words only ("Invalid input"), not its character counter ("25/20", "25 of 20 characters").
      const said = ids.map((id) => { const e = document.getElementById(id); return e ? (e.innerText || '') : ''; })
        .join('\n').split('\n').map((t) => t.trim())
        .filter((t) => t && !/^\d+\s*\/\s*\d+$|^\d+ of \d+ characters$/i.test(t)
          && /invalid|enter|must|number|whole|decimal|between|required/i.test(t)).join('; ');
      // The question as the matcher read it (with its section: "Work Experience 1 - From"),
      // never a bare label or the site's own error text.
      out.push({ question: clean(fs.question || labelOf(el) || el.getAttribute('aria-label') || ''), tried: fs.forms.slice(0, fs.at + 1),
                 said: said || 'Invalid input', type: 'text', options: [], max_chars: counterOf(el) });
    }
    // Choices LinkedIn flags ("This field is required") with nothing chosen: a Yes/No, a list.
    const seen = new Set();
    for (const g of document.querySelectorAll('dialog[open] fieldset, dialog[open] [role=radiogroup], dialog[open] select')) {
      const box = g.closest('[componentkey], [data-test-form-element]') || g.parentElement;
      if (!box || seen.has(box) || !rejected(g)) continue;
      const picked = g.tagName === 'SELECT' ? (g.selectedIndex > 0) : !!g.querySelector('input:checked, [aria-checked=true]');
      if (picked) continue;
      seen.add(box);
      const opts = g.tagName === 'SELECT' ? [...g.options].slice(1).map((o) => clean(o.textContent))
        : [...g.querySelectorAll('input[type=radio], input[type=checkbox], [role=radio]')].map(optionLabel);
      const ERR = /^(this field is required|invalid input|please (enter|select|make)|enter a )/i;
      const cand = [labelOf(g)].concat([...box.querySelectorAll('legend, label, p, span')].map((e) => e.innerText))
        .map((t) => clean(t || '')).filter((t) => t && !ERR.test(t) && !/^(yes|no|select an option)$/i.test(t));
      const q = cand[0] || '';
      if (!q) continue;
      out.push({ question: q.replace(/\s*\*$/, ''), tried: [], said: 'This field is required',
                 type: g.tagName === 'SELECT' ? 'select' : 'radio', options: opts.filter(Boolean) });
    }
    return out;
  };
  // A corrected answer into the one box that refused this question's others. True when the box holds it.
  window.__jabCorrect = (question, value) => {
    const boxes = [...document.querySelectorAll('input, textarea')].filter((el) => {
      const fs = FORMS.get(el);
      return fs && rejected(el) && clean(fs.question || labelOf(el) || '') === question;
    });
    if (boxes.length !== 1) return false;  // not sure which: none is touched
    const el = boxes[0], fs = FORMS.get(el);
    if (fs.forms.includes(value)) return false;
    fs.forms = fs.forms.slice(0, fs.at + 1).concat([value]);
    fs.at = fs.forms.length - 1;
    typeInto(el, value);
    if (String(el.value) !== value) typeKeys(el, value);
    return String(el.value) === value;
  };
  // Retype every rejected box in its next equivalent form. Returns how many changed.
  window.__jabNextForm = () => {
    let changed = 0;
    for (const el of document.querySelectorAll('input, textarea')) {
      const fs = FORMS.get(el);
      if (!fs || fs.at >= fs.forms.length - 1 || !rejected(el)) continue;
      fs.at += 1;
      const v = fs.forms[fs.at];
      typeInto(el, v);
      if (String(el.value) !== v) typeKeys(el, v);
      changed++;
    }
    return changed;
  };

  function typeInto(el, value) {
    el.focus();
    setNative(el, value);
    fire(el, 'input');
    fire(el, 'change');
    el.blur();
    fire(el, 'blur');
  }

  // A text box that shows its answer while Workday's own copy of the form has none: Philips' School
  // was on the screen, and refused as "required and must have a value" (2026-12-25). Workday keeps
  // the box's value attribute the same as its own copy, so an empty one gives it away. The box is
  // emptied first: the same words put in again are no change, and the page would not hear them.
  const retyped = new WeakMap();
  const lostText = (el) => FORMS.has(el) && el.isConnected && !el.disabled && !!(el.value || '').trim()
    && (el.getAttribute('value') === '' || (el.getAttribute('aria-invalid') === 'true'
      && (el.getAttribute('aria-describedby') || '').split(/\s+/).some((id) => {
        const e = id && document.getElementById(id);
        return e && /required and must have a value/i.test(e.textContent);
      })));
  // The boxes still lost after that, marked for the driver to type into with real keys (Roche's page heard
  // nothing a script put in, 2026-12-25). Returns their texts, in the order of the marks.
  window.__jabLost = () => {
    document.querySelectorAll('[data-jab-lost]').forEach((e) => e.removeAttribute('data-jab-lost'));
    if (!/(^|\.)myworkday(jobs|site)?\.com$/i.test(location.hostname)) return [];
    return deepAll('input, textarea').filter((e) => lostText(e) && e.getAttribute('role') !== 'spinbutton')
      .map((e, i) => { e.setAttribute('data-jab-lost', String(i)); return e.value; });
  };
  window.__jabRetype = async () => {
    let count = 0;
    if (!/(^|\.)myworkday(jobs|site)?\.com$/i.test(location.hostname)) return count;
    // A textarea has no value attribute: only the site's own "required" beside its text tells it was lost
    // (The Hartford's "desired start date", 2026-12-25).
    for (const el of deepAll('input, textarea')) {
      const tries = retyped.get(el) || 0;
      if (tries >= 3 || !lostText(el)) continue;
      retyped.set(el, tries + 1);
      const text = el.value;
      el.focus();
      setNative(el, '');
      fire(el, 'input');
      await sleep(50);
      typeInto(el, text);
      await sleep(50);
      count++;
    }
    return count;
  };

  const n = (t) => clean(t).toLowerCase().replace(/[^a-z0-9+]+/g, ' ').trim();

  // The slow way, for fields that ignore a value set at once: one key at a time.
  function typeKeys(el, value) {
    el.focus();
    setNative(el, '');
    fire(el, 'input');
    for (const ch of String(value)) {
      el.dispatchEvent(new KeyboardEvent('keydown', { key: ch, bubbles: true }));
      el.dispatchEvent(new KeyboardEvent('keypress', { key: ch, bubbles: true }));
      setNative(el, el.value + ch);
      el.dispatchEvent(new InputEvent('input', { bubbles: true, data: ch, inputType: 'insertText' }));
      el.dispatchEvent(new KeyboardEvent('keyup', { key: ch, bubbles: true }));
    }
    fire(el, 'change');
    el.blur();
    fire(el, 'blur');
  }

  function setRich(el, value) {
    el.focus();
    const sel = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(el);
    sel.removeAllRanges();
    sel.addRange(range);
    // insertText goes through the editor's own input handling (Quill, ProseMirror, Draft).
    if (!document.execCommand('insertText', false, value) || !clean(el.textContent)) {
      el.textContent = value;
      el.dispatchEvent(new InputEvent('input', { bubbles: true, data: value, inputType: 'insertText' }));
    }
    el.blur();
  }

  // Did the field keep the answer? Compared as a person would read it.
  const stuck = (r, v) => {
    const now = readValue(r);
    const have = Array.isArray(now) ? now.join(' ') : now;
    if (!have) return false;
    const digits = (x) => String(x).replace(/\D/g, '');
    // A box that formats what is typed ("+91 90000 00000"): the digits are what count.
    if (digits(v).length >= 6 && digits(have).endsWith(digits(v))) return true;
    return n(have) === n(v) || n(have).includes(n(v)) || n(v).includes(n(have));
  };

  function chooseSelect(el, text) {
    const want = n(text);
    const opt = [...el.options].find((o) => n(o.text) === want);
    if (!opt) return false;
    setNative(el, opt.value);
    fire(el, 'input');
    fire(el, 'change');
    return true;
  }

  function markedRequired(el) {
    return el.getAttribute('aria-required') === 'true' || !!el.querySelector('input[required], [aria-required=true]');
  }

  function pressOn(el) {
    for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
      el.dispatchEvent(new MouseEvent(t, { bubbles: true, cancelable: true }));
    }
  }

  function tick(els, texts) {
    const want = new Set(texts.map(n));
    let hit = 0;
    for (const el of els) {
      if (!want.has(n(optionLabel(el)))) continue;
      hit++;
      if (!el.checked) el.click();
    }
    if (!hit) return false;
    // Already chosen counts (LinkedIn pre-selects remembered answers), and a page that redraws
    // its radios after a click is read again by name rather than through the old elements.
    const name = els[0] && els[0].name;
    const root = els[0] && els[0].getRootNode ? els[0].getRootNode() : document;
    const now = name && root.querySelectorAll ? [...root.querySelectorAll('input[name="' + CSS.escape(name) + '"]')] : els;
    return (now.length ? now : els).some((el) => el.checked && want.has(n(optionLabel(el))));
  }

  // The option among ``opts`` for the first answer in ``wants`` that one matches.
  function bestOption(opts, wants) {
    for (const w of wants) {
      const want = n(w);
      if (!want) continue;
      const exact = opts.find((o) => n(optText(o)) === want);
      if (exact) return exact;
      // Several options holding the answer: the one with the fewest other words. "Careers page"
      // is "MongoDB Careers Page", not "College Careers Page / Event" listed before it (#290).
      const words = (o) => n(optText(o)).split(' ').length;
      const fewest = (list) => list.reduce((best, o) => (best === null || words(o) < words(best) ? o : best), null);
      const hit = fewest(opts.filter((o) => n(optText(o)).startsWith(want + ' ')))
        || (want.length >= 4 ? fewest(opts.filter((o) => (' ' + n(optText(o)) + ' ').includes(' ' + want + ' '))) : null);
      if (hit) return hit;
      // The site's shorter name inside the answer ("University of Textiles and Energy Studies"
      // for "University of Textiles and Energy Studies (UTES), Nagpur"): the longest such.
      const inside = opts.filter((o) => { const t = n(optText(o)); return t.length >= 8 && t.split(' ').length >= 2 && (' ' + want + ' ').includes(' ' + t + ' '); });
      if (inside.length) return inside.reduce((a, b) => (n(optText(b)).length > n(optText(a)).length ? b : a));
    }
    return null;
  }

  // The options of this combobox's own list when it names one, else any visible.
  function comboOptions(el) {
    const id = el.getAttribute('aria-controls') || el.getAttribute('aria-owns');
    const own = id && document.getElementById(id);
    // Its own list, once shown; while it is still hidden, nothing (not another box's open list).
    if (own && !visible(own)) return [];
    const scope = own || document;
    return [...scope.querySelectorAll('[role="option"], [role="treeitem"], .select2-results__option, .chosen-results li, .choices__item--choice')]
      .filter((o) => visible(o) && !/loading|searching|no results/i.test(o.textContent));
  }

  // Lists that load from the server show "Loading…" first: wait for them (up to ~8 s).
  const LOADING = /loading|searching|please wait|fetching/i;
  function listLoading(el) {
    const id = el.getAttribute && (el.getAttribute('aria-controls') || el.getAttribute('aria-owns'));
    const own = id && document.getElementById(id);
    if (own && own.getAttribute('aria-busy') === 'true') return true;
    return deepAll('[role="listbox"], [role="tree"], .select2-results, .select2-results__option, [class*="loading" i], [aria-busy="true"]')
      .some((x) => visible(x) && !x.closest('#' + PANEL_ID) && (x.getAttribute('aria-busy') === 'true'
        || (LOADING.test(x.textContent || '') && (x.textContent || '').length < 60) || /loading|spinner/i.test(String(x.className))));
  }

  // The longest any one field may take, however its list loads.
  const FIELD_BUDGET_MS = 8000;
  const POLL_MS = 100;

  // Wait for one of ``wants`` to appear: picked the moment it shows. Gives up after
  // ``ms`` unless the list says it is still loading, and never past ``deadline``.
  async function waitOption(el, wants, ms, deadline) {
    const start = Date.now();
    while (Date.now() < deadline) {
      const hit = bestOption(comboOptions(el), wants);
      if (hit) return hit;
      if (Date.now() - start >= ms && !listLoading(el)) return null;
      await sleep(POLL_MS);
    }
    return bestOption(comboOptions(el), wants);
  }

  // A dropdown drawn by script shows its options only once opened, so the scan saw none and
  // the answer was chosen blind (a "Yes" to "Is your citizenship Cuba, Iran...?", #290). Open
  // it the ways the survey found (press it; ArrowDown for Ashby; the toggle beside it), read
  // the options that appear, close it with Escape. None appear: it is a type-to-search box.
  async function peekOptions(el) {
    const input = el.tagName === 'INPUT' ? el : (el.querySelector('input') || el);
    const box = input.closest('[class*="control" i]') || input.parentElement;
    const now = () => deepAll('[role="option"]').filter((o) => visible(o) && !o.closest('#' + PANEL_ID));
    const before = new Set(now());
    const tries = el.tagName === 'BUTTON' ? [() => pressOn(el)] : [
      () => pressOn(box || input),
      () => { input.focus(); input.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', code: 'ArrowDown', keyCode: 40, bubbles: true })); },
      () => { const b = input.parentElement && input.parentElement.querySelector('button'); if (b) pressOn(b); },
    ];
    // The box's own list when it names one (aria-controls / aria-owns), else any new options.
    const ownId = input.getAttribute('aria-controls') || input.getAttribute('aria-owns');
    const read = () => {
      const own = ownId && document.getElementById(ownId);
      // A box naming its own list is read from that list only, never from another still open
      // (SuccessFactors leaves the last box's list showing: Gender read as phone codes).
      const pool = ownId && own ? (visible(own) ? [...own.querySelectorAll('[role="option"], li')].filter(visible) : [])
        : ownId ? [] : now().filter((o) => !before.has(o));
      return pool.filter((o) => !LOADING.test(o.textContent || ''));
    };
    const texts = (els) => [...new Set(els.map((o) => clean(o.textContent)).filter(Boolean))];
    let got = [];
    for (const go of tries) {
      go();
      for (let i = 0; i < 8 && !got.length; i++) {
        await sleep(100);
        got = read();
      }
      if (got.length) break;
    }
    // One list shared by every box (SuccessFactors): it shows the previous box's options for a
    // moment before its own arrive (Gender read as the phone codes, 2026-12-16). Read until the
    // list is not the last one read and has stopped changing (up to ~2 s).
    let list = texts(got);
    const key = (l) => l.slice(0, 40).join('\u0001');
    for (let i = 0; i < 20 && list.length; i++) {
      await sleep(100);
      const again = texts(read());
      // A button's list is only ever options that came with its own press (``before``): the same
      // Yes / No as the last one is its own, read at once (JLL's twelve took the whole budget).
      if (key(again) === key(list) && (el.tagName === 'BUTTON' || key(list) !== peekOptions.last || i >= 15)) break;
      list = again;
    }
    peekOptions.last = key(list);
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', keyCode: 27, bubbles: true }));
    // A button's list that Escape leaves open (Workday): the button pressed again shuts it.
    if (el.tagName === 'BUTTON') {
      await sleep(120);
      if (el.getAttribute('aria-expanded') === 'true' || read().length) pressOn(el);
      for (let i = 0; i < 10 && read().length; i++) await sleep(100);
    }
    if (input.blur) input.blur();
    await sleep(80);
    return list.slice(0, 300);
  }

  // Each dropdown of this pass with no options read yet: its options (or that it is a typeahead).
  // Within a time budget, so a page of many lists still fills.
  // Tells the bot the script is still getting somewhere (wait_filled): it once went on to the next
  // page before the answers were in, and the site's remembered ones were sent (Ecolab, 2026-12-25).
  const beat = () => { window.__jabBeat = (window.__jabBeat || 0) + 1; };

  async function readDropdowns(fields) {
    const until = Date.now() + ((AUTO && AUTO.readBudgetMs) || 15000);  // tests set a small one
    for (const f of fields) {
      if (f.type !== 'combobox' || (f.options && f.options.length)) continue;
      beat();
      const r = refs.get(f.ref);
      const el = r && r.els[0];
      // Read in an earlier pass: kept on a question's button (a fixed list; never a State that
      // follows its Country).
      if (el && el.__jabOptions) { f.options = el.__jabOptions; continue; }
      if (Date.now() > until) { readLeft = true; f.later = true; continue; }  // the rest in the next pass
      // A button that opens a list is read too when it is a form's question (Workday's: their
      // options went to the rules and to Telegram as none, 2026-12-18); never a header menu.
      const formButton = el.tagName === 'BUTTON' && el.getAttribute('aria-haspopup') === 'listbox'
        && !el.closest('header, [data-automation-id="utilityMenuButton"]') && !!el.closest('fieldset, [data-automation-id^="formField"]');
      if (!el || (el.tagName === 'BUTTON' && !formButton) || !visible(el)) continue;
      // A location / city box only ever offers what is typed.
      // So does a school or employer box: its list is a few hundred of thousands, read by typing.
      // Only a box NAMED so: "How did you hear about our company?" is an ordinary list.
      if ((f.label || '').length < 50 && /^(your |current |previous |most recent )?(location|city|address|town|school|university|college|institut\w*|employer|company)( name)?\b/i.test(f.label || '')) { f.typeahead = true; continue; }
      try {
        const opts = await peekOptions(el);
        // Only its "Select One": the list isn't there yet (Dow's Degree follows its School,
        // 2026-12-24). Read again in the next passes, a few times at most.
        if (opts.length && opts.every((o) => /^(-+ *)?((please )?(select|choose)( one| an option)?)?[ .-]*$/i.test(clean(o)))
            && (el.__jabEmptyReads = (el.__jabEmptyReads || 0) + 1) <= 3) {
          readLeft = true; f.later = true; continue;
        }
        if (opts.length) { f.options = opts; r.options = opts; if (formButton && el.closest('fieldset')) el.__jabOptions = opts; } else f.typeahead = true;
      } catch (e) { /* left as it was */ }
    }
  }

  async function chooseCombo(el, text, alts) {
    const wants = [text].concat(alts || []);
    const deadline = Date.now() + FIELD_BUDGET_MS;
    const input = el.tagName === 'INPUT' ? el : el.querySelector('input');
    const side = input && input.parentElement && input.parentElement.querySelector('button');
    // 1. Open it: a click shows the whole list on most pick-lists (SuccessFactors, Workday).
    // react-select opens from its control box, not from the input inside it (Greenhouse's School).
    const control = input && input.closest('[class*="select__control"], [class*="-control"]');
    // A dropdown that names no list of its own (Workday's question buttons): the list still open
    // from the one before is closed first, or its options are taken for this one's (Accenture,
    // 2026-12-18: the non-compete's "No" went into the work-authorisation question above it).
    const ownsList = (input || el).getAttribute('aria-controls') || (input || el).getAttribute('aria-owns');
    if (!ownsList && el.tagName === 'BUTTON') {
      const stale = () => deepAll('[role="listbox"]').filter((l) => visible(l) && !l.closest('#' + PANEL_ID)
        && !l.matches('[data-automation-id="selectedItemList"]') && !l.contains(el));
      const esc = (t) => t.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', keyCode: 27, bubbles: true }));
      for (let t = 0; t < 15 && stale().length; t++) {
        esc(document.activeElement || document.body);
        stale().forEach(esc);
        // Escape doesn't close every list (GE Vernova's Country stayed open and every dropdown
        // after it was given up, 2026-12-18): its own button pressed again shuts it, else a press
        // beside the form.
        if (t === 3 || t === 8) {
          document.querySelectorAll('button[aria-haspopup="listbox"][aria-expanded="true"]').forEach((b) => {
            if (b !== el && !b.closest('header, [data-automation-id="utilityMenuButton"]')) pressOn(b);
          });
        }
        if (t === 6 || t === 11) pressOn(document.querySelector('h2, h3, [data-automation-id="pageFooter"]') || document.body);
        await sleep(120);
      }
      if (stale().length) return false;
    }
    // Already open (a search before this one left it so): a press would close it.
    if ((input || el).getAttribute('aria-expanded') !== 'true') pressOn(control && control.contains(input) ? control : (input || el));
    let hit = await waitOption(input || el, wants, 800, deadline);
    // 2a. A search box the widget opened (Select2, Chosen): search there.
    if (!hit) {
      const search = [document.activeElement, ...deepAll('.select2-search__field, .chosen-search input, .choices__input--cloned, input[type="search"]')]
        .find((x) => x && x !== input && x.tagName === 'INPUT' && visible(x) && !x.closest('#' + PANEL_ID));
      if (search) {
        search.focus();
        setNative(search, text);
        search.dispatchEvent(new InputEvent('input', { bubbles: true, data: text, inputType: 'insertText' }));
        search.dispatchEvent(new KeyboardEvent('keyup', { key: text.slice(-1), bubbles: true }));
        hit = await waitOption(input || el, wants, 2500, deadline);  // results may come from the server
      }
    }
    // 2. Type to filter (long lists, react-select). A long answer the list never spells out
    // whole ("... (UTES), Nagpur") is searched again by its first words.
    const words = String(text).replace(/[(),].*$/, '').trim().split(/\s+/);
    for (const q of [text, words.slice(0, 4).join(' ')]) {
      if (hit || !input || !q || Date.now() >= deadline) break;
      input.focus();
      setNative(input, q);
      fire(input, 'input');
      input.dispatchEvent(new KeyboardEvent('keyup', { key: q.slice(-1), bubbles: true }));
      // Suggestions come from the server a second or two after typing (Wipro, 2026-12-16).
      hit = await waitOption(input, wants, 4000, deadline);
      if (words.length <= 4 && q === text) break;
    }
    // 3. The arrow button beside it.
    if (!hit && side && Date.now() < deadline) {
      if (input) { setNative(input, ''); fire(input, 'input'); }
      pressOn(side);
      hit = await waitOption(input || el, wants, 1000, deadline);
    }
    if (hit) {
      const inner = hit.querySelector('a, [role="menuitem"]');
      const hitText = n(textOf(hit) || hit.textContent || '');
      pressOn(inner || hit);
      await sleep(200);
      // A button shows what was chosen: it must be this one that changed.
      if (!ownsList && el.tagName === 'BUTTON') {
        for (let t = 0; t < 10 && n(textOf(el) || el.textContent || '') !== hitText; t++) await sleep(100);
        if (n(textOf(el) || el.textContent || '') !== hitText) return null;  // pressed, not taken
      }
      return true;
    }
    // Close the list without choosing. Escape never submits. Emptied first: clearing the search
    // afterwards would open the list again.
    if (input) { setNative(input, ''); fire(input, 'input'); }
    (input || el).dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', keyCode: 27, bubbles: true }));
    if (input && input.blur) input.blur();
    await sleep(100);
    return false;
  }

  // A text box with a suggestion list beside it (Lever's location): typing alone
  // leaves the choice unmade. Search, then click the suggestion that matches.
  function looksTypeahead(el) {
    if (el.getAttribute('aria-autocomplete') || el.getAttribute('aria-controls') || el.getAttribute('role') === 'combobox') return true;
    const box = el.parentElement;
    return !!(box && box.querySelector('[class*="dropdown" i], [class*="autocomplete" i], [class*="suggest" i], [class*="typeahead" i]'));
  }

  function suggestionsNear(el) {
    const scope = el.closest('li, .application-field, [class*="field" i]') || el.parentElement;
    const local = [...scope.querySelectorAll('[role="option"], [class*="result" i] > *, [class*="suggest" i] > *, li')]
      .filter((o) => visible(o) && o !== el && !o.contains(el) && clean(o.textContent));
    return local.length ? local : [...document.querySelectorAll('[role="option"]')].filter(visible);
  }

  async function typeahead(el, search, full, wider = true) {
    const want = n(search);
    // The rest of the answer ("Kerala", "India") tells "Kochi, Ernakulam, Keralam, IND" from "Kochi, JPN":
    // each of its words whose first three letters begin a word of the suggestion counts.
    const rest = n(full).split(' ').filter((w) => w.length >= 3 && !want.split(' ').includes(w));
    const score = (o) => { const ws = n(o.textContent).split(' '); return rest.filter((w) => ws.some((x) => x.startsWith(w.slice(0, 3)))).length; };
    const pick = async (rounds) => {
      for (let i = 0; i < rounds; i++) {
        await sleep(250);
        const opts = suggestionsNear(el);
        const exact = opts.find((o) => n(o.textContent) === n(full));
        const starts = opts.filter((o) => n(o.textContent).startsWith(want));
        const hit = exact || starts.reduce((b, o) => (b === null || score(o) > score(b) ? o : b), null);
        if (hit) { pressOn(hit); await sleep(200); return true; }
      }
      return false;
    };
    // A pick counts once it has stayed: a late answer to an earlier search can undo it (Lever's
    // location emptied itself 2 s after the pick, #290). Then it is typed and picked again.
    const kept = async () => { const v = el.value; await sleep(2500); return !!v && el.value === v; };
    el.focus();
    setNative(el, search);
    fire(el, 'input');
    el.dispatchEvent(new KeyboardEvent('keyup', { key: search.slice(-1), bubbles: true }));
    if (await pick(6) && await kept()) return true;
    // Some lists answer only to keys pressed one by one (Lever's location, #290): type it that way,
    // without leaving the box (that would close the list).
    for (let tries = 0; tries < 2; tries++) {
      el.focus();
      setNative(el, '');
      fire(el, 'input');
      for (const ch of String(search)) {
        el.dispatchEvent(new KeyboardEvent('keydown', { key: ch, bubbles: true }));
        el.dispatchEvent(new KeyboardEvent('keypress', { key: ch, bubbles: true }));
        setNative(el, el.value + ch);
        el.dispatchEvent(new InputEvent('input', { bubbles: true, data: ch, inputType: 'insertText' }));
        el.dispatchEvent(new KeyboardEvent('keyup', { key: ch, bubbles: true }));
      }
      if (await pick(16) && await kept()) return true;
    }
    // The list knows no such city: some only list countries (Silver's Ashby location offers "India"
    // and nothing for "Kochi", 2026-12-23). Try the wider parts of the answer, region then country.
    if (wider) {
      const parts = String(full).split(',').map((x) => x.trim()).filter(Boolean);
      for (const part of parts.slice(1)) {
        if (n(part) === want) continue;
        if (await typeahead(el, part, part, false)) return true;
      }
    }
    // No list came: keep the full answer typed, for a person to confirm.
    setNative(el, full);
    fire(el, 'input');
    fire(el, 'change');
    return false;
  }

  // Workday's search box: type, Enter to search (a synthetic key never submits a
  // form), then click the result. A category ("Job Posting Sites >") opens its
  // list, which is searched again.
  const PROMPT_OPTS = '[data-automation-id="promptOption"], [data-automation-id="promptLeafNode"], [role="option"]';

  // A search that found nothing: Workday says "No Items." in the list it opens.
  const promptEmpty = () => [...document.querySelectorAll('[data-automation-id="activeListContainer"], [role="listbox"]')]
    .some((l) => visible(l) && /^\s*no (items|results|matches)\b/i.test(textOf(l)));

  // Workday's search-and-pick list, read whole: a click shows its top level, where a category
  // (a chevron, no tick box) opens its own options in place (Accenture's How Did You Hear: nine
  // categories, "Not Listed" under Other). Every option with its category, read once per field.
  const PROMPT_ITEM = '[data-automation-id="activeListContainer"] [data-automation-id="menuItem"]';
  const itemLabel = (it) => {
    const o = it.querySelector('[data-automation-id="promptOption"]');
    return ((o && (o.getAttribute('data-automation-label') || o.textContent)) || it.textContent || '').trim();
  };
  const isCategory = (it) => !it.querySelector('input') && !!it.querySelector('svg');
  const shownItems = () => [...document.querySelectorAll(PROMPT_ITEM)].filter(visible);

  // The list draws its rows bit by bit, and only those in view: Citi's was read as "Advertising,
  // Agency" the moment it opened (2026-12-24). Every row: waited for until no more come, then
  // scrolled through. ``find``: stop at that row, left in view to be pressed.
  const listScroller = () => [...document.querySelectorAll('[data-automation-id="activeListContainer"], [data-automation-id="activeListContainer"] *')]
    .find((e) => e.clientHeight > 20 && e.scrollHeight > e.clientHeight + 4 && /auto|scroll/.test(getComputedStyle(e).overflowY));
  // Just opened, the list can stand 1 px high with its first rows only: Jabil's was read as "Network,
  // Other Advertisement" of seven, "Website" among those missed (2026-12-26). Its rows are not all there yet.
  const squashed = () => [...document.querySelectorAll('[data-automation-id="activeListContainer"]')]
    .some((l) => l.clientHeight <= 20 && l.scrollHeight > l.clientHeight + 30);
  async function everyItem(find) {
    const seen = new Map();
    const take = () => {
      for (const it of shownItems()) {
        const label = itemLabel(it);
        if (label && !seen.has(label)) seen.set(label, isCategory(it));
        if (find !== undefined && label === find) return it;
      }
      return null;
    };
    let hit = take();
    for (let quiet = 0, t = 0; !hit && quiet < 4 && t < 20; t++) {
      const n0 = seen.size;
      await sleep(80);
      hit = take();
      quiet = seen.size === n0 && !squashed() ? quiet + 1 : 0;
    }
    const box = !hit && listScroller();
    if (box) {
      box.scrollTop = 0;
      for (let t = 0; t < 40 && !hit; t++) {
        await sleep(90);
        hit = take();
        if (hit || box.scrollTop + box.clientHeight >= box.scrollHeight - 2) break;
        box.scrollTop += Math.max(30, box.clientHeight * 0.8);
      }
      if (!hit) { await sleep(90); hit = take(); }
      if (!hit) box.scrollTop = 0;
    }
    return find !== undefined ? hit : [...seen].map(([label, category]) => ({ label, category }));
  }

  // Read in parts when one field's 8 s are not enough (Accenture's nine categories): what was read
  // is kept for the page, and the next pass goes on from the next category.
  const promptTrees = new Map();
  async function promptTree(el, listNow, deadline) {
    const until = async (test, ms) => {
      const end = Math.min(deadline, Date.now() + ms);
      while (Date.now() < end) { if (test()) return true; await sleep(50); }
      return test();
    };
    const key = location.pathname + '|' + (labelOf(el) || el.id || '');
    const st = promptTrees.get(key) || { tree: null, done: new Set(), top: null };
    promptTrees.set(key, st);
    // Read again each time: the first look can hold only the first rows (Philips' and Syneos' lists were
    // read as two categories of nine, and an untrue source was picked, 2026-12-25).
    const topUp = async () => {
      if (!st.top) { st.top = []; st.tree = []; }
      for (const t of await everyItem()) {
        if (st.top.some((k) => k.label === t.label)) continue;
        st.top.push(t);
        if (!t.category) st.tree.push({ label: t.label, path: [] });
      }
    };
    await topUp();
    for (;;) {
      let cat = st.top.find((t) => t.category && !st.done.has(t.label));
      if (!cat) {
        await topUp();
        cat = st.top.find((t) => t.category && !st.done.has(t.label));
        if (!cat) {
          // Still squashed: more rows are to come. Closed, and opened again by the next pass, a few times.
          if (squashed() && (st.squashed = (st.squashed || 0) + 1) <= 6) return { tree: st.tree, whole: false };
          break;
        }
      }
      if (Date.now() >= deadline - 600) return { tree: st.tree, whole: false };
      const item = await everyItem(cat.label);
      if (!item) return { tree: st.tree, whole: false };
      const before = listNow();
      pressOn(item.querySelector('[data-automation-id="promptOption"]') || item);
      if (!await until(() => listNow() && listNow() !== before, 2000)) return { tree: st.tree, whole: false };
      for (const it of await everyItem()) st.tree.push({ label: it.label, path: [cat.label] });
      st.done.add(cat.label);
      // Back to the top level: closed and opened again.
      el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      await sleep(80);
      el.focus();
      pressOn(el);
      if (!await until(() => shownItems().some((it) => itemLabel(it) === st.top[0].label), 2000)) return { tree: st.tree, whole: false };
    }
    return { tree: st.tree, whole: true };
  }

  // The first of ``wants`` the list has: the same name, else a name holding it or held by it.
  const LOOSE_SOURCE = /^(others?|online|internet|website)$/;
  // "Other" by a longer name that says nothing more. "Other Event", "Other Advertisement" (Comcast) name a
  // way of hearing that is not true, and are never taken.
  const PLAIN_OTHER = /^others?( (source|sources|website|web site|site|not listed|not specified|unspecified|please specify|specify|please explain|please describe|method|methods|channel|channels|means|ways?|reason|option))*$/;
  // Nothing better in the list or its search: a loose word after all, so the form isn't left standing.
  const pickLoosely = (tree, wants) => {
    for (const want of wants.filter((x) => LOOSE_SOURCE.test(n(String(x))))) {
      const w = n(String(want));
      const hit = tree.find((t) => (/^others?$/.test(w) ? PLAIN_OTHER.test(n(t.label)) : n(t.label).startsWith(w + ' ')));
      if (hit) return { want, hit };
    }
    return null;
  };

  function pickFromTree(tree, all) {
    // A board by name only after the company's own site, also where that is a category ("JLL Careers").
    const board = (x) => /^linked ?in$/.test(n(String(x)));
    const wants = all.filter((x) => !board(x));
    const last = all.filter(board);
    if (wants.length && last.length) return pickFromTree(tree, wants) || pickFromTree(tree, last);
    if (!wants.length) wants.push(...last);
    // "India" / "Indian" is never "British Indian Ocean Territory" (M&G, Medline 2026-12-24).
    if (wants.some((x) => /^indian?$/.test(n(String(x))))) tree = tree.filter((t) => !/indian ocean|american indian/.test(n(t.label)));
    for (const want of wants) {
      const w = n(String(want));
      const hit = tree.find((t) => n(t.label) === w)
        || (LOOSE_SOURCE.test(w)  // one loose word is not the name of a source it sits in: "online" took "Online Career
          // Center Mexico" (Citi), "internet" "Internet Job Board - CareerBuilder" (Ecolab), both sent 2026-12-25.
          // "Other ..." only where the rest names no other way of hearing ("Other (Conference)", "Other Advertisement").
          ? /^others?$/.test(w) && tree.find((t) => PLAIN_OTHER.test(n(t.label)))
          // "Job board" is no board by another name ("Online Career Center Mexico SAPI Job Board").
          : /^job (board|site|portal)s?$/.test(w)
            ? tree.find((t) => /^(other |online |internet )?job (board|site|portal)s?$|\blinked ?in\b.*\bjob |\bother job (board|site|portal)/.test(n(t.label)))
          : w.length >= 4 && tree.find((t) => n(t.label).includes(w) || (n(t.label).length >= 4 && w.includes(n(t.label)))));
      if (hit) return { want, hit };
    }
    // A choice that names a category ("Company website": JLL lists "JLL Careers" under "Company
    // Website", 2026-12-18): its first option.
    for (const want of wants) {
      const w = n(String(want));
      const hit = tree.find((t) => t.path.some((c) => n(c) === w))
        || (w.length >= 4 && tree.find((t) => t.path.some((c) => n(c).length >= 4 && (n(c).includes(w) || w.includes(n(c))))));
      // Its first option only when that is no more than the category said again, or an own page: under
      // "Job Board" the first is one board among many, never used ("104.com", Syneos 2026-12-25).
      if (hit && /job ?boards?|job sites?|social|online|internet|other/i.test(hit.path.join(' ')) ) {
        const under = tree.filter((t) => t.path.join('|') === hit.path.join('|'));
        const own = under.find((t) => /linked ?in/i.test(t.label)) || under.find((t) => /^(other|others|not listed|any)\b/i.test(t.label) && !/^\s*others?\s*[(:-]|\bads?\b|advert/i.test(t.label))
          || under.find((t) => t.path.some((c) => n(c) === n(t.label)));
        if (own) return { want, hit: own };
        continue;
      }
      if (hit) {
        // Several under the company's own site: the one that says so, not the first ("Kinapse, a Syneos
        // Health Company", 2026-12-25). None says so: the next choice.
        const under = tree.filter((t) => t.path.join('|') === hit.path.join('|'));
        const own = under.length > 1 && /site|career/i.test(hit.path.join(' '))
          ? under.find((t) => /career|web ?site|\bsite\b/i.test(t.label)) : hit;
        if (own) return { want, hit: own };
      }
    }
    return null;
  }

  async function choosePrompt(el, wants) {
    const deadline = Date.now() + FIELD_BUDGET_MS;
    const box = promptBox(el);
    const chosen = () => !!(box && box.querySelector('[data-automation-id="selectedItem"], [data-automation-id="selectedItemList"] li'));
    // The list's whole shown text (textOf leaves controls out, and this list is all options).
    const listNow = () => [...document.querySelectorAll('[data-automation-id="activeListContainer"]')]
      .filter(visible).map((l) => (l.innerText || '').trim()).join('|');
    // Kept for the bot, which logs it when the box is still empty in the end (Citi, 2026-12-24).
    const trace = (m) => {
      const said = (window.__jabPromptTrace = window.__jabPromptTrace || []);
      said.push(clean(labelOf(el) || el.id || '').slice(0, 40) + ': ' + m);
      if (said.length > 60) said.shift();
      if (window.__jabTrace) console.log('[jab prompt] ' + m);
    };
    const close = () => el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    // Filled in from the last application there: kept when it is one of the answers, else taken out and
    // chosen again (Citi remembered "Online Career Center Mexico", 2026-12-25).
    if (chosen()) {
      const item = box.querySelector('[data-automation-id="selectedItem"], [data-automation-id="selectedItemList"] li');
      const said = clean((item && item.textContent) || '');
      if (!AUTO || pickFromTree([{ label: said, path: [] }], wants)) return true;
      const x = item.querySelector('[data-automation-id="DELETE_charm"], [aria-label*="remove" i], [aria-label*="delete" i], [role="button"], button');
      if (x) pressOn(x); else { el.focus(); el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Backspace', code: 'Backspace', keyCode: 8, bubbles: true })); }
      for (let t = 0; t < 15 && chosen(); t++) await sleep(100);
      trace('held ' + JSON.stringify(said) + ', no answer of ours: ' + (chosen() ? 'would not go' : 'taken out'));
      if (chosen()) return true;
    }
    el.focus();
    pressOn(el);
    for (let t = 0; t < 25 && !shownItems().length; t++) await sleep(POLL_MS);
    trace('opened: ' + JSON.stringify(shownItems().slice(0, 40).map((it) => itemLabel(it) + (isCategory(it) ? ' >' : ''))));
    if (!shownItems().length) {  // a press on the box didn't open it (Ingram Micro): its list icon
      const icon = (promptBox(el) || el.parentElement || document).querySelector('[data-automation-id="promptIcon"]');
      if (icon) { pressOn(icon); for (let t = 0; t < 15 && !shownItems().length; t++) await sleep(POLL_MS); }
    }
    // An answer that names its category ("Citizen (India)" under "India"): gone to straight away. The
    // list of every country is too long to read whole, and it arrives a few rows at a time
    // (Caterpillar, 2026-12-24: read as Afghanistan and Aland Islands, and left empty). Only that very
    // answer is taken, never its neighbour "Non-citizen (India)".
    const homed = wants.map((w) => /^\S.*\(([^()]+)\)$/.exec(String(w).trim())).find(Boolean);
    if (homed && shownItems().some(isCategory)) {
      const reach = async (label, tries) => {
        for (let t = 0; t < tries; t++) { const it = await everyItem(label); if (it) return it; await sleep(250); }
        return null;
      };
      const home = await reach(homed[1], 2);
      if (home && isCategory(home)) {
        pressOn(home.querySelector('[data-automation-id="promptOption"]') || home);
        const leaf = await reach(homed[0].trim(), 6);
        if (leaf) pressOn(leaf.querySelector('input[type="checkbox"], input[type="radio"]') || leaf.querySelector('[data-automation-id="promptOption"]') || leaf);
        for (let t = 0; leaf && t < 20 && !chosen(); t++) await sleep(POLL_MS);
        trace('straight to ' + homed[1] + ': ' + (leaf ? 'pressed ' + homed[0] : 'no ' + homed[0]) + ', chosen ' + chosen());
        close();
        return chosen();
      }
      const sc = listScroller();
      trace('no ' + homed[1] + ' in the list; scrolls ' + JSON.stringify(sc && [sc.scrollTop, sc.clientHeight, sc.scrollHeight]) + ', shown '
        + JSON.stringify(shownItems().map(itemLabel).slice(-2)));
      // The real list never scrolled past its first rows (Medline, 2026-12-24): searched instead.
      const answer = homed[0].trim();
      el.focus();
      setNative(el, answer);
      fire(el, 'input');
      for (const t of ['keydown', 'keypress', 'keyup']) {
        el.dispatchEvent(new KeyboardEvent(t, { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
      }
      let row = null;
      for (let t = 0; t < 30 && !row && !chosen(); t++) {
        await sleep(100);
        row = shownItems().find((it) => !isCategory(it) && itemLabel(it) === answer);
      }
      const found = shownItems().map(itemLabel).slice(0, 6);
      if (row && !chosen()) pressOn(row.querySelector('input[type="checkbox"], input[type="radio"]') || row.querySelector('[data-automation-id="promptOption"]') || row);
      for (let t = 0; row && t < 20 && !chosen(); t++) await sleep(POLL_MS);
      trace('search ' + answer + ': ' + JSON.stringify(found) + ', chosen ' + chosen());
      if (chosen()) { close(); return true; }
      setNative(el, '');
      fire(el, 'input');
    }
    // A category shown now that the tree lacks: it was read before the list was all there. Read on.
    if (el.__jabTree && (el.__jabReread || 0) < 3 && (await everyItem())
      .some((x) => x.category && !el.__jabTree.some((t) => t.path[0] === x.label))) {
      el.__jabReread = (el.__jabReread || 0) + 1;
      el.__jabTree = null;
    }
    // Read whole only a list of categories: a flat one (a Field of Study's hundreds) is searched.
    const read = el.__jabTree ? { tree: el.__jabTree, whole: true }
      : (shownItems().some(isCategory) ? await promptTree(el, listNow, deadline) : null);
    if (read && !read.whole) {
      // Not all read yet: the next pass goes on (an early pick could miss a better choice).
      trace('tree read in part: ' + read.tree.length + ' options so far');
      readLeft = true;  // the pass that ends now starts the next one itself (JLL 2026-12-18: none came)
      retryEls.push(el);  // and scans this box again
      close();
      return false;
    }
    const tree = read && read.tree;
    if (tree && tree.length) {
      const until = Date.now() + 14000;
      el.__jabTree = tree;
      let found = pickFromTree(tree, wants);
      trace('tree ' + JSON.stringify(tree.slice(0, 60).map((t) => t.path.concat(t.label).join(' > '))));
      trace('tree of ' + tree.length + ' options; pick ' + JSON.stringify(found && [found.want, found.hit.path, found.hit.label]));
      if (!found) {
        // The list shows only part of what its search finds (Citi: "Newspaper", "Outdoor" and an
        // agency, 2026-12-24): the usual names are searched, and what comes back is read.
        const lists = [...document.querySelectorAll('[data-automation-id="activeListContainer"]')].filter(visible);
        trace('list ' + JSON.stringify(lists.map((l) => [l.clientHeight, l.scrollHeight, clean(l.innerText).slice(0, 200)])));
        for (const word of ['career', 'website', 'job', 'internet', 'online', 'linkedin', 'other']) {
          if (Date.now() >= until) break;
          const was = listNow();
          el.focus();
          setNative(el, word);
          fire(el, 'input');
          for (const t of ['keydown', 'keypress', 'keyup']) {
            el.dispatchEvent(new KeyboardEvent(t, { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
          }
          // Results come late, the last word's sometimes after this one was typed: read once they stand still
          // (Citi's "Citi Jobs Career Site" was pressed as the list changed under it, 2026-12-25).
          let seen = was, still = 0;
          for (let t = 0; t < 35 && !chosen() && !(still >= 6 && seen !== was) && !(still >= 20); t++) {
            await sleep(100);
            const now = listNow();
            still = now === seen ? still + 1 : 0;
            seen = now;
          }
          beat();
          if (chosen()) {
            // Workday picks a lone result itself: kept only when it is one of the answers (Philips'
            // "website" picked "Trade Show / Career Fair").
            const item = box.querySelector('[data-automation-id="selectedItem"], [data-automation-id="selectedItemList"] li');
            const said = clean((item && item.textContent) || '');
            const good = !!pickFromTree([{ label: said, path: [] }], wants);
            trace('search ' + word + ': picked by the page ' + JSON.stringify(said) + (good ? '' : ', not an answer: taken out'));
            if (good) { close(); return true; }
            const x = item && item.querySelector('[data-automation-id="DELETE_charm"], [aria-label*="remove" i], [aria-label*="delete" i], [role="button"], button');
            if (x) pressOn(x); else { el.focus(); el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Backspace', code: 'Backspace', keyCode: 8, bubbles: true })); }
            for (let t = 0; t < 15 && chosen(); t++) await sleep(100);
            if (chosen()) { close(); return false; }
            continue;
          }
          const rows = (await everyItem()).filter((x) => !x.category).map((x) => ({ label: x.label, path: [] }))
            .filter((x) => !tree.some((k) => k.label === x.label));
          trace('search ' + word + ': ' + JSON.stringify(rows.slice(0, 12).map((x) => x.label)));
          const got = rows.length && pickFromTree(rows, wants);
          const item = got && await everyItem(got.hit.label);
          if (item) {
            pressOn(item.querySelector('input[type="checkbox"], input[type="radio"]') || item.querySelector('[data-automation-id="promptOption"]') || item);
            for (let t = 0; t < 20 && !chosen(); t++) await sleep(POLL_MS);
            if (chosen()) { close(); return true; }
          }
        }
        setNative(el, '');
        fire(el, 'input');
        close();
        found = pickLoosely(tree, wants);
        trace('nothing better: ' + JSON.stringify(found && found.hit.label));
        if (!found) return false;
        await sleep(200);
        el.focus();
        pressOn(el);
        for (let t = 0; t < 25 && !shownItems().length; t++) await sleep(POLL_MS);
      }
      for (const step of [...found.hit.path, found.hit.label]) {
        let item = null;
        for (let t = 0; t < 5 && !item; t++) {
          item = await everyItem(step);
          if (!item) await sleep(POLL_MS);
        }
        if (!item) { trace('lost ' + step); close(); return false; }
        const tickBox = item.querySelector('input[type="checkbox"], input[type="radio"]');
        pressOn(tickBox || item.querySelector('[data-automation-id="promptOption"]') || item);
        await sleep(300);
      }
      for (let t = 0; t < 20 && !chosen(); t++) await sleep(POLL_MS);
      close();
      // Picked by its category ("JLL Careers" under "Company Website"): right, though its own words don't say so.
      if (chosen()) for (const r of refs.values()) if (r.els[0] === el) r.source = clean(found.hit.label);
      return chosen();
    }
    // No list to read (a box that lists only what is typed): each choice searched in turn.
    for (const want of wants) {
      if (Date.now() >= deadline) break;
      el.focus();
      setNative(el, String(want));
      fire(el, 'input');
      for (const t of ['keydown', 'keypress', 'keyup']) {
        el.dispatchEvent(new KeyboardEvent(t, { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
      }
      let hit = null;
      const until = Math.min(deadline, Date.now() + 1500);  // then the next choice
      while (!hit && Date.now() < until && !chosen()) {  // one match: Workday picks it on Enter
        const opts = [...document.querySelectorAll(PROMPT_OPTS)].filter((o) => visible(o) && !o.closest('#' + PANEL_ID));
        hit = bestOption(opts, [want]);
        if (!hit && promptEmpty()) break;
        if (!hit) await sleep(POLL_MS);
      }
      if (hit && !chosen()) {
        const tickBox = hit.querySelector('input[type="checkbox"], input[type="radio"]');
        pressOn(tickBox || hit);
        await sleep(500);
      }
      trace('search ' + JSON.stringify(want) + ': ' + (hit ? 'hit ' + JSON.stringify(clean(hit.textContent)) : 'none')
        + ', shown ' + JSON.stringify([...document.querySelectorAll(PROMPT_OPTS)].filter(visible).map((o) => clean(o.textContent)).slice(0, 6))
        + (promptEmpty() ? ' (empty)' : '') + ', chosen ' + chosen());
      if (chosen()) { close(); return true; }
      setNative(el, '');
      fire(el, 'input');
    }
    close();
    return false;
  }

  // Resume boxes already given the PDF on this page (page path + the box's question).
  const resumeSent = new Set();
  // Every PDF handed to the page is kept (window.__jabAttached): the bot fingerprints what went in
  // when the site empties its box once read (Greenhouse), to record which résumé went (#353).
  window.__jabAttached = window.__jabAttached || [];
  const pdfFile = (blob, filename) => {
    const file = new File([blob], filename, { type: 'application/pdf' });
    if (window.__jabAttached.length < 5) window.__jabAttached.push(file);
    return file;
  };

  function attach(el, blob, filename) {
    const dt = new DataTransfer();
    dt.items.add(pdfFile(blob, filename));
    el.files = dt.files;
    fire(el, 'input');
    fire(el, 'change');
    return el.files.length === 1;
  }

  // An upload area you drag a file onto (react-dropzone, Uppy, Filestack, Dropzone.js):
  // the same events a real drag-and-drop sends, carrying the PDF.
  function dropOn(zone, blob, filename) {
    const dt = new DataTransfer();
    dt.items.add(pdfFile(blob, filename));
    for (const type of ['dragenter', 'dragover', 'drop']) {
      zone.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }));
    }
  }

  // The resume is already on the page: its file name shown in the upload area (or anywhere on
  // the page beside "uploaded"/"successfully"), as an upload list does once it has the file.
  function resumeListed(el, filename) {
    const stem = n(filename.replace(/\.pdf$/i, ''));
    let area = el;
    for (let d = 0; area && d < 6; d++, area = area.parentElement) {
      const t = n(textOf(area));
      if (t.includes(stem) && /\b(uploaded|successfully|attached|remove|delete)\b/.test(t)) return true;
    }
    return false;
  }

  // Did the page take the file? Its name, "uploaded", or a progress bar appears near it.
  async function uploadShows(area, filename, before, pageBefore) {
    const stem = n(filename.replace(/\.pdf$/i, ''));
    const pageHad = (pageBefore || '').includes(stem);
    for (let i = 0; i < 10; i++) {
      await sleep(300);
      const now = n(textOf(area));
      if (now !== before && (now.includes(stem) || /\b(uploaded|uploading|attached|remove|replace|\d+ ?%)\b/.test(now))) return true;
      if (!pageHad && n(document.body.innerText).includes(stem)) return true;
    }
    return false;
  }

  // An "Upload a CV" / "+" button whose file input appears only in the dialog it
  // opens (SuccessFactors, iCIMS, Taleo attachment fields).
  const RESUME_WORDS = /\b(resume|résumé|cv|curriculum vitae)\b/i;
  // The heading of the field an upload sits in names another document ("Cover Letter" over a box
  // whose own words are only "Attach": Greenhouse put the resume in both, 2026-12-23).
  const OTHER_DOCUMENT = /\b(cover(ing)? letter|motivation letter|photo|picture|transcript|certificate|portfolio)\b/i;
  function notResumeUpload(el) {
    let box = el;
    for (let d = 0; box && d < 5; d++, box = box.parentElement) {
      const head = clean(textOf(box)).slice(0, 120);
      if (RESUME_WORDS.test(head)) return false;
      if (OTHER_DOCUMENT.test(head)) return true;
      if (head.length > 120) break;
    }
    return false;
  }
  function uploadButtons() {
    const out = [];
    const seenBoxes = new Set();
    for (const el of deepAll('button, [role="button"], a')) {
      if (!visible(el) || handled.has(el) || el.closest('#' + PANEL_ID) || el.closest(OUTSIDE_FORM)) continue;
      const own = clean(labelOf(el) + ' ' + textOf(el) + ' ' + (el.className || ''));
      if (!/upload|attach|browse|choose file|select file|from (device|computer)|my (device|computer)|plus|addattach/i.test(own)) continue;
      // Never: skip the resume, paste text, cloud pickers, or a section's own Add/Remove.
      if (/without|later|skip|paste|linkedin|dropbox|google|drive|onedrive|indeed|add another|remove|delete|cancel/i.test(own)) continue;
      // The field around it must be about the resume, not a cover letter or photo.
      let box = el.parentElement;
      for (let d = 0; box && d < 4 && !RESUME_WORDS.test(textOf(box).slice(0, 200)); d++) box = box.parentElement;
      if (!box || seenBoxes.has(box)) continue;
      const about = textOf(box).slice(0, 200);
      if (/cover letter|photo|picture|transcript|certificate/i.test(about) && !RESUME_WORDS.test(own)) continue;
      if (textOf(box).length > 600) continue;  // a whole section, not one field
      if ([...box.querySelectorAll('input[type="file"]')].some((f) => handled.has(f))) continue;
      seenBoxes.add(box);
      out.push({ el, box, about });
    }
    return out;
  }

  // A visible area that asks for a file to be dropped, with no file input of its own.
  const DROP_TEXT = /drag (and|&|n) drop|drop (your |the |a )?(file|files|resume|cv|document)s?( here)?|drop here|browse files|choose file|select file/i;
  function dropZones() {
    const zones = [];
    for (const el of deepAll('div, section, label, form, [role="button"]')) {
      if (!visible(el) || el.closest('#' + PANEL_ID) || handled.has(el)) continue;
      const own = textOf(el);
      if (own.length > 400 || !DROP_TEXT.test(own)) continue;
      // The smallest such area: skip one whose child is also a zone.
      if ([...el.children].some((c) => visible(c) && DROP_TEXT.test(textOf(c)) && textOf(c).length <= 400)) continue;
      // A caption beside a file input the scan already took ("Choose file"): not a second upload.
      const near = (el.parentElement && el.parentElement.parentElement) || el;
      if ([...near.querySelectorAll('input[type="file"]')].some((f) => handled.has(f))) continue;
      zones.push(el);
    }
    return zones;
  }

  // ------------------------------------------------------------------------
  // Reading what a field holds now (at submit)
  // ------------------------------------------------------------------------

  function selectedText(sel) {
    const o = sel.options[sel.selectedIndex];
    return o && o.value && !/^(select|choose|please)/i.test(o.text.trim()) ? clean(o.text) : '';
  }

  function readValue(r) {
    const el = r.els[0];
    switch (r.kind) {
      case 'select': return selectedText(el);
      case 'multiselect': return [...el.selectedOptions].map((o) => clean(o.text));
      case 'radio': { const c = r.els.find((e) => e.checked); return c ? optionLabel(c) : ''; }
      case 'checkbox_group': return r.els.filter((e) => e.checked).map(optionLabel);
      case 'checkbox': {
        // A UI5 checkbox (SuccessFactors, HCLTech): its own "checked" is the truth; the input inside
        // its shadow root is not kept in step (2026-12-16: ticked, read empty, jobs skipped).
        const h = ui5Box(el);
        if (h) return h.checked ? 'Yes' : '';
        return el.checked ? 'Yes' : '';
      }
      case 'ariacheck': return ariaChecked(el) ? 'Yes' : '';
      case 'ariaradio': { const c = r.radios.find(ariaChecked); return c ? optText(c) : ''; }
      case 'ariachecks': return r.chips.filter(ariaChecked).map((c) => optText(c));
      case 'richtext': return clean(el.textContent);
      case 'file': return '';
      case 'buttons': {
        const b = r.buttons.find((x) => x.getAttribute('aria-pressed') === 'true'
          || /(^|[\s_-])(active|selected|checked)\b/i.test(x.className));
        return b ? optText(b) : '';
      }
      case 'prompt': {
        const box = promptBox(el);
        const items = box ? [...box.querySelectorAll('[data-automation-id="selectedItem"], [data-automation-id="selectedItemList"] li')]
          .map((x) => optText(x)).filter(Boolean) : [];
        return items.length > 1 ? items : (items[0] || '');
      }
      case 'combobox': {
        if (el.tagName === 'BUTTON' || !NATIVE.test(el.tagName)) { const t = shownText(el); return PLACEHOLDER.test(t) ? '' : t; }
        // react-select shows the choice beside its input, not in it: the nearest box holding it
        // (Greenhouse nests the input in its own "input-container", #290).
        const VALUE = '[class*="single-value" i], [class*="singleValue" i], [class*="multi-value__label" i], [class*="multiValueLabel" i]';
        // Never so far up that the box holds another field (its value is not this one's).
        const alone = (b) => b.querySelectorAll('input:not([type=hidden]), select, textarea').length <= 1;
        let box = el.parentElement;
        for (let d = 0; box && d < 5 && alone(box) && !box.querySelector(VALUE); d++) box = box.parentElement;
        if (!box || !alone(box) || !box.querySelector(VALUE)) box = el.closest('[class*="control" i], [class*="container" i]');
        const one = box && box.querySelector('[class*="single-value" i], [class*="singleValue" i]');
        if (one) return clean(one.textContent);
        const many = box ? [...box.querySelectorAll('[class*="multi-value__label" i], [class*="multiValueLabel" i]')]
          .map((x) => optText(x)) : [];
        return many.length ? many : clean(el.value);
      }
      default: return clean(el.value);
    }
  }

  const isEmpty = (v) => (Array.isArray(v) ? !v.length : !v);

  // ------------------------------------------------------------------------
  // Nothing missed silently
  // ------------------------------------------------------------------------

  // How to find this element again on this site: id, name, or tag + role + stable classes.
  function fingerprint(el) {
    const tag = el.tagName.toLowerCase();
    if (el.id && !/\d{3,}|[:.]/.test(el.id)) return `${tag}#${CSS.escape(el.id)}`;
    if (el.getAttribute('name')) return `${tag}[name="${CSS.escape(el.getAttribute('name'))}"]`;
    const auto = el.getAttribute('data-automation-id') || el.getAttribute('data-testid') || el.getAttribute('data-qa');
    if (auto) return `${tag}[${el.hasAttribute('data-automation-id') ? 'data-automation-id' : el.hasAttribute('data-testid') ? 'data-testid' : 'data-qa'}="${CSS.escape(auto)}"]`;
    const role = el.getAttribute('role');
    const classes = [...el.classList].filter((c) => !/\d{2,}|^(jab-|is-|has-|active|focus|hover|open|selected)/i.test(c)).slice(0, 2);
    return tag + (role ? `[role="${role}"]` : '') + classes.map((c) => '.' + CSS.escape(c)).join('');
  }

  // Looks like a place to answer something, yet no pass took it: outline it grey.
  const FILLABLE = CONTROLS + ', [aria-haspopup="listbox"], [aria-haspopup="true"], [tabindex="0"][class*="select" i], '
    + '[class*="dropdown" i][tabindex], [class*="picker" i] input';
  const unseen = new Set();
  const sentMissed = new WeakMap();

  function coverage() {
    let added = 0;
    for (const el of deepAll(FILLABLE)) {
      if (handled.has(el) || unseen.has(el) || el.closest('#' + PANEL_ID) || inPopup(el) || el.closest(OUTSIDE_FORM)) continue;
      if (!visible(el) || el.disabled || (el.readOnly && !looksPicker(el))) continue;
      const type = (el.getAttribute('type') || '').toLowerCase();
      if (NATIVE.test(el.tagName) && SKIP_TYPES.includes(type)) continue;
      if (/captcha|search/i.test((el.name || '') + (el.id || '') + (el.className || '') + type)) continue;
      if (el.closest('[role="radiogroup"], fieldset') && handled.has(el.closest('[role="radiogroup"], fieldset'))) continue;
      if (hasValue(el)) continue;
      unseen.add(el);
      el.classList.add('jab-unseen');
      el.title = "Job Bot didn't recognise this field";
      added++;
    }
    totals.unseen = unseen.size;
    if (added) debugSnapshot(true);  // so the next fix starts from this very form
  }

  // After Next / Submit, the site's own "This field is required": whatever it
  // points at is a field this script missed or could not fill.
  const ERROR_TEXT = /required|must (have|be|contain|select)|please (enter|select|fill|provide|choose|upload|complete)|can'?t be (blank|empty)|cannot be (blank|empty)|is (invalid|missing|mandatory)|enter a valid|mandatory/i;

  function siteErrors() {
    let found = 0;
    const errs = deepAll('[role="alert"], [aria-live="assertive"], [aria-live="polite"], [class*="err" i], '
      + '[class*="invalid" i], [class*="warning" i], [id*="err" i], [class*="help" i]')
      .filter((e) => visible(e) && !e.closest('#' + PANEL_ID) && ERROR_TEXT.test(clean(e.textContent)) && clean(e.textContent).length < 220);
    const marked = new Set();
    for (const e of errs) {
      const msg = clean(e.textContent).slice(0, 120);
      let control = e.id ? deepAll(`[aria-describedby~="${CSS.escape(e.id)}"], [aria-errormessage="${CSS.escape(e.id)}"]`)[0] : null;
      for (let node = e.parentElement, d = 0; !control && node && d < 4; d++, node = node.parentElement) {
        control = [...node.querySelectorAll(FILLABLE)].find((c) => visible(c) && !c.closest('#' + PANEL_ID));
      }
      if (!control || marked.has(control)) continue;
      marked.add(control);
      const ref = [...refs.entries()].find(([, r]) => r.els.includes(control) || (r.radios && r.radios.includes(control)));
      if (ref) { mark(ref[0], 'jab-missing', 'the site says: ' + msg); found++; continue; }
      if (!unseen.has(control)) { unseen.add(control); control.classList.add('jab-unseen'); found++; }
      control.title = 'Job Bot missed this; the site says: ' + msg;
    }
    for (const c of deepAll('[aria-invalid="true"]')) {
      if (!visible(c) || marked.has(c) || handled.has(c) || unseen.has(c)) continue;
      unseen.add(c); c.classList.add('jab-unseen'); c.title = 'Job Bot missed this; the site marks it invalid'; found++;
    }
    totals.unseen = unseen.size;
    if (found) { say(summary()); debugSnapshot(true); }
  }

  // ------------------------------------------------------------------------
  // Learning from what you submit
  // ------------------------------------------------------------------------

  const QUEUE = 'jab-learn-queue';
  const sent = new Map();  // ref -> the value last reported, so each is sent once
  const SUBMITISH = /^(submit|submit application|submit your application|apply|apply now|send|send application|next|continue|save and continue|save & continue|review|review and submit|finish)\b/i;

  async function flush() {
    const q = GM_getValue(QUEUE, []);
    if (!q.length) return;
    GM_setValue(QUEUE, []);
    const failed = [];
    for (const body of q) {
      try {
        await request('POST', ENDPOINT + '/autofill/learn', {
          headers: { 'Content-Type': 'application/json', 'X-JAB': '1' }, data: JSON.stringify(body),
        });
      } catch (e) { failed.push(body); }
    }
    if (failed.length) GM_setValue(QUEUE, failed.concat(GM_getValue(QUEUE, [])).slice(-20));
  }

  // What the form-filler sees right now, field by field (the Easy Apply bot saves it before
  // every button it presses, next to a screenshot, to find what it misread or missed).
  window.__jabGroupOf = (el) => { try { return groupOf(el); } catch (e) { return ''; } };
  window.__jabFieldsNow = () => {
    const out = [];
    for (const [ref, r] of refs) {
      const el = r.els && r.els[0];
      if (!el || !el.isConnected) continue;
      const d = r.decision || {};
      let value = '';
      try { value = readValue(r); } catch (e) { value = '(unreadable)'; }
      out.push({
        question: d.question || clean(labelOf(el) || ''), kind: r.ftype || r.kind || '', options: (r.options || []).slice(0, 15),
        value: typeof value === 'string' ? value.slice(0, 200) : value,
        before: r.before === undefined ? '(untouched)' : (typeof r.before === 'string' ? r.before.slice(0, 200) : r.before),
        action: d.action || '', source: d.source || '',
        fallback: !!d.fallback, required: !!r.required, mark: (el.closest('[title^="Job Bot"]') || el).title || '',
      });
    }
    return out;
  };

  function report() {
    // The Easy Apply bot drives the form: what the boxes hold are its own answers and guesses,
    // not the operator's, so nothing is learned (their answers come via the questions bot).
    if (AUTO) return;
    const fields = [];
    for (const [ref, r] of refs) {
      if (!r.decision || !r.decision.question || !r.els[0] || !r.els[0].isConnected) continue;
      const value = readValue(r);
      if (isEmpty(value)) continue;
      const k = JSON.stringify(value);
      if (sent.get(ref) === k) continue;
      sent.set(ref, k);
      fields.push({
        question: r.decision.question, type: r.ftype || r.kind, options: r.options || [], value,
        filled: r.filled === undefined ? null : r.filled, key: r.decision.key || null,
        source: r.decision.source || null, required: !!r.required,
      });
    }
    const missed = [];
    for (const el of unseen) {
      if (!el.isConnected) continue;
      const value = NATIVE.test(el.tagName) ? clean(el.value) : clean(el.textContent);
      if (!value || PLACEHOLDER.test(value)) continue;
      if (sentMissed.get(el) === value) continue;  // one Submit fires both click and submit
      sentMissed.set(el, value);
      const question = labelOf(el) || contextOf(el, []);
      fields.push({ question, type: 'text', options: [], value, filled: null, key: null, source: null, required: false });
      missed.push({ selector: fingerprint(el), question });
    }
    if (!fields.length) return;
    // Queued first: if the page unloads before the request goes out, the next
    // ATS page sends it.
    const q = GM_getValue(QUEUE, []);
    q.push({ url: location.href, job_id: current && current.jobId, fields, missed });
    GM_setValue(QUEUE, q.slice(-20));
    flush();
  }

  function onSubmitish(e) {
    if (!active) return;
    if (e.type === 'click') {
      const t = e.target && e.target.closest && e.target.closest('button, input[type=submit], [role=button], a');
      if (!t || t.closest('#' + PANEL_ID)) return;
      const text = clean(t.textContent || t.value || t.getAttribute('aria-label') || '');
      if (!(t.type === 'submit' || SUBMITISH.test(text))) return;
    }
    try { report(); } catch (err) { /* never get in the way of a submit */ }
    // Give the site a moment to show its own "required" messages.
    setTimeout(() => { try { siteErrors(); } catch (err) { /* advisory only */ } }, 1500);
  }

  // ------------------------------------------------------------------------
  // Showing what happened
  // ------------------------------------------------------------------------

  const STYLE = `
    .jab-review  { outline: 2px solid #e0a000 !important; outline-offset: 2px; }
    .jab-missing { outline: 2px solid #d93025 !important; outline-offset: 2px; }
    .jab-optional{ outline: 2px dashed #5b8def !important; outline-offset: 2px; }
    .jab-unseen  { outline: 2px dashed #9aa0a6 !important; outline-offset: 2px; }
    #${PANEL_ID} { position: fixed; right: 16px; bottom: 16px; z-index: 2147483647; max-width: 340px;
      font: 13px/1.4 system-ui, sans-serif; background: #1f2328; color: #f0f0f0; border-radius: 8px;
      padding: 10px 12px; box-shadow: 0 4px 16px rgba(0,0,0,.35); }
    #${PANEL_ID} button { font: inherit; margin: 6px 6px 0 0; padding: 4px 10px; border-radius: 6px;
      border: 1px solid #555; background: #2d333b; color: #f0f0f0; cursor: pointer; }
    #${PANEL_ID} .k { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 4px; }
  `;

  function panel() {
    let p = document.getElementById(PANEL_ID);
    if (!p) {
      const style = document.createElement('style');
      style.textContent = STYLE;
      document.head.appendChild(style);
      p = document.createElement('div');
      p.id = PANEL_ID;
      document.body.appendChild(p);
    }
    return p;
  }

  const esc = (t) => String(t == null ? '' : t).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function say(html, buttons) {
    const p = panel();
    p.innerHTML = '<b>Job Bot</b> · ' + html;
    for (const [label, fn] of buttons || []) {
      const b = document.createElement('button');
      b.type = 'button';
      b.textContent = label;
      b.addEventListener('click', fn);
      p.appendChild(b);
    }
    const close = document.createElement('button');
    close.type = 'button';
    close.textContent = 'Hide';
    close.addEventListener('click', () => p.remove());
    p.appendChild(close);
  }

  // Marked unanswered before, answered now (a page that draws nothing new keeps the mark, Thermo Fisher).
  function unmark(r) {
    const m = (r.markEl || r.els[0]).closest('.jab-missing');
    if (m) { m.classList.remove('jab-missing'); m.removeAttribute('title'); }
  }

  function mark(ref, cls, why) {
    const r = refs.get(ref);
    if (!r) return;
    r.outcome = cls.replace('jab-', '') + (why ? ': ' + why : '');
    let target = r.markEl || (r.kind === 'buttons' ? r.buttons[0].parentElement : r.els[0]);
    if (!r.markEl && !/^(buttons|ariaradio|ariacheck|ariachecks|richtext|dropzone|uploadbutton)$/.test(r.kind) && (r.els.length > 1 || r.kind === 'file' || target.type === 'checkbox' || target.type === 'radio')) {
      target = r.els[0].closest('fieldset, [role="radiogroup"], [role="group"]') || r.els[0].parentElement || target;
      if (r.els.length > 1) {
        while (target && !r.els.every((e) => target.contains(e))) target = target.parentElement;
      }
    }
    if (!target) return;
    target.classList.add(cls);
    if (why) target.title = 'Job Bot: ' + why;
  }

  // ------------------------------------------------------------------------
  // One pass over the page
  // ------------------------------------------------------------------------

  const totals = { filled: 0, review: 0, missing: 0, optional: 0, unseen: 0, resume: '' };
  let busy = false;
  let active = false;
  let current = null;

  function summary() {
    const bits = [];
    if (totals.filled) bits.push(`${totals.filled} filled`);
    if (totals.review) bits.push(`<span class="k" style="background:#e0a000"></span>${totals.review} to check`);
    if (totals.missing) bits.push(`<span class="k" style="background:#d93025"></span>${totals.missing} required, no answer`);
    if (totals.optional) bits.push(`<span class="k" style="border:1px dashed #5b8def"></span>${totals.optional} optional, no answer`);
    // SuccessFactors / SmartRecruiters draw their questions as components this script can't read:
    // the bot fills them itself right after, so they are not "not recognised" (operator, 2026-12-23).
    const botFills = /sapsf|successfactors|smartrecruiters/i.test(location.host);
    if (totals.unseen) bits.push(`<span class="k" style="border:1px dashed #9aa0a6"></span>${totals.unseen} ` + (botFills ? 'left for Job Bot to fill' : 'not recognised (sent to Job Bot)'));
    if (totals.resume) bits.push(totals.resume);
    return (bits.join(' · ') || 'nothing to fill') + '<br><small>Review the form and submit it yourself.</small>';
  }

  async function apply(decision, resume) {
    const r = refs.get(decision.ref);
    if (!r) return;
    const el = r.els[0];
    // What the site had in this box before the form-filler touched it (step captures compare it).
    if (r.before === undefined) { try { r.before = readValue(r); } catch (e) { r.before = null; } }
    // An entry LinkedIn copied from the LinkedIn profile (its block has a "Delete experience" /
    // "Delete education" button) is never edited: the bot only keeps it or deletes it.
    // But LinkedIn stops at a town it left empty itself: that one is filled, with that job's own place.
    const emptyTown = el && el.tagName === 'INPUT' && !(el.value || '').trim() && r.required
      && decision.source === 'fact:profile' && /^(city|town|location)\b/i.test(clean(labelOf(el) || ''));
    if (el && copiedEntry(el) && !emptyTown) return;
    // A job block the site already filled (LinkedIn copies jobs from the LinkedIn profile)
    // keeps what it has: never renamed after another job of the profile. Its empty boxes
    // (missing dates) are still filled.
    if (el && el.tagName === 'INPUT' && /^(text|)$/.test((el.getAttribute('type') || '').toLowerCase())
        && (el.value || '').trim() && jobBlockOf(el)) return;
    const a = decision.action;
    if (a === 'skip') return;
    if (a === 'resume' && NO_FILES) return;  // auto-apply: the bot uploads the tailored PDF itself
    if (a === 'resume' && el && notResumeUpload(el)) return;  // a cover letter's box never gets the resume
    if (a === 'resume') {
      // Once per field per page: Rippling empties its file input after it reads the resume (the
      // file lives on in its own chip), so every later scan saw an empty Resume box and sent it
      // again: ~40 uploads and resume parses a form, each one rewriting the boxes already filled,
      // and "Apply" greyed for good (every Rippling job ended "no Submit button", #328).
      const once = location.pathname + '|' + (decision.question || decision.ref);
      if (resumeSent.has(once)) { totals.resume = totals.resume || 'resume attached'; return; }
      // One resume box can show up as three fields (Workday: the file input, "Drop files here"
      // and "Select files"): a page that already lists the file gets no second copy. Workday
      // kept each one, 3 copies of the PDF in one application (2026-12-18).
      if (resume && resumeListed(el, resume.filename)) {
        resumeSent.add(once); totals.resume = totals.resume || 'resume attached'; return;
      }
      if (!resume) {
        totals.resume = 'resume: attach it yourself (no match tag)';
        return mark(decision.ref, 'jab-missing', 'attach your resume');
      }
      try {
        const blob = await fetchResume(resume.url);
        resumeSent.add(once);
        const area = r.kind === 'dropzone' ? el : (uploadArea(el) || el.parentElement || el);
        const before = n(textOf(area));
        const pageBefore = n(document.body.innerText);
        if (r.kind === 'uploadbutton') {
          // Open its dialog, then give the file to the input that appears there.
          const had = new Set(deepAll('input[type="file"]'));
          pressOn(el);
          let input = null;
          for (let i = 0; i < 20 && !input; i++) {
            await sleep(200);
            input = deepAll('input[type="file"]').find((f) => !had.has(f) && !f.disabled);
          }
          if (input && attach(input, blob, resume.filename)
              && await uploadShows(r.box, resume.filename, n(textOf(r.box)), pageBefore)) {
            totals.resume = 'resume attached'; return;
          }
          if (input) {
            totals.resume = 'resume set in the upload dialog; please check it shows';
            totals.review++;
            return mark(decision.ref, 'jab-review', 'resume set in the upload dialog; check it shows (also in Downloads)');
          }
        } else if (r.kind === 'dropzone') {
          dropOn(el, blob, resume.filename);
          if (await uploadShows(area, resume.filename, before, pageBefore)) { totals.resume = 'resume attached (dropped)'; return; }
          // A hidden input may have appeared once the area was used.
          const input = el.querySelector('input[type="file"]');
          if (input && attach(input, blob, resume.filename) && await uploadShows(area, resume.filename, before, pageBefore)) {
            totals.resume = 'resume attached'; return;
          }
        } else if (attach(el, blob, resume.filename)) {
          // Most pages show the file at once; one that doesn't may want it dropped instead.
          if (await uploadShows(area, resume.filename, before, pageBefore)) { totals.resume = 'resume attached'; return; }
          const zone = area !== el && DROP_TEXT.test(textOf(area)) ? area : null;
          if (zone) {
            dropOn(zone, blob, resume.filename);
            if (await uploadShows(area, resume.filename, before, pageBefore)) { totals.resume = 'resume attached (dropped)'; return; }
          }
          totals.resume = 'resume set; please check it shows';
          totals.review++;
          return mark(decision.ref, 'jab-review', 'resume set; check the page shows it (it is also in Downloads)');
        }
      } catch (e) {
        totals.resume = 'resume: not available (' + e.message + ')';
      }
      return mark(decision.ref, 'jab-missing', 'attach your resume (the PDF is in Downloads)');
    }
    if (a === 'unknown' && el && OWN_FACT.test(el.id || '') && !isEmpty(readValue(r))) return;  // none of the list's is known: left as it was
    if (a === 'unknown' && NEVER_SKIP && !r.had && (decision.required || r.required)) {
      const fb = fallbackValue(decision.question || '', r.kind === 'checkbox' ? 'checkbox' : (r.ftype || r.kind),
        r.options || (r.radios ? r.radios.map((x) => optText(x)) : []), (AUTO && AUTO.years) || 1);
      if (fb === ASK) {
        // Nothing guessed: asked as it is; the box stays empty and the job waits.
        window.__jabFallbacks.push({ question: decision.question || '', answer: null,
          type: r.ftype || r.kind || '', options: (r.options || (r.radios ? r.radios.map((x) => optText(x)) : [])).slice(0, 20),
          all_options: (r.options || []).slice(0, 400), section: sectionOf(r.els[0]), at: fieldNo(r.els[0]) });
        totals.missing++;
        // A draft's box is asked again though it shows an answer: the new one goes over it, else the
        // box stayed marked as unanswered with "No" in it (Thermo Fisher, 2026-12-25).
        if (r.kind === 'combobox' || r.again) { const held = readValue(r); if (!isEmpty(held)) r.guessed = held; }
        return mark(decision.ref, 'jab-missing', 'asked on Telegram');
      }
      if (fb !== null && fb !== undefined) {
        window.__jabFallbacks.push({ question: decision.question || '', answer: String(fb),
          type: r.ftype || r.kind || '', options: (r.options || (r.radios ? r.radios.map((x) => optText(x)) : [])).slice(0, 20),
          all_options: (r.options || []).slice(0, 400), section: sectionOf(r.els[0]), at: fieldNo(r.els[0]) });
        await apply(Object.assign({}, decision, { action: 'review', value: fb, fallback: true }), resume);
        r.guessed = readValue(r);  // what the guess left in the box (putAnswers)
        return;
      }
    }
    if (a === 'unknown') {
      if (r.had) return;  // LinkedIn's remembered answer stays
      if (decision.required || r.required) { totals.missing++; return mark(decision.ref, 'jab-missing', decision.reason || 'no answer yet'); }
      totals.optional++;
      return mark(decision.ref, 'jab-optional', decision.reason || 'no answer yet');
    }
    const v = decision.value;
    let ok = false;
    if (r.kind === 'ariachecks') {
      const want = Array.isArray(v) ? v : [v];
      for (const w of want) {
        const chip = bestOption(r.chips, [String(w)]);
        if (chip && !ariaChecked(chip)) { pressOn(chip); await sleep(120); if (!ariaChecked(chip)) chip.click(); }
      }
      ok = r.chips.some(ariaChecked);
    } else if (r.kind === 'ariaradio') {
      const hit = bestOption(r.radios, [String(v)].concat(decision.alts || []));
      if (hit) {
        pressOn(hit); await sleep(150);
        ok = ariaChecked(hit) || (hit.click(), await sleep(150), ariaChecked(hit));
        // Workable's option is a box around a hidden radio: only the radio's own change counts
        // (JoVE and DataMark were refused with it unticked, #290).
        const inner = !ok && hit.querySelector('input[type=radio], input[type=checkbox], label');
        if (inner) { inner.click(); await sleep(150); ok = ariaChecked(hit) || !!(hit.querySelector('input:checked')); }
      }
    } else if (r.kind === 'ariacheck') {
      if (v === true && !ariaChecked(el)) { pressOn(el); await sleep(150); if (!ariaChecked(el)) el.click(); }
      ok = true;
      if (v !== true) return;
    } else if (r.kind === 'richtext') {
      setRich(el, String(v));
      ok = stuck(r, String(v));
    } else if (r.kind === 'select' || r.kind === 'multiselect') ok = chooseSelect(el, Array.isArray(v) ? v[0] : v);
    else if (r.kind === 'radio' || r.kind === 'checkbox_group') ok = tick(r.els, Array.isArray(v) ? v : [v]);
    else if (r.kind === 'checkbox') { if (v === true && !el.checked) el.click(); ok = true; if (v !== true) return; }
    else if (r.kind === 'buttons') {
      const b = r.buttons.find((x) => n(x.textContent) === n(String(v)));
      if (b) { b.click(); ok = true; }
    } else if (r.kind === 'combobox') {
      ok = await chooseCombo(el, String(v), decision.alts);
      if (el.tagName === 'BUTTON' && ok !== false) {
        // The press can miss, or be dropped as the page redraws: one of Intel's nine questions went
        // back to "Select One" and the job stopped (2026-12-24). Then picked once more.
        for (let t = 0; t < 6 && ok && readValue(r); t++) await sleep(50);
        for (let t = 0; t < 8 && !readValue(r); t++) await sleep(100);
        if (!readValue(r)) ok = await chooseCombo(el, String(v), decision.alts);
      }
      // A school the site's list doesn't have (Greenhouse lists no UTES): its "Other" entry.
      if (!ok && /^(school|university|college|institut\w*)( name)?\b/i.test(decision.question || labelOf(el) || '')) {
        ok = await chooseCombo(el, 'Other', ['Other (not listed)', 'Not listed', 'Others']);
      }
      if (!ok) { totals.review++; return mark(decision.ref, 'jab-review', 'choose: ' + v); }
    } else if (r.kind === 'prompt') {
      ok = await choosePrompt(el, [String(v)].concat(decision.alts || []));
      if (!ok) { totals.review++; return mark(decision.ref, 'jab-review', 'search and pick: ' + v); }
    } else if (decision.search && looksTypeahead(el)) {
      if (!(await typeahead(el, decision.search, String(v)))) {
        totals.review++;
        return mark(decision.ref, 'jab-review', 'typed ' + v + '; pick it from the list if one appears');
      }
      ok = true;
    } else {
      // The answer's equivalent forms ("15 days", "15"; "600000", "6", "6 LPA"): a site that
      // rejects one gets the next (__jabNextForm). A form already switched to stays switched.
      const fs = formState(el, String(v), decision.alts, decision.question);
      const form = fs.forms[fs.at];
      typeInto(el, form);
      // Some fields drop a value set at once (masked phone boxes, custom inputs): type it.
      if (!stuck(r, form)) typeKeys(el, form);
      if (!stuck(r, form)) { totals.review++; return mark(decision.ref, 'jab-review', "typed " + form + " but the field didn't keep it"); }
      ok = true;
    }
    if (ok && r.kind === 'combobox' && !readValue(r)) {
      totals.review++;
      return mark(decision.ref, 'jab-review', 'picked ' + v + '; please check it took');
    }
    if (!ok) {
      if (r.required) { totals.missing++; return mark(decision.ref, 'jab-missing', 'could not choose: ' + v); }
      totals.optional++;
      return mark(decision.ref, 'jab-optional', 'could not choose: ' + v);
    }
    answeredNow(r.els[0]);
    unmark(r);
    if (a === 'review') {
      totals.review++;
      mark(decision.ref, 'jab-review', 'filled; please check');
      // The bots: an answer it is unsure of is asked once on Telegram ("keep" or your own),
      // then remembered (#290). Its own never-skip guesses are asked through __jabFallbacks.
      if (AUTO && !decision.fallback) {
        // The answer it picked is one of the buttons: a dropdown drops the chosen option from
        // its list once picked, and "Male" was missing from every gender question (#290).
        const answer = String(readValue(r) || v);
        const opts = (r.options || (r.radios ? r.radios.map((x) => optText(x)) : [])).slice(0, 20);
        if (opts.length && answer && !opts.some((o) => clean(o).toLowerCase() === clean(answer).toLowerCase())) opts.unshift(answer);
        window.__jabDoubts.push({ question: decision.question || clean(labelOf(el) || ''), answer,
          key: decision.key || '', source: decision.source || '', type: r.ftype || r.kind || '', options: opts,
          required: !!(decision.required || r.required) });
      }
    }
    else { totals.filled++; r.outcome = 'filled: ' + String(readValue(r)).slice(0, 60); }
  }

  let recipeLoaded = false;
  async function loadRecipe() {
    if (recipeLoaded) return;
    recipeLoaded = true;
    try {
      const r = await request('GET', ENDPOINT + '/autofill/site?host=' + encodeURIComponent(location.hostname),
        { headers: { 'X-JAB': '1' } });
      siteExtra = (JSON.parse(r.responseText).selectors || []).filter((sel) => {
        try { document.querySelector(sel); return true; } catch (e) { return false; }
      });
    } catch (e) { /* no recipe: the generic scan alone */ }
  }

  // The bots: boxes this script only guessed at, whose question now has an answer ({question,
  // value, at}, see __jabRescan). A scan leaves a filled box alone, so the answer is put in here,
  // and only over the guess itself: a box holding anything else was filled by someone.
  let answers = [];
  const sameValue = (a, b) => JSON.stringify([].concat(a)) === JSON.stringify([].concat(b));
  const boxesOf = (a) => {
    const here = [...refs.values()].filter((r) => r.els[0] && r.els[0].isConnected
      && ((r.decision && r.decision.question) || '') === a.question);
    const own = here.filter((r) => a.at && fieldNos.get(r.els[0]) === a.at);
    return own.length ? own : here;
  };
  async function putAnswers() {
    const todo = answers;
    answers = [];
    for (const a of todo) {
      for (const r of boxesOf(a)) {
        const now = readValue(r);
        if (isEmpty(now) || isEmpty(r.guessed) || !sameValue(now, r.guessed)) continue;
        const want = new Set([].concat(a.value).map((v) => n(String(v))));
        // The answer is what the box holds already: nothing to choose.
        if (r.kind === 'combobox' && want.size === 1 && want.has(n(String(now)))) { r.guessed = ''; r.filled = now; answeredNow(r.els[0]); unmark(r); continue; }
        if (r.kind === 'checkbox_group') r.els.forEach((x) => { if (x.checked && !want.has(n(optionLabel(x)))) x.click(); });
        if (r.kind === 'ariachecks') r.chips.forEach((x) => { if (ariaChecked(x) && !want.has(n(optText(x)))) x.click(); });
        FORMS.delete(r.els[0]);  // the forms of the guess ("15 days", "15") are not the answer's
        const d = Object.assign({}, r.decision, { action: 'fill', value: a.value, alts: [], source: 'run:llm' });
        try { await apply(d, null); } catch (e) { /* __jabShows tells what the box holds */ }
        const then = readValue(r);
        if (!sameValue(then, now)) { r.decision = d; r.filled = isEmpty(then) ? null : then; r.guessed = ''; }
      }
    }
  }
  // The source box, when it holds something other than our answer: {id, held, want}, else null. The bot
  // looks before it leaves the page: a false source the site remembered went out (Citi, Ecolab 2026-12-25).
  window.__jabSourceWrong = () => {
    const el = [...document.querySelectorAll('[id="source--source"]')].find((x) => x.isConnected);
    if (window.__jabTrace) console.log('[jab prompt] ' + new Date().toISOString().slice(14, 23) + ' last look: box ' + !!el + ', decisions ' + [...refs.values()].filter((x) => x.decision).length);
    if (!el) return null;
    const box = promptBox(el);
    const item = box && box.querySelector('[data-automation-id="selectedItem"], [data-automation-id="selectedItemList"] li');
    const held = clean(box ? (item && item.textContent) || '' : shownText(el));
    const r = [...refs.values()].find((x) => x.els[0] === el && x.decision && x.decision.action === 'fill')
      || [...refs.values()].reverse().find((x) => x.decision && x.decision.key === 'how_heard' && x.decision.action === 'fill');
    if (!held || !r || PLACEHOLDER.test(held)) return null;
    const wants = [String(r.decision.value)].concat(r.decision.alts || []);
    const ok = box ? !!pickFromTree([{ label: held, path: [] }], wants) || r.source === held : n(held) === n(wants[0]);
    if (window.__jabTrace) console.log('[jab prompt] source at the end: ' + JSON.stringify([held, wants[0], ok]));
    return ok ? null : { held, want: wants[0], prompt: !!box };
  };

  // What the boxes of each question show now, for the bot to check an answer went in ([] when the
  // question is on the page no more). A box the site drew again is read by its label.
  window.__jabShows = (asks) => asks.map((a) => {
    const seen = boxesOf(a).map((r) => { try { return readValue(r); } catch (e) { return ''; } });
    if (seen.length) return seen;
    return keptAsHad.filter((x) => x.isConnected && clean(labelOf(x) || '') === a.question)
      .map((x) => (x.tagName === 'SELECT' ? selectedText(x) : NATIVE.test(x.tagName) && x.tagName !== 'BUTTON' ? clean(x.value) : shownText(x)));
  });

  async function pass() {
    if (busy) { again = true; return; }  // one more pass once this one ends: the page changed under it
    busy = true;
    window.__jabBusy = true;
    try {
      if (answers.length) await putAnswers();
      await loadRecipe();
      if (AUTO) await window.__jabRetype();
      const fields = scan();
      const say2 = (m) => { if (window.__jabTrace) console.log('[jab prompt] ' + new Date().toISOString().slice(14, 23) + ' ' + m); };
      say2('pass: ' + fields.length + ' fields ' + fields.map((f) => f.label).join(' / ').slice(0, 300));
      if (!fields.length) { coverage(); if (totals.unseen) say(summary()); return; }
      // The bots only: they answer unattended, so a list is read before anything is chosen.
      // By hand, the operator sees the list, and filling stays as quick as it was.
      if (AUTO) await readDropdowns(fields);
      // A list not read yet waits for the next pass: answered now, it would go out with no options.
      for (let i = fields.length - 1; i >= 0; i--) {
        if (!fields[i].later) continue;
        const r = refs.get(fields[i].ref);
        if (r) r.els.forEach((x) => retryEls.push(x));
        fields.splice(i, 1);
      }
      fields.forEach((f) => {
        const r = refs.get(f.ref);
        Object.assign(r, { required: f.required, ftype: f.type, options: f.options });
      });
      let res;
      window.__jabAsking = true;
      try {
        res = await matchFields({
          url: location.href, job_id: current && current.jobId,
          first: !!(current && !current.opened), fields, prefilled: [...prefilled].filter(Boolean).slice(0, 100),
          auto: !!AUTO,
        });
      } catch (e) {
        fields.forEach((f) => { const r = refs.get(f.ref); r && r.els.forEach((x) => handled.delete(x)); });
        say('endpoint not reachable (' + e.message + '). Nothing filled.', [['Retry', run]]);
        return;
      } finally { window.__jabAsking = false; beat(); }
      if (current && !current.opened) { current.opened = true; saveSession(current); }
      if (res.job && res.job.company) window.__jabCompany = res.job.company;
      say2('answers: ' + res.decisions.map((d) => d.key + '=' + d.action + ':' + String(d.value).slice(0, 40)).join(' / ').slice(0, 500));
      for (const d of res.decisions) {
        const f = fields.find((x) => x.ref === d.ref);
        // The page's own mark, or the bot's: a box the site refused to leave empty is required
        // though it looks optional (#290).
        d.required = !!(d.required || (f && f.required));
        if (d.required && refs.get(d.ref)) refs.get(d.ref).required = true;
        beat();
        try { await apply(d, res.resume); } catch (e) { mark(d.ref, 'jab-missing', 'fill failed: ' + e.message); }
        unseen.forEach((x) => { if (handled.has(x)) { unseen.delete(x); x.classList.remove('jab-unseen'); } });
        const r = refs.get(d.ref);
        if (r) {
          r.decision = d;
          // What the autofill left in the field: compared at submit to spot a correction.
          const now = (d.action === 'fill' || d.action === 'review') ? readValue(r) : '';
          r.filled = isEmpty(now) ? null : now;
          if (d.key === 'how_heard') say2('source now: ' + now + ' wanted ' + d.value);
        }
      }
      coverage();
      say(summary());
    } finally {
      busy = false;
      // Boxes left for a later pass are scanned again: each field's every element let go.
      if (retryEls.length) {
        const left = new Set(retryEls);
        retryEls.length = 0;
        for (const r of refs.values()) if (r.els.some((x) => left.has(x))) r.els.forEach((x) => handled.delete(x));
      }
      window.__jabPasses = (window.__jabPasses || 0) + 1;
      // A list read only in part goes on in a pass of its own (at most 8 in a row). The bot sees
      // the page busy meanwhile, so it does not go on to Next with the field still empty.
      if (readLeft && readRuns < 8) { readRuns += 1; again = true; } else if (!readLeft) readRuns = 0;
      readLeft = false;
      window.__jabBusy = again;
      if (again) { again = false; setTimeout(pass, 300); }
    }
  }
  let again = false;
  let readLeft = false;
  const retryEls = [];
  let readRuns = 0;

  // Workday and other single-page forms swap in each step without a reload.
  let timer = null;
  const observer = new MutationObserver(() => {
    if (!active) return;
    clearTimeout(timer);
    timer = setTimeout(pass, 900);
  });

  // The bot asks for a pass over a step drawn in place (Workday's pages).
  // ``empties``: every required field still empty is looked at again, even one taken as done
  // (a draft's How Did You Hear looked answered; Workday refused the step, JLL 2026-12-18).
  // ``given``: answers for the boxes this script only guessed at (putAnswers).
  window.__jabRescan = (empties, given) => {
    if (given && given.length) answers = answers.concat(given);
    if (empties) {
      // Taken as answered when first seen: looked at again if it is empty now.
      for (let i = keptAsHad.length - 1; i >= 0; i--) {
        const x = keptAsHad[i];
        if (!x.isConnected || !hasValue(x)) { handled.delete(x); keptAsHad.splice(i, 1); }
      }
      for (const r of refs.values()) {
        if (!r.required || !r.els.some((x) => x.isConnected)) continue;
        let v = '';
        try { v = readValue(r); } catch (e) { v = ''; }
        if (isEmpty(v)) r.els.forEach((x) => handled.delete(x));
      }
    }
    clearTimeout(timer); timer = setTimeout(pass, 600);
  };

  function run() {
    active = true;
    // Steps that load as new pages on the same site keep going in this tab.
    try { sessionStorage.setItem('jab-active', JSON.stringify({ host: location.hostname, at: Date.now() })); } catch (e) { /* private mode */ }
    observer.observe(document.body, { childList: true, subtree: true });
    pass();
  }

  function offer(text, buttons) {
    // Never fill unasked: offer once a real form is on screen.
    const check = () => {
      if (active || document.getElementById(PANEL_ID)) return true;
      const inputs = [...document.querySelectorAll('input[type=text], input[type=email], input:not([type]), textarea')]
        .filter(visible);
      if (inputs.length >= 3) { say(text, buttons); return true; }
      return false;
    };
    if (check()) return;
    const watch = new MutationObserver(() => { if (check()) watch.disconnect(); });
    watch.observe(document.body, { childList: true, subtree: true });
    setTimeout(() => watch.disconnect(), 120000);
  }

  // ------------------------------------------------------------------------
  // Job boards (LinkedIn, Naukri): never filled. The job opened from Telegram
  // is remembered for the company site their Apply button leads to.
  // ------------------------------------------------------------------------

  const jobName = (j) => [j && j.company, j && j.role].filter(Boolean).join(' — ');

  async function onBoard(tagged) {
    if (!tagged) return;
    GM_setValue(PENDING, { jobId: tagged, at: Date.now() });
    try {
      const j = await opened(tagged);
      const name = jobName(j);
      say('remembered this job' + (name ? ': ' + esc(name) : '') + '.'
        + (j.saved_to ? ' Resume saved to Downloads.' : '')
        + '<br><small>Apply on the company site within 30 minutes and that form is filled for this job.</small>');
    } catch (e) {
      say('remembered this job (endpoint not reachable: ' + esc(e.message) + ').');
    }
  }

  function pending() {
    const p = GM_getValue(PENDING, null);
    return p && Date.now() - p.at < PENDING_MS ? p : null;
  }

  async function fromPending(p) {
    let j = {};
    try { j = await opened(p.jobId); } catch (e) { /* still offered, unnamed */ }
    const start = () => { current = { jobId: p.jobId, at: Date.now(), opened: false }; saveSession(current); run(); };
    // The company's name in this site's address or title: surely the same job.
    const here = ' ' + n(location.hostname.replace(/\./g, ' ') + ' ' + document.title) + ' ';
    const words = n(j.company || '').split(' ').filter((w) => w.length >= 3);
    if (words.length && words.some((w) => here.includes(' ' + w + ' '))) return start();
    const name = jobName(j) || 'the job opened from Telegram';
    offer('a form is open.', [['Autofill for ' + name, start], ['Autofill, no resume', run]]);
  }

  // ------------------------------------------------------------------------
  // Debugging: what the page looks like to the script, saved by the endpoint
  // under data/logs/autofill_debug/ (local, gitignored).
  // ------------------------------------------------------------------------

  let snapshotSent = 0;
  async function debugSnapshot(silent) {
    if (silent && Date.now() - snapshotSent < 60000) return;  // automatic ones: at most one a minute
    snapshotSent = Date.now();
    const els = deepAll(FILLABLE)
      .filter((e) => !e.closest('#' + PANEL_ID) && e.type !== 'hidden').slice(0, 300);
    const fields = els.map((e) => {
      const box = e.closest('[data-automation-id^="formField-"]') || e.parentElement || e;
      return {
        tag: e.tagName, type: e.type || '', label: labelOf(e), group: groupOf(e), visible: visible(e),
        automation_id: e.getAttribute('data-automation-id') || '', handled: handled.has(e), unseen: unseen.has(e),
        selector: fingerprint(e),
        html: box.outerHTML.slice(0, 2500),
      };
    });
    const seen = [...refs.entries()].map(([ref, r]) => ({
      ref, kind: r.kind, decision: r.decision || null, outcome: r.outcome || null, now: readValue(r) }));
    try {
      await request('POST', ENDPOINT + '/autofill/debug', {
        headers: { 'Content-Type': 'application/json', 'X-JAB': '1' },
        data: JSON.stringify({ url: location.href, title: document.title, fields, refs: seen, auto: !!silent }),
      });
      if (!silent) say('form sent to Job Bot for debugging.');
    } catch (e) {
      if (!silent) say('could not send the form: ' + esc(e.message));
    }
  }

  // ------------------------------------------------------------------------
  // Start
  // ------------------------------------------------------------------------

  // At document-start, before the page's own router can drop the tag.
  const tagged = takeTag();

  // A page that looks like a job application, on a site not known as an ATS.
  function looksLikeApplication() {
    const words = (document.title + ' ' + (document.body.innerText || '').slice(0, 20000)).toLowerCase();
    const resume = /\b(resume|résumé|curriculum vitae|cv)\b/.test(words);
    const files = deepAll('input[type=file]');
    // "Upload your resume" pages: one drop area, no other fields (Archer, Filestack pickers).
    if (resume && (files.length || DROP_TEXT.test(words)) && /upload|attach|drop/.test(words)) return true;
    const inputs = deepAll('input:not([type=hidden]), select, textarea').filter(visible);
    if (inputs.length < 3) return false;
    return (files.length > 0 && resume) || (/\bappl(y|ication)\b/.test(words) && resume);
  }

  function start() {
    if (AUTO) {
      // Driven by the auto-apply bot: fill the dialog for this job, nothing else.
      current = { jobId: AUTO.jobId, at: Date.now(), opened: false };
      document.addEventListener('submit', onSubmitish, true);
      document.addEventListener('click', onSubmitish, true);
      run();
      return;
    }
    if (BOARD_HOSTS.test(location.hostname)) { onBoard(tagged); return; }
    // Any tagged page: the job is also remembered, for a form embedded in a frame
    // (iCIMS, an embedded Greenhouse) or the next page / tab of the application.
    if (tagged) GM_setValue(PENDING, { jobId: tagged, at: Date.now() });
    const known = ATS_HOSTS.test(location.hostname);
    // Inside another site's frame (ads, widgets): nothing, unless it is an ATS form
    // or a job opened from Telegram is pending.
    if (window.top !== window.self && !known && !tagged && !pending()) return;
    current = session(tagged);
    document.addEventListener('submit', onSubmitish, true);
    document.addEventListener('click', onSubmitish, true);
    flush();
    GM_registerMenuCommand('Autofill this form', run);
    GM_registerMenuCommand('Send this form to Job Bot (debugging)', debugSnapshot);
    if (current) { run(); return; }
    try {
      const was = JSON.parse(sessionStorage.getItem('jab-active') || 'null');
      if (was && was.host === location.hostname && Date.now() - was.at < SESSION_MS) { run(); return; }
    } catch (e) { /* none */ }
    if (known) {
      const p = pending();
      if (p) { fromPending(p); return; }
      offer('a form is open.', [['Autofill', run]]);
      return;
    }
    // Any other site: look a few times as the page settles; offer only on an application.
    let tries = 0;
    const look = () => {
      if (active || document.getElementById(PANEL_ID)) return;
      if (looksLikeApplication()) {
        const p = pending();
        if (p) fromPending(p); else say('this looks like a job application.', [['Autofill', run]]);
        return;
      }
      if (++tries < 5) setTimeout(look, [1500, 3000, 6000, 12000][tries - 1] || 12000);
    };
    setTimeout(look, 800);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => setTimeout(start, 300));
  else start();
})();
