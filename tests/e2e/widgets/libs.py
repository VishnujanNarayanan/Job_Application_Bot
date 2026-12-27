"""Real dropdown and calendar libraries, each drawn as a form a company might make."""
J = "https://cdn.jsdelivr.net/npm/"
OPT = ["Less than 1 year", "2 years", "5 years", "More than 10 years"]
O = "".join(f"<option>{o}</option>" for o in ["", *OPT])
OL = str([{"value": str(i), "label": o} for i, o in enumerate(OPT)])


def _lib(css, js, body, run):
    return "".join(f"<link rel=stylesheet href='{J}{c}'>" for c in css) + f"<form style='padding:20px'>{body}</form>" + "".join(f"<script src='{J}{s}'></script>" for s in js) + f"<script>{run}</script>"


def _react(imports, el):
    return f"<form style='padding:20px'><div><div>QQ</div><div id=r></div></div></form><script type=module>import React from 'https://esm.sh/react@18.3.1';import {{createRoot}} from 'https://esm.sh/react-dom@18.3.1/client';{imports};const h=React.createElement;createRoot(document.getElementById('r')).render({el});</script>"


D18 = "?deps=react@18.3.1,react-dom@18.3.1"
SEL = f"<label for=s>QQ</label><select id=s>{O}</select>"
INP = "<label for=s>QQ</label><input id=s>"
JQ = "jquery@3.7.1/dist/jquery.min.js"
LISTS = {
    "select2": _lib(["select2@4.0.13/dist/css/select2.min.css"], [JQ, "select2@4.0.13/dist/js/select2.min.js"], SEL, "$('#s').select2({width:300,placeholder:'Pick one'})"),
    "react-select": _react(f"import S from 'https://esm.sh/react-select@5.8.0{D18}'", f"h(S,{{options:{OL}}})"),
    "antd": _react(f"import {{Select}} from 'https://esm.sh/antd@5.20.0{D18}'", f"h(Select,{{options:{OL},style:{{width:300}},placeholder:'Select'}})"),
    "choices.js": _lib(["choices.js@10.2.0/public/assets/styles/choices.min.css"], ["choices.js@10.2.0/public/assets/scripts/choices.min.js"], SEL, "new Choices('#s')"),
    "tom-select": _lib(["tom-select@2.3.1/dist/css/tom-select.css"], ["tom-select@2.3.1/dist/js/tom-select.complete.min.js"], SEL, "new TomSelect('#s')"),
    "slim-select": _lib(["slim-select@2.8.2/dist/slimselect.css"], ["slim-select@2.8.2/dist/slimselect.min.js"], SEL, "new SlimSelect({select:'#s'})"),
    "chosen": _lib(["chosen-js@1.8.7/chosen.min.css"], [JQ, "chosen-js@1.8.7/chosen.jquery.min.js"], SEL, "$('#s').chosen({width:'300px'})"),
    "semantic-ui": _lib(["semantic-ui-css@2.5.0/semantic.min.css"], [JQ, "semantic-ui-css@2.5.0/semantic.min.js"], f"<label>QQ</label><select id=s class='ui dropdown'>{O}</select>", "$('#s').dropdown()"),
    "mui-select": _react(f"import S from 'https://esm.sh/@mui/material@5.16.7/Select{D18}';import M from 'https://esm.sh/@mui/material@5.16.7/MenuItem{D18}'", f"h(S,{{defaultValue:'',style:{{width:300}}}},{OL}.map(o=>h(M,{{key:o.value,value:o.value}},o.label)))"),
    "mui-autocomplete": _react(f"import A from 'https://esm.sh/@mui/material@5.16.7/Autocomplete{D18}';import T from 'https://esm.sh/@mui/material@5.16.7/TextField{D18}'", f"h(A,{{options:{OL},style:{{width:300}},renderInput:p=>h(T,p)}})"),
    "headlessui": _react(f"import {{Listbox as L}} from 'https://esm.sh/@headlessui/react@1.7.19{D18}'", f"h(()=>{{const[v,s]=React.useState(null);return h(L,{{value:v,onChange:s}},h(L.Button,null,v?v.label:'Choose…'),h(L.Options,null,{OL}.map(o=>h(L.Option,{{key:o.value,value:o}},o.label))))}})"),
    "own divs, no roles": f"<form style='padding:20px'><p>QQ</p><div id=b style='border:1px solid;width:300px;cursor:pointer'>Select…</div><div id=m style='display:none'>{''.join(f'<div class=x style=cursor:pointer>{o}</div>' for o in OPT)}</div></form><script>b.onclick=()=>setTimeout(()=>m.style.display='block',300);document.querySelectorAll('.x').forEach(x=>x.onclick=()=>{{b.textContent=x.textContent;m.style.display='none'}})</script>",
}
DATES = {
    "flatpickr": _lib(["flatpickr@4.6.13/dist/flatpickr.min.css"], ["flatpickr@4.6.13/dist/flatpickr.min.js"], INP, "flatpickr('#s')"),
    "react-datepicker": _react(f"import D from 'https://esm.sh/react-datepicker@6.9.0{D18}';document.head.insertAdjacentHTML('beforeend','<link rel=stylesheet href={J}react-datepicker@6.9.0/dist/react-datepicker.css>')", "h(()=>{const[v,s]=React.useState(null);return h(D,{selected:v,onChange:s})})"),
    "jquery-ui": _lib(["jquery-ui@1.13.3/dist/themes/base/jquery-ui.min.css"], [JQ, "jquery-ui@1.13.3/dist/jquery-ui.min.js"], INP, "$('#s').datepicker({changeMonth:true,changeYear:true})"),
    "bootstrap-datepicker": _lib(["bootstrap@4.6.2/dist/css/bootstrap.min.css", "bootstrap-datepicker@1.10.0/dist/css/bootstrap-datepicker.min.css"], [JQ, "bootstrap-datepicker@1.10.0/dist/js/bootstrap-datepicker.min.js"], INP, "$('#s').datepicker({format:'dd/mm/yyyy'})"),
    "air-datepicker": _lib(["air-datepicker@3.5.3/air-datepicker.css"], ["air-datepicker@3.5.3/air-datepicker.js"], INP, "new AirDatepicker('#s',{locale:{days:['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'],daysShort:['Su','Mo','Tu','We','Th','Fr','Sa'],daysMin:['Su','Mo','Tu','We','Th','Fr','Sa'],months:['January','February','March','April','May','June','July','August','September','October','November','December'],monthsShort:['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'],today:'Today',clear:'Clear',dateFormat:'dd.MM.yyyy',firstDay:0}})"),
    "pikaday": _lib(["pikaday@1.8.2/css/pikaday.css"], ["pikaday@1.8.2/pikaday.js"], INP, "new Pikaday({field:document.getElementById('s')})"),
    "vanillajs-datepicker": _lib(["vanillajs-datepicker@1.3.4/dist/css/datepicker.min.css"], ["vanillajs-datepicker@1.3.4/dist/js/datepicker-full.min.js"], INP, "new Datepicker(document.getElementById('s'),{format:'dd M yyyy'})"),
    "antd-date": _react(f"import {{DatePicker}} from 'https://esm.sh/antd@5.20.0{D18}'", "h(DatePicker)"),
    "litepicker": _lib([], ["litepicker@2.0.12/dist/litepicker.js"], INP, "new Litepicker({element:document.getElementById('s')})"),
}
#: Built on these; every other one is unseen until the filler is done.
BUILT_ON = {"select2", "react-select", "own divs, no roles", "flatpickr", "react-datepicker"}
