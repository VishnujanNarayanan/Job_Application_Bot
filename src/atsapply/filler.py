"""Fill any box on any site (#444): by what it does when it is used, not by how it was built.

A box is clicked and what is new on the screen says what it is: a run of short texts is a list, the
numbers of a month under a month's name are a calendar, nothing is a plain text box. The answer is
put in the way that fits, and the box is read again: only one that shows the answer counts as filled.
No site's or library's own names are used here. What to answer is decided elsewhere.
"""

from __future__ import annotations

import re
import time
from datetime import date

import structlog

log = structlog.get_logger(__name__)

_JS = r"""(() => { if (window.__jf) return; const J = window.__jf = {}; let seen = new WeakSet(), marks = 0; const asked = {};
const all = (r = document, out = []) => { if (r.shadowRoot && !out.length) all(r.shadowRoot, out); for (const e of r.querySelectorAll('*')) { out.push(e); if (e.shadowRoot) all(e.shadowRoot, out); } return out; };
const up = (e) => e.parentElement || (e.getRootNode().host || null);
let cut = new Map();
// Hidden by being cut away, itself or by what holds it: there for the page's program, not for the eye.
const clipped = (e) => { if (!e) return false; if (!cut.has(e)) { const s = getComputedStyle(e); cut.set(e, (s.clip !== 'auto' && /^rect\((0(px)?|1px)[, ]+(0(px)?|1px)[, ]+(0(px)?|1px)[, ]+(0(px)?|1px)\)$/.test(s.clip) && s.position !== 'static') || /^inset\((50|100)%/.test(s.clipPath) || clipped(up(e))); } return cut.get(e); };
const vis = (e) => { const b = e.getBoundingClientRect(); return b.width > 1 && b.height > 1 && (!e.checkVisibility || e.checkVisibility({opacityProperty: true, visibilityProperty: true})) && !clipped(e); };
// Words given to a component from outside stand in its slots, which its own text leaves out.
const given = (e) => e.getRootNode() !== document && e.querySelector ? [...e.querySelectorAll('slot')].flatMap((s) => s.assignedNodes({flatten: true})).filter((n) => !(n.matches && n.matches('style,script'))).map((n) => n.innerText ?? n.textContent).join(' ') : '';
const tx = (e) => ((e && (e.innerText ?? e.textContent)) || '').concat(e ? ' ' + given(e) : '').replace(/\s+/g, ' ').trim();
// Holds it, also through the walls between components.
const holds = (p, x) => { for (let n = x; n; n = up(n)) if (n === p) return true; return false; };
// What an element is drawn in, slots included.
const over = (e) => e.assignedSlot || up(e);
// The words around a list without the list's own options: a label can hold the list itself.
const LISTS = 'select,[role=listbox],[role=option],option,ul[class*=list],datalist';
const wd = (e) => { if (!e || !e.querySelector || !e.querySelector(LISTS)) return tx(e); const out = []; const w = document.createTreeWalker(e, 4); while (w.nextNode()) { const p = w.currentNode.parentElement; if (p && !p.closest('script,style') && !p.closest(LISTS) && vis(p)) out.push(w.currentNode.textContent); } return out.join(' ').replace(/\s+/g, ' ').trim(); };
const mark = (e) => { if (!e.hasAttribute('data-jf')) e.setAttribute('data-jf', String(++marks)); return e.getAttribute('data-jf'); };
const byIds = (e, a, inside) => (e.getAttribute(a) || '').split(/\s+/).filter(Boolean).map((i) => { const x = e.getRootNode().getElementById ? e.getRootNode().getElementById(i) : null; return x && x !== e && !x.contains(e) && (inside || !e.contains(x)) ? wd(x) : ''; }).filter(Boolean).join(' ');
const NAT = 'input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=image]):not([type=reset]),select,textarea';
const ROLE = '[role=combobox],[role=radio],[role=checkbox],[role=switch],[role=textbox],[role=spinbutton],[role=slider],[role=listbox],[contenteditable=true],[aria-haspopup]:not(a)';
const ASK = /^(-+ ?)?(please )?(select|choose|pick|search|type|start typing)\b|^-+$|^\W*(dd|mm|yyyy)\b/i;
// A box's own "Select..." is no question.
const HINT = {test: (s) => { if (/^\W*(all |the )?(fields?|questions?|items?)?\b.{0,30}(\*|asterisk).{0,20}\b(required|mandatory)\W*$|^\W*\*?\s*(indicates?|denotes?|=)?\s*(a |all )?(required|mandatory)( fields?)?\W*$/i.test(s)) return true; const w = s.toLowerCase().replace(/[^a-z]+/g, ' ').trim(); return !w || /^(dd mm yyyy|mm dd yyyy|yyyy mm dd|dd mmm yyyy)$/.test(w) || w.split(' ').every((x) => OWN.has(x)); }};
const OWN = new Set('please select choose pick search type start typing enter one an a the your from here to option options item value list answer date dates day datepicker picker calendar combobox combo box dropdown drop down listbox radio checkbox check group input field text textbox open toggle menu button undefined null'.split(' '));
const FURN = 'nav,header,footer,[role=navigation],[role=banner],[role=contentinfo],[role=dialog][aria-label*=cookie i]';
// A banner about cookies is the site's own, wherever it stands.
const banner = (e) => { for (let n = e, i = 0; n && i < 6 && n !== document.body; n = up(n), i++) if (/\bcookies?\b/i.test(tx(n)) && tx(n).length < 1500 && !n.querySelector('input[type=file],textarea,input[type=email]')) return true; return false; };
const isBox = (e) => { if (e.matches(NAT) || e.matches(ROLE)) return true;
  if (e.matches('label,option,li,form,body')) return false;
  if (e.tabIndex >= 0 && !e.matches('a[href],button') && [...e.querySelectorAll('select,input')].some((x) => !choice(x) && x.type !== 'file') && ![...e.querySelectorAll(NAT + ',' + ROLE)].some((x) => vis(x) && x.tagName !== 'SELECT')) return true;
  if (!tx(e) || tx(e).length > 80) return false;
  const own = e.tabIndex >= 0 || (getComputedStyle(e).cursor === 'pointer' && up(e) && getComputedStyle(up(e)).cursor !== 'pointer');
  return own && ASK.test(tx(e)); };
const choice = (e) => ['radio', 'checkbox'].includes(e.type) || ['radio', 'checkbox', 'switch'].includes(e.getAttribute('role'));
// A native choice is often drawn by something else, itself hidden: its label is what is seen.
const seenAs = (e) => vis(e) ? e : choice(e) ? [...(e.labels || []), up(e)].find((x) => x && vis(x)) : e.matches('[role=combobox],[aria-haspopup]') && getComputedStyle(e).display !== 'none' ? [up(e), up(e) && up(up(e)), up(e) && up(up(e)) && up(up(up(e)))].find((x) => x && vis(x)) : e.type === 'file' ? e : null;
// An answer already picked, with its own little cross: part of the box, not its question.
const picked = (p) => tx(p).length < 80 && (/[\u00d7\u2715\u2716]\s*$/.test(tx(p)) || [...p.querySelectorAll('[aria-label],[title]')].some((c) => /^(close|remove|delete|clear)\b/i.test(c.getAttribute('aria-label') || c.title || '')));
const aboves = (e, stop) => { for (let n = e, i = 0; n && i < 7; n = up(n), i++) { for (let p = n.previousElementSibling; p; p = p.previousElementSibling) {
    if (p.matches('script,style') || picked(p)) continue; if ([...p.querySelectorAll(NAT + ',' + ROLE)].some((x) => vis(x)) || (p.matches(NAT) && vis(p))) return ''; const t = wd(p); if (t && !HINT.test(t)) return t.slice(0, 600); }
    const own = up(n) && [...up(n).childNodes].filter((c) => c.nodeType === 3 && (c.compareDocumentPosition(n) & 4)).map((c) => c.textContent).join(' ').replace(/\s+/g, ' ').trim(); if (own && !HINT.test(own)) return own.slice(0, 600); if (stop && n === stop) break; } return ''; };
const hiddenTwin = (e) => { for (let n = e, i = 0; n && i < 4; n = up(n), i++) for (const s of [n.previousElementSibling, n.nextElementSibling, ...n.querySelectorAll('select,input')]) if (s && s !== e && s.matches('select,input') && !vis(s) && s.labels && s.labels.length) return tx(s.labels[0]); return ''; };
// The components a box is the inside of: it is their only box.
const hosts = (e) => { const out = []; for (let r = e.getRootNode(); r.host && out.length < 4; r = r.host.getRootNode()) { if (all(r).some((x) => x !== e && x.matches(NAT + ',[role=combobox],[role=textbox]') && vis(x))) break; out.push(r.host); } return [e, ...out].filter((h) => h.tagName.includes('-')); };
const labelled = (e) => [byIds(e, 'aria-labelledby'), e.labels && e.labels.length ? [...e.labels].map(wd).filter(Boolean).join(' ') : '', (e.getAttribute('aria-label') || '').trim(), ...hosts(e).flatMap((h) => [h.getAttribute('label'), h.getAttribute('aria-label'), byIds(h, 'aria-labelledby'), h.id && h.getRootNode().querySelector ? wd(h.getRootNode().querySelector(`label[for="${CSS.escape(h.id)}"]`)) : ''])].map((s) => (s || '').trim()).find((s) => s && !HINT.test(s)) || '';
const groupOf = (e) => { for (let n = up(e), i = 0; n && i < 8; n = up(n), i++) if (n.matches('fieldset,[role=radiogroup],[role=group]')) return n;
  const same = (x) => x.name && x.name === e.name && x.type === e.type; let n = e; if (e.name) while (up(n) && !(all(n).filter(same).length > 1 && all(n).filter(same).length === all(document).filter(same).length)) n = up(n);
  if (n !== e && up(n)) return n; for (n = up(e); n && n !== document.body; n = up(n)) if (all(n).filter((x) => x !== e && choice(x) && (x.type || x.getAttribute('role')) === (e.type || e.getAttribute('role'))).length) return n; return up(e); };
const groupName = (g, first) => { const l = g.querySelector(':scope > legend'), own = [tx(l), byIds(g, 'aria-labelledby', true), g.getAttribute('aria-label') || ''].find((s) => s && !HINT.test(s)); if (own) return own;
  const o = first && first.labels && first.labels[0], f = first && (o && !o.contains(first) && (o.compareDocumentPosition(first) & 4) ? o : first), a = f && aboves(f, g); return a || aboves(g) || ''; };
// In a table of choices the option's words stand at the top of its column.
const heading = (e) => { const c = e.closest('td,[role=gridcell],[role=cell]'), r = c && up(c), h = r && r.closest('table,[role=grid],[role=table]'); if (!h) return ''; const first = [...h.querySelectorAll('tr,[role=row]')][0]; return first && first !== r ? tx(first.children[[...r.children].indexOf(c)]) : ''; };
const optText = (e) => { const l = labelled(e) || tx(e) || heading(e); if (l) return l; const n = e.nextSibling; return ((n && n.textContent) || '').replace(/\s+/g, ' ').trim() || tx(up(e)); };
const trap = (e) => e.tabIndex < 0 && e.getAttribute('aria-hidden') === 'true' && !choice(e) || (() => { const b = e.getBoundingClientRect(); return b.right < 0 || b.bottom + scrollY < 0; })();
const region = (e) => { let n = e; for (let i = 0; i < 4 && up(n); i++) { const p = up(n); if (p.matches('form,body,fieldset') || [...p.querySelectorAll(NAT + ',' + ROLE)].some((x) => x !== e && !e.contains(x) && !x.contains(e) && vis(x) && !n.contains(x)) || [...p.children].some((c) => c !== n && c.matches('label,legend') && vis(c)) || (asked[e.getAttribute('data-jf')] && tx(p).includes(asked[e.getAttribute('data-jf')]) && !tx(n).includes(asked[e.getAttribute('data-jf')]))) break; n = p; } return n; };
// Buttons side by side under a question, with nothing that says they are a choice: "Yes" "No".
const LEAD = /^(next|back|previous|continue|submit|send|save|cancel|close|apply|upload|browse|attach|add|remove|delete|edit|clear|reset|log ?in|sign|search|ok|skip|help|menu|share|accept|reject|allow|today)\b/i;
const pressable = (e) => e.matches('button:not([type=submit]):not([aria-haspopup]),[role=button]:not([aria-haspopup])') || (!e.matches('a,label,input,select,textarea,li,option') && getComputedStyle(e).cursor === 'pointer' && up(e) && getComputedStyle(up(e)).cursor !== 'pointer');
const scale = (w) => w.length > 2 && w.length < 12 && /^[01]$/.test(w[0]) && w.every((x, i) => x === String(+w[0] + i));
const rowOf = (p) => { const k = [...p.children].map((c) => pressable(c) ? c : c.children.length === 1 && pressable(c.children[0]) ? c.children[0] : null).filter((c) => c && vis(c) && !isBox(c)); const w = k.map(tx);
  return k.length > 1 && k.length <= 40 && k.length === [...p.children].filter(vis).length && new Set(w).size === k.length && w.every((x) => x && x.length < 90 && !LEAD.test(x) && (scale(w) || !/^\W*\d{1,2}\W*$/.test(x))) ? k : null; };
const toolOf = (e, pair) => { if (e.matches('input,select,textarea')) return null; for (let n = up(e), i = 0; n && i < 4; n = up(n), i++) { const x = [...all(n)].filter((c) => c.matches('input:not([type=hidden]):not([type=radio]):not([type=checkbox]):not([type=file]),textarea') && vis(c)); if (x.length) return (x.length === 1 || (pair && x.length === 2 && e.hasAttribute('aria-haspopup'))) && !e.contains(x[0]) ? x[0] : null; } return null; };
// The page's own hidden tick beside the one that is drawn: one option, not two.
const doubled = (e) => { if (!e.matches('input')) return false; if (up(e) && up(e).closest('[role=checkbox],[role=radio],[role=switch]')) return true; if (vis(e)) return false; for (let n = up(e), i = 0; n && i < 2; n = up(n), i++) { const x = all(n).filter((c) => c !== e && choice(c)); if (x.length) return x.length === 1 && !x[0].matches('input') && vis(x[0]); } return false; };
// What a file box is for stands anywhere around it, up to the next one.
const fileFor = (e) => { let said = ''; for (let n = up(e), i = 0; n && i < 7; n = up(n), i++) { if (all(n).some((c) => c !== e && c.matches(NAT))) break; const w = wd(n); if (w && w.length < 400) said = w; } return said || aboves(e); };
// The search box inside a list that another control opens belongs to that control, not a question of its own.
const inPopup = (e) => { if (!e.matches('input')) return false; for (let n = up(e), i = 0; n && i < 6; n = up(n), i++) { if (!n.id) continue; const o = all().find((c) => c !== e && !n.contains(c) && (c.getAttribute('aria-controls') === n.id || c.getAttribute('aria-owns') === n.id)); if (o) return true; } return false; };
// The flag beside a phone number: a list of its own, though a button next to a box.
const dial = (e) => e.matches('[aria-haspopup]') && /\b(country|dial(ling|ing)?|calling)\b/i.test((e.getAttribute('aria-label') || '') + ' ' + (e.title || ''));
const GIVE = /\b(upload|attach|browse|choose|select|add)\b.{0,20}\b(resume|r\u00e9sum\u00e9|cv|file|document)\b|\b(drop|drag)\b.{0,40}\b(here|resume|r\u00e9sum\u00e9|cv|files?)\b/i, NOTGIVE = /\b(autofill|auto-fill|parse|linkedin|google|dropbox|onedrive|seek|indeed)\b/i;
const frontOfFile = (e) => { if (!e.matches('input:not([type=file])')) return false; for (let n = up(e), i = 0; n && i < 4; n = up(n), i++) { const x = all(n).filter((c) => c.matches(NAT) && !choice(c)); if (x.some((c) => c.type === 'file')) return x.filter((c) => c.type !== 'file').length === 1 || (e.readOnly && /\bno file\b|\bchoose\b.{0,12}\bfile\b/i.test(tx(n))); if (x.length > 1) return false; } return false; };
// Words that belong to a box alone, however far around it they stand: "MM/DD/YYYY" under it.
J.around = (id) => { const e = get(id); let said = e ? byIds(e, 'aria-describedby') : ''; for (let n = e && up(e), i = 0; n && i < 7 && n !== document.body; n = up(n), i++) { if (all(n).filter((c) => c !== e && c.matches(NAT) && vis(c)).length > 1 || tx(n).length > 250) break; said = said + ' ' + tx(n); } return said; };
J.opener = (id) => { const e = get(id); for (let n = e && up(e), i = 0; n && i < 4; n = up(n), i++) { const b = all(n).filter((c) => c !== e && !e.contains(c) && vis(c) && !(!c.matches('button') && c.closest('[role=combobox],[role=listbox]')) && (pressable(c) || c.matches('button[aria-haspopup],[role=button][aria-haspopup]')) && !LEAD.test(tx(c))); if (b.length) return b.length <= 2 && toolOf(b[0]) === e ? mark(b[0]) : null; } return null; };
// It says it offers suggestions while one types.
J.suggests = (id) => { const e = get(id); if (!e) return false; if (/^(list|both)$/.test(e.getAttribute('aria-autocomplete') || '') || e.matches('[role=combobox],[aria-haspopup=listbox]')) return true;
  for (let n = e, i = 0; n && i < 5; n = up(n), i++) if (/autocomplete|typeahead|autosuggest/i.test(n.tagName + ' ' + (typeof n.className === 'string' ? n.className : ''))) return true; return false; };
// Jobs and degrees added one at a time: the button that opens an empty one ("Add work experience"; a bare "Add" goes by the heading over it).
const JOBS = /\b(work|jobs?|employment|experiences?|employers?|positions?|career history)\b/i, STUDY = /\b(educations?|degrees?|schools?|qualifications?|universit\w+|academics?|stud(y|ies))\b/i;
J.adder = (kind) => { const re = kind === 'Education' ? STUDY : JOBS, not = kind === 'Education' ? JOBS : STUDY;
  for (const e of all()) { if (!vis(e) || !(e.matches('button,a,[role=button],input[type=button]') || pressable(e)) || e.closest(FURN)) continue; const s = tx(e) || e.value || e.getAttribute('aria-label') || e.title || ''; if (s.length > 45 || !(/^\W*(add|new|create)\b/i.test(s) || /^\W*\+\W*$/.test(s)) || /\b(resume|cv|file|document|cover|link|skill|language|reference|certif\w+|licen[cs]e)\b/i.test(s)) continue;
    if (re.test(s) && !not.test(s)) return mark(e); if (re.test(s) || not.test(s)) continue;
    const over = all().filter((h) => h.matches('h1,h2,h3,h4,h5,h6,legend,[role=heading]') && vis(h) && (h.compareDocumentPosition(e) & 4)).pop(), title = tx(over); if (over && re.test(title) !== not.test(title)) { if (re.test(title)) return mark(e); continue; }
    for (let n = e, i = 0; n && i < 5; n = up(n), i++) { const w = tx(n).slice(0, 160); if (w === s || !w) continue; if (re.test(w) !== not.test(w)) { if (re.test(w)) return mark(e); break; } if (re.test(w)) break; } } return null; };
// The button that keeps a small form: beside its boxes, not the page's own.
J.keeper = (ids, no) => { const l = ids.map(get).filter((e) => e && vis(e)); if (!l.length) return null; let p = l[0]; while (up(p) && !l.every((x) => holds(p, x))) p = up(p); for (let i = 0; p && i < 14 && p !== document.body && (i < 3 || !all(p).some((c) => c.matches(NAT) && vis(c) && !l.includes(c) && !choice(c))); p = up(p), i++) { const b = all(p).filter((e) => vis(e) && (e.matches('button,[role=button],input[type=button],input[type=submit]') || pressable(e)) && (no ? /^\W*(cancel|discard|close|remove|delete)\b/i : /^\W*(save|done|add|ok|update|confirm|save (and|&) close|(save|add) (work |this )?(experience|education|employment|entry|job|degree))\W*$/i).test(tx(e) || e.value || '')); if (b.length) return mark(b[b.length - 1]); if (p.matches('form,[role=dialog],dialog')) break; } return null; };
// Rows to put in order by dragging.
J.order = () => { for (const p of all()) { const k = [...p.children].filter((c) => vis(c) && (c.draggable || c.matches('[aria-roledescription*=sortable i],[aria-roledescription*=draggable i]') || /sortable|draggable/i.test(typeof c.className === 'string' ? c.className : ''))); if (k.length > 1 && k.every((c) => tx(c) && tx(c).length < 120) && !p.closest(FURN)) return {id: mark(p), els: k.map(mark), options: k.map(tx), question: groupName(p) || aboves(p)}; } return null; };
J.look = (id) => { const e = get(id); if (!e) return ''; const s = getComputedStyle(e); return [e.className, e.getAttribute('aria-pressed'), e.getAttribute('aria-checked'), e.getAttribute('aria-selected'), e.getAttribute('data-state'), s.backgroundColor, s.borderColor, s.color, s.fontWeight].join('|'); };
J.read = () => { cut = new Map(); const out = [], groups = new Map(), took = [];
  for (const e of all()) { if (!isBox(e) || e.disabled || e.getAttribute('aria-disabled') === 'true' || e.closest(FURN)) continue; const s = seenAs(e); if (!s || trap(e)) continue;
    if (took.some((t) => t.contains(e)) && !choice(e)) continue;
    if (choice(e)) { if (banner(e) || doubled(e)) continue; const g = groupOf(e); if (!groups.has(g)) { const o = {id: mark(g), kind: 'choice', els: [], options: [], checked: []}; groups.set(g, o); out.push([g, o]); }
      const o = groups.get(g); o.many = (e.type || e.getAttribute('role')) !== 'radio'; o.els.push(mark(e)); o.options.push(optText(e)); if (e.checked || e.getAttribute('aria-checked') === 'true') o.checked.push(optText(e)); o.req = o.req || e.required || e.getAttribute('aria-required') === 'true'; continue; }
    if (e.matches('button,[role=button]') && toolOf(e, true) && !dial(e) || frontOfFile(e) || inPopup(e)) continue;
    if (!e.matches(NAT)) took.push(e);
    out.push([e, {id: mark(e), kind: e.tagName === 'SELECT' ? 'select' : e.type === 'file' ? 'file' : 'box', type: e.tagName === 'TEXTAREA' ? 'textarea' : e.getAttribute('role') === 'slider' ? 'slider' : e.getAttribute('role') === 'spinbutton' && (e.readOnly || !e.matches('input')) ? 'stepper' : (e.type || '').toLowerCase(), many: !!e.multiple || e.getAttribute('aria-multiselectable') === 'true',
      options: e.tagName === 'SELECT' ? [...e.options].filter((o) => !o.disabled || o.selected).map(tx) : [], placeholder: e.placeholder || (e.matches(NAT) ? '' : tx(e)), req: e.required || e.getAttribute('aria-required') === 'true'}]); }
  // A place to give a file that has no file box on the page: made when pressed, or only dropped on.
  for (const e of all()) { if (!vis(e) || e.closest(FURN) || tx(e).length > 160 || !GIVE.test(tx(e)) || NOTGIVE.test(tx(e)) || [...e.children].some((c) => vis(c) && GIVE.test(tx(c)))) continue; let near = false; for (let n = e, i = 0; n && i < 5 && !near; n = up(n), i++) near = all(n).some((c) => c.type === 'file'); if (near || !(pressable(e) || e.matches('button') || /\bdr(op|ag)\b/i.test(tx(e)))) continue;
    out.push([e, {id: mark(e), kind: 'file', type: 'file', by: 'place', options: [], placeholder: '', req: false}]); }
  for (const p of all()) { if (p.closest(FURN) || !vis(p) || took.some((t) => t.contains(p)) || out.some(([e]) => e.contains(p))) continue; const k = rowOf(p); if (!k || banner(p)) continue; const q = groupName(p) || aboves(p); if (!q) continue;
    out.push([p, {id: mark(p), kind: 'buttons', els: k.map(mark), options: k.map(tx), question: q, many: k.every((x) => x.hasAttribute('aria-pressed')) && k.length > 2, checked: k.filter((x) => ['aria-pressed', 'aria-checked', 'aria-selected'].some((a) => x.getAttribute(a) === 'true')).map(tx)}]); }
  { const o = J.order(); if (o && /\b(order|rank\w*|priorit\w+|drag|arrange|sort)\b/i.test(o.question)) out.push([get(o.id), {...o, kind: 'order', type: 'order', placeholder: '', many: true, req: false, value: ''}]); }
  const partOf = (o, e) => { const s = [labelled(e), e.labels && tx(e.labels[0]), o.placeholder, e.getAttribute('aria-label'), e.name, o.options[0]].filter(Boolean).map((x) => x.toLowerCase().replace(/[^a-z]/g, '')); return s.some((x) => /^(day|dd|d)$/.test(x)) ? 'd' : s.some((x) => /^(month|mm|mmm|m)$/.test(x)) ? 'm' : s.some((x) => /^(year|yyyy|yy|y)$/.test(x)) ? 'y' : ''; };
  out.sort((a, b) => a[0] === b[0] ? 0 : a[0].compareDocumentPosition(b[0]) & 4 ? -1 : 1);
  for (let i = 0; i < out.length; i++) { const parts = {}; let n = i; for (; n < out.length && ['box', 'select'].includes(out[n][1].kind); n++) { const k = partOf(out[n][1], out[n][0]); if (!k || parts[k]) break; parts[k] = out[n][1]; }
    if (!(parts.y && parts.m)) continue; const e = out[i][0], g = e.closest('fieldset,[role=group],[role=radiogroup]'), l = [e, up(e)].map((x) => aboves(x)).find(Boolean); for (const o of Object.values(parts)) o.value = J.shown(o.id);
    out.splice(i, n - i, [e, {id: mark(e), kind: 'dateparts', parts, options: [], placeholder: '', type: '', many: false, question: (g && groupName(g, e)) || l || '', req: Object.values(parts).some((o) => o.req), value: Object.values(parts).map((o) => o.value).join(' ')}]); }
  out.sort((a, b) => a[0] === b[0] ? 0 : a[0].compareDocumentPosition(b[0]) & 4 ? -1 : 1);
  return out.map(([e, o]) => { if (o.kind === 'buttons' || o.kind === 'dateparts' || o.kind === 'order') { /* read above */ } else if (o.kind === 'choice') { const f = get(o.els[0]), q = groupName(e, f); o.question = o.els.length === 1 ? (o.options[0] || q) : q; if (o.els.length === 1) o.section = q; } else { o.question = ((e.type === 'file' || o.by === 'place') && fileFor(e)) || labelled(e) || hiddenTwin(e) || aboves(e) || (e.getAttribute('aria-label') || '').trim() || tx(e.labels && e.labels[0]) || o.placeholder; asked[o.id] = o.question;
      const g = e.closest('fieldset,[role=group]'); o.section = g ? groupName(g) : ''; }
    o.required = !!o.req || /[*✱]\s*$|\brequired\b/i.test(o.question); delete o.req; if (!['choice', 'buttons', 'dateparts', 'order'].includes(o.kind)) o.value = J.shown(o.id); return o; }); };
const get = J.get = (id) => all().find((e) => e.getAttribute('data-jf') === id) || null;
J.shown = (id) => { const e = get(id); if (!e) return ''; if (e.tagName === 'SELECT') return [...e.selectedOptions].map(tx).join('; ');
  const r = region(e), val = 'value' in e && e.tagName !== 'BUTTON' ? e.value || '' : '', said = [r, ...all(r)].filter((x) => vis(x) && !x.closest('[role=option],[role=listbox],label,select')).flatMap((x) => [...x.childNodes].filter((c) => c.nodeType === 3).map((c) => c.textContent.trim()));
  for (const x of all(r)) if (x !== e && x.matches('input:not([type=checkbox]):not([type=radio]):not([type=hidden]),textarea') && vis(x) && x.value) said.push(x.value);  // the frame around the real box
  if (dial(e)) { const m = (e.getAttribute('aria-label') || '').match(/\bselected:?\s+(.+)$/i); if (m && !/^country$/i.test(m[1])) said.unshift(m[1]); else if (e.title && !/\b(select|choose|change)\b/i.test(e.title)) said.unshift(e.title); }
  if (!val && !said.length) for (const h of hosts(e)) { const q = asked[id] || ''; for (const x of h.shadowRoot ? all(h.shadowRoot) : []) if (vis(x) && !x.closest('[role=option],[role=listbox],select,style,script')) for (const c of x.childNodes) if (c.nodeType === 3 && c.textContent.trim() && !HINT.test(c.textContent) && !q.includes(c.textContent.trim()) && !(h.getAttribute('label') || '').includes(c.textContent.trim())) said.push(c.textContent.trim()); if (said.length) break; }
  return [val, ...said].filter(Boolean).join(' ').replace(/\s+/g, ' ').trim(); };
J.remember = () => { cut = new Map(); seen = new WeakSet(all().filter(vis)); };
const MON = 'jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec';
const MONTHS12 = MON.split('|');
const isMonth = (x) => new RegExp('^(' + MON + ')[a-z]*$', 'i').test(x);
const isMonths = (l) => l.length === 12 && l.every((x, i) => x.toLowerCase().startsWith(MONTHS12[i]));
// Lists side by side that are turned rather than pressed: days, months, years.
J.wheels = () => { const w = {}, by = new Map(); for (const e of all()) { if (!vis(e) || seen.has(e) || e.tagName === 'OPTION' || !/^(\d{1,4}|[a-z]{3,9})$/i.test(tx(e))) continue; const p = up(e); if (!by.has(p)) by.set(p, []); by.get(p).push(e); }
  for (const k of by.values()) { const s = k.map(tx), y = k.map((c) => c.getBoundingClientRect().top); if (s.length < 3 || y.some((v, i) => i && v <= y[i - 1])) continue;  // one above the other
    const run = (a, b) => s.length >= a && s.length <= b && s.every((x, i) => +x === i + 1), what = isMonths(s) || run(12, 12) ? 'm' : run(28, 31) ? 'd' : s.every((x) => /^(19|20)\d\d$/.test(x)) ? 'y' : ''; if (what && !w[what]) w[what] = k.map((c) => ({id: mark(c), text: tx(c)})); } return w; };
J.scrolls = (id) => { for (let p = over(get(id)); p; p = over(p)) if (p.scrollHeight > p.clientHeight + 8 && /auto|scroll/.test(getComputedStyle(p).overflowY)) return true; return false; };
// Of a wheel that is pressed: this row if it can be, else the one in sight nearest to it.
J.reach = (ids, i) => { const on = (m) => { const e = get(m), r = e && e.getBoundingClientRect(), h = r && document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !!h && (e.contains(h) || h === e); }; let best = -1; ids.forEach((m, n) => { if (on(m) && (best < 0 || Math.abs(n - i) < Math.abs(best - i))) best = n; }); return best; };
// Months one under the other in a frame that scrolls: each with its own heading.
J.rolling = (id) => { const p = get(id); if (!p) return null; const re = new RegExp('^(' + MON + ')[a-z]*\\W{1,3}((19|20)\\d\\d)$', 'i'), list = all(p), heads = list.filter((e) => re.test(tx(e)) && ![...e.children].some((c) => re.test(tx(c))) && e.getBoundingClientRect().height > 1); if (heads.length < 2) return null;
  let f = heads[0]; while (f && !(f.scrollHeight > f.clientHeight + 8 && /auto|scroll/.test(getComputedStyle(f).overflowY) && heads.every((h) => { for (let n = h; n; n = over(n)) if (n === f) return true; return false; }))) f = over(f); if (!f || f === document.body || f === document.documentElement) return null;
  return {frame: mark(f), heads: heads.map((h) => { const m = tx(h).match(re); return {id: mark(h), ym: +m[2] * 12 + MONTHS12.indexOf(m[1].toLowerCase()), top: h.getBoundingClientRect().top}; })}; };
J.dayUnder = (head, pop, d) => { const l = all(get(pop)), h = get(head); let n = 0; for (const e of l.slice(l.indexOf(h) + 1)) { const s = tx(e); if (!/^\d{1,2}$/.test(s) || !vis(e) || [...e.children].some((c) => tx(c) === s)) continue; if (+s === 1) { if (n) return null; n = 1; } if (n && +s === d) { e.scrollIntoView({block: 'center'}); return mark(e); } } return null; };
J.dayUnder = (head, pop, d) => { const l = all(get(pop)), h = get(head); let n = 0; for (const e of l.slice(l.indexOf(h) + 1)) { const s = tx(e); if (!/^\d{1,2}$/.test(s) || !vis(e) || [...e.children].some((c) => tx(c) === s)) continue; if (+s === 1) { if (n) return null; n = 1; } if (n && +s === d) { e.scrollIntoView({block: 'center'}); return mark(e); } } return null; };
J.turn = (id) => { const e = get(id); if (!e) return; let p = over(e); while (p && p.scrollHeight <= p.clientHeight + 8) p = over(p); if (!p) return; const a = e.getBoundingClientRect(), b = p.getBoundingClientRect(); p.scrollTop += a.top + a.height / 2 - b.top - b.height / 2; };
J.year = (id) => { const p = get(id), m = p && [...new Set(((tx(p) + ' ' + all(p).filter((c) => c.matches('input,select') && vis(c)).map((c) => c.tagName === 'SELECT' ? tx(c.selectedOptions[0]) : c.value).join(' ')).match(/\b(19|20)\d\d\b/g) || []))]; return m && m.length === 1 ? +m[0] : null; };
// A point beside the box where a press means nothing: it shuts what Escape leaves open.
J.blank = (id) => { const e = id && get(id); if (!e) return null; const s = seenAs(e) || e, r = s.getBoundingClientRect(), home = e.closest('form,[role=dialog],dialog') || document.body;
  for (const [x, y] of [[r.left - 8, r.top + r.height / 2], [r.right + 30, r.top + r.height / 2], [r.left + 4, r.top - 6], [r.right + 80, r.top - 6]]) { const h = document.elementFromPoint(x, y); if (h && (home.contains(h) || h.contains(home)) && !h.closest('a,button,input,select,textarea,label,[role=button],[role=option],[onclick]') && getComputedStyle(h).cursor !== 'pointer' && (seen.has(h) || h === document.documentElement)) return [x, y]; } return null; };
J.more = () => { const e = all().find((c) => !seen.has(c) && vis(c) && /^\W*((load|show|see|view) (more|all)\b.{0,20}|more( results| options)?|next( page)?)\W*$/i.test(tx(c)) && ![...c.children].some((k) => tx(k) === tx(c))); return e ? mark(e) : null; };
J.near = (id, word) => { const e = get(id), w = word.toLowerCase(); for (let n = e && up(e), i = 0; n && i < 4 && n !== document.body; n = up(n), i++) if (all(n).some((c) => c !== e && !seen.has(c) && vis(c) && tx(c).toLowerCase().includes(w))) return true; return false; };
J.waits = () => all().filter((e) => e.matches('input,select,textarea,button[role]') && e.disabled && (vis(e) || (e.labels && e.labels[0] && vis(e.labels[0]))) && !e.closest(FURN)).length;
J.readThrough = () => { let n = 0; for (const e of all()) if (vis(e) && e !== document.body && e !== document.documentElement && e.scrollHeight > e.clientHeight + 4 && e.clientHeight > 30 && /auto|scroll/.test(getComputedStyle(e).overflowY)) { e.scrollTop = e.scrollHeight; n++; } return n; };
J.stepButtons = (id) => { const e = get(id); for (let n = e && up(e), i = 0; n && i < 4; n = up(n), i++) { const b = all(n).filter((c) => c !== e && vis(c) && (c.matches('button,[role=button]') || pressable(c))); if (b.length >= 2) return b.length <= 3 ? b.map(mark) : []; } return []; };
J.fresh = (id, word) => { cut = new Map(); const box = id && get(id), own = box && region(box);
  const f = all().filter((e) => !seen.has(e) && vis(e) && e !== box), says = all().some((e) => !e.children.length && tx(e).length < 40 && /^\W*(loading|searching|please wait|fetching)\b/i.test(tx(e)) && vis(e)); if (!f.length) return says ? {kind: 'other', n: 0, busy: true} : {kind: 'none', n: 0};
  const busy = says || f.some((e) => e.getAttribute('aria-busy') === 'true' || e.getAttribute('role') === 'progressbar');
  const top = (l) => { let p = l[0]; while (up(p) && !l.every((x) => holds(p, x))) p = up(p); while (up(p) && set.has(up(p)) && !(box && holds(up(p), box))) p = up(p); return mark(p); };
  const set = new Set(f), leaf = f.filter((e) => ![...e.children].some((c) => set.has(c) && tx(c)));
  const days = leaf.filter((e) => /^\d{1,2}$/.test(tx(e))), nums = new Set(days.map((e) => +tx(e)));
  if (days.length >= 28 && Object.keys(J.wheels()).length < 2 && Array.from({length: 28}, (_, i) => i + 1).every((d) => nums.has(d))) { let pop = days[0]; while (up(pop) && !days.every((d) => holds(pop, d))) pop = up(pop);
    for (let i = 0; i < 4 && up(pop) && !J.month(pop) && up(pop) !== document.body; i++) pop = up(pop);
    while (up(pop) && set.has(up(pop)) && up(pop) !== box && !(box && holds(up(pop), box))) pop = up(pop);  // its arrows can lie beside the month
    if (J.month(pop)) return {kind: 'calendar', id: mark(pop), n: days.length}; }
  const off = (e) => e.disabled || e.getAttribute('aria-disabled') === 'true';
  let items = f.filter((e) => !off(e) && e.matches('[role=option],[role=menuitem],[role=menuitemradio],[role=menuitemcheckbox],[role=treeitem],option') && tx(e));
  // Months or years drawn in rows of three or four: one list all the same.
  if (!items.some((e) => tx(e).length > 9)) { const ms = leaf.filter((e) => isMonth(tx(e))), ys = leaf.filter((e) => /^(19|20)\d\d$/.test(tx(e))); if (isMonths(ms.map(tx))) items = ms; else if (ys.length >= 9) items = ys; }
  if (!items.length) { const by = new Map(); for (const e of f) { const p = up(e), t = tx(e); if (!p || !t || t.length > 200) continue; if (!by.has(p)) by.set(p, {}); (by.get(p)[e.tagName] ??= []).push(e); }
    const good = [...by.values()].flatMap((g) => Object.values(g)).filter((l) => l.length > 1); good.sort((a, b) => b.length - a.length); items = good[0] || []; }
  if (!items.length && word) items = leaf.filter((e) => tx(e).length < 120 && tx(e).toLowerCase().includes(word.toLowerCase())).slice(0, 1);  // the one suggestion there is
  if (busy && items.length < 2) return {kind: 'other', n: f.length, busy};
  if (isMonths(items.map(tx))) { const pop = top(items); if (J.year(pop)) return {kind: 'months', n: 12, id: pop, items: items.map((e) => ({id: mark(e), text: tx(e)}))}; }
  return items.length ? {kind: 'list', n: items.length, pop: top(items), items: items.map((e) => ({id: mark(e), text: tx(e)}))} : {kind: 'other', n: f.length}; };
J.month = (pop) => { const d = all(pop).filter((e) => vis(e) && /^\d{1,2}$/.test(tx(e))); if (d.length < 28) return J.monthIn(pop); let g = d[0]; while (g !== pop && up(g) && d.filter((x) => g.contains(x)).length < 28) g = up(g);
  for (; g && g !== pop; g = up(g)) { const m = J.monthIn(g); if (m) return m; } return J.monthIn(pop); };
J.confirm = (id) => { const p = get(id), b = p && all(p).filter((e) => vis(e) && pressable(e) && /^\W*(ok|okay|done|apply|set|update|select|confirm|save)\W*$/i.test(tx(e))); return b && b.length ? mark(b[0]) : null; };
J.monthIn = (pop) => { const parts = [...all(pop)].filter((e) => vis(e) || e.tagName === 'OPTION'), said = []; for (const e of all(pop)) { if (e.tagName === 'SELECT' && vis(e)) said.push(tx(e.selectedOptions[0])); else if (e.tagName === 'INPUT' && vis(e)) said.push(e.value); else if (vis(e) && !e.closest('select')) for (const c of e.childNodes) if (c.nodeType === 3) said.push(c.textContent); }
  const t = said.join(' ').replace(/\s+/g, ' '), m = t.match(new RegExp('\\b(' + MON + ')[a-z]*\\b', 'i')), y = t.match(/\b(19|20)\d\d\b/), s = !y && t.match(new RegExp('\\b(?:' + MON + ')[a-z]*\\W{1,3}(\\d\\d)\\b', 'i')); return m && (y || s) ? [y ? +y[0] : 2000 + +s[1], MON.split('|').indexOf(m[1].toLowerCase()) + 1] : null; };
J.monthOf = (id) => { const p = get(id); return p ? J.month(p) : null; };
J.steps = (id) => { cut = new Map(); const n = {}, p = get(id); return p ? all(p).filter((e) => vis(e) && !e.matches('select,input') && !(up(e) && up(e).closest('button,a,[role=button]')) && (e.matches('button,a,[role=button],[tabindex]') || getComputedStyle(e).cursor === 'pointer') && !/^\d+$/.test(tx(e)) && !/today|clear|now|^ok$|apply|cancel|^\W*(done|select|set|update|confirm|save|reset|close)\W*$/i.test(tx(e)) && !new RegExp('\\b(' + MON + ')[a-z]*\\W*(19|20)?\\d\\d|^\\W*(' + MON + ')[a-z]*\\W*$|^\\W*(19|20)\\d\\d\\W*$', 'i').test(tx(e))
  && !all(e).some((c) => /^\d{1,2}$/.test(tx(c)))).filter((e, i, l) => l.filter((o) => o !== e && e.contains(o) && !l.some((q) => q !== o && o.contains(q))).length < 2).filter((e, i, l) => !l.some((o) => o !== e && o.contains(e))).map((e) => { const s = [e.tagName, (e.getAttribute('class') || '').split(/\s+/).filter((c) => !/hover|focus|active|press/i.test(c)).join(' '), e.getAttribute('aria-label') || e.title || tx(e)].join('|'); n[s] = (n[s] || 0) + 1; return {id: mark(e), sig: s + '|' + n[s]}; }) : []; };
J.selects = (id) => { const p = get(id); return p ? all(p).filter((e) => e.tagName === 'SELECT' && vis(e)).map((e) => ({id: mark(e), options: [...e.options].map(tx)})) : []; };
J.day = (id, d) => { const p = get(id); if (!p) return null; const set = all(p).filter((e) => vis(e) && /^\d{1,2}$/.test(tx(e)) && ![...e.children].some((c) => tx(c) === tx(e))); let on = false;
  for (const e of set) { const n = +tx(e); if (n === 1) { if (on) break; on = true; } if (on && n === d) return mark(e); } return null; };
})()"""

_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")


def norm(text) -> str:
    return re.sub(r"[^a-z0-9+#]+", " ", str(text or "").lower()).strip()


def _top(page):
    """The page a form stands in: a form in a frame of another site is read there, but the keyboard is the page's."""
    return getattr(page, "page", None) or page


def _nap(page, seconds: float) -> None:
    """A wait in which the browser is still answered (``keep_drawing`` needs it)."""
    _top(page).wait_for_timeout(seconds * 1000)


def _keys(page):
    return _top(page).keyboard


def _js(page, code: str, *args):
    page.evaluate(_JS)
    return page.evaluate(code, list(args))


def _at(page, mark: str):
    return page.locator(f"[data-jf='{mark}']").first


def read(page) -> list[dict]:
    """Every box on the page, in order: question, kind (box, select, choice, file), options, required, value."""
    return _js(page, "() => window.__jf.read()")


def keep_drawing(page) -> None:
    """A minimised window draws about once a second, and every click waits for it (2 s each instead of
    0.2, 2026-12-27): asked for its picture all along, the page keeps drawing."""
    top = _top(page)
    try:
        cdp = top.context.new_cdp_session(top)

        def drawn(frame) -> None:
            try:
                cdp.send("Page.screencastFrameAck", {"sessionId": frame["sessionId"]})
            except Exception:  # noqa: BLE001 - the page is closing: an error here leaves the program hanging
                pass

        cdp.on("Page.screencastFrame", drawn)
        cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 1, "maxWidth": 64, "maxHeight": 64})
    except Exception as exc:  # noqa: BLE001 - only slower without it
        log.info("filler_draws_slowly", error=str(exc)[:120])


def _press(page, mark: str) -> None:
    el = _at(page, mark)
    try:
        el.scroll_into_view_if_needed(timeout=1500)
        el.click(timeout=2000)
    except Exception:  # noqa: BLE001 - something of the widget's own lies over it: pressed where it is drawn
        box = el.bounding_box(timeout=1000) if el.count() else None
        if box:
            _top(page).mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)


_SEEN = ("list", "calendar", "months")


def _appeared(page, mark: str, wait_s: float = 1.5, none_s: float = 0.7, word: str = "") -> dict:
    """What is on the screen since ``remember``, once it has stopped changing."""
    start, last = time.monotonic(), None
    while time.monotonic() < start + wait_s:
        now = _js(page, "([m, w]) => window.__jf.fresh(m, w)", mark, word)
        if now.get("busy"):
            wait_s = max(wait_s, 10)  # it says it is loading
        if now["kind"] in _SEEN and last and (now["kind"], now["n"]) == (last["kind"], last["n"]):
            return now
        last = now
        if now["kind"] == "none" and time.monotonic() > start + none_s:
            break
        _nap(page, 0.12)
    return last or {"kind": "none", "n": 0}


def _use(page, box: dict) -> dict:
    """What the box offers: opened, or already open from the last look."""
    if box.pop("open", False):
        got = _appeared(page, box["id"])
        if got["kind"] in _SEEN:
            return got
    return probe(page, box["id"])


def probe(page, mark: str) -> dict:
    """Use the box and see what comes: {"kind": "list"/"calendar"/"other"/"none", ...}. Left open."""
    _js(page, "() => window.__jf.remember()")
    _press(page, mark)
    got = _appeared(page, mark)
    if got["kind"] not in _SEEN:
        _keys(page).press("ArrowDown")
        again = _appeared(page, mark, 0.8)
        got = again if again["kind"] in _SEEN else got
    held = _js(page, "([m]) => window.__jf.shown(m)", mark)  # beside an answer the small button may take it away
    if got["kind"] not in _SEEN and not re.search(r"\w", held) and (by := _js(page, "([m]) => window.__jf.opener(m)", mark)):
        _press(page, by)  # opened from a small button beside it
        again = _appeared(page, mark)
        got = again if again["kind"] in _SEEN else got
    return got


def _shut(page, mark: str | None = None) -> None:
    """What the box opened, closed again. Escape shuts a whole window too ("Add work experience"): in one,
    a press beside the box comes first, and with nothing open neither is used."""
    def open_still(tries: int) -> bool:
        for _ in range(tries):  # it may fade out
            if _js(page, "([m]) => window.__jf.fresh(m)", mark)["kind"] == "none":
                return False
            _nap(page, 0.1)
        return True

    def beside() -> None:
        spot = _js(page, "([m]) => window.__jf.blank(m)", mark)
        if spot:
            frame = page.frame_element().bounding_box() if getattr(page, "parent_frame", None) else None
            _top(page).mouse.click(spot[0] + (frame["x"] if frame else 0), spot[1] + (frame["y"] if frame else 0))
            _nap(page, 0.15)

    windowed = _js(page, "([m]) => { const e = m && window.__jf.get(m); return e ? !!e.closest('dialog,[role=dialog],[aria-modal=true]') : !!document.querySelector('dialog[open],[aria-modal=true]'); }", mark)
    if windowed:
        if mark is None or not open_still(1):
            return
        beside()
        if not open_still(4):
            return
    _keys(page).press("Escape")
    _nap(page, 0.15)
    if mark and not windowed and open_still(5):
        beside()


def shows(page, mark: str, want: str) -> bool:
    raw = _js(page, "([m]) => window.__jf.shown(m)", mark) or ""
    said = norm(raw)
    code = re.search(r"\+\s?(\d{1,4})\b", str(want))
    if code and not re.search(r"[^\W\d_]", raw) and re.sub(r"\D", "", raw) == code[1]:
        return True  # a dialling code alone: "India +91" chosen, "(+91)" in the box
    if bool(norm(want)) and f" {norm(want)} " in f" {said} ":
        return True
    # A number the site writes its own way: "+91 98765 43210", "12,00,000".
    digits = re.sub(r"\D", "", str(want))
    return len(digits) >= 5 and not re.search(r"[a-z]", str(want), re.I) and re.sub(r"\D", "", said).endswith(digits[-10:])


#: A file box that already names the file it holds ("Resume Asha_Resume.pdf Remove"), not one that lists what it takes (".doc / .pdf").
_HOLDS_FILE = re.compile(r"[\w)…]\.{1,3}(pdf|docx?|rtf)\b", re.I)
_CAPTCHA_ASK = re.compile(r"captcha|(enter|type|write)\b.{0,30}\b(characters|letters|text|code)\b.{0,30}\b(image|picture|shown|see)\b", re.I)


def captcha(page) -> bool:
    """A challenge for a person: what ``apply.captcha`` sees, or a box whose own question says so."""
    from . import apply

    return apply.captcha(page) or any(b["kind"] == "box" and _CAPTCHA_ASK.search(b["question"]) for b in read(form_in(page)))


#: Words that settle which of several options is meant ("Kochi, Kerala, India" or "Kochi, Japan"):
#: the applicant's own state and country, given with each page.
_home: list[str] = []


def _choose(items: list[dict], want: str) -> dict | None:
    """The option that is the answer: its exact words; else the only one that starts with or holds
    them; of several, the one with the applicant's own state and country in it."""
    w = norm(want)
    exact = [i for i in items if norm(i["text"]) == w]
    if exact:
        return exact[0]
    for test in (lambda t: t.startswith(w + " "), lambda t: f" {w} " in f" {t} "):
        some = [i for i in items if test(norm(i["text"]))]
        if len({norm(i["text"]) for i in some}) == 1:
            return some[0]
        fits = sorted(((sum(f" {h} " in f" {norm(i['text'])} " for h in _home), -len(i["text"]), n) for n, i in enumerate(some)), reverse=True)
        if fits and fits[0][0] and (len(fits) == 1 or fits[0][:2] != fits[1][:2]):
            return some[fits[0][2]]
    return None


def _typable(page, mark: str) -> bool:
    """The box, or what has the focus once it is open (a search box inside the list), takes typing."""
    return bool(page.evaluate("() => { let a = document.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;"
                              " return !!a && !a.readOnly && (a.matches('input:not([type=checkbox]):not([type=radio]), textarea') || a.isContentEditable); }"))


def _pick(page, mark: str, got: dict, want: str, box: dict | None = None, more: bool = False) -> bool:
    """``more``: other answers follow, so an Apply button is left for the last one."""
    was = norm(_js(page, "([m]) => window.__jf.shown(m)", mark))
    hit = _choose(got["items"], want) if got["kind"] == "list" else None
    if hit is None and _typable(page, mark):
        _keys(page).type(want[:40], delay=25)
        _nap(page, 0.4)
        end = time.monotonic() + 4  # a list fetched for what is typed
        while hit is None and time.monotonic() < end:
            got = _appeared(page, mark, 0.6)
            hit = _choose(got["items"], want) if got["kind"] == "list" else None
    for _ in range(40):  # a long list draws only the rows in view
        if hit is not None or got["kind"] != "list" or not got["items"]:
            break
        before = [i["text"] for i in got["items"]]
        _at(page, got["items"][-1]["id"]).evaluate("e => { let p = e; while (p && !(p.scrollHeight > p.clientHeight + 2 && /auto|scroll/.test(getComputedStyle(p).overflowY))) p = p.parentElement; if (p) p.scrollTop += Math.max(60, p.clientHeight * .8); }")
        _nap(page, 0.15)
        got = _js(page, "([m]) => window.__jf.fresh(m)", mark)
        if [i["text"] for i in got.get("items", [])] == before:
            break
        hit = _choose(got["items"], want) if got["kind"] == "list" else None
    for _ in range(30):  # the rest of a list behind its own "Load more"
        if hit is not None or got["kind"] != "list" or not (row := _js(page, "() => window.__jf.more()")):
            break
        n = len(got["items"])
        _press(page, row)
        for _ in range(12):
            _nap(page, 0.15)
            got = _js(page, "([m]) => window.__jf.fresh(m)", mark)
            if len(got.get("items", [])) != n:
                break
        else:
            break
        hit = _choose(got["items"], want) if got["kind"] == "list" else None
    if hit is None:
        return False
    old = [i["text"] for i in got["items"]]
    for _ in range(3):  # a list that draws as it scrolls draws the option anew once it is brought into view
        _js(page, "([m]) => { const e = window.__jf.get(m); if (e) e.scrollIntoView({block: 'center'}); }", hit["id"])
        _nap(page, 0.1)
        if _js(page, "([m]) => !!window.__jf.get(m)", hit["id"]):
            break
        again = _js(page, "([m]) => window.__jf.fresh(m)", mark)
        hit = _choose(again.get("items", []), hit["text"]) or hit
    _press(page, hit["id"])
    _nap(page, 0.3)
    ok = _js(page, "([p]) => window.__jf.confirm(p)", got["pop"]) if got.get("pop") else None
    if ok and not shows(page, mark, hit["text"]):
        if more:
            return True  # taken with the others, by one press at the end
        _press(page, ok)
        _nap(page, 0.4)
    if shows(page, mark, hit["text"]) or shows(page, mark, want):
        return True
    # Shown in short: "+91 IN - India" chosen, "+91" in the box. New there, and nothing but words of the option.
    now, words = norm(_js(page, "([m]) => window.__jf.shown(m)", mark)), norm(hit["text"]).split()
    # The same as before only when no other option could be shown so: it was the answer already.
    alone = not any(set(now.split()) <= set(norm(i["text"]).split()) for i in got["items"] if i["text"] != hit["text"])
    if bool(now) and (now != was or alone) and all(w in words for w in now.split()):
        return True
    if box is not None and now == was:
        deeper = _js(page, "([m]) => window.__jf.fresh(m)", mark)
        if deeper["kind"] == "list" and (texts := [i["text"] for i in deeper["items"]]) != old and not set(texts) <= set(old):
            box["deeper"] = {"under": hit["text"], "got": deeper}  # the option opened a list of its own
    return False


def as_date(want) -> date | None:
    m = re.fullmatch(r"\s*(\d{4})-(\d{1,2})-(\d{1,2})\s*", str(want or ""))
    return date(*map(int, m.groups())) if m else None


def _date_shown(page, mark: str, d: date, picked: bool = False) -> bool:
    """``picked``: chosen on a calendar, so 05/04 is that day whichever way round it is written."""
    said = str(_js(page, "([m]) => window.__jf.shown(m)", mark)).lower()
    nums = [int(n) for n in re.findall(r"\d+", said)]
    named = re.search(r"\b(" + "|".join(m[:3] for m in _MONTHS) + r")", said)
    month_ok = _MONTHS[d.month - 1][:3] == named.group(1) if named else d.month in nums
    if named is None and not picked and d.day != d.month and d.day <= 12:  # 05/04: which is the day? the box's own format says
        order = _order(page, mark)
        if order and len(nums) >= 3:
            return [nums[order.index(k)] for k in "dmy"] in ([d.day, d.month, d.year], [d.day, d.month, d.year % 100])
        return False if order is None else month_ok and d.day in nums
    return month_ok and d.day in nums and (d.year in nums or d.year % 100 in nums)


def _format(page, mark: str) -> str:
    return _at(page, mark).evaluate("e => [e.placeholder, e.getAttribute('aria-label'), e.title, e.getAttribute('aria-placeholder'), e.parentElement && e.parentElement.innerText, e.getAttribute('data-date-format'), window.__jf.around(e.getAttribute('data-jf'))].filter(Boolean).join(' ')")


def _order(page, mark: str) -> str | None:
    m = re.search(r"\b(d{1,2}|m{1,3}|y{2,4})[^a-z0-9]{1,3}(d{1,2}|m{1,3}|y{2,4})[^a-z0-9]{1,3}(d{1,2}|m{1,3}|y{2,4})\b", _format(page, mark), re.I)
    o = "".join(g[0].lower() for g in m.groups()) if m else ""
    return o if sorted(o) == ["d", "m", "y"] else None


def _calendar(page, mark: str, pop: str, d: date) -> bool:
    """To the month by the calendar's own controls (which way each one moves is tried, not known), then
    the day. Many draw themselves anew at every press, so a control is known by its looks, not its mark."""
    want = d.year * 12 + d.month - 1

    def here() -> str:
        nonlocal pop
        if not _js(page, "([p]) => !!window.__jf.get(p)", pop):
            got = _js(page, "([m]) => window.__jf.fresh(m)", mark)
            return got["id"] if got["kind"] == "calendar" else pop
        return pop

    def at():
        m = _js(page, "([p]) => window.__jf.monthOf(p)", here())
        return m[0] * 12 + m[1] - 1 if m else None

    def steps():
        return _js(page, "([p]) => window.__jf.steps(p)", here())

    def press(sig: str, was) -> int | None:
        there = next((s["id"] for s in steps() if s["sig"] == sig), None)
        if there is None:
            return was
        _press(page, there)
        last = was
        for _ in range(14):  # changed, and done changing: one that slides shows both months for a while
            _nap(page, 0.06)
            now = at()
            if now != was and now == last:
                break
            last = now
        return last

    if (rolled := _rolling(page, mark, pop, d)) is not None:
        return rolled
    for n in range(len(_js(page, "([p]) => window.__jf.selects(p)", here()))):
        lists = _js(page, "([p]) => window.__jf.selects(p)", here())
        names = [norm(o) for o in lists[n]["options"]] if n < len(lists) else []
        if str(d.year) in names:
            _at(page, lists[n]["id"]).select_option(index=names.index(str(d.year)), timeout=2000)
        elif len(names) == 12:
            _at(page, lists[n]["id"]).select_option(index=d.month - 1, timeout=2000)
        _nap(page, 0.2)
    moves: dict[str, int] = {}
    tried: set[str] = set()
    now = at()
    while now is not None and now != want and len(tried) < 12:  # pointing at one can reveal others
        sig = next((s["sig"] for s in steps() if s["sig"] not in tried), None)
        if sig is None:
            break
        tried.add(sig)
        after = press(sig, now)
        if after is None:  # another view of it (its years): shut, and opened anew
            _shut(page)
            got = probe(page, mark)
            if got["kind"] != "calendar":
                return False
            pop, after = got["id"], None
            now = at()
            continue
        if after is not None and after != now:
            moves[sig] = after - now
        now = after
    for _ in range(400):
        now = at()
        if now is None or now == want:
            break
        fit = [s for s, by in moves.items() if by * (want - now) > 0 and abs(by) <= abs(want - now)]
        if not fit and any(by * (now - want) == abs(now - want) for by in moves.values()):
            fit = [s for s, by in moves.items() if by * (want - now) > 0]  # past it, then back month by month
        if not fit or press(max(fit, key=lambda s: abs(moves[s])), now) == now:
            break
    if at() != want:
        return False
    _nap(page, 0.3)  # a month that slides in
    cell = _js(page, "([p, n]) => window.__jf.day(p, n)", here(), d.day)
    if cell is None:
        return False
    _press(page, cell)
    _nap(page, 0.3)
    if not _date_shown(page, mark, d, picked=True) and (ok := _js(page, "([p]) => window.__jf.confirm(p)", here())):
        _press(page, ok)
        _nap(page, 0.5)
    return _date_shown(page, mark, d, picked=True)


def _type(page, mark: str, text: str, keys: bool) -> None:
    el = _at(page, mark)
    if keys:
        el.click(timeout=2000)
        _keys(page).press("Control+a")
        _keys(page).press("Delete")
        _keys(page).type(text, delay=20)
    else:
        el.fill(text, timeout=2000)


def _month_shown(page, mark: str, d: date) -> bool:
    said = str(_js(page, "([m]) => window.__jf.shown(m)", mark)).lower()
    nums = [int(n) for n in re.findall(r"\d+", said)]
    return (d.year in nums or d.year % 100 in nums) and (d.month in nums or _MONTHS[d.month - 1][:3] in said)


def _month_view(page, mark: str, got: dict, d: date) -> bool:
    """Twelve months under a year with arrows: to the year, trying which way each arrow goes, then the month."""
    def year():
        return _js(page, "([p]) => window.__jf.year(p)", got["id"])

    for n in range(60):
        now = year()
        if now is None or now == d.year:
            break
        steps = _js(page, "([p]) => window.__jf.steps(p)", got["id"])
        for s in (steps[-1:] + steps[:1] if d.year > now else steps[:1] + steps[-1:]):
            _press(page, s["id"])
            _nap(page, 0.15)
            if (after := year()) is not None and abs(after - d.year) < abs(now - d.year):
                break
        else:
            return False
    again = _js(page, "([m]) => window.__jf.fresh(m)", mark)
    if year() != d.year or again["kind"] != "months":
        return False
    _press(page, again["items"][d.month - 1]["id"])
    _nap(page, 0.3)
    return True


def _drill(page, mark: str, got: dict, d: date) -> bool:
    """Year, then month, then day, each a view of its own."""
    for _ in range(4):
        if got["kind"] == "calendar":
            return _calendar(page, mark, got["id"], d)
        if got["kind"] == "months":
            if not _month_view(page, mark, got, d):
                return False
        elif got["kind"] == "list":
            texts = [norm(i["text"]) for i in got["items"]]
            want = next((w for w in (str(d.year), _MONTHS[d.month - 1], _MONTHS[d.month - 1][:3]) if w in texts), None)
            if want is None:
                return False
            _press(page, got["items"][texts.index(want)]["id"])
        else:
            return False
        _nap(page, 0.3)
        if _date_shown(page, mark, d, picked=True):
            return True
        got = _js(page, "([m]) => window.__jf.fresh(m)", mark)
    return False


def _middle(page, mark: str) -> tuple[float, float]:
    r = _at(page, mark).bounding_box(timeout=1000)
    return r["x"] + r["width"] / 2, r["y"] + r["height"] / 2


def _rolling(page, mark: str, pop: str, d: date) -> bool | None:
    """Months under each other in a frame that scrolls: to the month by how far apart two of them lie.
    None: the calendar is not of that kind."""
    want = d.year * 12 + d.month - 1
    for _ in range(40):
        now = _js(page, "([p]) => window.__jf.rolling(p)", pop)
        if now is None:
            return None
        heads = sorted(now["heads"], key=lambda h: h["ym"])
        here = next((h for h in heads if h["ym"] == want), None)
        if here:
            cell = _js(page, "([h, p, n]) => window.__jf.dayUnder(h, p, n)", here["id"], pop, d.day)
            _nap(page, 0.4)
            if cell and _js(page, "([c]) => !!window.__jf.get(c)", cell) and any(h["id"] == here["id"] and h["ym"] == want for h in (_js(page, "([p]) => window.__jf.rolling(p)", pop) or now)["heads"]):
                _press(page, cell)
                _nap(page, 0.3)
                if not _date_shown(page, mark, d, picked=True) and (ok := _js(page, "([p]) => window.__jf.confirm(p)", pop)):
                    _press(page, ok)
                    _nap(page, 0.4)
                return _date_shown(page, mark, d, picked=True)
            continue
        apart = (heads[-1]["top"] - heads[0]["top"]) / max(1, heads[-1]["ym"] - heads[0]["ym"])
        near = min(heads, key=lambda h: abs(h["ym"] - want))
        _js(page, "([f, by]) => { window.__jf.get(f).scrollTop += by; }", now["frame"], apart * (want - near["ym"]))
        _nap(page, 0.35)
    return False


def _wheels(page, mark: str, d: date) -> bool:
    wheels = _js(page, "() => window.__jf.wheels()")
    if len(wheels) < 2 or "m" not in wheels or "y" not in wheels:
        return False
    for k, rows in wheels.items():
        n = {"d": d.day, "m": d.month}.get(k)
        row = next((r for r in rows if r["text"] == str(d.year)), None) if n is None else rows[n - 1] if n <= len(rows) else None
        if row is None:
            return False
        if not _js(page, "([i]) => window.__jf.scrolls(i)", row["id"]):  # moved by pressing its rows
            ids = [r["id"] for r in rows]
            goal = ids.index(row["id"])
            for _ in range(len(ids)):
                n = _js(page, "([a, i]) => window.__jf.reach(a, i)", ids, goal)
                if n < 0:
                    return False
                _top(page).mouse.click(*_middle(page, ids[n]))
                _nap(page, 0.4)
                if n == goal:
                    break
            continue
        for _ in range(2):  # it may settle a little off
            _js(page, "([i]) => window.__jf.turn(i)", row["id"])
            _nap(page, 0.35)
    pop = _js(page, "([i]) => { let p = window.__jf.get(i); while (p && !window.__jf.confirm(p.getAttribute('data-jf') || (p.setAttribute('data-jf', 'w' + Math.random().toString(36).slice(2)), p.getAttribute('data-jf')))) p = p.parentElement; return p && p !== document.body ? window.__jf.confirm(p.getAttribute('data-jf')) : null; }", wheels["m"][0]["id"])
    if pop:
        _press(page, pop)
        _nap(page, 0.4)
    return _date_shown(page, mark, d, picked=True) if "d" in wheels else _month_shown(page, mark, d)


def _fill_date(page, box: dict, d: date) -> bool:
    mark = box["id"]
    if box.get("type") in ("month", "datetime-local"):
        text = f"{d:%Y-%m}" if box["type"] == "month" else f"{d.isoformat()}T09:00"
        _at(page, mark).fill(text)
        return _at(page, mark).input_value() == text
    if box.get("type") == "date":
        _at(page, mark).fill(d.isoformat())
        return _at(page, mark).input_value() == d.isoformat()
    got = _use(page, box)
    if got["kind"] == "calendar" and _calendar(page, mark, got["id"], d):
        return True
    if got["kind"] == "months" and _month_view(page, mark, got, d) and (_month_shown(page, mark, d) or _drill(page, mark, _js(page, "([m]) => window.__jf.fresh(m)", mark), d)):
        return True
    if got["kind"] == "list" and _drill(page, mark, got, d) or got["kind"] in ("list", "other") and _wheels(page, mark, d):
        return True
    _shut(page, mark)
    order = _order(page, mark)
    sep = (re.search(r"[a-z]([^a-z0-9])[a-z]", _format(page, mark), re.I) or [None, "/"])[1]
    if order is None:
        return False  # typed in an order that is not said, 05/04 could be another day
    parts = {"d": f"{d.day:02}", "m": f"{d.month:02}", "y": str(d.year)}
    for text in (sep.join(parts[k] for k in order), "".join(parts[k] for k in order)):
        try:
            _type(page, mark, text, True)
            _keys(page).press("Tab")
            _nap(page, 0.3)
            if _date_shown(page, mark, d):
                return True
        except Exception:  # noqa: BLE001 - it takes no typing
            break
    return False


_PLACE_ASK = re.compile(r"\b(city|town|location|where (are|do) you (live|based|located))\b", re.I)


def fill(page, box: dict, want) -> bool:
    """``want`` (one answer, or a list of them) into this box; True only when the box then shows it.
    A try that fails leaves no other answer behind in a box that can be emptied."""
    if box["kind"] == "box" and isinstance(want, str) and norm(want) and norm(want) == norm(_js(page, "([m]) => window.__jf.shown(m)", box["id"])):
        return True  # holds it already
    typed = box["kind"] == "box" and _at(page, box["id"]).evaluate("e => 'value' in e && e.tagName !== 'BUTTON'")
    was = _at(page, box["id"]).input_value() if typed else None
    if _fill(page, box, want):
        return True
    if typed:
        try:
            _shut(page)
            if _at(page, box["id"]).input_value() != was:
                _type(page, box["id"], was or "", False)
                _keys(page).press("Tab")
                log.info("filler_put_back", question=box["question"][:80])
        except Exception:  # noqa: BLE001 - it takes no typing: the job is held by its failed box
            pass
    return False


def _fill(page, box: dict, want) -> bool:
    mark, answers = box["id"], [str(w) for w in (want if isinstance(want, list) else [want])]
    if box["kind"] == "choice":
        return _fill_choice(page, box, answers)
    if box["kind"] == "dateparts":
        return bool(d := as_date(answers[0])) and _fill_parts(page, box["parts"], d)
    if box["kind"] == "buttons":
        return _fill_buttons(page, box, answers)
    if box["kind"] == "order":
        return _fill_order(page, answers)
    if box["kind"] == "select":
        idx = [box["options"].index(h["text"]) for w in answers if (h := _choose([{"text": o} for o in box["options"]], w))]
        if len(idx) != len(answers):
            return False
        real = _at(page, mark).evaluate("e => [...e.options].map((o, i) => [i, (o.innerText ?? o.textContent).replace(/\\s+/g, ' ').trim(), o.disabled])")
        _at(page, mark).select_option(index=[next(i for i, said, off in real if not off and said == box["options"][n]) for n in idx])
        return all(shows(page, mark, box["options"][i]) for i in idx)
    if box["kind"] == "file":
        return False
    if box.get("type") in ("slider", "stepper"):
        return _step_to(page, box, answers[0])
    if (len(answers) > 1 or _TAGS.search(box.get("placeholder") or "")) and box.get("plain"):
        return _fill_tags(page, box, answers)
    d = as_date(answers[0]) if len(answers) == 1 else None
    if d:
        return _fill_date(page, box, d)
    got: dict = {}
    kept: dict[str, str] = {}  # an answer the box shows in its own short way: what it showed when it was picked

    def said() -> str:
        return norm(_js(page, "([m]) => window.__jf.shown(m)", mark))

    for n, w in enumerate(answers):
        # A list for several answers often stays open after one is taken: gone on with as it is.
        still = _js(page, "([m]) => window.__jf.fresh(m)", mark) if n else {}
        if still.get("kind") != "list" and box.get("plain"):  # used a moment ago: nothing opened
            still = {"kind": "none"}
        else:
            still = still if still.get("kind") == "list" else _use(page, box)
        got = still
        if got["kind"] == "list" or not (box.get("plain") or _typable(page, mark)):
            ok = _pick(page, mark, got, w, box, more=n < len(answers) - 1)
            if not ok:
                if not box.get("deeper"):
                    _shut(page, mark)
                return False
            kept[w] = said()
            continue
        if n or len(answers) > 1:
            ok = _pick(page, mark, got, w)
        else:
            ok = False
            # Suggestions can come from the site's server, seconds later: words typed where one had to be
            # picked look right and leave Next greyed out (Nagarro's City, 2026-12-27).
            offers = box.get("type") not in _PLAIN and (_js(page, "([m]) => window.__jf.suggests(m)", mark)
                                                         or bool(_PLACE_ASK.search(box["question"])))
            for keys in ((True, False) if offers else (False, True)):
                _js(page, "() => window.__jf.remember()")
                try:
                    _type(page, mark, w, keys)
                except Exception:  # noqa: BLE001 - it does not take text this way
                    continue
                got = _appeared(page, mark, 5, 5, w[:12]) if offers and keys else _appeared(page, mark, 0.7)
                if got["kind"] == "list":  # suggestions: one of them is the answer, not the typed words
                    ok = _pick(page, mark, got, w)
                    kept[w] = said() if ok else ""
                else:
                    _keys(page).press("Tab")
                    _nap(page, 0.15)
                    ok = shows(page, mark, w)
                if ok:
                    break
        if not ok:
            return False
    _shut(page, mark)
    return all(shows(page, mark, w) or (len(answers) == 1 and kept.get(w) and kept[w] == said()) for w in answers)


_TAGS = re.compile(r"\b(press|hit|and|then|use) (enter|return|comma)\b|\bcomma[- ]separated\b|\badd (a )?(tag|skill)", re.I)


def _fill_tags(page, box: dict, answers: list[str]) -> bool:
    """Words added one by one, each ended with Enter; where Enter adds nothing, all of them with commas.
    The form is held meanwhile: Enter in a text box can send it."""
    mark = box["id"]
    page.evaluate("() => { window.__jfHold = true; if (!window.__jfHeld) { window.__jfHeld = true; window.addEventListener('submit', (e) => { if (window.__jfHold) { e.preventDefault(); e.stopImmediatePropagation(); } }, true); } }")
    try:
        _js(page, "() => window.__jf.remember()")
        for n, w in enumerate(answers):
            _type(page, mark, w, True)
            got = _appeared(page, mark, 0.8)
            if got["kind"] == "list" and (hit := _choose(got["items"], w)):
                _press(page, hit["id"])
            else:
                _keys(page).press("Enter")
            _nap(page, 0.25)
            if not _js(page, "([m, w]) => window.__jf.near(m, w)", mark, w):
                if n:
                    return False
                break
        else:
            return True
    finally:
        page.evaluate("() => { window.__jfHold = false; }")
    _type(page, mark, ", ".join(answers), False)
    return shows(page, mark, ", ".join(answers))


def _step_to(page, box: dict, want: str) -> bool:
    """A slider or a number that only goes up and down: moved one step at a time, each one looked at."""
    m = re.search(r"-?\d+", want)
    if not m:
        return False
    mark, goal = box["id"], int(m[0])
    now = _number(page, mark)
    ways = [lambda: _keys(page).press("ArrowRight"), lambda: _keys(page).press("ArrowLeft"), lambda: _keys(page).press("ArrowUp"), lambda: _keys(page).press("ArrowDown")]
    ways += [lambda b=b: _press(page, b) for b in _js(page, "([m]) => window.__jf.stepButtons(m)", mark)]
    _at(page, mark).evaluate("e => e.focus()")
    for way in ways:
        for _ in range(300):
            if now is None or now == goal:
                break
            way()
            _nap(page, 0.05)
            after = _number(page, mark)
            if after is None or abs(after - goal) >= abs(now - goal):
                now = after
                break
            now = after
    return now == goal


def _fill_choice(page, box: dict, answers: list[str]) -> bool:
    items = [{"id": m, "text": t} for m, t in zip(box["els"], box["options"], strict=True)]
    hits = [_choose(items, w) for w in answers]
    if len(items) == 1 and hits == [None] and norm(answers[0]) in ("yes", "true"):
        hits = items
    if None in hits:
        return False
    on = "e => e.checked === true || e.getAttribute('aria-checked') === 'true'"
    wanted = {h["id"] for h in hits}
    for item in items:
        el = _at(page, item["id"])
        if el.evaluate(on) == (item["id"] in wanted) or (item["id"] not in wanted and not box.get("many")):
            continue
        for way in (lambda e=el: e.click(timeout=1200), lambda e=el: e.evaluate("e => ((e.labels && e.labels[0]) || e).click()"), lambda e=el: e.press("Space")):
            try:
                way()
            except Exception:  # noqa: BLE001 - drawn by its label: the next way
                pass
            _nap(page, 0.15)
            if el.evaluate(on) == (item["id"] in wanted):
                break
    return all(_at(page, i["id"]).evaluate(on) == (i["id"] in wanted) for i in items)


def _fill_buttons(page, box: dict, answers: list[str]) -> bool:
    """Buttons used as a choice. What one looks like once chosen is not known: pressed, it has to come
    to look unlike it did and unlike the ones that were not chosen, and stay so."""
    items = [{"id": m, "text": t} for m, t in zip(box["els"], box["options"], strict=True)]
    hits = [_choose(items, w) for w in answers]
    if None in hits:
        return False

    def look(m: str) -> str:
        return _js(page, "([m]) => window.__jf.look(m)", m)

    held = {norm(x) for x in box.get("checked") or []}
    if held and held == {norm(h["text"]) for h in hits}:
        return True
    away = (2, 2)
    _top(page).mouse.move(*away)
    for h in hits:
        before = look(h["id"])
        _press(page, h["id"])
        _top(page).mouse.move(*away)  # a button merely pointed at looks different too
        page.evaluate("() => document.activeElement && document.activeElement.blur && document.activeElement.blur()")
        _nap(page, 0.4)
        if look(h["id"]) == before:
            return False
    chosen = {h["id"] for h in hits}
    return not {look(m) for m in chosen} & {look(i["id"]) for i in items if i["id"] not in chosen}


def _fill_order(page, answers: list[str]) -> bool:
    """Rows dragged into the order of ``answers``, looked at after each move."""
    mouse = _top(page).mouse
    for n, want in enumerate(answers):
        for _ in range(3):
            now = _js(page, "() => window.__jf.order()")
            at = next((i for i, o in enumerate(now["options"]) if norm(o) == norm(want)), None) if now else None
            if at is None:
                return False
            if at == n:
                break
            x, y = _middle(page, now["els"][at])
            over = _at(page, now["els"][n]).bounding_box(timeout=1000)
            mouse.move(x, y)
            mouse.down()
            mouse.move(x, y - 6, steps=3)
            mouse.move(x, over["y"] + over["height"] * 0.25, steps=12)
            _nap(page, 0.1)
            mouse.up()
            _nap(page, 0.35)
    now = _js(page, "() => window.__jf.order()")
    return bool(now) and [norm(o) for o in now["options"]][: len(answers)] == [norm(a) for a in answers]


def _fill_parts(page, parts: dict, d: date) -> bool:
    """Day, month and year in boxes of their own, each as its list or its width writes it."""
    ways = {"d": [str(d.day), f"{d.day:02}"], "y": [str(d.year), f"{d.year % 100:02}"],
            "m": [_MONTHS[d.month - 1], _MONTHS[d.month - 1][:3], f"{d.month:02}", str(d.month)]}
    for k, box in parts.items():
        if box["kind"] == "select":
            tries = [w for w in ways[k] if any(norm(o) == norm(w) for o in box["options"])]
            if not any(_fill(page, box, w) for w in tries):
                return False
            continue
        number = {"d": d.day, "m": d.month, "y": d.year}[k]
        for text in (f"{number:02}", str(number)):
            _at(page, box["id"]).click(timeout=2000)
            _keys(page).press("Control+a")
            _keys(page).type(text, delay=30)
            _nap(page, 0.15)
            if _number(page, box["id"]) == number:
                break
        else:
            return False
    _shut(page)
    return all(box["kind"] == "select" or _number(page, box["id"]) == {"d": d.day, "m": d.month, "y": d.year}[k] for k, box in parts.items())


def _number(page, mark: str) -> int | None:
    said = _at(page, mark).evaluate("e => String('value' in e ? e.value : e.getAttribute('aria-valuenow') || e.innerText)")
    return int(said) if re.fullmatch(r"\d+", said.strip()) else None


#: What a kind of box is called when its question is asked (the matcher's own names).
_ASKED = {"list": "combobox", "calendar": "date", "dateparts": "date", "select": "select", "buttons": "radio"}
_PLAIN = ("email", "tel", "number", "url", "password", "textarea")


def _known_as(page, box: dict) -> tuple[str, list[str]]:
    """The type of answer this box takes, and its options: found by using it."""
    if box["kind"] == "choice":
        if len(box["els"]) == 1:
            return "checkbox", []
        return ("checkbox_group" if box.get("many") else "radio"), box["options"]
    if box["kind"] == "order":
        return "order", box["options"]
    if box["kind"] in ("dateparts", "buttons", "select"):
        return ("multiselect" if box.get("many") and box["kind"] != "dateparts" else _ASKED[box["kind"]]), [o for o in box["options"] if norm(o)]
    if box.get("type") in ("date", "month", "datetime-local"):
        return "date", []
    if box.get("type") in ("slider", "stepper"):
        return "number", []
    if box.get("type") in _PLAIN:
        box["plain"] = True
        return box["type"], []
    got = probe(page, box["id"])
    turned = got["kind"] in ("list", "other") and "y" in _js(page, "() => window.__jf.wheels()")
    _shut(page, box["id"])
    # Some stay open whatever is pressed: gone on with as it is, since a second look finds nothing new.
    box["open"] = _js(page, "([m]) => window.__jf.fresh(m)", box["id"])["kind"] != "none"
    if got["kind"] == "months" or turned or got["kind"] == "list" and _DATE_ASK.search(box["question"]) and not _YEAR_ASK.search(box["question"]) \
            and all(re.fullmatch(r"(19|20)\d\d", i["text"]) for i in got["items"]):
        return "date", []
    if got["kind"] == "list":
        return ("multiselect" if box.get("many") else "combobox"), [i["text"] for i in got["items"]]
    if got["kind"] in ("none", "other") and _order(page, box["id"]):
        return "date", []  # typed only, in the order it says
    box["plain"] = got["kind"] == "none"
    return _ASKED.get(got["kind"], "text"), []


_DATE_ASK = re.compile(r"\b(date|when|day|dob|birth|start|available|from|until)\b", re.I)
_YEAR_ASK = re.compile(r"\byear\b", re.I)


def _still(page, box: dict) -> dict:
    """The same box: drawn anew meanwhile (a site that reads the resume and redraws), by its question."""
    if _js(page, "([m]) => !!window.__jf.get(m)", box["id"]):
        return box
    again = [b for b in read(page) if (b["question"], b["kind"]) == (box["question"], box["kind"])]
    return {**again[0], **{k: box[k] for k in ("plain",) if k in box}} if again else box


def _of_what(question: str, options: list[str]) -> str:
    """A list of dialling codes or currencies often stands under the question of the box beside it."""
    real = [o for o in options if norm(o)]
    if len(real) >= 3 and sum(bool(re.search(r"\+\s?\d{1,4}\b", o)) for o in real) > len(real) * 0.7:
        return "Phone country code"
    if len(real) >= 3 and sum(bool(re.search(r"(^|\()[A-Z]{3}(\)|$|\b)", o)) for o in real) > len(real) * 0.7:
        return "Currency"
    return question


def _open_entry(page, name: str, outside: set[str], answer) -> bool:
    """An empty job or degree opened by the page's own button, unless this one already stands there."""
    study = name.startswith("Education")
    add = _js(page, "([k]) => window.__jf.adder(k)", "Education" if study else "Work")
    if add is None:
        return False
    whose = answer("School" if study else "Company", "text", [], {"required": False, "section": name, "kind": "box", "id": ""})
    said = norm(page.evaluate("() => document.body.innerText + ' ' + [...document.querySelectorAll('input')].map((e) => e.value).join(' ')"))
    if not whose or norm(whose) in said:
        return False
    _press(page, add)
    for _ in range(24):
        _nap(page, 0.25)
        if any(b["id"] not in outside for b in read(page)):
            _nap(page, 0.4)
            return True
    return False


def _keep_entry(page, name: str, outside: set[str], out: list[dict]) -> None:
    """The small form saved by its own button; one that stays open was not taken."""
    ids = [b["id"] for b in read(page) if b["id"] not in outside]
    keep = _js(page, "([l]) => window.__jf.keeper(l)", ids) if ids else None
    if keep is None:
        return  # part of the page itself: sent with it
    _press(page, keep)
    for _ in range(24):
        _nap(page, 0.25)
        if not _js(page, "([l]) => l.some((m) => { const e = window.__jf.get(m); return e && e.checkVisibility(); })", ids):
            return
    cancel = _js(page, "([l]) => window.__jf.keeper(l, true)", ids)
    if cancel:  # an entry left half open would hold the whole form
        _press(page, cancel)
        _nap(page, 0.6)
    outside |= set(ids)
    out.append({"question": f"{name}: the site did not take the entry", "section": name, "kind": "entry", "required": True, "held": "", "type": "entry",
                "options": [], "answer": name, "filled": False})


_EMPLOYER = re.compile(r"^(name of (the )?)?(previous |last )?(company|employer|organi[sz]ation)( name)?$")
_SCHOOL = re.compile(r"^(name of (the )?)?(school|university|college|institut(e|ion))\b.{0,40}$")
_OF_ENTRY = re.compile(r"\b(title|designation|position|role|company|employer|organi[sz]ation|location|city|description|responsibilities|from|to|start|end|joining|relieving|leaving|"
                       r"currently|current|month|year|dates?|degree|course|qualification|major|branch|field|speciali[sz]ation|study|gpa|cgpa|grade|percentage|school|university|college|institut\w+)\b")
_ENTRY_DATE = re.compile(r"\b(from|to|start|end|joining|relieving|leaving|year|dates?)\b")


def _number_entries(boxes: list[dict], answer, names: dict[str, list[str]]) -> None:
    """Jobs and degrees that already stand on the page, side by side (a site that read the resume draws
    them): each box is told whose it is ("Work Experience 2"), by the employer it holds, else in order."""
    for kind, ask, lead in (("Work Experience", "Company", _EMPLOYER), ("Education", "School", _SCHOOL)):
        blocks = []
        for i in [i for i, b in enumerate(boxes) if b["kind"] in ("box", "select") and lead.match(norm(b["question"]))]:
            used, block = {norm(boxes[i]["question"])}, [i]
            for way in (-1, 1):
                j = i + way
                while 0 <= j < len(boxes):
                    q = norm(boxes[j]["question"])
                    if (q and (q in used or len(q.split()) > 6 or not _OF_ENTRY.search(q))) or any(j in b for b in blocks) or lead.match(q):
                        break
                    used.add(q) if q else None
                    block.append(j)
                    j += way
            if any(_ENTRY_DATE.search(norm(boxes[j]["question"])) for j in block) and not re.search(r"\d$", str(boxes[i].get("section") or "")):
                blocks.append(block)
        if not blocks:
            continue
        if kind not in names:
            names[kind] = [norm(answer(ask, "text", [], {"required": False, "section": f"{kind} {n}", "kind": "box", "id": ""}) or "") for n in range(1, 6)]
        whose: dict[int, int] = {}
        for k, block in enumerate(blocks):
            held = norm(boxes[block[0]].get("value"))
            hit = next((n for n, name in enumerate(names[kind]) if name and held and (name in held or held in name) and n not in whose.values()), None)
            if hit is not None:
                whose[k] = hit
        for k, block in enumerate(blocks):
            n = whose.setdefault(k, next(n for n in range(99) if n not in whose.values()))
            for j in block:
                boxes[j]["section"] = f"{kind} {n + 1}"


def fill_page(page, answer, upload=None, most: int = 90, home: tuple[str, ...] = (), entries: tuple[str, ...] = ()) -> list[dict]:
    """Every box on this page, one at a time in order; read again after each, since an answer can
    reveal another. ``answer(question, type, options, box)`` says what goes in: a value, or None to
    leave it. ``upload(box)`` puts the resume in. ``entries``: the jobs and degrees to add where the page
    has a button for it ("Work Experience 1", "Education 1"). Returns what became of each box."""
    _home[:] = [norm(h) for h in home if norm(h)]
    done: set[tuple] = set()
    waited = 0
    names: dict[str, list[str]] = {}  # the employers and schools of the applicant
    dropped: set[str] = set()  # the boxes of an entry the site did not take
    todo = list(entries)
    entry, outside = "", set()  # the job or degree being added, and the boxes that are not its
    filled: dict[str, str] = {}  # its mark: its question then
    out: list[dict] = []
    for _ in range(most):
        seen: dict[tuple, int] = {}
        box = None
        now = read(page)
        if not entry:
            _number_entries(now, answer, names)
        for b in now:
            if entry and b["id"] not in outside:
                b["section"] = entry
            base = (norm(b["question"])[:200], norm(b.get("section"))[:80], b["kind"])
            seen[base] = seen.get(base, 0) + 1
            if b["id"] in filled and norm(filled[b["id"]]) in norm(b["question"]):
                continue
            if b["id"] in dropped:
                continue
            if (*base, seen[base]) not in done:
                box = b
                done.add((*base, seen[base]))
                break
        if box is None and entry:
            was = set(outside)
            _keep_entry(page, entry, outside, out)
            dropped |= outside - was
            entry = ""
            continue
        if box is None and todo:
            name = todo.pop(0)
            outside = {b["id"] for b in read(page)}
            entry = name if _open_entry(page, name, outside, answer) else ""
            continue
        if box is None:
            # A list that waits for another answer, a tick that opens once the terms are read to the end.
            if waited >= 3:
                break
            waited += 1
            before = len(read(page))
            _js(page, "() => window.__jf.readThrough()")
            for _ in range(16 if _js(page, "() => window.__jf.waits()") else 3):
                _nap(page, 0.25)
                if len(read(page)) != before:
                    break
            else:
                break
            continue
        held = "; ".join(box["checked"]) if box["kind"] in ("choice", "buttons") else box.get("value") or ""
        row = {"question": box["question"], "section": box.get("section") or "", "kind": box["kind"], "required": box["required"], "held": held,
               "type": "", "options": [], "answer": None, "filled": False}
        out.append(row)
        try:
            if box["kind"] != "file":
                box = _still(page, box)
            if box["kind"] == "file":
                if _HOLDS_FILE.search(box["question"]) and any(r["type"] == "file" and r["filled"] for r in out):
                    row["type"], row["held"] = "file", "a file"
                    continue
                row["type"], row["filled"] = "file", bool(upload and upload(box))
                continue
            row["type"], row["options"] = _known_as(page, box)
            row["answer"] = answer(_of_what(box["question"], row["options"]), row["type"], row["options"], box)
            if row["answer"] in (None, "", []):
                continue
            if row["type"] == "checkbox":
                row["filled"] = norm(row["answer"]) in ("no", "false") or _fill_choice(page, box, ["yes"])
            else:
                box = _still(page, box)
                row["filled"] = fill(page, box, row["answer"])
                for _ in range(3):  # the option opened a list of its own: asked again, for that one
                    if row["filled"] or not (deep := box.pop("deeper", None)):
                        break
                    texts = [i["text"] for i in deep["got"]["items"]]
                    then = answer(f"{box['question']} ({deep['under']})", "combobox", texts, box)
                    if then in (None, "", []):
                        _shut(page, box["id"])
                        break
                    row["answer"], row["options"] = then, texts
                    row["filled"] = _pick(page, box["id"], deep["got"], str(then), box)
        except Exception as exc:  # noqa: BLE001 - one box never ends the page
            row["error"] = str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__
        if row["filled"] and norm(box["question"]) and box["kind"] == "box":
            filled[box["id"]] = box["question"]
        log.info("filler_box", question=box["question"][:90], kind=row["type"] or box["kind"], filled=row["filled"], error=row.get("error"))
    return out


def upload(page, box: dict, file) -> bool:
    """``file`` (a path, or name / mimeType / buffer) into this place for files: its file box; else the
    window that opens when it is pressed; else dropped on it."""
    import base64
    from pathlib import Path

    mark = box["id"]
    if box.get("by") != "place":
        _at(page, mark).set_input_files(file)
        return True
    _js(page, "() => window.__jf.remember()")
    try:
        with _top(page).expect_file_chooser(timeout=2500) as asked:
            _press(page, mark)
        asked.value.set_files(file)
        return True
    except Exception:  # noqa: BLE001 - pressing it opens nothing
        pass
    if not isinstance(file, dict):
        file = {"name": Path(file).name, "mimeType": "application/pdf", "buffer": Path(file).read_bytes()}
    _at(page, mark).evaluate("""(e, f) => { const raw = atob(f.data), bytes = Uint8Array.from(raw, (c) => c.charCodeAt(0)), d = new DataTransfer();
        d.items.add(new File([bytes], f.name, {type: f.type})); for (const k of ['dragenter', 'dragover', 'drop']) e.dispatchEvent(new DragEvent(k, {bubbles: true, cancelable: true, dataTransfer: d})); }""",
                             {"data": base64.b64encode(file["buffer"]).decode(), "name": file["name"], "type": file["mimeType"]})
    _nap(page, 0.5)
    stem = file["name"].rsplit(".", 1)[0].lower()[:12]
    return stem in str(page.evaluate("() => document.body.innerText")).lower()  # said back by the page: a drop has no other sign


def form_in(page):
    """The page itself, or the frame in it that holds the form."""
    best, most = page, -1
    for f in _top(page).frames:
        try:
            n = len(read(f))
        except Exception:  # noqa: BLE001 - a frame that is gone or not a page
            continue
        if n > most:
            best, most = f, n
    return best
