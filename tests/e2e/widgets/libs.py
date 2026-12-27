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
    "litepicker": _lib([], ["litepicker@2.0.12/dist/litepicker.js"], INP, "new Litepicker({element:document.getElementById('s')})"),
}
#: Built on these; every other one is unseen until the filler is done.
BUILT_ON = set(LISTS) | set(DATES)
AJ = ["react@18.3.1/umd/react.production.min.js", "react-dom@18.3.1/umd/react-dom.production.min.js", "dayjs@1.11.13/dayjs.min.js", "antd@5.20.0/dist/antd.min.js"]
VUE = "<form style='padding:20px'><div><p>QQ</p><div id=r></div></div></form>"
LISTS |= {
    "antd": _lib([], AJ, "<div><p>QQ</p><div id=r></div></div>", f"ReactDOM.createRoot(document.getElementById('r')).render(React.createElement(antd.Select,{{options:{OL},style:{{width:300}},placeholder:'Select'}}))"),
    "element-plus": _lib(["element-plus@2.8.0/dist/index.css"], ["vue@3.4.38/dist/vue.global.prod.js", "element-plus@2.8.0/dist/index.full.min.js"], "<div><p>QQ</p><div id=r></div></div>", f"Vue.createApp({{data:()=>({{v:'',o:{OL}}}),template:'<el-select v-model=\"v\" style=\"width:300px\"><el-option v-for=\"x in o\" :key=\"x.value\" :label=\"x.label\" :value=\"x.value\"/></el-select>'}}).use(ElementPlus).mount('#r')"),
    "selectize": _lib(["@selectize/selectize@0.15.2/dist/css/selectize.default.css"], [JQ, "@selectize/selectize@0.15.2/dist/js/selectize.min.js"], SEL, "$('#s').selectize()"),
    "nice-select2": _lib(["nice-select2@2.2.0/dist/css/nice-select2.css"], ["nice-select2@2.2.0/dist/js/nice-select2.js"], SEL, "NiceSelect.bind(document.getElementById('s'))"),
    "bootstrap-select": _lib(["bootstrap@4.6.2/dist/css/bootstrap.min.css", "bootstrap-select@1.13.18/dist/css/bootstrap-select.min.css"], [JQ, "bootstrap@4.6.2/dist/js/bootstrap.bundle.min.js", "bootstrap-select@1.13.18/dist/js/bootstrap-select.min.js"], SEL, "$('#s').selectpicker()"),
    "vue-multiselect": _lib(["vue-multiselect@3.0.0/dist/vue-multiselect.css"], ["vue@3.4.38/dist/vue.global.prod.js", "vue-multiselect@3.0.0/dist/vue-multiselect.umd.min.js"], "<div><p>QQ</p><div id=r></div></div>", f"const V=window['vue-multiselect'];Vue.createApp({{components:{{M:V.default||V}},data:()=>({{v:null,o:{OL}}}),template:'<M v-model=\"v\" :options=\"o\" label=\"label\" track-by=\"value\"/>'}}).mount('#r')"),
}
DATES |= {
    "antd-date": _lib([], AJ, "<div><p>QQ</p><div id=r></div></div>", "ReactDOM.createRoot(document.getElementById('r')).render(React.createElement(antd.DatePicker))"),
    "element-plus-date": _lib(["element-plus@2.8.0/dist/index.css"], ["vue@3.4.38/dist/vue.global.prod.js", "element-plus@2.8.0/dist/index.full.min.js"], "<div><p>QQ</p><div id=r></div></div>", "Vue.createApp({data:()=>({v:''}),template:'<el-date-picker v-model=\"v\" type=\"date\"/>'}).use(ElementPlus).mount('#r')"),
    "tempus-dominus": _lib(["@eonasdan/tempus-dominus@6.9.4/dist/css/tempus-dominus.min.css"], ["@popperjs/core@2.11.8/dist/umd/popper.min.js", "@eonasdan/tempus-dominus@6.9.4/dist/js/tempus-dominus.min.js"], INP, "new tempusDominus.TempusDominus(document.getElementById('s'),{display:{components:{clock:false}}})"),
}


BUILT_ON = set(LISTS) | set(DATES)  # all seen by now (2026-12-27); below, the third unseen set
R = "import {%s} from '%s'"
XD = "https://esm.sh/"
AV = "<div><p>QQ</p><div id=r></div></div>"
VUEJS = "vue@3.4.38/dist/vue.global.prod.js"
NEW_DATES = {
    "daterangepicker": _lib(["daterangepicker@3.1.0/daterangepicker.css"], [JQ, "moment@2.30.1/min/moment.min.js", "daterangepicker@3.1.0/daterangepicker.js"], INP, "$('#s').daterangepicker({singleDatePicker:true,autoUpdateInput:true})"),
    "materialize": _lib(["materialize-css@1.0.0/dist/css/materialize.min.css"], ["materialize-css@1.0.0/dist/js/materialize.min.js"], INP, "M.Datepicker.init(document.querySelectorAll('#s'))"),
    "gijgo": _lib(["gijgo@1.9.14/css/gijgo.min.css"], [JQ, "gijgo@1.9.14/js/gijgo.min.js"], INP, "$('#s').datepicker()"),
    "zebra": _lib(["zebra_datepicker@2.2.2/dist/css/default/zebra_datepicker.min.css"], [JQ, "zebra_datepicker@2.2.2/dist/zebra_datepicker.min.js"], INP, "$('#s').Zebra_DatePicker()"),
    "vuepic": _lib(["@vuepic/vue-datepicker@8.8.1/dist/main.css"], [VUEJS, "@vuepic/vue-datepicker@8.8.1/dist/vue-datepicker.iife.js"], AV, "Vue.createApp({components:{D:VueDatePicker},data:()=>({v:null}),template:'<D v-model=\"v\" :enable-time-picker=\"false\"/>'}).mount('#r')"),
    "duet": f"<link rel=stylesheet href='{J}@duetds/date-picker@1.4.0/dist/duet/themes/default.css'><script type=module src='{J}@duetds/date-picker@1.4.0/dist/duet/duet.esm.js'></script><form style='padding:20px'><label for=s>QQ</label><duet-date-picker identifier=s></duet-date-picker></form>",
    "react-date-picker": _react(f"import D from 'https://esm.sh/react-date-picker@11.0.0{D18}';document.head.insertAdjacentHTML('beforeend','<link rel=stylesheet href={J}react-date-picker@11.0.0/dist/DatePicker.css><link rel=stylesheet href={J}react-calendar@5.0.0/dist/Calendar.css>')", "h(()=>{const[v,s]=React.useState(null);return h(D,{value:v,onChange:s})})"),
    "jsuites": _lib(["jsuites@5.6.0/dist/jsuites.min.css"], ["jsuites@5.6.0/dist/jsuites.min.js"], INP, "jSuites.calendar(document.getElementById('s'),{format:'DD/MM/YYYY'})"),
    "three lists": "<form style='padding:20px'><fieldset><legend>QQ</legend><select aria-label=Day><option>Day</option>" + "".join(f"<option>{i}</option>" for i in range(1, 32)) + "</select><select aria-label=Month><option>Month</option>" + "".join(f"<option>{m}</option>" for m in "January February March April May June July August September October November December".split()) + "</select><select aria-label=Year><option>Year</option>" + "".join(f"<option>{y}</option>" for y in range(2020, 2031)) + "</select></fieldset></form>",
}
YN = ["Yes", "No"]
MANY = ["Python", "SQL", "Java", "Go"]
_own = "<style>.b{display:inline-block;border:1px solid #999;padding:6px 14px;margin:3px;cursor:pointer}.on{background:#05f;color:#fff}.h{position:absolute;opacity:0;width:0;height:0}</style><form style='padding:20px'>%s</form><script>%s</script>"
#: name: (page, the answer, a script that says what the page itself holds)
CHOICES = {
    "radio, legend": (_own % ("<fieldset><legend>QQ</legend><label><input type=radio name=a value=Yes> Yes</label><label><input type=radio name=a value=No> No</label></fieldset>", ""), "No", "[...document.querySelectorAll(':checked')].map(x=>x.value)"),
    "radio drawn by its label": (_own % ("<p>QQ</p><div><input class=h type=radio name=a id=y value=Yes><label class=b for=y>Yes</label><input class=h type=radio name=a id=n value=No><label class=b for=n>No</label></div>", ""), "Yes", "[...document.querySelectorAll(':checked')].map(x=>x.value)"),
    "ticks, several": (_own % ("<div><p>QQ</p>" + "".join(f"<div><input type=checkbox id=c{i} value={m}><label for=c{i}>{m}</label></div>" for i, m in enumerate(MANY)) + "</div>", ""), ["Python", "SQL"], "[...document.querySelectorAll(':checked')].map(x=>x.value)"),
    "roles only": (_own % ("<div role=radiogroup aria-labelledby=q><span id=q>QQ</span><div><div role=radio tabindex=0 aria-checked=false class=b>Yes</div><div role=radio tabindex=0 aria-checked=false class=b>No</div></div></div>", "document.querySelectorAll('[role=radio]').forEach(x=>x.onclick=()=>{document.querySelectorAll('[role=radio]').forEach(y=>y.setAttribute('aria-checked',y===x))})"), "No", "[...document.querySelectorAll('[aria-checked=true]')].map(x=>x.innerText)"),
    "plain buttons": (_own % ("<div><div>QQ</div><div><button type=button class=b>Yes</button><button type=button class=b>No</button></div></div>", "document.querySelectorAll('.b').forEach(x=>x.onclick=()=>{document.querySelectorAll('.b').forEach(y=>y.classList.toggle('on',y===x))})"), "Yes", "[...document.querySelectorAll('.on')].map(x=>x.innerText)"),
    "divs as chips": (_own % ("<div><h4>QQ</h4><div>" + "".join(f"<div class=b>{m}</div>" for m in MANY) + "</div></div>", "document.querySelectorAll('.b').forEach(x=>x.onclick=()=>x.classList.toggle('on'))"), ["Python", "Go"], "[...document.querySelectorAll('.on')].map(x=>x.innerText)"),
    "each option twice": (_own % ("<div><p>QQ</p>" + "".join(f"<div><button type=button role=checkbox aria-checked=false id=k{i} style='width:18px;height:18px'></button><input type=checkbox tabindex=-1 aria-hidden=true style='position:absolute;opacity:0;pointer-events:none;width:0;height:0'><label for=k{i}>{m}</label></div>" for i, m in enumerate(MANY)) + "</div>", "document.querySelectorAll('[role=checkbox]').forEach(x=>x.onclick=()=>x.setAttribute('aria-checked',x.getAttribute('aria-checked')!=='true'))"), ["SQL", "Go"], "[...document.querySelectorAll('[aria-checked=true]')].map(x=>x.nextSibling.nextSibling.innerText)"),
    "one tick": (_own % ("<label><input type=checkbox value=Yes> QQ</label>", ""), "Yes", "[...document.querySelectorAll(':checked')].map(x=>x.value)"),
    "antd radio buttons": (_lib([], AJ, AV, "ReactDOM.createRoot(document.getElementById('r')).render(React.createElement(antd.Radio.Group,{optionType:'button',options:['Yes','No']}))"), "No", "[...document.querySelectorAll(':checked')].map(x=>x.value)"),
    "antd ticks": (_lib([], AJ, AV, "ReactDOM.createRoot(document.getElementById('r')).render(React.createElement(antd.Checkbox.Group,{options:['Python','SQL','Java']}))"), ["SQL", "Java"], "[...document.querySelectorAll('.ant-checkbox-wrapper-checked')].map(x=>x.innerText)"),
    "antd several from a list": (_lib([], AJ, AV, "ReactDOM.createRoot(document.getElementById('r')).render(React.createElement(antd.Select,{mode:'multiple',style:{width:300},options:['Python','SQL','Java'].map(v=>({value:v,label:v}))}))"), ["Python", "Java"], "[...document.querySelectorAll('.ant-select-selection-item-content')].map(x=>x.innerText)"),
    "element-plus radios": (_lib(["element-plus@2.8.0/dist/index.css"], [VUEJS, "element-plus@2.8.0/dist/index.full.min.js"], AV, "Vue.createApp({data:()=>({v:''}),template:'<el-radio-group v-model=\"v\"><el-radio value=\"Yes\">Yes</el-radio><el-radio value=\"No\">No</el-radio></el-radio-group>'}).use(ElementPlus).mount('#r')"), "Yes", "[...document.querySelectorAll('.is-checked')].map(x=>x.innerText).filter((x,i,l)=>x&&l.indexOf(x)===i)"),
    "react-select, several": (_react(f"import S from 'https://esm.sh/react-select@5.8.0{D18}'", "h(S,{isMulti:true,options:['Python','SQL','Java'].map(v=>({value:v,label:v}))})"), ["SQL", "Python"], "[...document.querySelectorAll('[aria-label^=Remove]')].map(x=>x.getAttribute('aria-label').replace('Remove ',''))"),
    "select2, several": (_lib(["select2@4.0.13/dist/css/select2.min.css"], [JQ, "select2@4.0.13/dist/js/select2.min.js"], "<label for=s>QQ</label><select id=s multiple><option>Python</option><option>SQL</option><option>Java</option></select>", "$('#s').select2({width:300})"), ["Python", "Java"], "$('#s').val()"),
}


def cached(context, folder):
    """The libraries' files kept on disk: the same page every time, and no waiting for the network."""
    import hashlib
    import json
    from pathlib import Path

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)

    def serve(route):
        name = folder / hashlib.sha1(route.request.url.encode()).hexdigest()
        if not (name.with_suffix(".json")).exists():
            for _ in range(3):
                try:
                    r = route.fetch(timeout=15000)
                except Exception:  # noqa: BLE001 - tried again
                    continue
                if r.ok:
                    name.with_suffix(".body").write_bytes(r.body())
                    name.with_suffix(".json").write_text(json.dumps({"type": r.headers.get("content-type", ""), "url": route.request.url}))
                    break
            else:
                print("NOT FETCHED", route.request.url)
                return route.abort()
        kind = json.loads(name.with_suffix(".json").read_text())["type"]
        return route.fulfill(body=name.with_suffix(".body").read_bytes(), headers={"content-type": kind, "access-control-allow-origin": "*"})

    context.route("**/*", serve)
