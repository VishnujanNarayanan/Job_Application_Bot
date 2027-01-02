"""An answer goes into its own box or nowhere: a phone number was typed into the cover letter (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401
from tests.exam.test_unit_beside import fill

LETTER = "<p><label for=c>Cover Letter</label><textarea id=c></textarea></p>"
KNOW = {"Phone": "+91-1234-567-890"}


def test_a_box_folded_away_is_no_box(page):
    body = f'<div><label for=p>Phone</label><div><div style="height:0;overflow:hidden"><input id=s placeholder="Search Country"></div><input id=p type=tel></div></div>{LETTER}'
    f, rows, heard = fill(page, body, KNOW)
    assert page.input_value("#c") == "" and page.input_value("#s") == "" and page.input_value("#p").replace("-", "").endswith("1234567890")
    assert not [r for r in rows if r["why"]] and "Search Country" not in heard
    f.close()


def test_a_box_that_takes_no_keys_leaves_the_others_alone(page):
    """Whoever enters it is sent on to the next one."""
    f, rows, heard = fill(page, f'<p><label for=p>Phone</label><input id=p onfocus="c.focus()"></p>{LETTER}', KNOW)
    row = next(r for r in rows if r["question"] == "Phone")
    assert page.input_value("#c") == "" and not row["filled"] and row["why"]
    f.close()


def test_what_landed_in_another_box_is_taken_out(page):
    """The page itself hands the keys on, one by one."""
    f, rows, heard = fill(page, f'<p><label for=p>Phone</label><input id=p oninput="c.value += this.value; this.value = \'\'"></p>{LETTER}', {"Phone": "7"*10})
    row = next(r for r in rows if r["question"] == "Phone")
    letter = next(r for r in rows if r["question"] == "Cover Letter")
    assert row["why"] and (page.input_value("#c") == "" or letter["why"])
    f.close()


def test_a_box_the_page_fills_from_another_is_left(page):
    f, rows, heard = fill(page, '<p><label for=a>Current Location</label><input id=a oninput="b.value = this.value"></p><p><label for=b>Town</label><input id=b></p>', {"Current Location": "Pune"})
    assert page.input_value("#b") == "Pune" and not [r for r in rows if r["why"]]
    f.close()


def test_what_nobody_meant_for_a_box_does_not_stay_in_it(page):
    """The number is in its own box and, by the page's doing, in the letter too; the town it works out is right to stay."""
    body = f'<p><label for=p>Phone</label><input id=p oninput="c.value = this.value"></p><p><label for=z>Postcode</label><input id=z oninput="t.value = \'Pune\'"></p>{LETTER}<p><label for=t>Town</label><input id=t></p>'
    f, rows, heard = fill(page, body, {**KNOW, "Postcode": "411001"})
    by = {r["question"]: r for r in rows}
    assert page.input_value("#c") == "" and page.input_value("#t") == "Pune" and by["Phone"]["filled"]
    assert by["Town"]["left"] == "the page filled it itself" and not [r for r in rows if r["why"]]
    f.close()


def test_what_nobody_meant_and_will_not_go_stops_the_form(page):
    f, rows, heard = fill(page, f'<p><label for=p>Phone</label><input id=p oninput="setInterval(() => {{ c.value = this.value }}, 40)"></p>{LETTER}', KNOW)
    letter = next(r for r in rows if r["question"] == "Cover Letter")
    assert letter["why"] and letter["changed"]
    f.close()


def test_a_phone_box_that_has_the_code_in_front(page):
    """Whatever is typed goes behind a "+91 " that cannot be taken away: with the code it stood there twice."""
    f, rows, heard = fill(page, """<p><label for=p>Phone Number</label><input id=p value="+91 "></p><script>p.oninput = () => { const v = p.value, n = v.replace(/[^0-9]/g, '');
        const r = ('+91'.startsWith(v) ? '' : v.startsWith('+91') ? n.slice(2) : n).slice(0, 10); p.value = '+91 ' + r.slice(0, 5) + (r.length > 5 ? '-' + r.slice(5) : ''); }</script>""", {"Phone Number": "+91-1234-567-890"})
    assert page.input_value("#p") == "+91 12345-67890" and next(r for r in rows if r["question"] == "Phone Number")["filled"]
    f.close()


@pytest.mark.parametrize("first", ["", "91812-96886"])
def test_a_phone_box_that_refuses_to_be_emptied(page, first):
    """Blumetra: whatever does not begin with "+91" is turned down whole, so the digits already there can only be taken from the end."""
    f, rows, heard = fill(page, """<p><label for=p>Contact Number</label><input id=p type=tel value="+91 """ + first + """"></p><script>let was = p.value; const show = r => '+91 ' + r.slice(0, 5) + (r.length > 5 ? '-' + r.slice(5) : '');
        p.oninput = () => { const v = p.value, r = v.replace(/[^0-9]/g, '').slice(2); if (v.startsWith('+91') && r.length <= 10) was = show(r); else if (v.startsWith('+91') && was.length < 15) was = show(r.slice(0, 10)); p.value = was; };</script>""", {"Contact Number": "+91-1234-567-890"})
    assert page.input_value("#p") == "+91 12345-67890" and next(r for r in rows if r["question"] == "Contact Number")["filled"], rows
    f.close()


def test_the_search_box_of_a_shut_menu_is_no_question(page):
    """GoHire: the list of countries beside the phone box is shut, and its search box took the number. The word "Phone" is tied to the e-mail box by the page's code."""
    from tests.exam.test_unit_beside import fill
    f, rows, heard = fill(page, """<style>.dd{display:none;position:absolute;top:40px;left:0;background:#fff;border:1px solid #ccc;z-index:1000}.dd.show{display:block}.iti{position:relative;width:300px}.fl{position:absolute;left:0;top:0;height:38px}.sf{width:60px;height:38px;cursor:pointer}#phone{padding-left:70px;height:34px;width:220px}ul{height:200px;overflow-y:scroll;margin:0;padding:0;list-style:none;width:280px}</style>
<p><label for=email>Email</label><input id=email type=email></p>
<div><label for=email>Phone</label><div class=iti><div class=fl><div class=sf id=flag aria-haspopup=true aria-expanded=false><div id=fg style="width:20px;height:15px;background:red"></div></div>
<div class=dd id=dd><div><input id=search autofocus placeholder="Search Country"></div><ul id=ul></ul></div></div><input type=tel id=phone autocomplete=off maxlength=16></div></div><p><label>Cover Letter <textarea></textarea></label></p>
<script>const C=[['United States','1'],['United Kingdom','44'],['Afghanistan','93'],['India','91'],['Indonesia','62'],['Singapore','65'],...Array.from({length:60},(_,i)=>['Land'+i,'9'+i])];let cc='65';
const draw=()=>{ul.innerHTML='';for(const [n,d] of C.filter(c=>c[0].toLowerCase().includes(search.value.toLowerCase()))){const l=document.createElement('li');l.innerHTML=`<div></div><span>${n}</span><span>+${d}</span>`;l.onclick=()=>{cc=d;fg.className='flag f'+d;shut();phone.focus()};ul.append(l)}};
const shut=()=>{dd.classList.remove('show');flag.setAttribute('aria-expanded','false')};draw();search.oninput=draw;
flag.onclick=e=>{const on=dd.classList.toggle('show');flag.setAttribute('aria-expanded',on);if(on){search.value='';draw();search.focus()}};document.addEventListener('click',e=>{if(!e.target.closest('.fl'))shut()});</script>""", {"Phone country code": "India+91", "Phone": "+91-1234-567-890", "Email": "a@b.test", "Cover": "hello"})
    assert [q for q in heard if q != "Name"] == ["Email", "Phone country code", "Phone", "Cover Letter"], heard
    assert page.input_value("#email") == "a@b.test" and page.evaluate("cc") == "91"
    assert [r["filled"] for r in rows] == [True] * 5, rows
    assert page.input_value("#phone").replace(" ", "").replace("-", "").endswith("1234567890"), rows
    f.close()


@pytest.mark.parametrize("title, value", [("India: + 91", ""), ("", "+91 "), ("", "+91 91812-96886")])
def test_the_country_a_flag_stands_for_is_read(page, title, value):
    """Blumetra: the flag was right already; picked again it looked the same, and was called not filled."""
    from src.atsapply.forms.page import Page
    page.set_content(f"""<p>Contact Number</p><div><input type=tel value="{value}"><div><div role=button tabindex=0 aria-haspopup=listbox title="{title}" style="width:40px;height:30px"><div class="flag in" style="width:20px;height:15px;background:red"></div></div></div></div>""")
    assert [(b["question"], b["held"]) for b in Page(page).boxes() if b["kind"] == "list"] == [("Phone country code", "+91")]


def test_a_box_keeps_its_number_when_one_before_it_goes_away(page):
    """PalTech: "I currently work here" switched off the job's end date; the school's was then taken for it, and left empty."""
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><form><p><label>Company Name <input></label></p><p><label>End Date <input id=j></label></p>
        <p><label><input type=checkbox required onchange="j.disabled=this.checked"> I am currently working here</label></p>
        <p><label>University <input></label></p><p><label>End date * <input id=s required></label></p></form>""")
    f = Form(page, lambda q, *a: {"I am currently working here": True, "Company Name": "Acme", "University": "Delhi"}.get(q, None if page.evaluate("!j.disabled") else "05/2025"))
    f.page()
    assert page.input_value("#s") in ("05/2025", "May 2025") and page.input_value("#j") == ""
    f.close()


@pytest.mark.parametrize("answer, held, why", [("15 days, and it is negotiable.", "15", ""), ("15 to 30 days", "15 to 30 days", "refused"), ("soon", "soon", "refused")])
def test_a_box_that_wants_a_number_gets_the_number(page, answer, held, why):
    """Atlas Copco (SuccessFactors): nothing but the message under the box says that it takes a number only."""
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><form><p><label>Name <input></label></p><p><label for=n>Notice period? Is it negotiable? *</label><input id=n required aria-describedby=m
        onchange="const bad=!/^\\d*$/.test(this.value);this.setAttribute('aria-invalid',bad);m.textContent=bad?'Invalid number.':''"><div id=m role=alert></div></p></form>""")
    f = Form(page, lambda q, *a: answer if "Notice" in q else "Asha")
    row = f.page()[1]
    assert row["why"] == why and (why or page.input_value("#n") == held) and (why or row["answer"] == held)
    f.close()


def test_a_long_answer_ends_where_it_fits(page):
    """Atlas Copco: 235 letters for a box of 200; it was left empty."""
    from src.atsapply.forms.fill import Form, within
    long = "I built a data platform on AWS in Python and SQL that collects years of market data from free sources, replacing costly vendor feeds for the team."
    page.set_content("<!doctype html><form><p><label>Name <input></label></p><p><label>Describe your work * <textarea id=t maxlength=110 required></textarea></label></p></form>")
    f = Form(page, lambda q, *a: long if "work" in q else "Asha")
    rows = f.page()
    assert page.input_value("#t") == "I built a data platform on AWS in Python and SQL that collects years of market data from free sources." and rows[1]["filled"]
    f.close()
    assert within("Asha Rao", 5) == "Asha Rao" and within("One two three. Four five six seven eight nine ten.", 20) == "One two three."
    said = "My work is with AWS, which is comparable to Azure. In my role at Acme, I built a data platform in Python that collects years of equity, crypto and news data, replacing feeds."
    assert within(said, 120).endswith("I built a data platform in Python.") and within(said, 168).endswith("crypto and news data.") and within(said, 60).endswith("to Azure.")
