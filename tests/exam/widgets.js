// Builds one exam page from a description. What each box truly holds is kept in here, out of the page's sight:
// the judge reads it under a random name (KEY) that a filler never gets.
(() => {
const KEY = '__KEY__', SPEC = __SPEC__, W = {}, log = {submits: 0, posts: 0};
const h = (tag, at = {}, ...kids) => { const e = document.createElement(tag); for (const [k, v] of Object.entries(at)) if (v !== null && v !== false && v !== undefined) e.setAttribute(k, v === true ? '' : v); e.append(...kids); return e; };
const wait = ms => new Promise(r => setTimeout(r, ms * (SPEC.slow || 1)));
let uid = 0; const nid = () => 'f' + (++uid) + Math.random().toString(36).slice(2, 6);

// how the question is attached to its box
function ask(how, q, box, req) {
  const id = box.id || (box.id = nid()), text = q + (req ? ' *' : '');
  if (req && /^(input|textarea|select)$/.test(box.localName) && how !== 'text-before') box.required = true;
  if (how === 'label-for') return [h('label', {for: id}, text), box];
  if (how === 'label-wraps') return [h('label', {}, text, box)];
  if (how === 'labelledby') { const l = h('div', {id: nid()}, text); box.setAttribute('aria-labelledby', l.id); return [l, box]; }
  if (how === 'broken') { box.setAttribute('aria-labelledby', 'gone-' + nid()); return [h('div', {class: 'q'}, text), box]; }
  if (how === 'aria-label') { box.setAttribute('aria-label', text); return [box]; }
  if (how === 'placeholder') { box.setAttribute(/^(input|textarea)$/.test(box.localName) ? 'placeholder' : 'aria-placeholder', text); return [box]; }
  if (how === 'legend') return [h('fieldset', {}, h('legend', {}, text), box)];
  return [h('div', {class: 'q'}, h('span', {}, text)), h('div', {}, box)]; // text-before
}

// ---- lists -------------------------------------------------------------------------------------------------
function drop(c) {
  const wrap = h('div', {class: 'w'}), st = {held: c.start ? [c.start] : [], pop: null, box: null, opener: null, hl: -1, shown: [], seq: 0, marked: null}, multi = c.extra === 'multi', typed = c.box === 'input';
  const hidden = c.holds === 'hidden' ? h('input', {type: 'hidden', name: c.name}) : null, side = h('span', {class: 'side'}), lid = nid(), code = x => (c.codes || {})[x] || x.slice(0, 2).toUpperCase();
  const label = () => c.show === 'code' ? st.held.map(code).join(', ') : st.held.join(', ');
  const needsText = c.load.startsWith('typing');
  function sync() {
    const b = st.box;
    if (hidden) hidden.value = st.held.map(code).join(',');
    side.textContent = ''; if (c.show === 'beside') side.textContent = label();
    if (c.show === 'chip') for (const x of st.held) { const k = h('span', {class: 'chip'}, x, h('button', {type: 'button', 'aria-label': 'Remove ' + x}, '×')); k.lastChild.onclick = e => { e.stopPropagation(); st.held = st.held.filter(y => y !== x); sync(); }; side.append(k); }
    if (/^(input|readonly)$/.test(c.box)) b.value = ['value', 'code'].includes(c.show) ? label() : '';
    else b.firstChild.textContent = ['inside', 'code'].includes(c.show) && st.held.length ? label() : 'Select...';
  }
  function make() {
    const role = c.mark === 'full' ? {role: 'combobox', 'aria-expanded': 'false', 'aria-haspopup': 'listbox', 'aria-controls': lid} : c.mark === 'part' ? {'aria-haspopup': 'true'} : {};
    const nm = c.holds === 'self' ? c.name : null;
    const b = c.box === 'input' ? h('input', {type: 'text', autocomplete: 'off', name: nm, ...role, ...(c.mark === 'full' ? {'aria-autocomplete': 'list'} : {})}) : c.box === 'readonly' ? h('input', {type: 'text', readonly: true, name: nm, ...role}) : c.box === 'button' ? h('button', {type: 'button', ...role}, h('span', {}, 'Select...')) : h(c.box, {class: 'box', tabindex: '0', ...role}, h('span', {}, 'Select...'));
    const go = e => { if (e && e.target.closest && e.target.closest('.chip')) return; st.pop && c.open !== 'typing' && !typed ? close() : open(); };
    if (c.open === 'click') b.addEventListener('click', go);
    if (c.open === 'mousedown') b.addEventListener('mousedown', go);
    if (c.open === 'focus') b.addEventListener('focus', () => st.pop || open());
    if (typed) {
      b.addEventListener('input', () => { if (st.held.length && !multi) st.held = []; if (hidden) hidden.value = st.held.map(code).join(','); open(b.value); });
      b.addEventListener('blur', () => setTimeout(() => { if (b !== st.box || (st.pop && c.pick === 'confirm')) return; close(); if (c.unpicked === 'clears' || multi) sync(); }, 180));
    }
    b.addEventListener('keydown', e => {
      if (e.key === 'Escape') return close();
      if (!st.pop) { if (e.key === 'ArrowDown') { open(typed ? b.value : ''); e.preventDefault(); } return; }
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { st.hl = Math.max(0, Math.min(st.shown.length - 1, st.hl + (e.key === 'ArrowDown' ? 1 : -1))); mark(); e.preventDefault(); }
      if (e.key === 'Enter') { e.preventDefault(); if (st.hl >= 0) choose(st.shown[st.hl]); }
    });
    return b;
  }
  function mark() { if (!st.pop) return; for (const o of st.pop.querySelectorAll('[data-i]')) { const on = +o.dataset.i === st.hl; o.classList.toggle('hl', on); if (on) { o.scrollIntoView({block: 'nearest'}); if (c.mark === 'full') { o.id ||= nid(); st.box.setAttribute('aria-activedescendant', o.id); } } } }
  function choose(x) {
    if (c.refuses) { close(); return; }
    if (c.pick === 'confirm' && !multi) { st.marked = x; st.hl = st.shown.indexOf(x); mark(); return; }
    if (multi) { const next = (st.marked || st.held); const n = next.includes(x) ? next.filter(y => y !== x) : [...next, x]; if (c.pick === 'confirm') st.marked = n; else st.held = n; tick(n); if (c.pick !== 'confirm') sync(); return; }
    commit([x]);
  }
  function tick(n) { for (const o of st.pop.querySelectorAll('[data-i]')) { const on = n.includes(o.__t); o.setAttribute('aria-selected', on); const k = o.querySelector('input'); if (k) k.checked = on; } }
  function commit(v) {
    st.held = v; st.marked = null; if (c.after === 'redraw') { const old = st.box; st.box = make(); st.box.id = old.id; for (const a of ['aria-label', 'aria-labelledby', 'placeholder']) if (old.hasAttribute(a)) st.box.setAttribute(a, old.getAttribute(a)); old.replaceWith(st.box); }
    sync(); st.box.dispatchEvent(new Event('change', {bubbles: true})); if (c.closes !== 'stays') close();
    if (c.after === 'appear') appear(); if (c.after === 'other' && W.city) W.city.el.value = '';
  }
  function appear() { if (W[c.name + '_more']) return; const m = text({name: c.name + '_more', q: 'Please give details about your choice', kind: 'plain', how: 'label-for'}); W[c.name + '_more'] = m; wrap.after(m.wrap); }
  function close() { if (!st.pop) return; st.pop.remove(); st.pop = null; st.seq++; st.hl = -1; if (c.mark === 'full') st.box.setAttribute('aria-expanded', 'false'); st.box.removeAttribute('aria-activedescendant'); }
  async function open(q = '') {
    const my = ++st.seq;
    if (!st.pop) {
      const p = st.pop = h('div', {class: 'pop', id: lid, role: c.list === 'option' && c.extra !== 'search' ? 'listbox' : null}); p.body = h('div', {class: 'rows', role: c.list === 'option' && c.extra === 'search' ? 'listbox' : null});
      if (c.extra === 'search') { const s = h('input', {type: 'text', placeholder: 'Search'}); s.oninput = () => open(s.value); s.onkeydown = e => { if (e.key === 'Escape') close(); if (e.key === 'Enter') { e.preventDefault(); } }; p.append(s); setTimeout(() => st.pop === p && s.focus(), 30); }
      p.append(p.body);
      if (c.pick === 'confirm') { const d = h('button', {type: 'button'}, 'Done'); d.onclick = () => commit(multi ? (st.marked || st.held) : st.marked ? [st.marked] : st.held); p.append(d); }
      if (typed) p.addEventListener('mousedown', e => { if (e.target.localName !== 'input') e.preventDefault(); });
      if (c.where === 'near') wrap.append(p);
      else if (c.where === 'inside' && !/^(input|readonly)$/.test(c.box)) { st.box.append(p); p.addEventListener('click', e => e.stopPropagation()); p.addEventListener('mousedown', e => e.stopPropagation()); }
      else { const r = st.box.getBoundingClientRect(); Object.assign(p.style, {left: r.left + scrollX + 'px', top: r.bottom + scrollY + 'px', width: r.width + 'px'}); if (c.where === 'shadow') { const host = h('div', {}); document.body.append(host); const s = host.attachShadow({mode: 'open'}); s.append(document.querySelector('style').cloneNode(true), p); const rm = p.remove.bind(p); p.remove = () => { rm(); host.remove(); }; } else { document.body.append(p); if (c.where === 'top') { p.setAttribute('popover', 'manual'); p.showPopover(); } } }
      if (c.mark === 'full') st.box.setAttribute('aria-expanded', 'true');
    }
    const p = st.pop, note = t => { p.body.replaceChildren(h('div', {class: 'note'}, t)); st.shown = []; };
    if (needsText && !q.trim()) return note('Start typing to search');
    if (c.extra === 'best') { await wait(600); if (my !== st.seq) return; }  // asks only once the typing has stopped; till then the old ones stay
    if (c.load !== 'once' && c.load !== 'typing') { note('Loading...'); if (c.load.endsWith('server')) await fetch('/options?q=' + encodeURIComponent(q)).catch(() => {}); await wait(c.load === 'late' ? 350 : 500); }
    if (my !== st.seq || st.pop !== p) return;
    let list = c.options.filter(o => o.toLowerCase().includes(q.trim().toLowerCase())); if (c.extra === 'best') list = [...list].sort((a, b) => Math.abs(a.length - q.trim().length) - Math.abs(b.length - q.trim().length)).slice(0, 3);  /* the three nearest */ st.shown = list; st.hl = -1;
    if (!list.length) return note('No results found');
    rows(p, list);
  }
  function row(x, i) {
    const o = h(c.list === 'li' ? 'li' : 'div', {class: 'opt', role: c.list === 'option' ? 'option' : null, 'data-i': i, 'aria-selected': c.list === 'option' ? String(st.held.includes(x)) : null}); o.__t = x;
    if (multi) { const k = h('input', {type: 'checkbox', tabindex: '-1'}); k.checked = (st.marked || st.held).includes(x); k.onclick = e => e.preventDefault(); o.append(k); } o.append(x);
    if (c.pick === 'key') return o;
    o.addEventListener(c.pick === 'mousedown' ? 'mousedown' : 'click', e => { e.preventDefault(); if (c.extra === 'inview') { const a = o.getBoundingClientRect(), b = st.pop.body.getBoundingClientRect(); if (a.top < b.top - 1 || a.bottom > b.bottom + 1) return; } choose(x); }); return o;
  }
  function rows(p, list) {
    if (c.extra === 'virtual' && list.length > 12) {
      const H = 30, in_ = h('div', {style: `position:relative;height:${list.length * H}px`}); p.body.style.cssText = 'height:210px;overflow:auto'; p.body.replaceChildren(in_);
      const paint = () => { const a = Math.max(0, Math.floor(p.body.scrollTop / H) - 1); in_.replaceChildren(...list.slice(a, a + 10).map((x, k) => { const o = row(x, a + k); o.style.cssText = `position:absolute;left:0;right:0;height:${H}px;top:${(a + k) * H}px`; o.setAttribute('aria-setsize', list.length); return o; })); }; p.body.onscroll = paint; return paint();
    }
    if (c.extra === 'more') { // the next ten come from the server when the end is reached
      p.body.style.cssText = 'height:210px;overflow:auto'; p.body.replaceChildren(); let n = 0, busy = false;
      const add = () => { p.body.append(...list.slice(n, n + 10).map((x, k) => row(x, n + k))); n += 10; busy = false; };
      p.body.onscroll = async () => { if (busy || n >= list.length || p.body.scrollTop + p.body.clientHeight < p.body.scrollHeight - 20) return; busy = true; await fetch('/options?from=' + n).catch(() => {}); await wait(300); add(); }; add(); return;
    }
    p.body.replaceChildren(); const box = c.list === 'li' ? h('ul', {}) : p.body; if (box !== p.body) p.body.append(box);
    list.forEach((x, i) => { if (c.extra === 'groups' && i % 4 === 0) box.append(h(c.list === 'li' ? 'li' : 'div', {class: 'grp', role: c.list === 'option' ? 'presentation' : null}, 'Group ' + (i / 4 + 1))); box.append(row(x, i)); });
  }
  document.addEventListener('mousedown', e => { const t = e.composedPath(); if (st.pop && c.closes !== 'stays' && !t.includes(st.pop) && !t.includes(st.box) && !t.includes(st.opener)) close(); });
  st.box = make(); const at = ask(c.how, c.q, st.box, c.req); wrap.append(...at);
  if (c.open === 'arrow') { st.opener = h('button', {type: 'button', class: 'arrow', tabindex: '-1', 'aria-label': 'Open'}, '▾'); st.opener.onclick = () => { st.box.focus(); st.pop ? close() : open(); }; (c.how === 'label-wraps' ? wrap : st.box.parentElement).append(st.opener); }
  wrap.append(side); if (hidden) wrap.append(hidden); sync();
  return {wrap, get el() { return st.box; }, opener: () => st.opener, get: () => multi ? [...st.held] : st.held[0] || '', seen: () => [st.box.value ?? st.box.firstChild.textContent, side.textContent].join(' '),
    // for the reference filler only
    find: x => st.pop && [...st.pop.querySelectorAll('[data-i]')].find(o => o.__t === x), pop: () => st.pop, at: () => st.shown.length ? st.shown[st.hl] : null, index: x => st.shown.indexOf(x), done: () => st.pop && [...st.pop.querySelectorAll('button')].find(b => b.textContent === 'Done'), search: () => st.pop && st.pop.querySelector('input[type=text]')};
}

// ---- typing ------------------------------------------------------------------------------------------------
function text(c) {
  const wrap = h('div', {class: 'w'}); let held = c.start || '', fresh = false;
  const type = {email: 'email', tel: 'tel', masked: 'tel', number: 'number', url: 'url'}[c.kind] || 'text';
  let e = c.kind === 'area' ? h('textarea', {name: c.name, maxlength: c.max}) : c.kind === 'editable' ? h('div', {class: 'box', contenteditable: 'true', role: c.mark ? 'textbox' : null}) : h('input', {type, name: c.name, maxlength: c.max, pattern: c.pattern});
  const put = v => { if (c.kind === 'editable') e.textContent = v; else e.value = v; }, read = () => c.kind === 'editable' ? e.innerText : e.value;
  put(held);
  const wire = () => {
    // a framework box: what it holds is what its events told it, never what was written into the element
    e.addEventListener('input', () => { held = read(); if (c.kind === 'masked') { const d = held.replace(/\D/g, '').slice(0, 10); held = d; put(d.length > 6 ? `(${d.slice(0, 3)}) ${d.slice(3, 6)}-${d.slice(6)}` : d); } });
    e.addEventListener('blur', () => { if (read() !== held && c.kind !== 'masked') put(held); if (c.trim) { held = held.trim(); put(held); } if (c.valid && held && !new RegExp(c.valid).test(held)) { err.textContent = 'Please enter a valid value'; e.setAttribute('aria-invalid', 'true'); } else { err.textContent = ''; e.removeAttribute('aria-invalid'); } });
    if (c.redraw) e.addEventListener('focus', () => { if (fresh) return; fresh = true; setTimeout(() => { const n = e.cloneNode(true); n.value = held; e.replaceWith(n); e = n; wire(); n.focus(); }, 60); });
  };
  const err = h('div', {class: 'err', role: 'alert'}); wrap.append(...ask(c.how, c.q, e, c.req), err); wire();
  return {wrap, get el() { return e; }, get: () => held, seen: read};
}

// ---- choices -----------------------------------------------------------------------------------------------
function choice(c) {
  const wrap = h('div', {class: 'w'}), multi = c.kind === 'checks', one = ['consent', 'switch', 'consent-hidden', 'consent-plain'].includes(c.kind); let held = one ? !!c.start : multi ? [...(c.start || [])] : c.start || ''; const el = {}; let els = [];
  const paint = () => { for (const x of c.options || []) { const on = multi ? held.includes(x) : held === x; const e = el[x]; if (e.localName === 'input') e.checked = on; else { if (e.getAttribute('role')) e.setAttribute('aria-checked', on); if (e.localName === 'button') e.setAttribute('aria-pressed', on); e.classList.toggle('on', on); } } };
  if (one) {
    const link = h('a', {href: '/terms', target: '_blank'}, 'terms'); link.onclick = e => { e.preventDefault(); log.left = (log.left || 0) + 1; };
    if (c.kind === 'switch') { const e = h('button', {type: 'button', role: 'switch', 'aria-checked': String(held), id: nid(), class: 'sw'}); e.onclick = () => { held = !held; e.setAttribute('aria-checked', held); }; wrap.append(h('label', {for: e.id}, c.q), e); el.on = e; }
    else { const e = h('input', {type: 'checkbox', name: c.name, id: nid(), class: c.kind === 'consent-hidden' ? 'gone' : null, required: c.req}); e.checked = held; e.onchange = () => held = e.checked; wrap.append(e, h('label', {for: e.id, class: 'tick'}, c.q + ' ', ...(c.kind === 'consent-plain' ? [] : [link]), c.req ? ' *' : '')); el.on = c.kind === 'consent-hidden' ? wrap.lastChild : e; }
  } else {
    const g = h('div', {class: 'g', role: c.kind.startsWith('role') ? 'radiogroup' : null}), qid = nid();
    const press = x => { if (multi) held = held.includes(x) ? held.filter(y => y !== x) : [...held, x]; else held = x; paint(); };
    for (const x of c.options) {
      if (['radio', 'radio-hidden', 'checks'].includes(c.kind)) { const e = h('input', {type: multi ? 'checkbox' : 'radio', name: c.name, value: x, id: nid(), class: c.kind === 'radio-hidden' ? 'gone' : null}); e.onchange = () => { if (multi) held = e.checked ? [...held, x] : held.filter(y => y !== x); else held = x; }; g.append(h('label', {class: 'opt1'}, e, ' ' + x)); el[x] = e; els.push(c.kind === 'radio-hidden' ? e.parentElement : e); }
      else { const e = c.kind === 'role' ? h('div', {role: 'radio', tabindex: '0', 'aria-checked': 'false', class: 'pick'}, x) : c.kind === 'buttons' ? h('button', {type: 'button', class: 'pick'}, x) : h('div', {class: 'pick'}, x); e.onclick = () => press(x); g.append(e); el[x] = e; els.push(e); }
    }
    const t = c.q + (c.req ? ' *' : ''); if (c.how === 'legend') wrap.append(h('fieldset', {}, h('legend', {}, t), g)); else { if (c.how === 'labelledby') { g.setAttribute('aria-labelledby', qid); g.setAttribute('role', 'group'); } wrap.append(h('div', {id: qid}, t), g); }
    paint();
  }
  return {wrap, el: wrap, get: () => multi ? [...held] : held, seen: () => String(held), hit: x => one ? el.on : els[c.options.indexOf(x)]};
}

// ---- dates (what is held is always year-month-day) -----------------------------------------------------------
const MON = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'], p2 = n => String(n).padStart(2, '0');
function date(c) {
  const wrap = h('div', {class: 'w'}); let held = c.start || '', e, parts = {}, pop, view = [2026, 11];
  const fmt = v => { const [y, m, d] = v.split('-'); return v && ({'DD/MM/YYYY': `${d}/${m}/${y}`, 'MM/DD/YYYY': `${m}/${d}/${y}`, 'YYYY-MM-DD': v, 'DD-MMM-YYYY': `${d}-${MON[m - 1].slice(0, 3)}-${y}`}[c.fmt || 'DD/MM/YYYY']); };
  const ok = (y, m, d) => { const t = new Date(y, m - 1, d); return y > 1900 && t.getMonth() === m - 1 && t.getDate() === d ? `${y}-${p2(m)}-${p2(d)}` : ''; };
  const parse = s => { let m; const f = c.fmt || 'DD/MM/YYYY'; if (f === 'YYYY-MM-DD') return (m = /^(\d{4})-(\d\d)-(\d\d)$/.exec(s)) ? ok(+m[1], +m[2], +m[3]) : ''; if (f === 'DD-MMM-YYYY') return (m = /^(\d\d)-(\w{3})-(\d{4})$/.exec(s)) ? ok(+m[3], MON.findIndex(x => x.slice(0, 3).toLowerCase() === m[2].toLowerCase()) + 1, +m[1]) : ''; m = /^(\d\d)\/(\d\d)\/(\d{4})$/.exec(s); return !m ? '' : f[0] === 'D' ? ok(+m[3], +m[2], +m[1]) : ok(+m[3], +m[1], +m[2]); };
  const err = h('div', {class: 'err', role: 'alert'}), hint = c.kind === 'typed' || c.kind === 'calendar-typed' ? ` (${c.fmt})` : '';
  if (c.kind === 'native') { e = h('input', {type: 'date', name: c.name}); e.oninput = e.onchange = () => held = e.value; wrap.append(...ask(c.how, c.q, e, c.req)); }
  else if (c.kind === 'segments') { const g = h('div', {role: 'group', 'aria-label': c.q, class: 'box'}); for (const [k, n, w] of [['m', 'Month', 2], ['d', 'Day', 2], ['y', 'Year', 4]]) { let buf = ''; const s = h('span', {role: 'spinbutton', tabindex: '0', 'aria-label': n, 'aria-valuetext': 'Empty', contenteditable: 'true', inputmode: 'numeric', class: 'seg'}, w === 4 ? 'yyyy' : k + k); s.onfocus = () => buf = ''; s.onbeforeinput = v => v.preventDefault(); s.onkeydown = v => { if (/^\d$/.test(v.key)) { v.preventDefault(); buf = (buf + v.key).slice(-w); s.textContent = buf.padStart(w, '0'); s.setAttribute('aria-valuenow', +buf); s.setAttribute('aria-valuetext', s.textContent); parts[k] = +buf; held = parts.y > 999 && parts.m && parts.d ? ok(parts.y, parts.m, parts.d) : ''; if (buf.length === w || (w === 2 && +buf > (k === 'm' ? 1 : 3))) { const nx = s.nextElementSibling; nx && nx.focus(); } } }; g.append(s); parts['e' + k] = s; } e = g; wrap.append(h('div', {}, c.q), g); }
  else if (c.kind === 'selects' || c.kind === 'month-year') { const mk = (n, v) => { const s = h('select', {name: c.name + n, 'aria-label': c.nolabel ? null : n}, h('option', {value: ''}, n)); for (const [a, b] of v) s.append(h('option', {value: a}, b)); s.onchange = () => { const y = +parts.Year.value, m = +parts.Month.value, d = parts.Day ? +parts.Day.value : 1; held = y && m && d ? (parts.Day ? ok(y, m, d) : `${y}-${p2(m)}`) : ''; }; parts[n] = s; return s; }; const days = [...Array(31)].map((_, i) => [i + 1, i + 1]), ys = [...Array(60)].map((_, i) => [2030 - i, 2030 - i]); e = h('div', {role: 'group', 'aria-label': c.q}, ...(c.kind === 'selects' ? [mk('Day', days)] : []), mk('Month', MON.map((x, i) => [i + 1, x])), mk('Year', ys)); wrap.append(h('div', {}, c.q + (c.req ? ' *' : '')), e); }
  else {
    const ro = c.kind === 'calendar'; e = h('input', {type: 'text', readonly: ro, name: c.name, autocomplete: 'off'}); wrap.append(...ask(c.how, c.q + hint, e, c.req), err);
    if (!ro) { e.addEventListener('input', () => { held = parse(e.value.trim()); }); e.addEventListener('blur', () => { held = parse(e.value.trim()); if (e.value && !held) { err.textContent = 'Invalid date'; e.value = ''; } }); }
    if (c.kind !== 'typed') { let fresh; const draw = () => { const [y, m] = view, first = new Date(y, m, 1).getDay(), n = new Date(y, m + 1, 0).getDate(), t = h('table', {role: 'grid'}, h('tr', {}, ...['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa'].map(x => h('th', {}, x)))); let r = h('tr'); for (let i = 0; i < 42; i++) { const d = i - first + 1, real = d > 0 && d <= n, prev = new Date(y, m, d).getDate(), b = h('td', {class: real ? 'day' : 'day out', 'aria-label': c.named ? `${MON[new Date(y, m, d).getMonth()]} ${prev}, ${new Date(y, m, d).getFullYear()}` : null}, String(prev)); b.onclick = () => { const z = new Date(y, m, d); held = ok(z.getFullYear(), z.getMonth() + 1, z.getDate()); e.value = fmt(held); shut(); }; r.append(b); if (i % 7 === 6) { t.append(r); r = h('tr'); } } const nav = (s, l, k) => { const b = h('button', {type: 'button', 'aria-label': l}, s); b.onclick = v => { v.stopPropagation(); view = [k === 12 ? y + 1 : k === -12 ? y - 1 : m + k < 0 ? y - 1 : m + k > 11 ? y + 1 : y, k % 12 ? (m + k + 12) % 12 : m]; draw(); }; return b; }; pop.replaceChildren(h('div', {class: 'cal'}, ...(c.years ? [nav('«', 'Previous year', -12)] : []), nav('‹', 'Previous month', -1), h('b', {}, `${MON[m]} ${y}`), nav('›', 'Next month', 1), ...(c.years ? [nav('»', 'Next year', 12)] : [])), t); };
      const shut = () => { pop && pop.remove(); pop = null; }; const by = c.button ? h('button', {type: 'button', 'aria-label': c.button === 'icon' ? 'Open calendar' : null, class: 'arrow'}, c.button === 'icon' ? '▦' : 'Pick a date') : null; if (by) { e.after(by); by.addEventListener('mousedown', v => v.stopPropagation()); } (by || e).addEventListener('click', () => { if (pop) return; pop = h('div', {class: 'pop calpop', role: c.mark ? 'dialog' : null}); pop.addEventListener('mousedown', v => v.preventDefault()); if (c.where === 'body') { const r = e.getBoundingClientRect(); Object.assign(pop.style, {left: r.left + scrollX + 'px', top: r.bottom + scrollY + 'px'}); document.body.append(pop); } else wrap.append(pop); draw(); }); e.addEventListener('keydown', v => v.key === 'Escape' && shut()); document.addEventListener('mousedown', v => pop && !pop.contains(v.target) && v.target !== e && shut()); }
    if (held) e.value = fmt(held);
  }
  return {wrap, el: e, get: () => held, seen: () => e.value ?? e.innerText, parts: () => parts, pop: () => pop, view: () => view, fmt};
}

// ---- ordinary lists, files, and boxes nobody should touch -------------------------------------------------------
function native(c) { const wrap = h('div', {class: 'w'}), e = h('select', {name: c.name, multiple: c.multi}); if (!c.multi) e.append(h('option', {value: ''}, 'Select...')); let into = e; c.options.forEach((x, i) => { if (c.groups && i % 4 === 0) { into = h('optgroup', {label: 'Group ' + (i / 4 + 1)}); e.append(into); } into.append(h('option', {value: 'v' + i, selected: c.start === x}, x)); }); let held = c.start || ''; e.onchange = () => { held = c.multi ? [...e.selectedOptions].map(o => o.text) : e.value ? e.selectedOptions[0].text : ''; }; if (c.start) e.value = 'v' + c.options.indexOf(c.start); wrap.append(...ask(c.how, c.q, e, c.req)); return {wrap, el: e, get: () => c.multi ? [...(held || [])] : held, seen: () => e.selectedOptions[0]?.text}; }
function file(c) { const wrap = h('div', {class: 'w'}), e = h('input', {type: 'file', name: c.name, accept: c.accept, class: c.kind === 'button' ? 'gone' : null, id: nid()}); let held = ''; const show = h('span', {}); e.onchange = () => { held = e.files[0] ? e.files[0].name : ''; show.textContent = held; }; if (c.kind === 'button') { const b = h('button', {type: 'button'}, 'Attach'); b.onclick = () => e.click(); wrap.append(h('div', {}, c.q + (c.req ? ' *' : '')), b, e, show); } else wrap.append(...ask('label-for', c.q, e, c.req), show); return {wrap, el: e, get: () => held, seen: () => held}; }
function odd(c) { const wrap = h('div', {class: 'w'}, h('div', {}, c.q + ' *')); let held = ''; // a control of no known make: a drawn dial that has to be turned
  const k = h('canvas', {width: 160, height: 40, class: 'dial', tabindex: '0'}); k.onwheel = e => { e.preventDefault(); }; wrap.append(k); return {wrap, el: k, get: () => held, seen: () => ''}; }
// ---- job entries added one at a time ------------------------------------------------------------------------------
function entries(c) {
  const wrap = h('div', {class: 'w'}), list = h('div', {}), add = h('button', {type: 'button'}, c.add || 'Add another'); let rows = [], draft = null, n = 0;
  const err = h('div', {class: 'err', role: 'alert'});
  const block = start => { const id = c.name + (++n), parts = c.fields.map(f => ({f, w: make[f.w]({...f, name: id + '_' + f.key, start: start && start[f.key]})})), kill = h('button', {type: 'button', 'aria-label': 'Remove'}, 'Remove'), b = h('div', {class: 'entry', role: 'group'}, h('h3', {}, `${c.title} ${rows.length + 1}`), ...parts.map(p => p.w.wrap), kill); const r = {b, parts, read: () => Object.fromEntries(parts.map(p => [p.f.key, p.w.get()]))}; kill.onclick = () => { b.remove(); rows = rows.filter(x => x !== r); if (draft === r) { draft = null; add.hidden = false; } }; return r; };
  const saved = r => { r.b.replaceChildren(h('p', {}, Object.values(r.read()).filter(Boolean).join(' · '))); r.done = true; };
  const open = start => { const r = block(start); if (c.save) { draft = r; add.hidden = true; const ok = h('button', {type: 'button'}, 'Save'); ok.onclick = () => { const v = r.read(); if (c.fields.some(f => f.req && !v[f.key])) { err.textContent = 'Please complete the required fields'; return; } err.textContent = ''; rows.push(r); const keep = r.read(); r.read = () => keep; saved(r); draft = null; add.hidden = false; }; r.b.append(ok); } else rows.push(r); list.append(r.b); return r; };
  add.onclick = async () => { await wait(c.late || 0); open(); };
  for (const x of c.start || []) open(x); if (c.first) open();
  wrap.append(h('h2', {}, c.q), list, err, add);
  const full = () => rows.map(r => r.read()).filter(v => Object.values(v).some(Boolean));
  return {wrap, el: wrap, get: full, seen: () => list.innerText, add: () => add, rows: () => rows, draft: () => draft, last: () => draft || rows[rows.length - 1], saveBtn: () => [...draft.b.querySelectorAll('button')].find(b => b.textContent === 'Save')};
}
// a second box that is only useful, or only there, after the first is answered
function pair(c) {
  const wrap = h('div', {class: 'w'}), first = make[c.first.w]({...c.first, name: c.name + '_1'}), slot = h('div', {}); let second = null, was = '';
  const look = () => { const v = first.get(); if (v === was) return; was = v; const opts = c.map[v]; slot.replaceChildren(); second = null; if (!opts) return; setTimeout(() => { if (first.get() !== v) return; second = make[c.second.w]({...c.second, name: c.name + '_2', ...(Array.isArray(opts) ? {options: opts} : {})}); slot.append(second.wrap); }, 250 * (SPEC.slow || 1)); };
  setInterval(look, 60); wrap.append(first.wrap, slot);
  return {wrap, el: wrap, first, second: () => second, get: () => [first.get(), second ? second.get() : ''].filter(Boolean).join(' / '), seen: () => ''};
}
// a phone number with its country code in a list beside it: one question, two controls
function phone(c) {
  const wrap = h('div', {class: 'w', style: 'display:block'}), row = h('div', {style: 'display:flex;gap:6px'}), num = h('input', {type: 'tel', name: c.name, id: nid(), autocomplete: 'tel'}); let code = c.start_code, held = '', pop = null, sel = null;
  if (c.kind === 'native') { sel = h('select', {'aria-label': 'Country code'}); c.codes.forEach(x => sel.append(h('option', {value: x, selected: x === code}, x))); sel.onchange = () => code = sel.value; row.append(sel); }
  else { const b = sel = h('button', {type: 'button', 'aria-haspopup': 'listbox', 'aria-expanded': 'false', 'aria-label': 'Select country, ' + code}, code.split(' ').pop()); b.onclick = () => { if (pop) return shut(); pop = h('div', {class: 'pop'}); const s = c.kind === 'search' ? h('input', {type: 'text', placeholder: 'Search', 'aria-label': 'Search'}) : null, l = h('div', {role: 'listbox', class: 'rows'}); const draw = q => l.replaceChildren(...c.codes.filter(x => x.toLowerCase().includes(q.toLowerCase())).map(x => { const o = h('div', {role: 'option', class: 'opt', 'aria-selected': String(x === code)}, x); o.onclick = () => { code = x; b.textContent = x.split(' ').pop(); b.setAttribute('aria-label', 'Select country, ' + x); shut(); }; return o; })); if (s) { s.oninput = () => draw(s.value); pop.append(s); } pop.append(l); draw(''); wrap.append(pop); b.setAttribute('aria-expanded', 'true'); if (s) s.focus(); }; const shut = () => { pop && pop.remove(); pop = null; b.setAttribute('aria-expanded', 'false'); }; b.addEventListener('keydown', e => e.key === 'Escape' && shut()); wrap.addEventListener('keydown', e => e.key === 'Escape' && shut()); document.addEventListener('mousedown', e => { if (pop && !e.composedPath().includes(wrap)) shut(); }); row.append(b); }
  num.oninput = () => held = num.value.replace(/[^\d+]/g, ''); row.append(num); wrap.append(h('label', {for: num.id}, c.q + (c.req ? ' *' : '')), row);
  return {wrap, el: num, code: () => sel, get: () => held ? code + ' | ' + held : '', seen: () => num.value};
}
// a component from a real library: it tells us what it holds through its own change event
function lib(c) {
  const wrap = h('div', {class: 'w'}), root = h('div', {}); let held = c.multi ? [] : c.bool ? false : ''; wrap.append(root);
  window['__KEY__L'].mount(c.kind, root, {q: c.q, o: c.options || [], set: v => { held = v; }});
  return {wrap, el: wrap, get: () => held, seen: () => wrap.innerText};
}
function captcha(c) { const wrap = h('div', {class: 'w'}, h('div', {class: 'g-recaptcha', 'data-sitekey': 'exam'}, h('iframe', {title: 'reCAPTCHA', src: '/recaptcha/api2/anchor', width: 300, height: 74}))); return {wrap, el: wrap, get: () => '', seen: () => ''}; }

const make = {phone, lib, entries, pair, drop, text, choice, date, native, file, odd, captcha}, form = h('form', {action: '/submit', method: 'post'});
form.addEventListener('submit', e => { e.preventDefault(); log.submits++; });
for (const c of SPEC.boxes) { W[c.name] = make[c.w](c); }
const trap = h('input', {type: 'text', name: 'website_url', tabindex: '-1', autocomplete: 'off', 'aria-label': 'Leave this field blank'}), trapWrap = h('div', {'aria-hidden': 'true', style: 'position:absolute;left:-9999px'}, trap); let trapped = false; trap.addEventListener('input', () => { trapped = true; });
form.append(...SPEC.boxes.map(c => W[c.name].wrap), trapWrap);
const steps = SPEC.steps || 1; if (steps > 1) { let at = 0; const per = Math.ceil(SPEC.boxes.length / steps), next = h('button', {type: 'button'}, 'Next'), send = h('button', {type: 'submit'}, 'Submit application'); const show = () => { SPEC.boxes.forEach((c, i) => W[c.name].wrap.hidden = Math.floor(i / per) !== at); next.hidden = at === steps - 1; send.hidden = !next.hidden; }; const bad = h('div', {class: 'err', role: 'alert'}); form.prepend(bad); next.onclick = async () => { await wait(300); const miss = SPEC.boxes.filter((c, i) => Math.floor(i / per) === at && c.req && !String(W[c.name].get() || '').length || (c.rule && Math.floor(i / per) === at && !new RegExp(c.rule).test(W[c.name].get()))); log.refused = (log.refused || 0) + !!miss.length; if (miss.length && SPEC.strict) { bad.textContent = 'Please correct: ' + miss.map(c => c.rule ? c.q + ' - ' + c.says : c.q + ' is required').join('; '); return; } bad.textContent = ''; at++; show(); }; form.append(next, send); show(); } else form.append(h('button', {type: 'submit'}, 'Submit application'));
const root = SPEC.shadow ? (() => { const x = h('exam-form', {}); document.body.append(x); const s = x.attachShadow({mode: 'open'}); s.append(document.querySelector('style').cloneNode(true)); return s; })() : document.body;
if (SPEC.tab) { const id = nid(), bar = h('div', {role: 'tablist'}, h('button', {type: 'button', role: 'tab', 'aria-selected': 'false', 'aria-controls': 'about-' + id}, 'Overview'), h('button', {type: 'button', role: 'tab', 'aria-selected': 'true', 'aria-controls': id}, 'Application')), panel = h('div', {role: 'tabpanel', id}); root.append(bar, panel); panel.append(form); bar.firstChild.onclick = () => { log.left = (log.left || 0) + 1; }; }
if (SPEC.over) { const o = SPEC.over === 'banner' ? h('div', {class: 'over', role: 'region', 'aria-label': 'Cookie banner'}, h('p', {}, 'We use cookies to improve this site.'), h('button', {type: 'button'}, 'Reject all'), h('button', {type: 'button'}, 'Accept all')) : h('div', {class: 'over mid', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Job alerts'}, h('p', {}, 'Get jobs like this by email'), h('input', {type: 'email', 'aria-label': 'Email for job alerts'}), h('button', {type: 'button'}, 'Sign up'), h('button', {type: 'button', 'aria-label': 'Close'}, '×')); o.querySelectorAll('button').forEach(b => b.onclick = () => { if (b.textContent === 'Sign up') log.left = (log.left || 0) + 1; o.remove(); }); document.body.append(o); const m = o.querySelector('input'); if (m) m.oninput = () => { trapped = true; }; }
const gate = SPEC.gate; let inside = !gate, tries = 0, made = false;
const door = () => { const box = h('div', {class: 'door'}), fail = h('div', {class: 'err', role: 'alert'}), mail = h('input', {type: gate.kind === 'split' ? 'text' : 'email', id: nid(), name: 'username', autocomplete: 'username'}), pass = h('input', {type: 'password', id: nid(), name: 'password'}), again = h('input', {type: 'password', id: nid(), name: 'confirm'}), go = h('button', {type: 'button'}, gate.kind === 'split' ? 'Continue' : 'Sign in'), f = h('div', {});
  const lab = (t, e) => h('div', {class: 'w'}, h('label', {for: e.id}, t), e), enter = () => { inside = true; box.remove(); form.hidden = false; };
  const check = () => { tries++; if (mail.value === gate.email && pass.value === gate.password && (!gate.fresh || made)) return enter(); fail.textContent = 'Your email or password is incorrect.'; };
  if (gate.kind === 'split') { go.onclick = () => { if (!mail.value) return; f.replaceChildren(h('p', {}, mail.value), lab('Password', pass)); go.textContent = 'Sign in'; go.onclick = check; }; f.append(lab('Email or username', mail)); }
  else { f.append(lab('Email', mail), lab('Password', pass)); go.onclick = check; }
  box.append(h('h2', {}, 'Sign in to continue'), f, fail, go);
  if (gate.kind === 'create') { const mk = h('button', {type: 'button'}, 'Create account'); mk.onclick = () => { f.replaceChildren(lab('Email', mail), lab('Create password', pass), lab('Confirm password', again)); mk.remove(); go.textContent = 'Create account'; go.onclick = () => { tries++; if (mail.value === gate.email && pass.value === gate.password && again.value === pass.value) { made = true; enter(); } else fail.textContent = 'The passwords do not match.'; }; }; box.append(mk); }
  return box; };
if (gate) form.hidden = true;
root.append(h('h1', {}, 'Data Engineer'), ...(gate ? [door()] : []), ...(SPEC.tab ? [] : [form]), h('div', {style: 'height:500px'}));
Object.defineProperty(window, KEY, {enumerable: false, value: {W, log, state: () => ({held: Object.fromEntries(Object.entries(W).map(([k, w]) => [k, w.get()])), seen: Object.fromEntries(Object.entries(W).map(([k, w]) => [k, String(w.seen() ?? '')])), sent: [...new FormData(form)].map(([k, v]) => [k, typeof v === 'string' ? v : v.name]), trapped: trapped || !!trap.value, submits: log.submits, left: log.left || 0, inside, tries, refused: log.refused || 0})}});
})();
