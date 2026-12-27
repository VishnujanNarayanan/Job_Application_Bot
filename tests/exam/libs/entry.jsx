// Real components from widely used libraries. set() is called only from each component's own change event,
// so what is held is what the library itself believes, not what its box shows.
import $ from './jq.js';
import React, {useState, useEffect} from 'react';
import {createRoot} from 'react-dom/client';
import dayjs from 'dayjs';
import {Autocomplete, TextField, Select, MenuItem, FormControl, InputLabel, RadioGroup, Radio, FormControlLabel, FormLabel, Checkbox} from '@mui/material';
import {LocalizationProvider, DatePicker as MuiDate} from '@mui/x-date-pickers';
import {AdapterDayjs} from '@mui/x-date-pickers/AdapterDayjs';
import {Select as AntSelect, DatePicker as AntDate, Radio as AntRadio, Checkbox as AntCheckbox, Form as AntForm, Input as AntInput} from 'antd';
import RS from 'react-select';
import RSAsync from 'react-select/async';
import RSCreatable from 'react-select/creatable';
import * as RxSelect from '@radix-ui/react-select';
import * as RxRadio from '@radix-ui/react-radio-group';
import * as RxCheck from '@radix-ui/react-checkbox';
import {Listbox, ListboxButton, ListboxOptions, ListboxOption, Combobox, ComboboxInput, ComboboxOptions, ComboboxOption, Field, Label} from '@headlessui/react';
import {useCombobox} from 'downshift';
import * as RA from 'react-aria-components';
import select2 from 'select2';
import 'select2/dist/css/select2.css';
import 'jquery-ui-dist/jquery-ui.js';
import 'jquery-ui-dist/jquery-ui.css';
import '@selectize/selectize';
import '@selectize/selectize/dist/css/selectize.css';
if (!$.fn.select2) select2(window, $);

const iso = d => d && d.isValid() ? d.format('YYYY-MM-DD') : '', vals = o => o.map(x => ({value: 'id-' + x, label: x})), has = (o, q) => o.filter(x => x.toLowerCase().includes((q || '').toLowerCase()));
const R = {
  'mui-autocomplete': ({q, o, set}) => <Autocomplete options={o} onChange={(e, v) => set(v || '')} renderInput={p => <TextField {...p} label={q} required />} />,
  'mui-autocomplete-many': ({q, o, set}) => <Autocomplete multiple disableCloseOnSelect options={o} onChange={(e, v) => set(v)} renderInput={p => <TextField {...p} label={q} />} />,
  'mui-autocomplete-server': ({q, o, set}) => { const [l, sl] = useState([]), [t, st] = useState(''), [b, sb] = useState(false); useEffect(() => { if (!t) return sl([]); sb(true); const k = setTimeout(() => { sl(has(o, t)); sb(false); }, 500); return () => clearTimeout(k); }, [t]); return <Autocomplete options={l} loading={b} filterOptions={x => x} onInputChange={(e, v) => st(v)} onChange={(e, v) => set(v || '')} noOptionsText="Type to search" renderInput={p => <TextField {...p} label={q} />} />; },
  'mui-select': ({q, o, set}) => { const [v, s] = useState(''); return <FormControl fullWidth><InputLabel id="ms">{q}</InputLabel><Select labelId="ms" label={q} value={v} onChange={e => { s(e.target.value); set(o[e.target.value]); }}>{o.map((x, i) => <MenuItem key={x} value={i}>{x}</MenuItem>)}</Select></FormControl>; },
  'mui-date': ({q, set}) => <LocalizationProvider dateAdapter={AdapterDayjs}><MuiDate label={q} format="DD/MM/YYYY" onChange={v => set(iso(v))} /></LocalizationProvider>,
  'mui-radio': ({q, o, set}) => <FormControl><FormLabel id="mr">{q}</FormLabel><RadioGroup aria-labelledby="mr" onChange={e => set(e.target.value)}>{o.map(x => <FormControlLabel key={x} value={x} control={<Radio />} label={x} />)}</RadioGroup></FormControl>,
  'mui-checkbox': ({q, set}) => <FormControlLabel control={<Checkbox onChange={e => set(e.target.checked)} />} label={q} />,
  'mui-text': ({q, set}) => { const [v, s] = useState(''); return <TextField label={q} value={v} onChange={e => { s(e.target.value); set(e.target.value); }} />; },
  'antd-select': ({q, o, set}) => <AntForm layout="vertical"><AntForm.Item label={q} name="as"><AntSelect style={{width: 300}} options={vals(o)} onChange={(v, x) => set(x.label)} /></AntForm.Item></AntForm>,
  'antd-select-search': ({q, o, set}) => <AntForm layout="vertical"><AntForm.Item label={q} name="aq"><AntSelect showSearch optionFilterProp="label" style={{width: 300}} options={vals(o)} onChange={(v, x) => set(x.label)} /></AntForm.Item></AntForm>,
  'antd-select-many': ({q, o, set}) => <AntForm layout="vertical"><AntForm.Item label={q} name="am"><AntSelect mode="multiple" optionFilterProp="label" style={{width: 400}} options={vals(o)} onChange={(v, x) => set(x.map(y => y.label))} /></AntForm.Item></AntForm>,
  'antd-date': ({q, set}) => <AntForm layout="vertical"><AntForm.Item label={q} name="ad"><AntDate format="DD/MM/YYYY" onChange={v => set(iso(v))} /></AntForm.Item></AntForm>,
  'antd-radio': ({q, o, set}) => <AntForm layout="vertical"><AntForm.Item label={q} name="ar"><AntRadio.Group options={o} optionType="button" onChange={e => set(e.target.value)} /></AntForm.Item></AntForm>,
  'antd-checkbox': ({q, set}) => <AntCheckbox onChange={e => set(e.target.checked)}>{q}</AntCheckbox>,
  'antd-text': ({q, set}) => <AntForm layout="vertical"><AntForm.Item label={q} name="at"><AntInput onChange={e => set(e.target.value)} /></AntForm.Item></AntForm>,
  'react-select': ({q, o, set}) => <><label htmlFor="rs1">{q}</label><RS inputId="rs1" options={vals(o)} onChange={v => set(v ? v.label : '')} /></>,
  'react-select-body': ({q, o, set}) => <><div id="rs2l">{q}</div><RS aria-labelledby="rs2l" menuPortalTarget={document.body} isSearchable={false} options={vals(o)} onChange={v => set(v ? v.label : '')} /></>,
  'react-select-many': ({q, o, set}) => <><label htmlFor="rs3">{q}</label><RS inputId="rs3" isMulti options={vals(o)} onChange={v => set(v.map(x => x.label))} /></>,
  'react-select-server': ({q, o, set}) => <><label htmlFor="rs4">{q}</label><RSAsync inputId="rs4" loadOptions={t => new Promise(r => setTimeout(() => r(vals(has(o, t))), 600))} onChange={v => set(v ? v.label : '')} /></>,
  'react-select-creatable': ({q, o, set}) => <><label htmlFor="rs5">{q}</label><RSCreatable inputId="rs5" options={vals(o)} onChange={v => set(v ? (v.__isNew__ ? 'NEW ' : '') + v.label : '')} /></>,
  'radix-select': ({q, o, set}) => <><label htmlFor="rx1">{q}</label><RxSelect.Root onValueChange={set}><RxSelect.Trigger id="rx1"><RxSelect.Value placeholder="Select..." /></RxSelect.Trigger><RxSelect.Portal><RxSelect.Content style={{background: '#fff', border: '1px solid'}}><RxSelect.Viewport>{o.map(x => <RxSelect.Item key={x} value={x}><RxSelect.ItemText>{x}</RxSelect.ItemText></RxSelect.Item>)}</RxSelect.Viewport></RxSelect.Content></RxSelect.Portal></RxSelect.Root></>,
  'radix-radio': ({q, o, set}) => <><div id="rx2">{q}</div><RxRadio.Root aria-labelledby="rx2" onValueChange={set}>{o.map(x => <div key={x}><RxRadio.Item id={'rx' + x} value={x} style={{width: 18, height: 18}}><RxRadio.Indicator>•</RxRadio.Indicator></RxRadio.Item><label htmlFor={'rx' + x}>{x}</label></div>)}</RxRadio.Root></>,
  'radix-checkbox': ({q, set}) => <><RxCheck.Root id="rx3" onCheckedChange={v => set(v === true)} style={{width: 18, height: 18}}><RxCheck.Indicator>✓</RxCheck.Indicator></RxCheck.Root><label htmlFor="rx3">{q}</label></>,
  'headless-listbox': ({q, o, set}) => { const [v, s] = useState(null); return <Field><Label>{q}</Label><Listbox value={v} onChange={x => { s(x); set(x); }}><ListboxButton>{v || 'Select...'}</ListboxButton><ListboxOptions anchor="bottom" style={{background: '#fff', border: '1px solid'}}>{o.map(x => <ListboxOption key={x} value={x}>{x}</ListboxOption>)}</ListboxOptions></Listbox></Field>; },
  'headless-combobox': ({q, o, set}) => { const [v, s] = useState(null), [t, st] = useState(''); return <Field><Label>{q}</Label><Combobox value={v} onChange={x => { s(x); set(x || ''); }} onClose={() => st('')}><ComboboxInput displayValue={x => x || ''} onChange={e => st(e.target.value)} /><ComboboxOptions style={{border: '1px solid'}}>{has(o, t).map(x => <ComboboxOption key={x} value={x}>{x}</ComboboxOption>)}</ComboboxOptions></Combobox></Field>; },
  'downshift': ({q, o, set}) => { const [l, sl] = useState(o), c = useCombobox({items: l, onInputValueChange: e => sl(has(o, e.inputValue)), onSelectedItemChange: e => set(e.selectedItem || '')}); return <div><label {...c.getLabelProps()}>{q}</label><input {...c.getInputProps()} /><ul {...c.getMenuProps()}>{c.isOpen && l.map((x, i) => <li key={x} {...c.getItemProps({item: x, index: i})}>{x}</li>)}</ul></div>; },
  'aria-select': ({q, o, set}) => <RA.Select onSelectionChange={k => set(String(k))}><RA.Label>{q}</RA.Label><RA.Button><RA.SelectValue /></RA.Button><RA.Popover style={{background: '#fff', border: '1px solid', overflow: 'auto'}}><RA.ListBox>{o.map(x => <RA.ListBoxItem key={x} id={x}>{x}</RA.ListBoxItem>)}</RA.ListBox></RA.Popover></RA.Select>,
  'aria-combobox': ({q, o, set}) => <RA.ComboBox onSelectionChange={k => set(k ? String(k) : '')}><RA.Label>{q}</RA.Label><div><RA.Input /><RA.Button>▾</RA.Button></div><RA.Popover style={{background: '#fff', border: '1px solid', overflow: 'auto'}}><RA.ListBox>{o.map(x => <RA.ListBoxItem key={x} id={x}>{x}</RA.ListBoxItem>)}</RA.ListBox></RA.Popover></RA.ComboBox>,
  'aria-date': ({q, set}) => <RA.I18nProvider locale="en-GB"><RA.DateField onChange={v => set(v ? v.toString() : '')}><RA.Label>{q}</RA.Label><RA.DateInput style={{display: 'flex', border: '1px solid', width: 200}}>{s => <RA.DateSegment segment={s} />}</RA.DateInput></RA.DateField></RA.I18nProvider>,
};
const lab = (root, q, tag, at) => { const l = $('<label>').text(q).attr('for', at.id), e = $(tag).attr(at); $(root).append(l, $('<div>').append(e)); return e; }, opts = (e, o, blank) => { if (blank) e.append(new Option('', '')); o.forEach(x => e.append(new Option(x, 'id-' + x))); };
const J = {
  'select2': (root, {q, o, set}) => { const e = lab(root, q, '<select>', {id: 's21'}); opts(e, o, true); e.select2({width: 300, placeholder: 'Select...'}).on('change', () => set(e.find(':selected').text())); },
  'select2-many': (root, {q, o, set}) => { const e = lab(root, q, '<select multiple>', {id: 's22'}); opts(e, o); e.select2({width: 300}).on('change', () => set(e.find(':selected').toArray().map(x => x.text))); },
  'select2-server': (root, {q, o, set}) => { const e = lab(root, q, '<select>', {id: 's23'}); e.select2({width: 300, placeholder: 'Select...', minimumInputLength: 2, ajax: {delay: 200, transport: (p, ok) => { setTimeout(() => ok(has(o, p.data.term || p.data.q)), 400); return {abort() {}}; }, processResults: d => ({results: d.map(x => ({id: 'id-' + x, text: x}))})}}).on('change', () => set(e.find(':selected').text())); },
  'jqueryui-autocomplete': (root, {q, o, set}) => { const e = lab(root, q, '<input>', {id: 'jq1'}); e.autocomplete({source: o, select: (x, u) => set(u.item.value), change: (x, u) => { if (!u.item) { e.val(''); set(''); } }}); },
  'jqueryui-date': (root, {q, set}) => { const e = lab(root, q, '<input readonly>', {id: 'jq2'}); e.datepicker({dateFormat: 'dd/mm/yy', changeMonth: true, changeYear: true, onSelect: () => set(dayjs(e.datepicker('getDate')).format('YYYY-MM-DD'))}); },
  'selectize': (root, {q, o, set}) => { const e = lab(root, q, '<select>', {id: 'sz1'}); opts(e, o, true); e.selectize({onChange: v => set(v.replace(/^id-/, ''))}); },
};
window.__KEY__L = {names: [...Object.keys(R), ...Object.keys(J)], mount: (id, root, p) => { if (J[id]) return requestAnimationFrame(() => J[id](root, p)); const C = R[id]; createRoot(root).render(<C {...p} />); }};
