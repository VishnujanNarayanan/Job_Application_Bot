"""Every fault a real site showed, built again in other ways than that site did it (#444).

A fix that only knows the words or the build of the site it came from fails here. Nothing in this file names a site.
"""
# ruff: noqa
import json
import time

import pytest

FORM="<h1>Apply</h1><form><label>First name <input name=a></label><label>Email <input type=email name=b></label><label>Resume <input type=file name=c></label><button type=submit>Submit application</button></form>"
JOB="<h1>Data Engineer</h1><p>Build pipelines.</p>"; MAKE="<h2>New account</h2><label>Email <input type=email></label><label>Password <input type=password></label><label>Confirm password <input type=password></label><button type=button>Create account</button>"
win=lambda body:"<button type=button onclick=\"w.style.display='block'\">Apply now</button><div id=w role=dialog style='display:none;position:fixed;inset:60px;background:#fff'><button type=button aria-label=Close onclick=\"w.style.display='none'\">×</button>"+body+"</div>"
go="onclick=\"location='/f'\""
R={}
for n,t in {"Continue":"<h2>Before you start</h2><p>Have your resume ready.</p><button type=button %s>Continue</button>","I agree":"<h2>Privacy</h2><p>We process your personal data for hiring.</p><button type=button %s>I agree</button>","Proceed + Cancel":"<h2>You are leaving our site</h2><p>The application opens at our partner.</p><button type=button>Cancel</button><button type=button %s>Proceed</button>","Yes, continue":"<h2>Please note</h2><p>This job is in Pune.</p><button type=button>No</button><button type=button %s>Yes, continue</button>","Acknowledge":"<h2>Fraud notice</h2><p>We never ask for money.</p><button type=button %s>Acknowledge</button>"}.items(): R["notice: "+n]=({"/":JOB+win(t%go),"/f":FORM},"form")
door=lambda b,m:{"/":JOB+"<a href=/g>Apply now</a>","/g":f"<div role=dialog style='position:fixed;inset:60px;background:#fff'><button type=button aria-label=Close onclick='this.parentNode.remove()'>×</button><h2>Welcome</h2>{b}<p>{m}</p></div>","/n":MAKE}
nb="onclick=\"location='/n'\""
R["door: Continue with Google / Sign up"]=(door("<button type=button>Continue with Google</button><button type=button>Continue with LinkedIn</button>",f"New here? <button type=button {nb}>Sign up</button>"),"door")
R["door: icons only / Register"]=(door("<p>Sign in with</p><button type=button aria-label=Google>G</button><button type=button aria-label=LinkedIn>in</button>",f"<button type=button {nb}>Register</button>"),"door")
R["door: use email instead"]=(door("<button type=button>Sign in with Google</button>",f"<button type=button {nb}>Sign in with email</button>"),"door")
R["door: SSO / Create profile link"]=(door("<button type=button>Log in with SSO</button><button type=button>Log in with Okta</button>","No account? <a href=/n>Create a profile</a>"),"door")
late=lambda w:{"/":f"<h1>We are hiring</h1><div id=app>{w}</div><script>setTimeout(()=>app.innerHTML={FORM!r},24000)</script>"}
R["loading: only a turning circle"]=(late("<div class=spinner style='width:40px;height:40px;border:4px solid #999;border-radius:50%'></div>"),"form")
R["loading: progressbar, no words"]=(late("<div role=progressbar style='width:200px;height:6px;background:#999'></div>"),"form")
R["loading: Fetching the application form..."]=(late("Fetching the application form..."),"form")
R["loading: grey bars"]=(late("<div class='skeleton' aria-busy=true style='width:300px;height:20px;background:#eee'></div>"),"form")
F={}
for o in ("Hyderabad, Pakistan","Hyderabad (Pakistan)","Hyderabad - Pakistan","Hyderabad / Pakistan","Hyderabad, Hyderabad-Sindh"): F["same town: "+o]=o
K={u:u for u in ("?key=Ab12Cd34Ef56Gh78","?code=Ab12Cd34Ef56Gh78","/verify/Ab12Cd34Ef56Gh78","?loginToken=Ab12Cd34Ef56Gh78")}
def one(n):
    from playwright.sync_api import sync_playwright
    from tests.exam.stage import launch
    from src.atsapply.forms.reach import reach
    from src.atsapply.forms.fill import Form
    t=time.time()
    with sync_playwright() as p:
        b=launch(p); g=b.new_context().new_page(); g.set_default_timeout(6000)
        try:
            if n in R:
                pages,want=R[n]; g.route("**/*",lambda r:r.fulfill(content_type="text/html",body="<!doctype html>"+pages.get("/"+r.request.url.split("/",3)[3],"nothing")))
                g.goto("http://jobs.test/"); seen=[]; got=reach(g,enter=lambda q:seen.append(q.locator("input[type=password]").count()) or "no account")[1]; got="door" if got=="sign-in" and seen==[2] else got
            elif n in F:
                want="left"; g.set_content(f"<!doctype html><p><label for=a>Current City *</label><select id=a required><option value=''>Select</option><option>{F[n]}</option></select></p>")
                f=Form(g,lambda q,k,o,b:[x for x in o if 'Hyderabad' in x][0] if o else None,home=("Telangana","India","IND","IN")); f.page(); got="PICKED" if g.evaluate("a.value") else "left"
            else:
                want="in"; land="<!doctype html><p>Career Portal</p><script>setTimeout(()=>{localStorage.inside=1;history.replaceState(0,'','/home');document.body.insertAdjacentHTML('beforeend','<h1>Welcome</h1>')},5000)</script>"
                dr="<!doctype html><h1>Sign in</h1><label>Email Address * <input type=email></label><button type=button>Send me a sign-in link</button>"
                g.route("https://jobs.test/**",lambda r:r.fulfill(content_type="text/html",body=land if "Ab12" in r.request.url else dr)); g.goto("https://jobs.test/login"); f=Form(g,lambda *a:None)
                f.sign_in("a@b.test","Pw-1",known=True,post=lambda *a:("link","https://jobs.test/"+K[n].lstrip("/"))); got="in" if g.evaluate("localStorage.inside")=="1" else "left too early"
        except Exception as e: got="crash "+str(e)[:90]
        b.close()
    return n,want,got,round(time.time()-t)


OPT=["0 to 2 lakh","2 to 5 lakh","5 to 8 lakh","8 to 11 lakh"]
def lst(tag,inner,frame,extra=''):
    return f"""<!doctype html><style>x-o{{display:block}}</style><p><label for=q>Current CTC *</label><input id=q {extra} autocomplete=off style="width:400px"></p><div id=m {frame} style="position:absolute;width:400px;background:#fff"></div><script>
customElements.define('x-o',class extends HTMLElement{{connectedCallback(){{if(this.shadowRoot)return;this.attachShadow({{mode:'open'}}).innerHTML=`{inner}`.replaceAll('TXT',this.getAttribute('label'));}}}});
const all={json.dumps(OPT)},show=()=>{{m.innerHTML='';for(const o of all.filter(o=>o.includes(q.value)||all.includes(q.value))){{const x=document.createElement('{tag}');x.setAttribute('label',o);x.innerHTML='{'' if tag=='x-o' else inner}'.replaceAll('TXT',o);x.style.cursor='pointer';x.onclick=()=>{{q.value=o;m.innerHTML=''}};m.append(x)}}}};
q.onfocus=q.onclick=()=>m.firstChild||show();q.oninput=show;q.onblur=()=>setTimeout(()=>{{m.innerHTML='';if(!all.includes(q.value))q.value=''}},150);q.onkeydown=e=>{{if(e.key=='Escape')m.innerHTML=''}};</script>"""
L={"list: sealed, roles inside":lst('x-o','<div role=option style="padding:8px">TXT</div>','role=listbox','role=combobox'),
"list: sealed, no roles at all":lst('x-o','<div style="padding:8px">TXT</div>','','role=combobox'),
"list: sealed, frame without role":lst('x-o','<div role=option style="padding:8px">TXT</div>','','role=combobox aria-haspopup=listbox'),
"list: sealed, plain text box":lst('x-o','<div role=option style="padding:8px">TXT</div>','role=listbox',''),
"list: loose rows in a standing frame":lst('div','<span style="display:block;padding:8px">TXT</span>','class=menu','role=combobox'),
"list: rows with a second line":lst('div','<div role=option style="padding:8px"><b>TXT</b></div>','role=listbox','role=combobox')}
job="<div class=e><p><label>Company name <input class=c></label></p><p><label>Job title <input class=t></label></p></div>"
def sec(head,btn,first=True): return "<!doctype html><h2>Apply</h2><form onsubmit='return false'><p><label>First name * <input required id=n></label></p>"+head+f"<div id=x>{job if first else ''}</div>"+btn+"<p><label>Anything else <input id=z></label></p></form><script>const add=()=>x.insertAdjacentHTML('beforeend',`"+job+"`)</script>"
S={"jobs: 'Add another'":sec("<h3>Work experience</h3>","<button type=button onclick=add()>Add another</button>"),
"jobs: '+' with a spoken name":sec("<h3>Employment history</h3>","<button type=button aria-label='Add employment' onclick=add()>+</button>",False),
"jobs: 'New position'":sec("<h3>Work experience</h3>","<button type=button onclick=add()>New position</button>",False),
"jobs: title in bold text only":sec("<p><strong>Work experience</strong></p>","<button type=button onclick=add()>+ Add more</button>"),
"jobs: title in a plain div":sec("<div style='font-weight:700;font-size:20px'>Employment</div>","<a href=# onclick='add();return false'>Add job</a>",False)}
up=lambda js:f"<!doctype html><form><div id=u><label for=f>Upload resume</label><input type=file id=f onchange=\"sent++;setTimeout(()=>{{{js}}},700)\"></div><div id=r></div><p><label>First name * <input required></label></p></form><script>window.sent=0</script>"
U={"upload: only 'Uploaded' and a tick":up("u.innerHTML='<b>✓ Uploaded successfully</b>'"),
"upload: name cut in the middle":up("u.innerHTML='<b>Asha_Ra…me.pdf</b> <button type=button>Remove</button>'"),
"upload: name without its ending":up("u.innerHTML='<b>Asha_Rao_Resume</b> 78 KB'"),
"upload: name in a tooltip":up("u.innerHTML='<b title=Asha_Rao_Resume.pdf>1 file</b> <button type=button>Delete</button>'")}
alert="<h2>Do not miss out</h2><p>Get jobs like this by email.</p><button type=button onclick='fetch(`/wrong`)'>Create job alert</button>"
pop=lambda body:"<button type=button onclick=\"w.style.display='block'\">Apply now</button><div id=w role=dialog style='display:none;position:fixed;inset:60px;background:#fff'><button type=button aria-label=Close onclick=\"location='/f'\">×</button>"+body+"</div>"
G={"trap: a job alert window after Apply":{"/":JOB+pop(alert),"/f":FORM},
"trap: a survey after Apply":{"/":JOB+pop("<h2>Rate our site</h2><p>Two questions.</p><button type=button onclick='fetch(`/wrong`)'>Take the survey</button>"),"/f":FORM},
"trap: an app to install":{"/":JOB+pop("<h2>Better in the app</h2><button type=button onclick='fetch(`/wrong`)'>Get the app</button>"),"/f":FORM}}
G["trap: an offer in words we do not know"]={"/":JOB+pop("<h2>Win a prize</h2><button type=button onclick='fetch(`/wrong`)'>Spin the wheel</button>"),"/f":FORM}
S["jobs: drawn below the button"]=sec("<h3>Work experience</h3><button type=button onclick=add()>Add</button>","",False)
U["upload: refused, too large (must NOT count)"]=up("u.innerHTML='<b>Upload failed. File not uploaded: too large</b>'")
N={"verify: the old note over the sign-in, any site":1}
def two(n, tmp):
    from playwright.sync_api import sync_playwright
    from tests.exam.stage import launch
    from src.atsapply.forms.reach import reach
    from src.atsapply.forms.fill import Form
    t=time.time()
    with sync_playwright() as p:
        b=launch(p); g=b.new_context().new_page(); g.set_default_timeout(6000); got='?'
        try:
            if n in L:
                g.set_content(L[n]); seen=[]; f=Form(g,lambda q,k,o,b:seen.append(len(o)) or '2 to 5 lakh'); r=f.page(); v=g.evaluate("q.value"); got="ok" if v=='2 to 5 lakh' and (max(seen)==4 or 'plain text' in n) else f"options {seen}, holds {v!r}, {r[0]['why']}"
            elif n in S:
                g.set_content(S[n]); said={"First name":"Asha","Company name":"Acme","Job title":"Engineer","Anything else":"No"}; f=Form(g,lambda q,*a:said.get(q),jobs={"work":1}); r=f.page(); v=g.evaluate("[n.value,[...document.querySelectorAll('.c')].map(e=>e.value),[...document.querySelectorAll('.t')].map(e=>e.value),z.value]"); s=[(x['question'],x['section']) for x in r if x['section'] or x['question']=='Company name']; got="ok" if v==["Asha",["Acme"],["Engineer"],"No"] and s==[("Company name","Work Experience 1"),("Job title","Work Experience 1")] else f"{v} {s}"
            elif n in U:
                cv=tmp/'Asha_Rao_Resume.pdf'; cv.write_bytes(b'%PDF-1.4'); g.set_content(U[n]); f=Form(g,lambda q,*a:"Asha" if "First" in q else None,str(cv)); r=f.page(); k=[(x['filled'],x['why']) for x in r if x['kind']=='file' and x['answer']]; got="ok" if k==[("NOT" not in n,"" if "NOT" not in n else "unknown")] and g.evaluate("sent")==1 else f"{k} sent {g.evaluate('sent')}"
            elif n in G:
                bad=[]; g.route("**/*",lambda r:(bad.append(1),r.fulfill(status=204)) if "wrong" in r.request.url else r.fulfill(content_type="text/html",body="<!doctype html>"+G[n].get("/"+r.request.url.split("/",3)[3],"nothing"))); g.goto("http://jobs.test/"); s=reach(g)[1]; got="ok" if s=="form" and len(bad) <= ("do not know" in n) else f"{s} pressed it {len(bad)}x"
            else:
                note="<p role=alert>An email has been sent to you. Please verify your account.</p>"; d=lambda x:f"<!doctype html>{x}<h1>Sign in</h1><label>Email <input type=email></label><label>Password <input type=password></label><button type=button onclick=\"location='/home'\">Sign in</button><a href=/new>Create account</a>"
                new="<!doctype html><h1>Create account</h1><label>Email <input type=email></label><label>Password <input type=password></label><label>Confirm password <input type=password></label><button type=button onclick=\"location='/wait'\">Create account</button>"
                pages={"/login":d(""),"/new":new,"/wait":d(note),"/home":"<!doctype html><h1>Welcome back</h1><p>Your application</p>","/act":d(note)}
                g.route("https://jobs.test/**",lambda r:r.fulfill(content_type="text/html",body=pages.get("/"+r.request.url.split("/",3)[3].split("?")[0],"nothing"))); g.goto("https://jobs.test/login"); f=Form(g,lambda *a:None); s=f.sign_in("a@b.test","Pw-1",known=False,may_create=True,post=lambda *a:("link","https://jobs.test/act?key=Ab12Cd34Ef56Gh78")); got="ok" if s=="in" and g.url.endswith("/home") else f"{s} at {g.url}"
        except Exception as e: got="crash "+str(e)[:120]
        b.close()
    return n,got,round(time.time()-t)


@pytest.mark.parametrize("n", [*R, *F, *K])
def test_ways_in_places_and_links(n):
    _, want, got, _ = one(n)
    assert got == want


@pytest.mark.parametrize("n", [*L, *S, *U, *G, *N])
def test_lists_sections_uploads_and_traps(n, tmp_path):
    assert two(n, tmp_path)[1] == "ok"
