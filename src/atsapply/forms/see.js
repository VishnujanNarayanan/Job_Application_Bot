// The eyes of the form filler (#444): the only place that decides what a box is, what it asks and what it holds.
// It looks and never changes the page. No company, site or library name belongs in here.
(() => {
if (window.__see) return;
const S = window.__see = {}, ids = new Map(), mine = new WeakMap(); let last = 0;
const id = e => { if (!e) return null; if (!mine.has(e)) { mine.set(e, ++last); ids.set(last, e); } return mine.get(e); };
S.el = i => { const e = ids.get(i); return e && e.isConnected ? e : null; };
const deep = (root = document, out = []) => { for (const e of root.querySelectorAll('*')) { out.push(e); if (e.shadowRoot) deep(e.shadowRoot, out); } return out; };
const up = e => e.assignedSlot || e.parentElement || (e.getRootNode && e.getRootNode().host) || null;
const holds = (a, b) => { for (let x = b; x; x = up(x)) if (x === a) return true; return false; };
const near = (e, css) => { for (let x = e; x; x = up(x)) if (x.matches && x.matches(css)) return x; return null; };
const flat = s => String(s || '').replace(/[\u200b\u200c\u200d\u00ad\ufeff]/g, '').replace(/\s+/g, ' ').trim();
const box = e => e.getBoundingClientRect();
const folded = e => { for (let p = up(e), k = 0; p && k < 7 && p !== document.body; p = up(p), k++) if ((p.offsetHeight === 0 || p.offsetWidth === 0) && p.offsetParent !== undefined && getComputedStyle(p).display !== 'contents' && /hidden|clip|auto|scroll/.test(getComputedStyle(p).overflow)) return true; return false; };  // inside a part folded up to nothing
const drawn = e => { if (!e.checkVisibility || !e.checkVisibility({checkOpacity: true, checkVisibilityCSS: true, opacityProperty: true, visibilityProperty: true})) return false; const r = box(e); if (r.width <= 1 || r.height <= 1 || folded(e)) return false; let x = r.right + scrollX, y = r.bottom + scrollY;
  if (x <= 0 || y <= 0) for (let p = up(e); p && p !== document.body && p !== document.documentElement; p = up(p)) { x += Math.max(0, p.scrollLeft); y += Math.max(0, p.scrollTop); }  // scrolled away within a part of the page is still there
  return x > 0 && y > 0; };
const away = e => !!near(e, '[aria-hidden=true],[inert]');
const at = (e, k) => e.getAttribute(k) || '';
const role = e => at(e, 'role').split(' ')[0];
const TYPED = 'input' + ['checkbox', 'radio', 'hidden', 'file', 'submit', 'button', 'image', 'reset', 'range', 'color'].map(t => `:not([type=${t}])`).join('');  // an unknown type is typed into like text
const TYPABLE = TYPED + ',textarea,[contenteditable=""],[contenteditable=true],[contenteditable=plaintext-only]';
const TICK = 'input[type=checkbox],input[type=radio],[role=checkbox],[role=radio],[role=switch]';
const ROLES = '[role=combobox],[role=textbox],[role=searchbox],[role=spinbutton],[role=listbox]';
const EMPTY = /^\W*no (answer|selection)\W*$|^\W*[-–—]\s*none\s*[-–—]\W*$|^\W*(please )?make a (selection|choice)\W*$|^\W*(please )?(select|choose|pick|search|none selected|nothing selected|not selected|start typing|type( here)?|enter|add)\b.{0,40}?(\.{2,}|…|an? (option|answer|value|date)|one|here|country|date|item)?\W*$|^\W*$/i;
const PLAIN = /^\W*(please )?(select|choose|pick|search|type|enter|open|toggle|clear|show|option|value|answer|text|combobox|dropdown|list ?box|input|field)( (an?|the|your|one|here|to search|option|options|answer|value|menu|list|item|flyout))*\W*$/i;
const NOTE = /^\W*(no (results|options|matches|matching|data|records|items|suggestions|entries)|nothing found|not found|start typing|type (to|at|in|a)|keep typing|(please )?enter .{0,20}(character|letter)|loading|searching|please wait)/i, BUSY = /^\W*(loading|searching|please wait|fetching)/i;
const LEAVE = /validation purposes|should be left (unchanged|blank|empty)|leave (this|it)?.{0,20}(blank|empty)|do not (fill|enter)( (this|it|in|out|here|anything|any ?thing|a value|the field|text)\b|\W*$)|honey ?pot|if you are (a )?human/i;
const ACT = /^\W*(submit|send|apply|next|back|previous|continue|proceed|save|cancel|close|done|ok|add|remove|delete|edit|upload|attach|browse|drop|sign|log|create|clear|reset|learn|read|show|view|share|search|menu|help|(select|choose) (a |your |the )?(files?|documents?|photos?|images?)|accept all|reject all|deny|print|replace|paste|write|enter manually|dropbox|google drive|from )\b/i;

// ---- the text of a thing, without what stands in its boxes --------------------------------------------------------
const SKIP = /^(script|style|noscript|template|svg|option|textarea|input|select)$/;
function words(e, not, out = []) {
  if (e.nodeType === 3) { if (e.data.trim()) out.push(e.data); return out; }
  if (e.nodeType !== 1 || SKIP.test(e.localName) || (not && not(e))) return out;
  if (e.checkVisibility && !e.checkVisibility({visibilityProperty: true}) && getComputedStyle(e).display !== 'contents') return out;
  const block = !/^(span|b|i|em|strong|a|u|small|sup|abbr|font|label)$/.test(e.localName); if (block) out.push(' ');
  for (const k of (e.shadowRoot || e).childNodes) words(k, not, out);
  if (e.localName === 'slot') for (const k of e.assignedNodes()) words(k, not, out);
  if (block) out.push(' '); return out;
}
const text = (e, not) => flat(words(e, not).join(''));
const find = (e, ref) => flat(ref).split(' ').map(i => { for (let r = e.getRootNode(); r; r = r.host && r.host.getRootNode()) { const x = i && r.getElementById && r.getElementById(i); if (x) return x; } return null; }).filter(Boolean);

// ---- which things on the page are boxes ----------------------------------------------------------------------------
let A = [], C = [], owner = new Map();
const only = (p, set) => C.every(c => set.has(c.el) || !holds(p, c.el));
function face(e) { // what a person sees and presses
  if (e.localName === 'select' && !drawn(e)) { // unseen, yet it may lie over its picture and take the press
    const q = box(e); if (q.width < 20 || q.height < 8 || !e.checkVisibility()) return null; e.scrollIntoView({block: 'nearest', behavior: 'instant'}); const w = box(e); return e.getRootNode().elementFromPoint(w.x + w.width / 2, w.y + w.height / 2) === e ? e : null; }
  const r = box(e), tick = e.matches(TICK + ',[role=spinbutton]:not(input)');
  if (drawn(e) && (tick || r.width > 30)) return e;
  if (e.matches(TICK)) { for (const l of [...(e.labels || []), near(e, 'label')]) if (l && drawn(l)) return l;
    const p = up(e); if (p && p.querySelectorAll(TICK).length === 1 && drawn(p)) { // no label: the little square drawn for it, else the words that name it
      const sq = [...p.querySelectorAll('*')].find(x => { if (x === e || !drawn(x) || flat(x.innerText || '')) return false; const q = box(x); return q.width >= 10 && q.width <= 44 && q.height >= 10 && q.height <= 44 && Math.abs(q.width - q.height) < 6; }); if (sq) return sq;
      const w = find(e, at(e, 'aria-labelledby')).find(x => holds(p, x) && drawn(x)); if (w) return w; } }
  const shut = tick && up(e) && !up(e).checkVisibility();  // the part it is in is itself not shown: a menu for small screens
  for (let x = up(e), k = 0; x && k < 6 && x !== document.body; x = up(x), k++) {
    if (shut && drawn(x) && x.querySelectorAll('a[href]').length > 2) return null;
    if (A.some(o => o !== e && o.checkVisibility() && !holds(e, o) && !holds(o, e) && holds(x, o) && !(tick && o.matches('[aria-hidden=true]')))) return null;
    const q = box(x); if (drawn(x) && (tick || e.matches('input[role=spinbutton]') ? q.width > 8 : q.width > 40) && q.height > 8) return tick && x.querySelector('nav,[role=navigation]') ? null : x;  // the switch of a menu asks nothing
  }
  return null;
}
const pointer = e => getComputedStyle(e).cursor === 'pointer';
const inPop = e => S.open.some(p => p.isConnected && holds(p, e));
S.open = []; const lists = new WeakSet();
const OKS = /^\W*(accept|allow|agree|reject|decline|deny|refuse|save|confirm|necessary|essential|only|manage|got it|ok\b|i (accept|agree))/i;
let baked = new WeakMap();
function cookie(e) { // part of a cookie notice: named so, or ticks beside words on cookies with buttons to accept or reject
  if (baked.has(e)) return baked.get(e); let r = false;
  for (let x = e; x && !r && !/^(html|body)$/.test(x.localName); x = up(x)) if (/cookie/i.test(at(x, 'id') + ' ' + at(x, 'class') + ' ' + at(x, 'aria-label')) && !x.querySelector('input[type=email],input[type=file],input[type=tel]')) r = true;
  if (!r && e.matches(TICK + ',button,[role=button],[role=combobox]')) for (let x = up(e), k = 0; x && k < 12 && !/^(html|body)$/.test(x.localName); x = up(x), k++) {
    if (x.querySelector('input[type=email],input[type=file],input[type=tel],input[type=text],textarea,select')) break;
    if (/\bcookies?\b/i.test(x.textContent) && [...x.querySelectorAll('button,[role=button],a')].some(b => OKS.test(flat(b.innerText || at(b, 'aria-label'))))) { r = true; break; } }
  baked.set(e, r); return r; }
const NEWS = /\b(job|e-?mail) alerts?\b|\bnewsletter\b|\bsubscribe\b|\btalent (community|network|pool)\b|\bstay (connected|in touch|updated|informed)\b|\b(get|be) notified\b|\bcontact (us|sales)\b/i, HEADS = 'h1,h2,h3,h4,h5,h6,legend,[role=heading]';
const CHAT = /\bchat ?bot\b|\b(open|start|launch|live) (a |the |our )?chat\b|\bchat (with us|now)\b/i;
function news(e) { // a form of its own that only signs up for news, as its title or its button says: not the application
  const f = near(e, 'form'); if (!f || f.querySelector('input[type=file],input[type=password]')) return false;
  let h = null; for (let x = f, k = 0; x && k < 4 && !h; x = up(x), k++) { if (x !== f && x.querySelectorAll('form').length > 1) { let b = x.firstElementChild, last = null; for (; b && !holds(b, f); b = b.nextElementSibling) last = b.matches('form') || b.querySelector('form') ? null : b.matches(HEADS) ? b : b.querySelector(HEADS) || last; h = last; break; }
    h = [...x.querySelectorAll(HEADS)].find(y => x === f || order(y, f) < 0) || null; }
  const go = [...f.querySelectorAll('button,input[type=submit]')].filter(drawn).map(b => flat(b.innerText || b.value));
  return !!h && NEWS.test(flat(h.textContent)) || go.length === 1 && NEWS.test(go[0]); }
function gather() {
  const every = deep(); C = []; baked = new WeakMap();
  const usable = e => !(e.matches(':disabled') || at(e, 'aria-disabled') === 'true') && !away(e) && !inPop(e) && !cookie(e) && !near(e, '[role=menu],[role=menubar],[role=tablist],nav,[role=navigation],[role=option]');
  A = every.filter(e => e.matches(TYPABLE + ',' + TICK + ',' + ROLES + ',select,input[type=file]'));
  for (const e of A) {
    if (e.matches('input[type=file]')) { let shut = false; for (let x = up(e), k = 0; x && k < 6 && !shut; x = up(x), k++) shut = getComputedStyle(x).display === 'none' && !![...x.querySelectorAll('button,input[type=submit]')].some(o => !drawn(o)); if (shut) continue;  // a part of the page that is still folded away, with its own button
      let later = false; for (let x = up(e), k = 0; x && k < 9 && !later; x = up(x), k++) later = at(x, 'aria-hidden') === 'true' && getComputedStyle(x).visibility === 'hidden';  // on a step that is still to come
      if (later) continue;
      let room = e; for (let k = 0; k < 4 && room && !drawn(room); k++) room = up(room); if (!e.matches(':disabled') && !near(e, '[inert]') && (face(e) || room && drawn(room) || [...(e.labels || [])].some(drawn))) C.push({el: e, face: face(e) || [...(e.labels || [])].find(drawn) || null, type: 'file'}); continue; }
    if (!usable(e) || /captcha/i.test(e.name + ' ' + e.id)) continue;
    if (news(e)) continue;
    if (/^(textbox|searchbox)$/.test(role(e)) && !e.matches(TYPABLE)) continue;  // words dressed as a box
    if (role(e) === 'listbox' && (near(up(e) || e, '[role=combobox]') || !drawn(e) || e.querySelectorAll('[role=option]').length < 2)) continue;
    if (e.matches(TICK) && (!drawn(e) || e.tabIndex < 0 && !(e.labels || []).length || e.tabIndex < 0 && e.type === 'checkbox') && [...(up(e) || e).children].filter(k => k !== e && (k.localName === 'button' || role(k) === 'button') && drawn(k)).length > 1) continue;  // only the memory of the buttons beside it
    if (e.matches(TYPABLE) && !drawn(e)) { let shut = false; for (let x = up(e), k = 0; x && k < 6 && !drawn(x) && !shut; x = up(x), k++) shut = !!x.id && every.some(o => (o.localName === 'button' || role(o) === 'button') && drawn(o) && (at(o, 'aria-controls') + ' ' + at(o, 'aria-owns')).split(' ').includes(x.id)); if (shut) continue; }  // the search line inside a closed list: the button that opens the list is the box
    if (e.matches(TYPABLE) && !drawn(e)) { let shut = false; for (let x = up(e), k = 0; x && k < 8 && !drawn(x) && !shut; x = up(x), k++) shut = getComputedStyle(x).display === 'none' && [...(e.labels || [])].some(l => holds(x, l)); if (shut) continue; }  // folded away together with its own question
    if (e.matches(TYPABLE) && !drawn(e)) { let shut = false; for (let x = up(e), k = 0; x && k < 6 && !drawn(x) && !shut; x = up(x), k++) shut = getComputedStyle(x).display === 'none' && x.querySelectorAll('li,[role=option]').length > 1 && !!up(x) && [...up(x).children].some(o => o !== x && drawn(o) && (at(o, 'aria-expanded') === 'false' || /^(listbox|true|menu)$/.test(at(o, 'aria-haspopup')))); if (shut) continue; }  // the search line of a menu that is shut, beside what opens it
    if (e.matches(TYPABLE) && !drawn(e) && !(e.labels || []).length && [...(up(e) || e).children].some(k => k !== e && (k.localName === 'button' || role(k) === 'button') && /^(listbox|true|menu)$/.test(at(k, 'aria-haspopup')) && drawn(k))) continue;  // only the memory of the list button beside it
    const several = o => /^(checkbox|radio|switch)$/.test(role(o)) && o.localName !== 'input' && (o.querySelectorAll('input[type=checkbox],input[type=radio]').length > 1 || !o.hasAttribute('aria-checked') && o.querySelector('input[type=checkbox],input[type=radio]')); if (several(e)) continue;  // a whole group dressed as one tick, or a dress that never says whether it is ticked: the real ones inside count
    const outer = A.find(o => o !== e && holds(o, e) && !several(o) && o.matches('[role=combobox],[role=spinbutton],[role=radio],[role=checkbox],[role=switch]')); if (outer && !away(outer)) continue;
    const f = face(e); if (!f) continue;
    { let trap = false; for (let x = e, k = 0; x && k < 4 && !trap; x = up(x), k++) trap = /honey.?pot/i.test(at(x, 'class') + ' ' + at(x, 'id') + ' ' + at(x, 'name')) && x.localName !== 'form'; if (trap) continue; }
    if (LEAVE.test([at(e, 'aria-label'), at(e, 'placeholder'), ...[...(e.labels || [])].map(l => l.textContent)].join(' '))) continue;
    if (kept_(e)) continue;  // the list of what is picked in a box is that box's answer, no question of its own
    C.push({el: e, face: f, type: e.matches(TICK) ? (e.type === 'radio' || role(e) === 'radio' ? 'radio' : 'check') : e.localName === 'select' ? 'select' : role(e) === 'spinbutton' && e.localName !== 'input' ? 'part' : role(e) === 'listbox' ? 'standing' : 'line'});
  }
  // lists drawn by hand: a button or a pressable box that opens something, or stands empty where an answer goes
  const got = C.slice(), inC = e => got.some(c => holds(c.el, e) || holds(e, c.el) || (c.face && (holds(c.face, e) || (c.type !== 'file' && holds(e, c.face)))));
  for (const e of every) {
    if (e.localName === 'a' && e.href || !(e.localName === 'button' || role(e) === 'button' || e.hasAttribute('aria-haspopup') || pointer(e) && !(up(e) && pointer(up(e))))) continue;
    if (/^(html|body|label|form|option|summary)$/.test(e.localName) || !drawn(e) || !usable(e) || inC(e) || e.querySelector('button,a[href]') && !/button/.test(e.localName)) continue;
    const t = flat(e.innerText), pop = /^(listbox|true|dialog|grid|tree)$/.test(at(e, 'aria-haspopup')), r = box(e);
    if (CHAT.test(at(e, 'aria-label') + ' ' + at(e, 'title') + ' ' + t.slice(0, 60))) continue;
    const sure = e.localName === 'button' && at(e, 'aria-haspopup') === 'listbox';  // its pick can be a whole sentence
    if ((sure ? t.length > 1200 || r.height > 500 : t.length > 120 || r.height > 120) || r.width < 20 || /^\W*(remove|delete|clear)\b/i.test(at(e, 'aria-label'))) continue;
    { const h = near(e, 'header,[role=banner]'); if (h && !near(e, 'form') && !A.some(o => o !== e && holds(h, o) && drawn(o) && !/search/i.test(o.type + ' ' + at(o, 'placeholder') + ' ' + at(o, 'aria-label')) && o.localName !== 'button' && role(o) !== 'combobox')) continue; }  // the language and the account at the top of the site ask nothing
    if (lists.has(e) || pop && !ACT.test(t || at(e, 'aria-label')) || /[a-z-]/i.test(t) && EMPTY.test(t) && !ACT.test(t)) lists.add(e), C.push({el: e, face: e, type: 'drawn', pop});
  }
  const bare_ = S.noResume();  // a step of its own for the papers, with hardly another box on it
  if (bare_ || C.filter(c => c.type !== 'drawn').length > 2) for (const e of every) {  // inside a form: a button that brings its file box only when it is pressed
    const link = bare_ && e.localName === 'a' && /^(#.*|javascript:.*)?$/i.test(at(e, 'href')) && /\b(add|upload|attach)\b.{0,12}(resume|résumé|cv)/i.test(told(e));
    if (!(e.localName === 'button' || role(e) === 'button' || link) || !drawn(e) || !usable(e) || C.some(c => holds(c.el, e) || holds(e, c.el))) continue;
    const t = told(e), has = /\.(pdf|docx?|rtf|txt|odt)\b/i.test(t); if (/^\W*error\b/i.test(t)) continue;  // the page's list of what is wrong, with a way to each box
    if (t.length > 160 || /linked ?in|dropbox|google drive|one ?drive/i.test(t) || !(has ? /\b(edit|replace|change|update|delete|remove|download|view)\b/i.test(t) : /\b(upload|attach|browse|choose|select|add)\b.{0,20}\b(resume|résumé|cv|curriculum|file|document|cover ?letter|letter)\b/i.test(t) && !/\b(delete|remove|download|view)\b/i.test(t))) continue;
    let mine = true; for (let x = up(e), k = 0; x && k < 7; x = up(x), k++) { if (x.querySelector('input[type=file]')) { mine = false; break; } if (C.some(c => holds(x, c.el))) break; }
    if (mine) C.push({el: e, face: e, type: 'opens'});
  }
  { const shy = c => /\b(delete|remove|download|view)\b/i.test(told(c.el)), all = C.filter(c => c.type === 'opens'), twin = (a, b) => { let x = up(a.el); for (let k = 0; x && k < 6 && !holds(x, b.el); k++) x = up(x); return !!x && holds(x, b.el) && [...x.querySelectorAll('label,legend')].filter(drawn).length < 2 && !C.some(c => c.type !== 'opens' && holds(x, c.el)); };
    for (const a of all) if (C.includes(a)) for (const b of all) if (b !== a && C.includes(b) && twin(a, b)) C.splice(C.indexOf(shy(a) && !shy(b) ? a : b), 1); }  // the buttons around one file are one box
  C = C.filter(c => { if (c.type !== 'drawn' || !/\b(pick|choose|open|select|change|show)\b.{0,14}\b(date|calendar)|calendar|current (value|date)/i.test(at(c.el, 'aria-label') + ' ' + at(c.el, 'title'))) return true;  // opens the calendar of the line beside it
    for (let x = up(c.el), k = 0; x && k < 4; x = up(x), k++) { const n = C.filter(o => o !== c && holds(x, o.el)); if (n.length) return !(n.length === 1 && n[0].type === 'line'); } return true; });
  C = C.filter(c => { if (c.type !== 'drawn') return true; const mate = C.find(o => o !== c && /^(line|select)$/.test(o.type) && up(o.el) === up(c.el)); return !mate || /country|dial|code|\+\d/i.test(at(c.el, 'aria-label') + ' ' + c.el.innerText); });
  // a line nobody can write in beside a file box only shows the name of the file: the two are one box
  for (const c of C.filter(c => c.type === 'line' && c.el.readOnly && role(c.el) !== 'combobox' && !at(c.el, 'aria-haspopup'))) for (let x = up(c.el), k = 0; x && k < 6 && x.localName !== 'form'; x = up(x), k++) { const n = C.filter(o => o !== c && holds(x, o.el)); if (!n.length) continue; if (n.length === 1 && n[0].type === 'file') { n[0].shows = c; C = C.filter(o => o !== c); } break; }
  C.sort((a, b) => a.el === b.el ? 0 : order(a.el, b.el));
}
const SENDS = /^\W*((send|submit|subscribe|sign ?(me )?up|search|get|register|contact|enquire|request|notify|join|go|apply)\b.{0,30})?$/i;
const LOGS = /^\W*(log|sign) ?in\b.{0,30}$/i;  // the staff's own way in, at the foot of a job's page (2027-01-01)
function ours(out) { // on a page with several forms: those that ask for a mail or a search and send it off on their own are not the application
  const by = new Map(); for (const b of out) { const f = near(S.el(b.id), 'form'); if (f) by.set(f, [...(by.get(f) || []), b]); }
  if (!by.size || out.some(b => b.input === 'password')) return out;
  const asked = (g, r) => g.some(b => r.test(b.question) || r.test(b.input)), files = g => g.some(b => b.kind === 'file'), sends = f => [...f.querySelectorAll('button:not([type=button]),input[type=submit],input[type=image]')].find(x => SENDS.test(flat(x.innerText || x.value || ''))), logs = f => [...f.querySelectorAll('button,input[type=submit]')].some(x => LOGS.test(flat(x.innerText || x.value || at(x, 'aria-label'))));
  const worth = g => (files(g) ? 4 : 0) + (g.some(b => b.kind === 'file' && /resume|résumé|\bcv\b|curriculum/i.test(b.question)) ? 4 : 0) + (asked(g, /linked ?in|notice|salary|experience|position|\brole\b|\bjob\b/i) ? 2 : 0) + (asked(g, /e-?mail/i) && asked(g, /name/i) ? 1 : 0);
  const all = [...by].map(([f, g]) => [f, worth(g)]).sort((a, b) => b[1] - a[1]), [main, most] = all[0];
  if (most < 1 || all[1] && all[1][1] === most || most < 4 && !sends(main)) return out;  // which is the application is not certain: all stay
  const M = by.get(main), whole = most >= 8 && asked(M, /e-?mail/i) && asked(M, /name/i) && sends(main);  // asks for all of it and sends it: nothing outside belongs to it
  const EDGE = 'header,footer,[role=banner],[role=contentinfo]';
  return out.filter(b => { const e = S.el(b.id), f = near(e, 'form'); return f === main || (f ? !(asked(by.get(f), /search|keyword/i) || asked(by.get(f), /e-?mail/i) && (sends(f) || by.get(f).length < 3 && logs(f))) : !whole && !near(e, EDGE) || !!near(main, EDGE)); }); }
function order(a, b) { // also across shadow roots
  const chain = e => { const o = []; for (let x = e; x; x = up(x)) o.unshift(x); return o; }, p = chain(a), q = chain(b); let i = 0; while (p[i] && p[i] === q[i]) i++;
  if (!p[i]) return -1; if (!q[i]) return 1; return p[i].compareDocumentPosition(q[i]) & 4 ? -1 : 1;
}

// ---- what a box asks --------------------------------------------------------------------------------------------------
const faces = () => C.flatMap(c => [c.el, c.face]).filter(Boolean);
const PICKS = /^\W*(or )?(choose|select|browse|upload|attach|drag|drop|click|no file)\b(?!.{0,60}\b(resume|résumé|cv|cover|letter|photo|picture|image|certificate|transcript|portfolio|document|id|passport)\b).{0,60}$/i;  // how to give a file
const RULES = /^\W*(file\W?(input|upload|field)?\W*$|(accepted|supported|allowed|valid|permitted)\b.{0,25}\b(files?|formats?|types?|extensions?)|max(imum)?\b.{0,12}\bsize|\(?(pdf|docx?)\b)/i;  // what a file box takes, not what it asks for
function before(els, parts, over) {  // over: words that lie on this are what stands in the box
  const lies = s => { if (!over || s.nodeType !== 1 || s.matches('label,legend')) return false; const a = box(over), b = box(s); return b.height > 0 && b.height < 60 && b.top + b.height / 2 > a.top && b.top + b.height / 2 < a.bottom && b.left >= a.left - 60 && b.right <= a.right + 60; }; // the words just before it, in the smallest piece of the page that has any
  const set = new Set(els), first = els[0], marks = els.length > 1 || /^(checkbox|radio)$/.test(first.type || role(first)), own = marks ? new Set(els.flatMap(e => [...(e.labels || []), near(e, 'label')]).filter(Boolean)) : new Set(), said = marks ? new Set(els.map(e => optionName({el: e}))) : new Set(); let x = first; S.heading = false; const others = C.filter(c => !set.has(c.el) && !(parts && parts.has(c.el)));
  for (let k = 0; x && k < (els.length > 1 ? 13 : 9); k++, x = up(x)) {
    const p = up(x); if (!p || /^(body|html)$/.test(p.localName) && k > 6) break;
    const kids = [...((p.shadowRoot && holds(p.shadowRoot.host, x) && x.getRootNode() === p.shadowRoot) ? p.shadowRoot : p).childNodes], n = kids.indexOf(x); let t = [];
    for (let i = n - 1; i >= 0; i--) {
      const s = kids[i]; if (s.nodeType === 1 && others.some(c => holds(s, c.el))) return flat(t.reverse().join(' '));
      if (s.nodeType === 1 && (s.matches('[role=alert],[aria-live],button,[role=button],[role=status]') || S.open.includes(s) || lies(s))) continue;
      const w = flat(words(s, e => e.matches('button,[role=button],[role=alert]') || els.includes(e) || own.has(e)).join('')); if (w && !/^\W+$/.test(w) && !said.has(w) && !LEAVE.test(w) && !(first.type === 'file' && (RULES.test(w) || PICKS.test(w)))) { t.push(w); if (s.nodeType === 1 && (/^h[1-3]$/.test(s.localName) || s.querySelector('h1,h2'))) S.heading = true; if (s.nodeType === 1 && w.length > 2 && (/^(label|legend|h[1-6]|strong|b|dt|th)$/.test(s.localName) || s.children.length === 1 && /^(label|h[1-6]|strong|b)$/.test(s.children[0].localName))) break; }
    }
    if (t.length) return flat(t.reverse().join(' '));
    if (kids.slice(0, n).some(s => s.nodeType === 1 && others.some(c => holds(s, c.el)))) return '';
    const l = kids.slice(n + 1).find(s => s.nodeType === 1 && s.localName === 'label' && !own.has(s) && !others.some(c => holds(s, c.el))); if (l && els.length === 1) return text(l);
    if (p.localName === 'fieldset' || role(p) === 'group') { const g = named(p); if (g) return g; }
  }
  return '';
}
const look = e => flat(e.innerText) ? '' : deep(e).filter(drawn).map(x => [at(x, 'class'), at(x, 'style'), at(x, 'src'), at(x, 'title')].join(' ')).join('|');  // how a box without words looks
const flags = new WeakMap(), flagged = e => { const f = flags.get(e); return f && f[0] === look(e) ? f[1] : ''; };  // what was picked in it, for as long as it looks as it did then
const wrong = x => x.nodeType === 1 && /(^|[\s_-])(error|invalid|validation|feedback)([\s_-]|$)/i.test(at(x, 'class'));  // tells that an answer is refused
const astray = (l, e) => { for (let x = up(l), k = 0; x && k < 5 && !holds(x, e); x = up(x), k++) if ([...x.querySelectorAll('input,select,textarea')].some(o => o.type !== 'hidden' && drawn(o))) return true; return false; };  // stands with another box, though the page's code ties it to this one
const ghost = y => at(y, 'aria-hidden') === 'true' && flat(y.textContent).length > 1 && (box(y).width < 3 || box(y).height < 3);  // neither seen nor read out: the page's own note of what is picked
const inLine = e => { if (e.matches('input,textarea,select') || at(e, 'aria-expanded') === 'true') return ''; const l = [...e.querySelectorAll('input,textarea')].filter(x => x.matches(TYPABLE) && drawn(x)); return l.length === 1 ? flat(l[0].value) : ''; };  // a list whose line to type in stands inside it: once it is shut, the line says what was picked
const held_ = e => flat(words(e, y => y !== e && y.nodeType === 1 && /^[×✕✖]?\s*((clear|remove|delete)( all| selection| item| value)?)?$/i.test(flat(y.innerText)) && !!flat(y.innerText)).join('')) || flat(e.innerText) || inLine(e);  // without its little cross
const told = e => flat([...find(e, at(e, 'aria-labelledby')).map(x => x.textContent), at(e, 'aria-label'), e.innerText, at(e, 'title')].join(' '));  // all a button is called, also by words only a screen reader is given
function named(e, own = '') { // by the page's own marks
  const l = find(e, at(e, 'aria-labelledby')).filter(x => !holds(e, x)).map(x => text(x, y => y !== x && y.nodeType === 1 && ghost(y)) || flat(x.textContent)).filter(t => !/^(current|selected) value\b/i.test(t)).join(' ').trim(); if (l && !/^error$/i.test(l) && !PLAIN.test(l)) return l;
  const L = e.labels ? [...e.labels] : e.id ? [...e.getRootNode().querySelectorAll('label[for]')].filter(x => at(x, 'for') === e.id) : [], fit = L.filter(x => !wrong(x)), near_ = fit.length > 1 ? fit.filter(x => !astray(x, e)) : fit, sound = near_.length ? near_ : fit, f = (sound.length ? sound : L).map(x => { const no = y => y === e || y.matches && (y.matches('[role=alert]') || ghost(y)); return text(x, y => no(y) || y !== x && wrong(y)) || text(x, no); }).filter(Boolean).join(' '); if (f && !PLAIN.test(f)) return f;
  const g = e.localName === 'fieldset' && [...e.children].find(x => x.localName === 'legend'); if (g && text(g)) return text(g);
  const a = flat(at(e, 'aria-label')); if (a && !PLAIN.test(a) && a !== own && !/^[\w-]{24,}$/.test(a)) return a;
  return '';
}
const outside = (e, f) => { for (let x = up(e); x && x !== document.body; x = up(x)) { if (!only(x, new Set([e]))) return ''; if (x.matches('label')) return text(x, y => y === e || y === f); if (x.matches('[aria-label],[aria-labelledby]') && !x.matches('[role=region],[role=dialog],[role=tabpanel],form')) { const t = named(x); if (t) return t; } } return ''; };
function asks(c) {
  const e = c.el, own = c.type === 'drawn' ? flat(e.innerText) : ''; let n = named(e, own); const val = flat(e.value !== undefined ? e.value : ''); if (val.length > 3 && c.type !== 'file' && n.includes(val)) n = '';  // it tells what stands there, not what is asked
  if (own && n.length > own.length && n.endsWith(own) && !EMPTY.test(own)) n = flat(n.slice(0, -own.length));
  if (own && n && (bare(n) === bare(own) || EMPTY.test(bare(n)))) n = '';  // its label repeats what is picked in it, or that nothing is
  const hint1 = h => PLAIN.test(h) || EMPTY.test(h) && !/^\W*(select|choose|enter|type)( (your|an?|the))? [a-z]/i.test(h) ? '' : flat(h.replace(/^\W*(please )?(select|choose|enter|type)( (your|an?|the))? /i, ''));
  for (const f of [() => n, () => c.shows ? named(c.shows.el) || before([e, c.shows.el]) || asks(c.shows) : '', () => c.face !== e && c.face && c.type !== 'file' ? named(c.face) : '', () => c.type === 'file' ? '' : outside(e, c.face), () => { let t = ''; if (c.type === 'line' && c.face && (role(e) === 'combobox' || at(e, 'aria-haspopup'))) { t = before([e], null, c.face); if (S.heading) t = ''; } t = t || before([e]); return S.heading && !/\?\W*$/.test(t) && hint1(flat(at(e, 'placeholder'))) ? '' : t; }, () => hint1(flat(at(e, 'placeholder') || at(e, 'aria-placeholder') || at(e, 'title'))), () => e.localName === 'select' && e.options[0] ? hint1(flat(e.options[0].text)) : c.type === 'drawn' ? hint1(own) : '', () => c.type === 'file' && c.face ? text(c.face) : '']) { const t = f(); if (bare(t || '') && !(c.type === 'file' && (RULES.test(t) || PICKS.test(t)))) return t; }
  return c.type === 'file' ? flat(n || (c.face ? text(c.face) : '')) : '';
}
const MUST = /\*|\(required\)|\brequired\b\W*$|✱|＊/i;
const bare = q => flat(q.replace(/\s*[-–—]+\s*(select|choose)\s*[-–—]*\s*$/i, ' ').replace(/\(optional\)\s*$/i, ' ').replace(/[*✱＊]+/g, ' ').replace(/\(?\brequired\b\)?\W*$/i, '').replace(/\s*:\s*$/, ''));
const hint = e => flat([at(e, 'placeholder'), at(e, 'aria-placeholder'), at(e, 'title'), at(e, 'data-date-format'), ...find(e, at(e, 'aria-describedby') + ' ' + at(e, 'aria-description')).map(x => text(x))].join(' '));

// ---- the page as a list of boxes ------------------------------------------------------------------------------------------
const PART = {day: /^(day|dd?|date of month)$/i, month: /^(month|mm?m?)$/i, year: /^(year|yyyy|yy)$/i};
const span_ = e => { // "Select year, 0, 1, 2 ...": how long, not when. Which of the two, or ''
  if (e.localName !== 'select' || e.options.length < 4) return ''; const o = [...e.options].map(x => flat(x.text)), n = o.filter(x => /^\d+\+?$/.test(x)), rest = o.filter(x => x && !/^\d+\+?$/.test(x)); if (n.length < 3 || rest.length > 1 || !(n.includes('0') || n.includes('1') && /years?\b/i.test(rest[0] || ''))) return '';
  const w = (rest[0] || '').match(/\b(year|month|day)s?\b/i) || (rest[0] || '').match(/^(yr|mth|mo)s?$/i); return w ? {y: 'Years', m: 'Months', d: 'Days'}[w[0][0].toLowerCase()] : ''; };
function part(c) { // is it one third of a date?
  const e = c.el; if (!/^(select|part|line|drawn)$/.test(c.type)) return null;
  if (span_(e)) return null;
  const say = [at(e, 'aria-label'), at(e, 'placeholder'), at(e, 'data-placeholder'), e.localName === 'select' && e.options[0] ? e.options[0].text : '', c.type === 'drawn' ? e.innerText : '', ...[...(e.labels || [])].map(l => text(l)), ...(at(e, 'aria-labelledby').trim().includes(' ') ? find(e, at(e, 'aria-labelledby')).map(l => text(l)) : [])].map(s => flat(s).replace(/^(select|choose)( an?)? /i, '').replace(/[*,:]/g, '').trim());
  for (const k in PART) if (say.some(s => PART[k].test(s))) return k;
  if (e.localName === 'select') { const o = [...e.options].map(x => flat(x.text)).filter(x => x && !EMPTY.test(x)); if (o.length >= 12 && o.length < 14 && o.every(x => /^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|^\d\d?$/i.test(x))) return 'month'; if (o.length === 31 && o.every(x => /^\d\d?$/.test(x))) return 'day'; if (o.length > 3 && o.every(x => /^(19|20)\d\d$/.test(x))) return 'year'; }
  return null;
}
const lit = e => { const s = getComputedStyle(e); return [e.className, s.backgroundColor, s.borderColor, s.color, s.fontWeight].join('|'); };
const ticked = c => { const h = c.el.getRootNode().host, s = h && at(h, 'checkedstate'); if (s) return s !== 'unchecked'; // drawn by a part of the page's own, which can refuse what the box inside it was given
  return 'checked' in c.el ? c.el.checked : at(c.el, 'aria-checked') === 'true'; };
function optionName(c) { const e = c.el; const l = [...(e.labels || [])].map(x => text(x)).filter(Boolean).join(' ') || (near(e, 'label') ? text(near(e, 'label')) : '') || named(e) || (e.localName !== 'input' ? text(e) : ''); if (l) return flat(l);
  for (let x = e, k = 0; x && k < 4; x = up(x), k++) { for (let s = x.nextSibling; s; s = s.nextSibling) { const t = flat(words(s).join('')); if (s.nodeType === 1 && C.some(o => o !== c && holds(s, o.el))) break; if (t) return t; } } return flat(at(e, 'value')); }
function optionNames(g) {
  const e_ = c => c.el, says = [c => [...(c.el.labels || [])].map(x => text(x)).join(' ') || (near(c.el, 'label') ? text(near(c.el, 'label')) : ''), c => c.el.localName !== 'input' ? text(c.el) : '', c => find(c.el, at(c.el, 'aria-labelledby')).filter(x => g.every(o => o === c || !find(o.el, at(o.el, 'aria-labelledby')).includes(x))).map(x => text(x)).join(' '), c => at(c.el, 'aria-label'), optionName, c => c.face ? text(c.face) : '', c => at(c.el, 'value')];
  let got = null; for (const f of says) { const t = g.map(c => flat(f(c))); if (t.every(Boolean) && new Set(t).size === t.length) { got = t; break; } } if (!got) return g.map(optionName);
  if (g.length > 1) { let n = 0; while (got.every(t => t[n] !== undefined && t[n] === got[0][n])) n++; const cut = got[0].slice(0, n).lastIndexOf(' ') + 1, q = bare(got[0].slice(0, cut)); if (cut > 8 && (/[?:*]\W*$/.test(got[0].slice(0, cut).trim()) || g.map(e_).some(e => named(near(up(e), '[role=radiogroup],[role=group],fieldset') || e) .startsWith(q)))) got = got.map(t => t.slice(cut).trim()); }
  return got;
}
const HOWTO = /^\W*(please )?(select|choose|pick|tick|check|mark)( (one|an?|any|the|all|option|answer|item|options|answers|that apply|from|list|below|of|following))*\W*$/i;  // how to answer, not what is asked: that stands in the heading over it
const topic = (c, o) => { const e = c.el, mine = new Set((o.options || []).map(x => S.el(x.id)).concat(e)), h = deep().filter(x => (/^h[1-6]$/.test(x.localName) || role(x) === 'heading') && drawn(x) && order(x, e) < 0 && flat(x.innerText)).pop();
  return h && flat(h.innerText).length < 300 && !C.some(k => !mine.has(k.el) && !(e.name && k.el.name === e.name) && order(h, k.el) < 0 && order(k.el, e) < 0) && !HOWTO.test(flat(h.innerText)) ? bare(flat(h.innerText)) : ''; };
S.read = () => {
  gather(); const out = [], done = new Set(); owner = new Map();
  // the question itself, where the label over the box is only its title: "Convince Us!", and under it "Why should we choose you?"
  const more = c => { const q = named(c.el); if (/\?/.test(q)) return ''; const p = block(c.el), own = [...(c.el.labels || []), ...find(c.el, at(c.el, 'aria-labelledby'))];
    return flat(deep(p).filter(x => /^(p|div|span|small|em|strong|b|i)$/.test(x.localName) && [...x.childNodes].some(n => n.nodeType === 3 && /\?\W{0,3}$/.test(n.data.trim()) && n.data.trim().length > 9) && drawn(x) && !away(x) && !own.some(l => holds(l, x)) && !near(x, 'a,button,[role=button],[role=alert],[role=tooltip],[aria-live]')).map(text).filter(t => t.length < 600).join(' ')); };
  const add = (c, o) => { const b = {id: id(c.el), face: id(c.face || c.el), hint: hint(c.el), max: +at(c.el, 'maxlength') || null, invalid: at(c.el, 'aria-invalid') === 'true', auto: at(c.el, 'autocomplete'), input: c.el.type || '', ident: o.how === 'parts' ? '' : flat(at(c.el, 'name') + ' ' + at(c.el, 'id')), ...o}; b.must = b.must || c.el.required || at(c.el, 'aria-required') === 'true' || MUST.test(b.raw || ''); b.question = bare(b.raw || ''); { const w = o.kind === 'list' && span_(c.el); if (w && b.question && !new RegExp('\\b' + w.slice(0, -1), 'i').test(b.question)) b.question += ` (${w})`; } if (b.question && HOWTO.test(b.question)) b.question = topic(c, o) || b.question; if (b.kind === 'text') b.more = more(c); delete b.raw; out.push(b); return b; };
  // ticks and round buttons that answer one question together
  const ticks = C.filter(c => c.type === 'radio' || c.type === 'check'), long = c => optionName(c).length > 70 || /\b(i|you|by) .{0,30}\b(agree|consent|acknowledge|certify|confirm|understand)|terms|privacy policy/i.test(optionName(c));
  const together = (c, set) => { const g = ticks.filter(o => set(o) && o.type === c.type); return g; };
  function groupOf(c) {
    const e = c.el, native = e.localName === 'input'; if (role(e) === 'switch') return [c];
    if (c.type === 'check' && long(c)) return [c];  // each promise is its own tick
    if (native && e.name) { const g = together(c, o => o.el.name === e.name && o.el.form === e.form); if (c.type === 'radio' || g.length > 1) return g; }
    for (let x = up(e), k = 0; x && k < 9; x = up(x), k++) {
      const inside = C.filter(o => holds(x, o.el)); if (inside.some(o => o.type !== c.type || (c.type === 'check' && long(o)))) return [c];
      if (inside.length > 1 && (x.matches('[role=radiogroup],[role=group],fieldset') || before(inside.map(o => o.el)))) return inside;
    }
    return [c];
  }
  // buttons of which one is pressed: brothers of one make, with a question before them
  const press = new Map(); for (const e of deep()) { if (!(e.localName === 'button' || role(e) === 'button' || pointer(e)) || !drawn(e) || e.matches('a[href],label,input,select') || away(e) || inPop(e) || near(e, 'nav,[role=tablist],[role=toolbar],[role=menu],header,footer') || C.some(c => holds(c.el, e) || holds(e, c.el) || c.face && c.type !== 'file' && holds(c.face, e))) continue;
    const p = up(e), t = flat(e.innerText); if (!p || pointer(p) || !t || t.length > 60 || ACT.test(t) || e.type === 'submit') continue; if (!press.has(p)) press.set(p, []); press.get(p).push(e); }
  for (const [p, g] of press) if (!C.some(c => c.type === 'line' && (up(c.el) === p || up(up(c.el)) === p)) && g.length > 1 && g.length < 16 && g.every(e => e.localName === g[0].localName) && !g.some(e => /^[×✕✖✗]$/.test(flat(e.innerText)) || /^(close|dismiss)\b/i.test(at(e, 'aria-label'))) && new Set(g.map(e => flat(e.innerText))).size === g.length) C.push({el: g[0], face: g[0], type: 'press', all: g, p});
  C.sort((a, b) => a.el === b.el ? 0 : order(a.el, b.el));
  // dates in three pieces
  const parts = C.map(c => [c, part(c)]).filter(x => x[1]);
  for (let i = 0; i < parts.length; i++) { if (done.has(parts[i][0])) continue; const g = [parts[i]]; for (let j = i + 1; j < parts.length && j < i + 3; j++) { if (g.some(x => x[1] === parts[j][1]) || C.indexOf(parts[j][0]) !== C.indexOf(g[g.length - 1][0]) + 1) break; g.push(parts[j]); }
    if (g.length < 2) continue; const els = g.map(x => x[0].el); let r = els[0]; while (r && !els.every(e => holds(r, e))) r = up(r); let raw = ''; for (let x = r; x && !raw && only(x, new Set(els)); x = up(x)) raw = named(x); raw = raw || before(els); if (!bare(raw) || Object.values(PART).some(p => p.test(bare(raw)))) raw = find(els[0], at(els[0], 'aria-labelledby')).map(l => text(l)).find(t => bare(t) && !Object.values(PART).some(p => p.test(bare(t)))) || raw;
    g.forEach(x => done.add(x[0])); g[0][0].join = {kind: 'date', how: 'parts', raw, must: els.some(e => e.required || at(e, 'aria-required') === 'true'), parts: Object.fromEntries(g.map(x => [x[1], {id: id(x[0].el), face: id(x[0].face || x[0].el), type: x[0].type === 'line' && role(x[0].el) === 'combobox' ? 'combo' : x[0].type}])), held: g.map(x => x[0].el.localName === 'select' ? (x[0].el.selectedIndex > 0 ? flat(x[0].el.selectedOptions[0].text) : '') : x[0].el.value ?? flat(x[0].el.innerText)).filter(v => v && !Object.values(PART).some(r => r.test(v))).join(' ')}; }
  for (const c of C) {
    if (c.join) { add(c, c.join); continue; } if (done.has(c)) continue; done.add(c); const e = c.el;
    if (c.type === 'press') { const raw = named(c.p) || before(c.all); if (!raw) continue; const st = c.all.map(lit), odd = c.all.filter((x, i) => at(x, 'aria-pressed') === 'true' || at(x, 'aria-checked') === 'true' || st.filter(s => s === st[i]).length === 1 && c.all.length > 2 || false);
      add(c, {kind: 'choice', how: 'press', raw, options: c.all.map(x => ({id: id(x), face: id(x), text: flat(x.innerText), on: at(x, 'aria-pressed') === 'true'})), held: odd.length === 1 ? flat(odd[0].innerText) : ''}); continue; }
    if (c.type === 'radio' || c.type === 'check') {
      let g = groupOf(c); if (c.type === 'check' && g.length > 1 && !before(g.map(x => x.el)) && !g.some((x, i) => i === 0 && (named(near(up(x.el), '[role=group],fieldset') || document.createElement('i'))))) g = [c];  // no question over them: each is one of its own
      g.forEach(x => done.add(x)); const els = g.map(x => x.el);
      if (c.type === 'check' && g.length === 1) { add(c, {kind: 'tick', raw: /^\W*(yes|ok|i (agree|accept|consent|confirm|acknowledge)|agree|accept|confirm(ed)?|agreed|true)\W*$/i.test(bare(optionName(c))) && bare(before([e])) ? before([e]) + ' ' + optionName(c) : optionName(c), held: ticked(c) ? 'yes' : '', about: before([e])}); continue; }
      let r = els[0]; while (r && !els.every(x => holds(r, x))) r = up(r); let raw = ''; for (let x = r; x && !raw && x !== document.body && only(x, new Set(els)); x = up(x)) raw = named(x); raw = raw || before(els);
      const nm = optionNames(g), o = g.map((x, k) => ({id: id(x.el), face: id(x.face), text: nm[k], on: ticked(x)}));
      add(c, {kind: c.type === 'check' ? 'checks' : 'choice', how: 'tick', raw, must: els.some(x => x.required || at(x, 'aria-required') === 'true') || !!near(e, '[role=radiogroup][aria-required=true],[role=group][aria-required=true]'), options: o, held: o.filter(x => x.on).map(x => x.text).join('; ')}); continue;
    }
    if (c.type === 'opens') { let r = up(e); for (let k = 0; r && k < 9 && up(r) && !C.some(o => o !== c && holds(up(r), o.el)) && text(up(r)).length < 400; k++) r = up(r); const l = [...r.querySelectorAll('label,legend')].filter(drawn).map(x => text(x)).find(Boolean) || '', n = told(e); add(c, {kind: 'file', how: 'opens', raw: l || n, must: /\brequired\b/i.test(n) || MUST.test(l) || /^\W*[*✱]/.test(l) || !!r.querySelector('[aria-required=true]') || /\b(resume|cv|file|document)\b.{0,20}\brequired\b/i.test(r.textContent), held: ((text(r) + ' ' + n).match(/[^\s:|]+\.(pdf|docx?|rtf|txt|odt)\b/i) || [''])[0], shy: /\b(delete|remove|download|view)\b/i.test(n)}); continue; }
    if (c.type === 'file') { let r = e; while (up(r) && !C.some(o => o !== c && holds(up(r), o.el)) && text(up(r)).length < 600 && !up(r).querySelector('h1,h2,h3,h4,h5,h6,[role=heading]')) r = up(r);  // what belongs to it alone
      const told_ = [...r.querySelectorAll('button,[role=button]')].concat(e).flatMap(x => find(x, at(x, 'aria-describedby')).map(y => flat(y.textContent))), must = told_.some(t => /^\W*required\W*$/i.test(t)) || [...r.querySelectorAll('label,legend')].some(l => /[*✱＊]\s*$/.test(flat(l.textContent)));
      add(c, {kind: 'file', must, raw: asks(c), held: e.files && e.files.length ? e.files[0].name : '', dom: at(e, 'name') || at(e, 'id'), accept: at(e, 'accept')}); continue; }
    if (c.type === 'select') { const chosen = [...e.selectedOptions].filter(o => o.value !== '' && !EMPTY.test(o.text)); add(c, {kind: e.multiple ? 'many' : 'list', how: 'native', raw: asks(c), options: [...e.options].filter(o => !o.disabled && flat(o.text) && !(o.value === '' && EMPTY.test(o.text)) && !(o.index === 0 && /^\W*(select|choose|please|-)/i.test(o.text))).map(o => ({at: o.index, text: flat(o.text)})), held: chosen.map(o => flat(o.text)).join('; ')}); continue; }
    if (c.type === 'standing') { add(c, {kind: at(e, 'aria-multiselectable') === 'true' ? 'checks' : 'choice', how: 'press', raw: asks(c), options: [...e.querySelectorAll('[role=option]')].filter(drawn).map(o => ({id: id(o), face: id(o), text: text(o), on: at(o, 'aria-selected') === 'true'})), held: [...e.querySelectorAll('[role=option][aria-selected=true]')].map(o => text(o)).join('; ')}); continue; }
    if (c.type === 'drawn') { // a helper beside a box that has its own question ("Pick a date" by a date box) is no question
      const mate = C.find(o => o !== c && /^(line|select)$/.test(o.type) && up(o.el) === up(e)); const code = mate && /country|dial|code|\+\d/i.test(at(e, 'aria-label') + ' ' + e.innerText); if (mate && !code) continue; const t = held_(e);
      add(c, {kind: 'list', how: 'drawn', raw: code ? 'Phone country code' : asks(c), held: flagged(e) ? flagged(e) : EMPTY.test(t) ? beside(e, e) : code ? flat(at(e, 'aria-label') + ' ' + t) : t}); continue; }
    if (c.type === 'part') { add(c, {kind: 'text', how: 'part', raw: asks(c), held: flat(at(e, 'aria-valuetext') || e.innerText)}); continue; }
    let raw = asks(c); const t = e.type || '', com = role(e) === 'combobox' || !!picked(e) || line_(e) && /^\W*(search|select|choose)( (an?|one|for)\b.{0,20})?\W*$/i.test(at(e, 'placeholder')) && !!named(e) && e.type !== 'search' && !/^\W*(search|find|keyword)/i.test(named(e)) || /^(list|both)$/.test(at(e, 'aria-autocomplete')) || /^(listbox|true)$/.test(at(e, 'aria-haspopup')), native = /^(date|month|week|time|datetime-local)$/.test(t);
    const line = /^(input|textarea)$/.test(e.localName), v = line ? e.value : com && !e.isContentEditable ? held_(e) : flat(e.innerText), inner = !line && e.querySelector && deep(e).find(x => x.matches(TYPABLE));
    const pattern_ = /\b(d{1,2}|m{1,3}|y{4}|y{2})\s*[\/.\- ]\s*(d{1,2}|m{1,3}|y{4})(\s*[\/.\- ]\s*(d{1,2}|m{1,3}|y{4}|y{2}))?\b/i.exec([at(e, 'placeholder'), raw, hint(e), v].join(' ').replace(/\u2009|\u2066|\u2069/g, ''));
    const pattern = pattern_ && new Set((pattern_[0].match(/[dmy]+/gi) || []).map(x => x[0].toLowerCase())).size > 1 ? pattern_ : null;  // "M M" is a word said twice, no date
    const mate = t === 'tel' ? null : C.find(o => o !== c && o.el.type === 'tel' && o.type === 'line' && up(up(o.el)) && holds(up(up(o.el)), e)); if (com && mate && /country|dial|code|\+\d/i.test(at(e, 'aria-label') + ' ' + v) && !/city|location/i.test(raw)) raw = 'Phone country code';
    add(c, {kind: native || pattern ? 'date' : com ? 'list' : 'text', how: native ? 'native' : line ? 'line' : 'free', raw, typable: line ? !e.readOnly : !!inner || e.isContentEditable, readonly: !!e.readOnly, long: e.localName === 'textarea' || e.isContentEditable && !line, format: pattern ? pattern[0] : '', held: com && (!v || !line && EMPTY.test(v)) ? beside(e, c.face) : EMPTY.test(v) && !line ? '' : v});
  }
  for (const c of C) if (c.type === 'select' && c.el.localName === 'select') { const tel = C.find(o => o.el.type === 'tel' && holds(up(up(c.el)) || c.el, o.el)); const b = tel && out.find(x => x.id === id(c.el)); if (b && b.options.filter(o => /\+\s?\d/.test(o.text)).length > 1) b.question = 'Phone country code'; }
  for (const b of out) { const k = b.how !== 'parts' && Object.keys(PART).find(k => PART[k].test(b.question)); if (!k) continue; const g = near(up(S.el(b.id)), 'fieldset,[role=group]'), n = g && (named(g) || g.localName !== 'fieldset' && near(up(g), 'fieldset') && named(near(up(g), 'fieldset'))); const q = n && bare(n); if (q && !PLAIN.test(q) && !/current value|error/i.test(q)) b.question = `${q} (${k})`; else { const f = near(S.el(b.id), 'fieldset'), l = f && named(f); if (l && bare(l)) b.question = `${bare(l)} (${k})`; } }  // the year alone, of a date that its group names
  const UNIT = /^(years?|months?|days?|weeks?|hours?|%|lpa|lakhs?|annual(ly)?|monthly|per (year|month|annum))$/i; let past = null;
  for (let i = out.length - 1; i >= 0; i--) if (out[i].readonly && /^([A-Z]{3}|[₹$€£¥]|\+\d{1,3})$/.test(out[i].held) && [out[i - 1], out[i + 1]].some(b => b && b.question === out[i].question)) out.splice(i, 1);  // the locked currency beside an amount
  for (let i = 0; i < out.length; i++) { const b = out[i], u = out[i + 1]; if (!u || !u.readonly || !UNIT.test(u.held) || !/text|list/.test(b.kind)) { past = null; continue; } b.unit = u.held; if (!b.question && past) b.question = past; past = b.question.replace(/ \([^)]*\)$/, ''); if (b.question && !new RegExp('\\b' + u.held.slice(0, 4), 'i').test(b.question)) b.question += ` (${u.held})`; out.splice(i + 1, 1); }
  for (const b of out) if (b.kind === 'text' && b.how === 'line' && !b.unit && b.question) { const e = S.el(b.id); let u = '';  // a unit only printed after the box: "[ 3.6 ] lakh"
    for (let x = up(e), k = 0; x && k < 6 && !u && !x.matches('form,body,main,fieldset'); x = up(x), k++) { if (out.some(o => o !== b && o.how === 'line' && o.kind === 'text' && S.el(o.id) && holds(x, S.el(o.id)))) break;
      const y = deep(x).find(y => !y.children.length && order(e, y) < 0 && UNIT.test(flat(y.textContent)) && drawn(y) && !near(y, 'button,a,option,select,[role=option],[role=radio],[role=button],[role=listbox]') && !(near(y, 'label') && near(y, 'label').querySelector('input,select'))); if (y) u = flat(y.textContent); }
    if (u) { b.unit = u; if (!new RegExp('\\b' + u.slice(0, 4), 'i').test(b.question)) b.question += ` (${u})`; } }
  for (const b of out) if (typeof b.held === 'string' && /^\W*[-–—]\s*none\s*[-–—]\W*$/i.test(b.held)) b.held = '';  // "-None-" is written there before anything is chosen
  // one name over a list and a line to write in, "First Name * [Mr.] [____]": the line has no name of its own, and it is the one that is asked for
  for (let i = 1; i < out.length; i++) { const y = out[i], x = out[i - 1]; if (y.kind !== 'text' || y.question || y.about || x.kind !== 'list' || !x.question || S.together(x.id, y.id) !== 2) continue;
    const e = S.el(y.id); if (e.readOnly || e.disabled) continue; y.question = /country|code|dial/i.test(x.question) && e.type === 'tel' ? 'Phone' : x.question; y.must = y.must || x.must; x.leads = true; }
  // a flag and nothing else beside a phone box: the country of the number. The words above both are the number's own.
  for (const c of C) if (c.type === 'line' && c.el.type === 'tel') { let x = c.el, m = null; for (let k = 0; k < 3 && !m && up(x); k++) { x = up(x); m = C.find(o => o.type === 'drawn' && !flat(o.el.innerText) && holds(x, o.el)); } if (!m || C.some(o => o !== c && o !== m && holds(x, o.el))) continue;
    const b = out.find(o => o.id === id(c.el)), l = out.find(o => o.id === id(m.el)); if (!b || !l) continue;
    if (!b.question) b.question = l.question && !/country|code|dial/i.test(l.question) ? l.question : 'Phone';
    l.question = 'Phone country code'; const n = /\+\s?\d{1,4}\b/.exec(at(m.el, 'title') + ' ' + at(m.el, 'aria-label')) || /^\+\d{1,3}(?= |$)/.exec(flat(c.el.value)); if (!l.held && n) l.held = n[0].replace(/\s/g, ''); }
  for (const b of out) { if (b.kind === 'list' && /(country|dial|calling|phone).{0,30}(code|phone|calling)|country.*\(\+\d{1,4}\)\W*$/i.test(b.question) && (/\+\s?\d/.test(b.held + ' ' + b.question) || (b.options || []).filter(o => /\+\s?\d/.test(o.text)).length > 1)) { b.held = b.held || (/[^,(]*\(?\+\s?\d+\)?/.exec(b.question) || [''])[0].replace(/^\s*(currently )?selected:?/i, '').trim(); b.question = 'Phone country code'; } owner.set(b.id, b); }
  for (const b of out) if (!b.must && needed([b.id, ...(b.options || []).map(o => o.id), ...Object.values(b.parts || {}).map(o => o.id)].map(S.el).filter(Boolean))) b.must = true;
  return ours(out);
};
// what a list shows for its pick when the box itself stays empty: words drawn in or right beside it, its question left out
function beside(e, f) { const p = block(e), q = p && [...find(e, at(e, 'aria-labelledby')), ...(e.labels || [])]; if (!p) return ''; const root = f && f !== e && holds(p, f) ? p : p, t = chunks(root, e, q, f || e).filter(x => !EMPTY.test(x)); return t.join('; '); }
// the other ways a page says that a box is needed: an attribute of its own making, a class on the box, its label or the part that is its alone, or words tied to it
const NEED = /(^|[\s_-])(is-?)?(required|mandatory)([\s_-]|$)/i, NEEDNOT = /(not|non|un)[\s_-]?(required|mandatory)|optional|required[\w-]*(error|message|text|hint|note|star|mark|icon)|(error|message)[\w-]*required/i;
const needy = x => [...x.classList].some(c => NEED.test(c) && !NEEDNOT.test(c));
function needed(els) { if (!els.length) return false; const yes = v => v !== null && !/^(false|0|no|n)$/i.test(v);
  for (const e of els) { for (const k of ['data-required', 'data-is-required', 'data-mandatory', 'ng-required', 'data-ng-required', 'data-val-required', 'data-rule-required', 'data-parsley-required', 'data-bv-notempty']) if (yes(e.getAttribute(k))) return true;
    if (needy(e) || [...(e.labels || [])].some(needy)) return true;
    if (find(e, at(e, 'aria-describedby')).some(x => /^\W*(required|mandatory)( field)?\W*$/i.test(flat(x.textContent)))) return true; }
  for (let x = up(els[0]), k = 0; x && k < 6 && !x.matches('form,body,main,section'); x = up(x), k++) { if (C.some(c => !els.includes(c.el) && !(c.all || []).some(y => els.includes(y)) && holds(x, c.el))) return false; if (needy(x)) return true; }
  return false; }
const line_ = e => e.localName === 'input' && /^(text|)$/.test(e.type);
// its picks, kept in a list of their own beside the line one types in
const picks_ = x => role(x) === 'listbox' && /\bselected\b|\bchosen\b/i.test(at(x, 'aria-label'));
const kept_ = x => { for (let y = x; y; y = up(y)) if (picks_(y)) return true; return false; };
function picked(e) { if (!line_(e)) return null; const p = block(e); return p && [...p.querySelectorAll('[role=listbox]')].find(picks_) || null; }
function block(e) { let x = e; const set = new Set([e]); while (up(x) && up(x) !== document.body && C.every(c => c.el === e || !holds(up(x), c.el)) && box(up(x)).height < 260 && !up(x).matches('form,main,section')) x = up(x); return x; }
// words wholly above or under the box, with nothing to take them away again: its help, not its pick
function help(x, f) { const a = box(f), b = box(x); if (holds(f, x) || holds(x, f) || a.height < 12 || !b.height || b.top < a.bottom - 2 && b.bottom > a.top + 2) return false;
  const taken = z => [z, ...deep(z)].some(y => y.matches('button,[role=button],svg') || /remove|delete|close/i.test(at(y, 'class'))); if (taken(x)) return false;
  for (let z = up(x), k = 0; z && k < 3 && !holds(z, f); z = up(z), k++) if (box(z).height < 80 && taken(z)) return false; return true; }
function chunks(p, e, q, strict) { const b = owner.get(id(e)), ask_ = b ? b.question : null, out = [], note = strict ? find(e, at(e, 'aria-describedby')).filter(x => at(x, 'aria-hidden') === 'true') : []; const go = x => { if (note.includes(x) || x.nodeType === 1 && ghost(x)) return; if (x === e && /^(input|textarea|select)$/.test(x.localName)) return; if (x.nodeType === 3) { const t = flat(x.data); if (t) out.push(t); return; } if (x.nodeType !== 1 || SKIP.test(x.localName) || q.includes(x) || S.open.includes(x) || x.matches('label,legend,[role=alert],[aria-live],[role=listbox],[role=status]') && !picks_(x) || !x.checkVisibility() && getComputedStyle(x).display !== 'contents' || strict && !(x.matches('[role=listbox],[role=listbox] *') && kept_(x)) && !x.querySelector('[role=listbox]') && help(x, strict)) return; for (const k of (x.shadowRoot || x).childNodes) go(k); }; go(p);
  return out.filter(t => !/^\d+ (items?|options?|results?) selected\b/i.test(t) && t !== ask_ && bare(t) !== ask_ && !/^[×✕x▾▼+*]$/.test(t)); }

// ---- one box, looked at again: everything that can prove an answer ----------------------------------------------------------
S.facts = i => { const e = S.el(i); if (!e) return null; if (!C.some(c => c.el === e)) gather(); const p = block(e), line = /^(input|textarea)$/.test(e.localName), hid = [...p.querySelectorAll('input[type=hidden],select,input[aria-hidden=true],input[tabindex="-1"]')].filter(x => x !== e && !/^(radio|checkbox)$/.test(x.type) && !inPop(x)).map(x => x.value).join('|');
  return {value: line ? e.value : flagged(e) ? flagged(e) : e.localName === 'select' || EMPTY.test(held_(e)) ? '' : held_(e), shown: chunks(p, e, [...find(e, at(e, 'aria-labelledby')), ...(e.labels || [])]), kept: chunks(p, e, [...find(e, at(e, 'aria-labelledby')), ...(e.labels || [])], S.el((owner.get(id(e)) || {}).face) || e), hidden: hid, look: line ? '' : look(e), invalid: at(e, 'aria-invalid') === 'true' || [...p.querySelectorAll('[role=alert]')].some(x => drawn(x) && flat(x.innerText)), said: [...new Set([...p.querySelectorAll('[role=alert]'), ...(at(e, 'aria-invalid') === 'true' ? find(e, at(e, 'aria-errormessage') + ' ' + at(e, 'aria-describedby')) : [])])].map(x => flat(x.innerText)).join(' '), expanded: at(e, 'aria-expanded') === 'true', focus: S.active() === e, files: e.files ? [...e.files].map(f => f.name) : null}; };
S.active = () => { let a = document.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement; return a; };
// The keys would go into another box than the one meant.
S.astray = (i, own) => { const a = S.active(), e = S.el(i); if (!e || !a || a === document.body || a === e || holds(a, e) || holds(e, a)) return false; return S.read().some(r => r.id !== i && r.id !== own && (r.id === id(a) || holds(S.el(r.id), a))); };
S.typeInto = i => { const e = S.el(i); if (!e) return null; if (e.matches(TYPABLE)) return e.readOnly ? null : id(e); const x = deep(e).find(y => y.matches(TYPABLE) && !y.readOnly && !y.disabled); return x ? id(x) : null; };
S.puzzles = () => deep().filter(e => e.matches(TYPABLE) && /captcha/i.test(e.name + ' ' + e.id) && drawn(e) && !e.matches(':disabled') && !away(e)).map(id);  // a code to be read off a picture
S.nameless = () => deep().some(e => e.matches('input,select,textarea,[role=radiogroup],[role=group],[role=combobox]') && at(e, 'aria-labelledby') && (box(up(e) || e).width > 2) && !away(e) && !find(e, at(e, 'aria-labelledby')).some(x => flat(x.textContent)));  // its label is there, or promised, but says nothing yet
S.enters = i => at(S.el(i) || document.body, 'enterkeyhint') === 'search';  // it looks things up when Enter is pressed
S.arrow = i => { const e = S.el(i); if (!e) return null; const p = block(e); const o = deep(p).filter(x => (x.localName === 'button' || role(x) === 'button' || pointer(x) || /^(svg|i)$/.test(x.localName)) && drawn(x) && !holds(x, e) && !holds(e, x) && !/clear|remove|delete|info|help|tip/i.test(at(x, 'aria-label') + at(x, 'title')) && !x.matches('a[href],label') && order(e, x) < 0 && flat(x.innerText || '').length < 25); return o.length ? id(o[0]) : null; };
S.over = i => { // the label of a tick that lies on the tick itself: pressing it is pressing the tick
  const e = S.el(i); if (e && e.localName === 'label' && e.control && e.control.matches(TICK)) { const r = box(e), t = [.5, .05].map(a => e.getRootNode().elementFromPoint(r.x + r.width * a, r.y + r.height / 2)); return t.includes(e.control) ? id(e.control) : null; } // or the tick lies, unseen, on its label
  if (!e || !e.matches(TICK)) return null; const r = box(e), t = e.getRootNode().elementFromPoint(r.x + r.width / 2, r.y + r.height / 2), l = t && [...(e.labels || [])].find(l => holds(l, t)); return l ? id(l) : null; };
S.point = i => { const e = S.el(i); if (!e) return null; e.scrollIntoView({block: 'nearest', inline: 'nearest', behavior: 'instant'}); const r = box(e), top = (x, y) => { let t = document.elementFromPoint(x, y); while (t && t.shadowRoot) { const n = t.shadowRoot.elementFromPoint(x, y); if (!n || n === t) break; t = n; } return t; };
  const link = x => x && x.closest && x.closest('a[href]') && !holds(x.closest('a[href]'), e); const parts = [...e.getClientRects()].filter(q => q.width > 3 && q.height > 3), at0 = parts.length > 1 ? parts.map(q => [(q.x + q.width / 2 - r.left) / r.width, (q.y + q.height / 2 - r.top) / r.height]) : []; // a link broken over two lines: the middle of the whole lies between its parts
  for (const [a, b] of [...at0, [.5, .5], [.03, .5], [.03, .15], [.97, .5], [.25, .3], [.03, .85]]) { const x = Math.min(r.right - 2, Math.max(r.left + 3, r.left + r.width * a)), y = Math.min(r.bottom - 2, Math.max(r.top + 3, r.top + r.height * b)), t = top(x, y); if (t && (holds(e, t) || holds(t, e) && !link(t)) && !link(t)) return {x: x - r.left, y: y - r.top}; } return null; };

// ---- what an act made appear --------------------------------------------------------------------------------------------------
let was = new WeakSet(), wasLit = new WeakMap();
S.mark = () => { was = new WeakSet(deep().filter(e => drawn(e))); S.open = []; };
S.leave = () => { S.open = []; };
S.lure = i => { // a plain box that may yet turn out to be a list: something beside it waits to hold or show a pick
  const e = S.el(i); if (!e) return false; const w = /auto.?(complete|suggest)|type.?ahead|suggest|look.?up|drop.?down|combo|listbox|result/i;
  if (/^(off|nope|none|false|new-password)$/i.test(at(e, 'autocomplete')) || w.test(e.className + ' ' + e.id) || at(e, 'aria-controls') || at(e, 'aria-owns')) return true;
  for (let x = up(e), k = 0; x && k < 3 && !C.some(c => c.el !== e && holds(x, c.el)); x = up(x), k++) if ([...x.querySelectorAll('input[type=hidden],div,ul')].some(y => !holds(y, e) && (y.localName === 'input' || !drawn(y) && w.test(y.className + ' ' + y.id)))) return true;
  return false; };
S.consent = () => { // a window that came up after an upload and only wants a yes to the privacy notice; never offers, never one with questions in it
  const wins = deep().filter(e => drawn(e) && !was.has(e) && !away(e) && (e.matches('dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true]') || /fixed|absolute/.test(getComputedStyle(e).position)));
  const offer = /marketing|newsletter|promotion|sms|text messages|job (alerts?|recommendations?)|recommended jobs|talent (community|network|pool)|other (jobs|opportunities)/i;
  const joins = new RegExp('\\b(receiv\\w*|gets?|send(ing)?|sent|subscrib\\w*|sign(ing)? up|opt(ing)?.?in|join(ing)?|be added|contact(ed)?|e-?mail(ed)?|text(ed)?|agree to|consent to)\\b[^.;!?]{0,80}(' + offer.source + ')', 'i');  // a yes that signs up for them; a notice may say that the site shows jobs
  for (const w of wins) { let t = text(w); const inside = [w, ...deep(w)], ticks = inside.filter(x => x.matches('input[type=checkbox]')), off = [];
    // the only boxes it may hold are offers nobody has to take: those are left, or made, empty
    if (!ticks.every(x => { let l = (x.labels || [])[0] || up(x); while (l !== w && !flat(l.innerText)) l = up(l); const s = text(l); if (l === w || !offer.test(s) || x.required || at(x, 'aria-required') === 'true') return false; t = t.replace(s, ' '); if (x.checked) off.push(id(x)); return true; })) continue;
    if (t.length > 30000 || !/privacy|data (protection|processing)|personal (data|information)/i.test(t) || !/agree|consent|confirm|accept|acknowledge/i.test(t) || joins.test(t) || inside.some(x => x.matches('input:not([type=hidden]):not([type=checkbox]),select,textarea'))) continue;
    const yes = inside.filter(x => (x.localName === 'button' || role(x) === 'button') && drawn(x) && !x.disabled && /^\W*(i )?(agree|accept|confirm|consent|acknowledge)\W*$/i.test(flat(x.innerText))); if (yes.length === 1) return {yes: id(yes[0]), off}; }
  return null; };
S.cancel = () => { // the way out of a window that came up and was not agreed to
  for (const w of deep().filter(e => drawn(e) && !was.has(e) && !away(e) && e.matches('dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true]'))) {
    const no = [w, ...deep(w)].filter(x => (x.localName === 'button' || role(x) === 'button') && drawn(x) && !x.disabled), pick = no.find(x => /^\W*(cancel|no|not now|decline|disagree|i (do not|don.t) agree)\W*$/i.test(flat(x.innerText))) || no.find(x => /^\W*(close|dismiss|x|×)\W*$/i.test(flat(x.innerText) || at(x, 'aria-label'))); if (pick) return id(pick); }
  return null; };
S.loads = () => deep().some(e => (e.localName === 'progress' || role(e) === 'progressbar' || /(^|[\s_-])(progress-?bar|uploading|spinner)([\s_-]|$)/i.test(at(e, 'class'))) && !was.has(e) && drawn(e));  // something came up that shows work going on
S.above = i => { const e = S.el(i); if (!e) return ''; const h = deep().filter(x => /^(h[1-6]|legend)$/.test(x.localName) || role(x) === 'heading').filter(x => flat(x.innerText) && order(x, e) < 0); return h.slice(-2).map(x => text(x)).join(' | '); };  // the headings a box stands under
S.plainFile = i => { const e = S.el(i); return !!e && e.matches('input[type=file]') && !e.matches(':disabled') && drawn(e); };  // the browser itself shows what it holds
S.unveil = i => {  // the box is kept out of sight until the page's own "Attach resume" beside it is pressed
  const e = S.el(i); if (!e || drawn(e)) return null;
  for (let x = up(e), k = 0; x && k < 6 && x.localName !== 'form' && x !== document.body && ![...x.querySelectorAll('input[type=file]')].some(o => o !== e); x = up(x), k++) {
    const go = deep(x).filter(b => (b.localName === 'button' || role(b) === 'button' || b.localName === 'a' && /^(#.*|javascript:.*)?$/i.test(at(b, 'href'))) && drawn(b) && /^\W*(attach|upload|add|choose|select|browse)\b(?!.*\b(from|with|paste|google|drive|dropbox|linkedin|link)\b).{0,40}$/i.test(told(b)));
    if (go.length) return go.length === 1 ? id(go[0]) : null;
  } return null; };
S.noResume = () => /\bno (resume|résumé|cv)( ?(\/|or) ?(resume|résumé|cv))?( file)? (is |was |has been )?(selected|attached|uploaded|added|chosen)\b/i.test(document.body ? document.body.innerText : '');  // the page says so itself
S.listed = n => text(document.body).includes(n) || flat(document.body.innerText).includes(n);  // written on the page, not merely held by the file box
S.sends = i => {  // a file that is only chosen: it goes up when "Attach" beside it is pressed
  const e = S.el(i); if (!e || !drawn(e)) return null;
  for (let x = up(e), k = 0; x && k < 6 && x !== document.body && ![...x.querySelectorAll('input[type=file]')].some(o => o !== e); x = up(x), k++) {
    const go = deep(x).filter(b => (b.localName === 'button' || role(b) === 'button' || b.localName === 'input' && /^(button|submit)$/.test(b.type)) && drawn(b) && !b.disabled && order(e, b) < 0 && /^\W*(attach|upload)( (the |this |your )?(file|document|resume|cv))?\W*$/i.test(b.localName === 'input' ? b.value : flat(b.innerText)));
    if (go.length) return go.length === 1 ? id(go[0]) : null;
  } return null; };
S.files0 = () => { window.__files = new WeakSet(deep().filter(e => e.matches('input[type=file]'))); };
S.file1 = () => { const e = deep().find(e => e.matches('input[type=file]:not(:disabled)') && !(window.__files && window.__files.has(e))); return e ? id(e) : null; };  // a file box that was not there before
S.hasFile = (i, n) => { // this file is in this box already: it is listed there, with a button that takes it away
  const e = S.el(i); let r = up(e); for (let x = r, k = 0; x && k < 7 && x.localName !== 'form' && x !== document.body && ![...x.querySelectorAll('input[type=file]')].some(o => o !== e); x = up(x), k++) r = x;
  return !!r && deep(r).some(b => { if (b.localName !== 'button' && role(b) !== 'button' && b.localName !== 'a' || !drawn(b) || !/\b(delete|remove|clear)\b/i.test(told(b))) return false; for (let y = b, k = 0; y && k < 5 && holds(r, y); y = up(y), k++) { const t = text(y); if (t.length > 300) return false; if (t.includes(n)) return true; } return false; }); };
S.says = t => text(document.body).includes(t) || deep().some(e => e.localName === 'input' && (e.readOnly || e.matches(':disabled') || /\.(pdf|docx?|rtf|odt|txt)\s*$/i.test(e.value)) && drawn(e) && e.value.includes(t));
S.shows = n => {  // the file went up, said in another way than by its whole name: cut in the middle, by a spoken name, or by words that were not there before
  const low = n.toLowerCase(), seen = deep().filter(e => drawn(e) && !away(e));
  if (seen.some(e => [at(e, 'title'), at(e, 'aria-label')].some(t => t.toLowerCase().includes(low)))) return true;
  const own = seen.filter(e => [...e.childNodes].some(k => k.nodeType === 3 && k.data.trim())), cut = t => { const m = t.toLowerCase().match(/^(.{4,}?)\s*(?:…|\.{3})\s*(.{2,})$/); return !!m && low.startsWith(m[1]) && low.endsWith(m[2]) && m[1].length + m[2].length > 7; };
  if (own.some(e => cut(flat(e.innerText)))) return true;
  const came = own.filter(e => !was.has(e)).map(e => flat(e.innerText)).filter(t => t.length < 120), bad = /\b(fail\w*|error|invalid|unable|could ?n.t|cannot|can.t|not|no|too (large|big)|exceed\w*|unsupported|must|should|try again|please|only|max\w*|to be)\b/i;
  return !came.some(t => /\b(fail\w*|error|invalid|unable|too (large|big)|unsupported|try again)\b/i.test(t)) && came.some(t => !bad.test(t) && /\b(uploaded|attached)\b|\bupload(ing)? (is )?(complete|completed|successful|done|finished)\b/i.test(t)); };
S.drawnAll = (i, a, b) => { // the rows drawn fill all there is to scroll, from top to bottom: nothing is drawn only later
  const s = S.el(i), x = S.el(a), y = S.el(b); if (!s || !x || !y) return false; const r = box(s), p = box(x), q = box(y), h = Math.max(p.height, q.height, 12);
  return p.top - r.top + s.scrollTop < 3 * h + 60 && s.scrollHeight - (q.bottom - r.top + s.scrollTop) < 2 * h; };
S.fresh = () => { const n = deep().filter(x => drawn(x) && !was.has(x)), set = new Set(n); return n.filter(x => !set.has(up(x))); };  // all that came up, for a person who looks into a failure
const SEARCH = 'input:not([type=checkbox]):not([type=radio]):not([type=hidden]),[contenteditable=true]';
function rowsOf(root) {
  const every = [root, ...deep(root)].filter(drawn), lists = [e => /^(option|menuitem|menuitemradio|menuitemcheckbox|treeitem)$/.test(role(e)), e => e.localName === 'li' && !e.querySelector('li')];
  for (const f of lists) { let o = every.filter(f); if (!o.length) continue; if (f === lists[1] && o.some(pointer)) o = o.filter(pointer); o = o.filter(e => !/^(presentation|none|separator)$/.test(role(e))); if (o.length) return o; }
  const leaf = every.filter(e => !e.matches(SEARCH + ',button,svg,a[href]') && !near(e, 'button') && [...e.childNodes].some(n => n.nodeType === 3 && n.data.trim())); if (!leaf.length) return [];
  const row = e => { let x = e; while (up(x) && x !== root && up(x) !== root && [...up(x).children].filter(k => flat(k.innerText)).length < 2) x = up(x); return x; };
  const r = [...new Set(leaf.map(row))].filter(e => flat(e.innerText).length < 160), p = r.filter(pointer); return p.length ? p : r;
}
function monthDays(root) { const cells = [root, ...deep(root)].filter(e => drawn(e) && /^\d{1,2}$/.test(flat(e.innerText)) && ![...e.children].some(k => /^\d{1,2}$/.test(flat(k.innerText || '')))); return cells.length >= 28 && cells.length < 140 ? cells : null; }
S.popup = i => {
  const e = S.el(i), every = deep().filter(x => drawn(x) && !was.has(x) && !(e && (holds(x, e) || x === e))), set = new Set(every); let tops = every.filter(x => { const p = up(x); return !p || !set.has(p); });
  if (e) for (const x of find(e, at(e, 'aria-controls') + ' ' + at(e, 'aria-owns'))) if (drawn(x) && !tops.some(t => holds(t, x)) && at(e, 'aria-expanded') !== 'false') tops.push(x);
  // what came is an option, or lies in one (each can be sealed in a part of its own): the list it belongs to is what opened, also when its empty frame was always there
  tops = [...new Set(tops.map(t => { const o = role(t) === 'option' ? t : near(t, '[role=option]') || deep(t).find(x => role(x) === 'option'), l = o && near(up(o), '[role=listbox]'); return l && l !== t && holds(l, t) && drawn(l) && !(e && holds(l, e)) ? l : t; }))]; tops = tops.filter(t => !tops.some(x => x !== t && holds(x, t)));
  tops = tops.filter(t => !cookie(t) && !(/\bcookies\b/i.test(t.textContent) && [...t.querySelectorAll('button,[role=button]')].some(b => OKS.test(flat(b.innerText))) && t.querySelectorAll('[role=option]').length < 2));
  const hintOf = t => near(t, '[role=tooltip]') || [t, ...deep(t)].some(x => role(x) === 'tooltip' || /tool-?tip/i.test(x.getAttribute('class') || '')) || e && find(e, at(e, 'aria-describedby')).some(x => holds(t, x) && !t.querySelector('li'));  // the bubble that explains a box
  tops = tops.filter(t => !hintOf(t) || [t, ...deep(t)].some(x => /^(option|listbox|dialog|grid)$/.test(role(x))));
  const unseen = t => { for (let x = t, k = 0; x && k < 5 && x !== document.body; x = up(x), k++) { const r = box(x), s = getComputedStyle(x); if (s.overflow !== 'visible' && r.width < 3 && r.height < 3 || /^rect\((0|1)px,? (0|1)px,? (0|1)px,? (0|1)px\)$/.test(s.clip) || /^inset\((50|100)%\)$/.test(s.clipPath)) return true; } return false; };
  tops = tops.filter(t => { for (let x = t; x; x = up(x)) if (picks_(x)) return false; return ![...t.querySelectorAll('[role=listbox]')].some(picks_); });  // what is picked already, no list to pick from
  tops = tops.filter(t => !unseen(t));  // words for a screen reader only
  tops = tops.filter(t => !near(t, '[aria-live],[role=log]') || [t, ...deep(t)].some(x => /^(option|listbox)$/.test(role(x))));  // what is read out to the blind
  tops = tops.filter(t => !t.matches('[role=alert],[role=tooltip],[role=status],svg,path') && !near(t, '[role=alert]') && [...deep(t), t].filter(x => x.matches('select,textarea,' + SEARCH)).length < 4);
  const over = t => { for (let x = t; x && !(e && holds(x, e)); x = up(x)) if (/absolute|fixed/.test(getComputedStyle(x).position)) return true; return false; };
  const beside_ = t => { if (!e) return true; const a = box(near(e, 'label') || e), b = box(t), q = box(S.el(owner.get(i) ? owner.get(i).face : i) || e), gap = Math.max(b.top - Math.max(a.bottom, q.bottom), Math.min(a.top, q.top) - b.bottom); return gap < 80 && b.left < Math.max(a.right, q.right) + 40 && b.right > Math.min(a.left, q.left) - 40 || find(e, at(e, 'aria-controls') + ' ' + at(e, 'aria-owns')).some(x => holds(t, x) || holds(x, t)); };
  const plain = e && e.matches(TYPABLE) && role(e) !== 'combobox' && !['aria-haspopup', 'aria-controls', 'aria-owns', 'list'].some(k => at(e, k)), modal = t => !!near(t, 'dialog,[role=dialog],[aria-modal=true]') || !!t.querySelector('dialog,[role=dialog],[aria-modal=true]');
  if (plain) tops = tops.filter(t => beside_(t) || modal(t) || monthDays(t) || deep(t).some(monthDays));  // an announcement that slides in while one types belongs to no line of text
  tops = tops.filter(t => over(t) || beside_(t));  // what merely comes into view elsewhere is no list of this box
  tops = tops.filter(t => over(t) || ![t, ...deep(t)].some(x => x.matches(SEARCH + ',textarea,select') && (named(x) || before([x]))));
  const see = tops.map(t => { const cal = monthDays(t); return {t, cal, rows: cal ? [] : rowsOf(t)}; }).filter(x => x.cal || x.rows.length > 1 || (over(x.t) || x.rows.some(r => /^(option|menuitem|treeitem)/.test(role(r)) || r.localName === 'li' || NOTE.test(flat(r.innerText)))) && (x.rows.length || x.t.querySelector(SEARCH)));  // one new word in the flow is the pick shown, no list
  // a list whose frame is always there: only its options came, side by side. Together they are the list
  const alone = x => !x.cal && x.rows.length && !x.t.matches('[role=listbox],[role=menu],[role=dialog],dialog,ul,ol') && !x.t.querySelector('[role=listbox],[role=menu],ul,ol') && up(x.t) && up(x.t) !== document.body;
  const kin = (a, b) => up(a.t) === up(b.t) && a.t.localName === b.t.localName && (role(a.rows[0]) === role(b.rows[0]) && (role(a.rows[0]) || a.rows[0].localName === 'li') || a.rows.length + b.rows.length > 1 && b.rows.length === 1 && at(a.t, 'class') === at(b.t, 'class'));
  const whole = []; for (const x of see) { const y = alone(x) && whole.find(z => alone(z) && kin(z, x)); if (y) y.rows = [...y.rows, ...x.rows]; else whole.push({...x}); }
  const best = whole.sort((a, b) => !!b.cal - !!a.cal || b.rows.length - a.rows.length)[0]; if (!best) { S.open = []; return {open: false}; }
  tops = see.map(x => x.t); S.open = tops; const {t, cal} = best, says = r => flat(r.innerText) || text(r) /* handed in from outside its sealed part */ || flat(at(r, 'aria-label')), notes = best.rows.map(says).filter(x => NOTE.test(x)), rows = best.rows.filter(r => says(r) && !NOTE.test(says(r)));
  const every2 = tops.flatMap(x => [x, ...deep(x)]).filter(drawn), done = every2.find(x => (x.localName === 'button' || role(x) === 'button') && /^\W*(done|ok|okay|apply|confirm|set|select|save)\W*$/i.test(flat(x.innerText))), search = every2.find(x => x.matches(SEARCH) && !x.readOnly && x !== e);
  let sc = null; const seed = rows[0] || t; for (let x = seed; x && x !== document.body; x = up(x)) { const o = getComputedStyle(x).overflowY; if (x.scrollHeight > x.clientHeight + 4 && /auto|scroll/.test(o) || o === 'hidden' && x.clientHeight > 80 && x.scrollHeight > x.clientHeight + 24) { sc = x; break; } }
  const active = e && find(S.active() || e, at(S.active() || e, 'aria-activedescendant'))[0];
  const L = rows.map(lit), items = rows.map((r, k) => ({id: id(r), text: text(r) || flat(r.innerText) || flat(at(r, 'aria-label')), on: r.querySelector('input[type=radio],input[type=checkbox]') ? [...r.querySelectorAll('input[type=radio],input[type=checkbox]')].some(x => x.checked || at(x, 'aria-checked') === 'true') : at(r, 'aria-selected') === 'true' || at(r, 'aria-checked') === 'true', shape: [...r.querySelectorAll('*')].map(x => x.localName + (x.type || '')).join(' '), off: at(r, 'aria-disabled') === 'true' || r.hasAttribute('data-disabled'), hl: active ? r === active : L.length > 2 && L.filter(x => x === L[k]).length === 1, ticks: !!r.querySelector('input[type=checkbox],[role=checkbox]')}));
  return {open: true, kind: cal ? 'calendar' : items.length ? 'options' : 'note', items, note: notes.join(' '), busy: !items.length && !cal && (notes.some(x => BUSY.test(x)) || every2.some(x => x.matches('[role=progressbar],[aria-busy=true]'))), search: search ? id(search) : null, done: done ? id(done) : null, scroll: sc ? {id: id(sc), top: sc.scrollTop, more: sc.scrollTop + sc.clientHeight < sc.scrollHeight - 4} : null, root: id(t), many: at(t, 'aria-multiselectable') === 'true' || !!t.querySelector('[aria-multiselectable=true]') || items.length > 1 && items.every(x => x.ticks)};
};

// ---- calendars -------------------------------------------------------------------------------------------------------------------
const MON = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
S.years = () => { // a calendar that shows years, or the months of one, to pick from
  const root = S.open.find(t => t.isConnected && drawn(t)); if (!root) return null; const every = [root, ...deep(root)].filter(drawn), leaf = r => every.filter(e => r.test(flat(e.innerText)) && ![...e.children].some(k => r.test(flat(k.innerText || ''))) && !near(e, '[aria-disabled=true],:disabled')).map(e => ({id: id(e), t: flat(e.innerText)}));
  const ys = leaf(/^(19|20)\d\d$/), ms = leaf(/^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}\.?$/i), b = every.filter(e => e.localName === 'button' || role(e) === 'button'), name = e => flat(at(e, 'aria-label') + ' ' + at(e, 'title') + ' ' + e.innerText);
  const head = b.find(e => /\b(19|20)\d\d\b/.test(flat(e.innerText)) && !/^\d{1,2}$/.test(flat(e.innerText)) && flat(e.innerText).length < 24) || b.find(e => /(choose|select|switch|open).*year|year.*(view|picker)/i.test(name(e))), go = r => { const e = b.find(x => r.test(name(x))); return e ? id(e) : null; };
  return {years: ys.length > 5 ? ys.map(x => ({id: x.id, y: +x.t})) : [], months: ms.length > 11 ? ms.map(x => ({id: x.id, m: MON.indexOf(x.t.slice(0, 3).toLowerCase()) + 1})) : [], of: ys.length && ys.length < 6 ? +ys[0].t : +((/\b(19|20)\d\d\b/.exec(head ? flat(head.innerText) : '') || [0])[0]), head: head ? id(head) : null, prev: go(/prev|back|‹|←|«/i), next: go(/next|forward|›|→|»/i)}; };
S.calendar = () => {
  let root = S.open.find(t => t.isConnected && monthDays(t)); if (!root) return null;
  const dated = x => /\b(19|20)\d\d\b/.test(x.innerText || '') || [...x.querySelectorAll('select')].some(s => [...s.options].some(o => /^(19|20)\d\d$/.test(o.text.trim()))) || [...x.querySelectorAll('input')].some(s => /^(19|20)\d\d$/.test(s.value));
  if (!dated(root)) for (let x = up(root), k = 0; x && k < 4 && x !== document.body && !C.some(c => holds(x, c.el) && !holds(root, c.el) && c.type !== 'select' && !/^(19|20)\d\d$/.test(c.el.value || '')); x = up(x), k++) if (dated(x)) { root = x; S.open = [x, ...S.open.filter(t => !holds(x, t))]; break; }  // only the days are new: the heading stood there already
  const cells = monthDays(root), first = cells.findIndex(c => +flat(c.innerText) === 1); let end = cells.length; for (let i = first + 1; i < cells.length; i++) if (+flat(cells[i].innerText) === 1) { end = i; break; }
  const every = [root, ...deep(root)].filter(drawn), sel = every.filter(e => e.localName === 'select'), monthSel = sel.find(s => [...s.options].some(o => /^(jan|feb)/i.test(o.text.trim()))), yearSel = sel.find(s => [...s.options].some(o => /^(19|20)\d\d$/.test(o.text.trim())));
  const head = flat(words(root, e => e.localName === 'td' || e.localName === 'th' || cells.includes(e)).join(' ')), m = monthSel ? MON.indexOf(monthSel.selectedOptions[0].text.trim().slice(0, 3).toLowerCase()) : MON.indexOf(((/\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b/i.exec(head) || [''])[0]).slice(0, 3).toLowerCase()), y = yearSel ? +yearSel.selectedOptions[0].text : +((/\b(19|20)\d\d\b/.exec(head) || [0])[0]);
  const yearBox = every.find(e => e.localName === 'input' && /^(19|20)\d\d$/.test(e.value) && !e.readOnly);
  const btn = every.filter(e => (e.localName === 'button' || role(e) === 'button' || e.localName === 'a') && !cells.some(c => holds(e, c) || holds(c, e))), name = e => flat([at(e, 'aria-label'), at(e, 'title'), e.innerText].join(' ')), pick = r => { const b = btn.find(e => r.test(name(e))); return b ? id(b) : null; };
  return {y: y || (yearBox ? +yearBox.value : 0), yearBox: yearBox ? id(yearBox) : null, m: m + 1, days: cells.slice(first, end).map(c => ({id: id(c), d: +flat(c.innerText), off: !!near(c, '[aria-disabled=true],:disabled')})), next: pick(/^(?!.*year).*(next|forward|›|→)/i), prev: pick(/^(?!.*year).*(prev|back|last month|‹|←)/i), nextYear: pick(/next.*year|»/i), prevYear: pick(/(prev|last).*year|«/i), month: monthSel ? {id: id(monthSel), at: [...monthSel.options].map(o => MON.indexOf(o.text.trim().slice(0, 3).toLowerCase()) + 1)} : null, year: yearSel ? {id: id(yearSel), at: [...yearSel.options].map(o => +o.text)} : null};
};

// ---- buttons, entries, windows ----------------------------------------------------------------------------------------------------
// a button's own words; of one drawn by a component they can stand outside it, put in through a slot
const says_ = e => flat(e.innerText || e.value) || text(e) || flat(at(e, 'aria-label') || at(e, 'title') || at(e, 'alt'));
// plain words made to be pressed, when they say no less than how to apply
const BYHAND = /^\W*(apply( now| here| for this (job|role|position))?|((apply|continue|fill( (it|this|form))?( in| out)?|enter( (my|your))?( details| information)?) (manually|by hand)))\W*$/i, PRESS = 'button,input[type=submit],input[type=button],input[type=image],[role=button],a';
const soft = e => /^(span|div|p|li|label|strong|b)$/.test(e.localName) && [...e.childNodes].some(n => n.nodeType === 3 && n.data.trim()) && BYHAND.test(flat(e.innerText)) && pointer(e) && !near(e, PRESS) && !e.querySelector(PRESS);
S.buttons = () => deep().filter(e => (e.matches(PRESS) || soft(e)) && drawn(e) && !away(e) && !inPop(e)).map(e => ({id: id(e), text: says_(e).slice(0, 90), label: flat(at(e, 'aria-label')), submits: e.type === 'submit' && !!e.form, sends: e.type === 'submit' && !!e.form && !!e.form.querySelector('input[type=email],input[type=file],input[type=password],textarea'), link: e.localName === 'a', href: e.href || '', off: !!e.disabled || at(e, 'aria-disabled') === 'true', window: !!near(e, 'dialog,[role=dialog],[role=alertdialog],[aria-modal=true]')}));
const ASKS = TYPABLE + ',select,input[type=file]', looks = e => e.type === 'search' || role(e) === 'searchbox' || !!near(e, '[role=search]');
S.holdsBoxes = () => deep().some(e => e.matches(ASKS) && !looks(e) && !cookie(e));  // any at all, seen or not, usable or not: something could be sent
S.greyed = () => { const all = deep().filter(e => e.matches(ASKS + ',' + TICK) && !looks(e) && (drawn(e) || e.type === 'file' && e.disabled)), off = all.filter(e => e.matches(':disabled') || at(e, 'aria-disabled') === 'true').length; return off >= 2 && off * 2 > all.length; };  // the page holds its form shut for the moment
const ADDS = /^\W*(add|insert|another|new (?!here|user|account|member|to\b|window|tab))\b/i, JOBPART = /\b(experience|employment|(work|career|job) history|education|qualifications?|academic)\b/i, JOBASK = /\b(compan\w*|employer|organi[sz]ation|job title|title|position|role|school|universit\w*|college|institut\w*|degree|qualification|field of study)\b/i;
S.entries = () => { const out = []; gather(); const calls = e => { const t = flat(e.innerText); return /[a-z]/i.test(t) ? t : flat(at(e, 'aria-label') || at(e, 'title') || t); };  // a bare "+" is called by its spoken name
  const adds = deep().filter(e => (e.localName === 'button' || role(e) === 'button' || e.localName === 'a') && drawn(e) && !away(e) && ADDS.test(calls(e))); let asks = null;
  const plain = (x, b) => { asks = asks || new Set(S.read().map(q => q.question)); return [...x.querySelectorAll('p,div,span,strong,b,dt')].filter(g => { const t = flat(g.innerText); return t && t.length < 60 && JOBPART.test(t) && drawn(g) && order(g, b) < 0 && !g.querySelector(ASKS + ',button,p,div') && !near(g, 'label,button,a') && !/\?\s*$/.test(t) && !asks.has(bare(t)) && (+getComputedStyle(g).fontWeight >= 600 || parseFloat(getComputedStyle(g).fontSize) >= 18); }); };  // a title that is only drawn as one
  for (const b of adds) { const t = calls(b);
  const heads = x => { const hs = [...x.querySelectorAll('h1,h2,h3,h4,h5,h6,legend,[role=heading],label')].filter(g => drawn(g) && order(g, b) < 0 && flat(g.innerText) && (g.localName !== 'label' || !g.control && !at(g, 'for') && !g.querySelector(ASKS) && !C.some(c => holds(g, c.el) || !holds(c.el, g) && holds(up(g), c.el) && up(g).querySelectorAll('label').length < 2 && !holds(up(g), b)))); return hs.some(h => JOBPART.test(flat(h.innerText))) ? hs : [...hs, ...plain(x, b)].sort(order); };
  for (let x = up(b), k = 0; x && k < 7 && x !== document.body; x = up(x), k++) { const hs = heads(x); if (!hs.length) continue;
    const other = adds.some(o => o !== b && holds(x, o) && hs.some(h => order(h, o) * order(h, b) < 0 || order(o, h) < 0 && order(h, b) < 0)), later = adds.some(o => o !== b && holds(x, o) && order(b, o) < 0), near_ = hs.filter(h => JOBPART.test(flat(h.innerText))), first = near_.length === 1 && hs[0] !== near_[0] ? near_[0] : hs[0];
    const kids = C.filter(c => holds(x, c.el)), h = other || later ? hs[hs.length - 1] : first, ahead = kids.some(c => order(c.el, h) < 0), past = kids.filter(c => order(b, c.el) < 0), foreign = past.length > 0 && !past.some(c => { const q = S.read().find(q => q.id === id(c.el)); return !q || JOBASK.test(q.question); });
    const span = other || later || foreign;  // one container for several sections, or for the rest of the form too: this one lies between its title and its button
    const area = span || ahead ? [id(x), id(h), span ? id(b) : ''].join('|') : id(x); // entries that stand there already, shown as cards: each with its own button to change it, and no boxes
    const from = String(area).includes('|') || ahead ? h : null, cards = C.some(c => S.inside(area, id(c.el))) ? 0 : deep(x).filter(g => (g.localName === 'button' || role(g) === 'button' || g.localName === 'a') && drawn(g) && /^\W*(edit|modify|change)\b/i.test(calls(g)) && order(g, b) < 0 && (!from || order(from, g) < 0)).length;
    out.push({cards, add: id(b), says: t, title: flat(h.innerText), boxes: C.filter(c => S.inside(area, id(c.el))).map(c => id(c.el)), area}); break; } } return out; };
const e_ = b => b.innerText || at(b, 'aria-label');
S.around_only = (i, all) => { const e = S.el(i), rest = all.filter(k => k !== i).map(S.el).filter(Boolean); if (!e) return ''; let x = e; while (up(x) && up(x) !== document.body && !rest.some(o => holds(up(x), o))) x = up(x); return (x.innerText || '').slice(0, 1500); };  // the words of the part that is this button's alone
S.together = (i, j) => { const a = S.el(i), b = S.el(j); if (!a || !b) return 99; let x = up(a); while (x && !holds(x, b)) x = up(x); return x ? C.filter(c => holds(x, c.el)).length : 99; };  // how many boxes the smallest part around both holds
S.inside = (a, i) => { const [x, from, to] = String(a).split('|').map(k => k === '' ? null : S.el(+k)), y = S.el(i); return !!(x && y && holds(x, y) && (!from || order(from, y) < 0) && (!to || order(y, to) < 0)); };
const DOORS = /\b(sign|log)[ -]?(in|on|up)\b|\bregister\b|\bcreate\b.{0,20}\b(account|profile)\b|\bcontinue with\b|\bsso\b|^\W*(google|linked ?in|facebook|apple|microsoft|indeed)\W*$/i;
const BACK = /^\W*(close|dismiss|cancel|no|no,? thanks?|not now|maybe later|later|skip|(go )?back|return|decline|disagree|i (do not|don.t) (agree|accept)|stay.{0,20}|x)\b.{0,25}$|^[×✕✖✗\W]*$/i, ASIDE = /\b(alerts?|subscribe|newsletter|notif\w*|join|download|install|chat|share|follow|survey|feedback|learn more|read more|more info\w*|print|save|help|contact|settings|preferences|refer|app|play store|submit|send|pay|buy|delete|remove|withdraw|sign out|log ?out)\b|\b(update|change|manage|edit|review|revoke|show)\b.{0,20}\b(consent|cookies?|privacy)\b/i;  // the last: it opens the cookie notice again
S.working = () => deep().some(e => drawn(e) && (e.localName === 'progress' || role(e) === 'progressbar' || at(e, 'aria-busy') === 'true' || /(^|[\s_-])(spinner|skeleton|loader|loading|shimmer|preloader)([\s_-]|$)/i.test(at(e, 'class'))));  // the page shows, in whatever way, that more is to come
S.cover = door => { // something that lies over the page and is not the form
  gather(); const v = deep().filter(e => drawn(e) && (e.matches('dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true]') || /fixed|sticky/.test(getComputedStyle(e).position) && box(e).height > 60) && !away(e)); const out = [];
  for (const e of v) { const n = C.filter(c => holds(e, c.el) && c.type !== 'check').length, t = text(e), cookie = /cookie|consent|tracking/i.test(t) && t.length < 4000; if (n && !cookie || !cookie && !e.matches('dialog,[role=dialog],[role=alertdialog],[aria-modal=true]')) continue;
    const b = [e, ...deep(e)].filter(x => (x.localName === 'button' || role(x) === 'button' || x.localName === 'a') && drawn(x) && !near(x, '[inert]')), nm = x => flat(at(x, 'aria-label') || x.innerText || x.value); if (!cookie && b.some(x => /\bapply\b|\bauto-?fill\b|\bapplication\b/i.test(nm(x)))) continue; /* the window that offers the ways to apply */ if (door && !cookie && b.some(x => DOORS.test(nm(x)))) continue; /* the way in, once Apply was pressed */ let hit = null; const on = door && !cookie && !/are you sure|\b(discard|delete|unsaved)\b|\blose your\b/i.test(t) ? b.filter(x => nm(x) && x.localName !== 'a' && !BACK.test(nm(x)) && !ASIDE.test(nm(x))) : []; /* it came once Apply was pressed: all its buttons but those that call it off, or offer something else. One left is the way on, whatever it is called */ if (on.length === 1) { out.push(id(on[0])); continue; } for (const r of [/^\W*(reject|decline|deny|refuse)( all)?( cookies| optional.*)?\W*$/i, /^\W*(only|use|accept)? ?(strictly )?(necessary|essential)( cookies)?( only)?\W*$/i, ...(cookie ? [/^\W*(accept|allow|agree)( all)?( cookies)?\W*$|^i (agree|accept)$|^got it|^ok(ay)?$|^continue$/i, /^\W*(close|dismiss)\b.{0,30}$/i, /^\W*(save|confirm)\b.{0,25}\b(preferences?|choices?|settings|selections?)\W*$/i] : []), /^\W*(close|dismiss|no,? thanks?|not now|maybe later|skip|cancel|got it|ok(ay)?|×|✕|x)\b.{0,12}$|^[×✕✖]$/i]) if ((hit = b.find(x => r.test(nm(x))))) break;
    if (!hit && !cookie && !/are you sure|\b(discard|delete|unsaved)\b|\blose your\b/i.test(t)) { const own = b.filter(x => x.localName !== 'a'); if (own.length === 1 && nm(own[0]) && !ASIDE.test(nm(own[0])) && !DOORS.test(nm(own[0]))) hit = own[0]; }  // a notice with one button: that one, whatever it says
    if (hit) out.push(id(hit)); }
  return out; };
S.around = (a, news) => { // what a press on "Add" brought up beside its own part: the nearest part that holds both, from the button on
  const b = S.el(a), n = news.map(S.el).filter(Boolean); if (!b || !n.length) return null; let x = up(b); while (x && !n.every(e => holds(x, e))) x = up(x);
  return x && n.every(e => order(b, e) < 0) ? [id(x), id(b), ''].join('|') : null; };
S.beside = a => { // an entry that stands open already, beside the part with its "Add": the nearest part around that holds boxes, when it is of this one button and asks about a job or a school
  const b = S.el(a); if (!b) return null; let x = up(b), mine; while (x && x !== document.body && !(mine = C.filter(c => holds(x, c.el))).length) x = up(x);
  if (!x || x === document.body || mine.some(c => order(c.el, b) < 0) || S.entries().some(e => e.add !== a && holds(x, S.el(e.add)))) return null;
  const ids = mine.map(c => id(c.el)), q = S.read().filter(r => ids.includes(r.id)).map(r => r.question); return q.length > 1 && JOBASK.test(q[0]) ? id(x) : null; };
S.orphans = () => { // questions marked as needed that belong to no box we know
  const known = S.read().map(b => b.question).join(' \n '); return deep().filter(e => drawn(e) && !away(e) && !inPop(e) && !e.matches('button,a') && [...e.childNodes].some(n => n.nodeType === 3 && /[*✱]\s*$/.test(n.data) && n.data.trim().length > 3)).map(e => bare(text(e))).filter(t => t && t.length < 200 && !known.includes(t) && !/required|mandatory|indicates/i.test(t)).concat(deep().filter(e => e.localName === 'label' && drawn(e) && !away(e) && !inPop(e) && !e.control && !e.querySelector(ASKS) && (/^[*✱]/.test(text(e)) || /[*✱]$/.test(text(e)))).map(e => bare(text(e))).filter(t => t && t.length < 200 && !known.includes(t) && !/required|mandatory|indicates/i.test(t))); };
// The second count: made without the rules above, so that what they drop is still heard of. Everything one could answer and every question in the form, less what a known box stands for.
// Parts of the form that are folded shut with boxes inside: what they ask is not seen until they are opened.
S.shut = () => { const out = [], asks_ = 'input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=image]):not([type=reset]):not([type=search]),select,textarea';
  for (const e of deep()) { if (!(e.matches('[aria-expanded=false]') || e.localName === 'summary' && up(e) && !up(e).open) || !drawn(e) || !(e.localName === 'button' || e.localName === 'summary' || role(e) === 'button' || e.localName === 'a') || e.matches('[aria-haspopup]:not([aria-haspopup=false]),[role=combobox],:disabled,[aria-disabled=true]') || near(e, 'nav,[role=navigation],[role=search],[role=menu],[role=menubar],[role=toolbar],[role=combobox],header,footer,[role=banner],[role=contentinfo]') || cookie(e)) continue;
    let panel = find(e, at(e, 'aria-controls'))[0] || (e.localName === 'summary' ? up(e) : null);
    for (let x = e, k = 0; !panel && x && k < 4; x = up(x), k++) { const n = x.nextElementSibling; if (n) { panel = n; break; } }
    if (!panel || panel.matches('[role=listbox],[role=menu],[role=dialog],[role=tooltip]') || holds(panel, e) && e.localName !== 'summary') continue;
    const inside = deep(panel).filter(x => x.matches(asks_)); if (!inside.length || inside.some(drawn)) continue;
    const must = inside.some(x => x.required || at(x, 'aria-required') === 'true') || /(^|\s)[*✱]|\(required\)/i.test(panel.textContent || '');
    out.push({id: id(e), text: text(e).slice(0, 80) || told(e).slice(0, 80), must, n: inside.length}); }
  return out; };
S.tally = () => { const known = S.read(); if (!known.length) return [];
  const own = new Set(known.flatMap(b => [b.id, b.face, ...(b.options || []).flatMap(o => [o.id, o.face]), ...Object.values(b.parts || {}).flatMap(o => [o.id, o.face])]).filter(Boolean)), els = [...own].map(S.el).filter(Boolean), out = [];
  const shown = e => drawn(e) || e.matches('input[type=checkbox],input[type=radio],input[type=file],select') && [up(e), ...(e.labels || [])].some(x => x && drawn(x) && box(x).height < 200);
  const rest = e => !!near(e, 'nav,[role=navigation],[role=search],[role=dialog][aria-hidden=true],footer,[role=contentinfo],[role=menu],[role=menubar],[role=tablist],[inert]') || inPop(e) || cookie(e) || e.matches(':disabled,[aria-disabled=true],[type=search],[role=searchbox]') || e.readOnly && !!e.value || /captcha/i.test(e.name + ' ' + e.id) || e.tabIndex < 0 && e.matches('input,select,textarea,[role],[contenteditable]') && (away(e) || [up(e), up(up(e) || e)].some(x => x && els.some(k => holds(x, k)))) || (w => LEAVE.test(w) && !/[*✱＊]|\brequired\b/i.test(w) && !e.required)([told(e), at(e, 'placeholder'), ...[...(e.labels || [])].map(l => l.textContent)].join(' '));  // the page's own helpers: out of reach of the keyboard, hidden from those who listen, or beside the box they serve
  const under = e => { if (e.localName !== 'select' || drawn(e) && getComputedStyle(e).opacity !== '0' && box(e).width > 4 && box(e).height > 4) return false;  // the page's own list lies over a plain one nobody sees
    let x = up(e); for (let k = 0; x && k < 3; k++, x = up(x)) { const own_ = els.filter(y => y !== e && holds(x, y)); if (own_.length) return deep(x).filter(y => y.localName === 'select').length === 1 && known.filter(b => own_.some(y => [b.id, b.face].includes(id(y)))).length === 1; } return false; };
  const mine = e => under(e) || els.some(x => x === e || holds(x, e) || holds(e, x)) || C.some(c => c.el === e || holds(c.el, e) || holds(e, c.el) || c.face && (c.face === e || holds(c.face, e)));
  for (const e of deep()) if (e.matches('input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=image]):not([type=reset]),select,textarea,[contenteditable=""],[contenteditable=true],[role=textbox],[role=combobox],[role=checkbox],[role=radio],[role=switch],[role=spinbutton],[role=slider]') && shown(e) && !rest(e) && !mine(e)) {
    let x = e, t = ''; for (let k = 0; x && k < 5 && !(t = flat(text(x))); k++) x = up(x); out.push({what: 'box', id: id(e), tag: e.localName + ':' + (role(e) || e.type || ''), text: (told(e) || t).slice(0, 120)}); }
  let form = els[0]; while (form && !els.every(x => holds(form, x))) form = up(form); if (els.length < 3) form = near(els[0], 'form,[role=form],main') || form; if (!form) return out;
  const key = t => flat(t).replace(/\W*\brequired\b\W*$/i, '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim(), said = known.map(b => key(b.question + ' ' + (b.options || []).map(o => o.text).join(' ') + ' ' + (b.about || '') + ' ' + (b.hint || '') + ' ' + (b.more || ''))).join(' | '), heard = new Set();
  for (const e of deep(form)) { if (!/^(p|div|span|label|legend|h[1-6]|strong|b|dt|td|th|li)$/.test(e.localName) || ![...e.childNodes].some(n => n.nodeType === 3 && /\?\W{0,3}$/.test(n.data.trim()) && n.data.trim().length > 9) || !drawn(e) || away(e) || rest(e) || near(e, 'a,button,[role=button],summary,aside,[role=alert]')) continue;
    const t = text(e), k = key(t); if (/\b(already|not|don.t|no|new|existing|forgot|lost)\b.{0,30}\b(account|registered|signed up|a (user|member)|password|here)\b/i.test(t) && !/\b(have you|do you|are you)\b/i.test(t) || /^\W*(first time (here|applying|user)|not ready (to|yet)\b.{0,40}|(need|want) (more time|to (finish|continue|save) .{0,20}later))\W*$/i.test(t)) continue;  // the way to the door or a button, not the form
    if (t.length > 300 || !k || heard.has(k) || said.includes(k.slice(0, 70))) continue;
    { let x = e, near_ = false; for (let n = 0; x && n < 4 && x !== form && !near_; n++, x = up(x)) near_ = deep(x).some(y => y !== e && drawn(y) && !holds(y, e) && (y.matches('button,input,select,textarea,[role=button],[role=radio],[role=checkbox],[role=option],[tabindex="0"]') || pointer(y)) && !y.matches('a')); if (!near_) continue; }  // only told, with nothing to answer it by: a page that sums up
    heard.add(k); out.push({what: 'question', id: id(e), tag: e.localName, text: t.slice(0, 200)}); }
  return out; };
S.flag = (i, what) => { const e = S.el(i); if (e) flags.set(e, [look(e), what]); };
S.papers = i => { // the links to the terms and policies a tick is about: in its own words, else in the nearest part around it
  for (let x = S.el(i), k = 0; x && k < 16 && x !== document.body && x.localName !== 'main'; x = x.localName === 'form' ? null : up(x), k++) { const a = deep(x).filter(e => e.localName === 'a' && drawn(e) && /privacy|terms|polic|statement|conditions|notice|agreement/i.test(text(e))); if (a.length) return a.slice(0, 5).map(id); }
  return []; };
S.sign = () => C.map(c => id(c.el)).join() + '|' + flat(document.body ? document.body.innerText : '').length;
})();
