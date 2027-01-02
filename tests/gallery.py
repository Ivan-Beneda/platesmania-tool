"""Miestna náhrada stránky PlatesMania pre testy. Polia a typy slovenského formulára sú zo skutočnej stránky (1. 1. 2027).

Nič neodosiela na internet. Správanie po odoslaní sa dá prepínať cez atribút landing.
"""
import json
import re
import threading
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

COUNTRIES = [("al", "Albania"), ("at", "Austria"), ("cz", "Czech Republic"), ("de", "Germany"), ("fr", "France"),
             ("gi", "Gibraltar (UK)"), ("hu", "Hungary"), ("pl", "Poland"), ("si", "Slovenia"), ("sk", "Slovakia"),
             ("ch", "Switzerland"), ("ae", "UAE"), ("us", "USA"), ("ua", "Ukraine"), ("uk", "United Kingdom")]
SK_TYPES = [(1, "Cars"), (2, "Motorcycles"), (3, "Export transit plates (AB V(A)123)"), (14, "Export transit plates (V(A) 123AB)"),
            (4, "Provincial governments, university rectors"), (5, "Dealer (AB M(A)123)"), (15, "Dealer (M(A) 123AB)"),
            (6, "Oldtimers (AB H(A)123)"), (16, "Oldtimers (H(A) 123AB)"), (7, "Sportcars (AB S(A)123)"),
            (17, "Sportcars (S(A) 123AB)"), (8, "Construction & farm machinery"), (9, "Vanity Plates"), (10, "Police"),
            (11, "Military"), (12, "Electric vehicles"), (13, "Diplomatic"), (18, "Agricultural vehicles (F(A) 123AB)"),
            (19, "Agricultural vehicles (AB F(A)123)"), (20, "Provisional (C(A) 12345)"), (21, "Provisional (C 123AB)")]
SK_LOOKS = [(1, "Single-row plate (with euroband and coat of arms)"), (2, "Single-row plate (with euroband and dash)"),
            (3, "Single-row plate without euroband"), (4, "Two-row plate (with euroband and coat of arms)"),
            (5, "Two-row plate with euroband"), (6, "Two-row plate without euroband"), (11, "Single-row plate (2023)"),
            (12, "Two-row plate (2023)")]
SK_REGIONS = "AA AB AC AD AE AF AG AH AI AJ AK AL AM AN AO AP BA BB BJ BL BN BR BS BT BY CA DK DS DT EL EV GA KK KE NR TT ZV".split()
CARS = {"Audi": {"A4": ["4th gen (B8), 2007–2015", "5th gen (B9), 2015–2024"]},
        "FIAT": {"500": ["2nd gen (312), 2007–"], "Panda": []},
        "Ford": {"Focus": ["3rd gen, 2011–2018", "4th gen, 2018–"], "Mustang Mach-E": ["1st gen, 2020–"]},
        "Mercedes-Benz": {"C-Klasse": ["4th gen (W205), 2014–2021"], "E-Klasse": ["4th gen Wagon (S212), 2009–2016",
                                                                                "5th gen (W213), 2016–2023"]},
        "Skoda": {"Citigo": ["1st gen, 2011–2019"], "Fabia": ["3rd gen, 2014–2021", "4th gen, 2021–"],
                  "Octavia": ["2nd gen (A5/1Z3), 2004–2013", "3rd gen Combi (A7/5E5), 2013–2017"], "Yeti": []},
        "Subaru": {"Forester": ["4th gen (SJ), 2012–2018"]}}
TAGS = {21: "bus", 24: "taxicab", 33: "trailer", 44: "vinyl wrapping", 66: "roof box"}
OPTION = "<option value='{}'>{}</option>".format


def select(name, options, extra=""):
    return f"<select name='{name}' id='{name}' class='form-control' {extra}>{''.join(OPTION(v, t) for v, t in options)}</select>"


def sk_fields():
    regions = [(21900 + i, code) for i, code in enumerate(SK_REGIONS)]
    return f"""{select('ctype', SK_TYPES)}{select('fon', SK_LOOKS)}<div id="plate" style="display:flex;gap:6px">
      <input name="let11" id="let11" maxlength="2" disabled hidden><input name="digit11" id="digit11" maxlength="3" disabled hidden>
      {select('region', regions)}<input name="let1" id="let1" maxlength="2" disabled hidden>
      <input name="digit" id="digit" maxlength="3"><input name="let2" id="let2" maxlength="2">
      <input name="nomerpl" id="nomerpl" maxlength="5" disabled hidden>{select('dip', [(1, 'EE'), (2, 'ZZ'), (3, 'CD')], 'disabled hidden')}</div>
    <script>
      const sets = {{1:['region','digit','let2'], 2:['region','digit','let2'], 9:['let2','nomerpl'], 12:['region','digit','let2'],
        20:['let1','nomerpl'], 21:['let1','digit','let2'], 13:['dip','nomerpl']}};
      for (const t of [3,5,6,7,19]) sets[t] = ['region','let1','digit'];
      for (const t of [14,15,16,17,18]) sets[t] = ['let1','digit','let2'];
      ctype.addEventListener('change', () => setTimeout(() => {{
        const on = sets[ctype.value] || ['region','nomerpl'];
        for (const el of document.querySelectorAll('#plate > *')) {{
          const i = on.indexOf(el.id); el.hidden = i < 0; el.disabled = i < 0; el.style.order = i; if (i < 0) el.value = '';
        }}
        fon.selectedIndex = 0;
      }}, 60));
    </script>"""


PLATES = {
    "sk": sk_fields,
    "cz": lambda: f"""{select('ctype', [(1, 'Cars'), (2, 'Motorcycles'), (5, 'Vanity plates')])}
        <input name="b1" id="b1" maxlength="1">{select('region', [(i, c) for i, c in enumerate('ABCEHJKLMPSTUZ', 10)])}
        <input name="b2" id="b2" maxlength="1"><input name="digit1" id="digit1" maxlength="4">""",
    "de": lambda: f"""{select('ctype', [(1, 'Cars'), (2, 'Oldtimers'), (3, 'Electric vehicles')])}
        {select('region', [(1, 'B'), (2, 'BM'), (3, 'M'), (4, 'HH')])}<input name="let1" id="let1" maxlength="2">
        <input name="digit" id="digit" maxlength="4">""",
    "ch": lambda: f"""{select('ctype', [(1, 'Cars'), (2, 'Motorcycles'), (3, 'Dealer plates')])}
        {select('region', [(1, 'ZH'), (2, 'BE'), (22, 'VD')])}<input name="digit" id="digit" maxlength="6">""",
    "us": lambda: f"""{select('ctype', [(1, 'Passenger cars'), (2, 'Trucks')])}
        {select('region', [('', '-'), (5, 'California'), (32, 'Nevada')])}<input name="nomer" id="nomer" maxlength="8">""",
}


def page(title, body):
    return f"<!doctype html><html><head><meta charset='utf-8'><title>{title}</title></head><body>{body}</body></html>"


def form(code):
    name = dict((c, n) for c, n in COUNTRIES).get(code, code)
    fields = PLATES.get(code, lambda: select("ctype", [(1, "Cars")]) + "<input name='nomer' id='nomer' maxlength='10'>")()
    makes = [(0, "I don`t know"), *((i, m) for i, m in enumerate(CARS, 80))]
    data = json.dumps({str(i): {str(1000 * i + j): [m, g] for j, (m, g) in enumerate(CARS[make].items())} for i, make in enumerate(CARS, 80)})
    tags = "".join(f"<label for='CheckBox{i}'>{t}</label><input type='checkbox' name='CheckBox[{i}]' id='CheckBox{i}'>" for i, t in TAGS.items())
    return page(f"Upload a photo, {name}", f"""
    <header><form action="/search"><input type="search" name="q"><button type="submit">Search</button></form>
      <a href="/{code}/nomer34990001">AA 111AA</a></header><h1>{name}</h1>
    <form method="post" action="/{code}/add" enctype="multipart/form-data" id="addform">
      <input type="file" name="filename" id="filename" required>{fields}
      <div>{select('markaavto', makes)}<select name="model" id="model" class="form-control" hidden></select>
        <select name="modgen" id="modgen" class="form-control"></select><input id="markamodtype" placeholder="Vehicle brand"></div>
      <div hidden><input placeholder="Year" maxlength="4"><input placeholder="Month" maxlength="2"><input placeholder="Day" maxlength="2"></div>
      <label>From file — automatically <input placeholder="Photo location"></label>
      <textarea name="dop" placeholder="Description"></textarea><div hidden>{tags}</div>
      <button type="submit" class="btn-u">Upload</button><label><input type="checkbox" name="enablesave" id="enablesave">Keep form data</label>
    </form><script>
      const cars = {data};
      markaavto.addEventListener('change', () => {{ model.innerHTML = ''; modgen.innerHTML = ''; model.hidden = true;
        setTimeout(() => {{ const list = cars[markaavto.value]; if (!list) return; model.hidden = false; model.add(new Option('', ''));
          for (const [id, [name]] of Object.entries(list)) model.add(new Option(name, id)); }}, 120); }});
      model.addEventListener('change', () => {{ modgen.innerHTML = '';
        setTimeout(() => {{ const gens = (cars[markaavto.value] || {{}})[model.value]?.[1] || []; if (!gens.length) return;
          modgen.add(new Option('', '')); gens.forEach((g, i) => modgen.add(new Option(g, 5000 + i))); }}, 90); }});
    </script>""")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, status=200, kind="text/html; charset=utf-8", headers=()):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        gallery, path = self.server.gallery, urlsplit(self.path).path
        gallery.requests.append(("GET", path))
        code = re.fullmatch(r"/([a-z]{2})/add", path)
        if not gallery.signed_in and (path == "/add" or code):
            return self.reply(page("Upload", 'To upload license plates, <a href="/login">authorization</a> is required'))
        if path == "/login":
            return self.reply(page("Login", "<form method='post' action='/login'><input name='user'><input type='password' name='p'>"
                                            "<button type='submit'>Sign in</button></form>"))
        if path == "/add":
            return self.reply(page("Upload", f"""{select('mySelect', [('', 'Select'), *COUNTRIES]).replace("name='mySelect'", "name='country'")}
                <button id="checkbutton" type="button" onclick="location.href='/'+mySelect.value+'/add'">Next</button>"""))
        if code:
            return self.reply(form(code[1]).replace("</body>", gallery.extra + "</body>"))
        if path.startswith("/done"):
            return self.reply(page("Thank you", f"<h1>Your photo was added</h1><div class='notice'>Photo added successfully</div>{gallery.link()}"))
        number = re.search(r"nomer(\d+)", path)
        self.reply(page("Photo", f"<h1>{gallery.plate if number else 'Gallery'}</h1>"))

    def do_POST(self):
        gallery = self.server.gallery
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path == "/login":
            gallery.signed_in = True
            return self.reply("", 303, headers=[("Location", "/")])
        if self.path == "/suggest":
            return self.reply("[]", kind="application/json")
        prefix = f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode()
        message = BytesParser(policy=policy.default).parsebytes(prefix + raw)
        fields = {p.get_param("name", header="content-disposition"): p.get_payload(decode=True) for p in message.iter_parts()}
        sent = {k: v if k == "filename" else v.decode() for k, v in fields.items()}
        gallery.received.append((self.path, sent))
        gallery.plate = " ".join(v for k, v in sent.items() if k in ("let1", "digit", "let2", "nomerpl", "nomer", "b1", "b2", "digit1") and v)
        number = 34996500 + len(gallery.received)
        code = self.path.strip("/").split("/")[0]
        gallery.last = f"/{code}/nomer{number}"
        landing = {"photo": gallery.last, "done": "/done?ok=1", "same": self.path}.get(gallery.landing, gallery.landing)
        if gallery.landing == "error":
            return self.reply(form(code).replace("<h1>", "<div class='alert-danger'>Photo is too small</div><h1>"))
        self.reply("", 303, headers=[("Location", landing)])


class Gallery:
    """Spustený miestny web: with Gallery() as g: g.url, g.received, g.landing = 'photo' | 'done' | 'error'."""

    def __init__(self, landing="photo", signed_in=True):
        self.landing, self.signed_in = landing, signed_in
        self.received, self.requests, self.plate, self.last, self.extra, self.links = [], [], "", "", "", False
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.gallery = self
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def link(self):
        return f"<p><a href='{self.last}'>{self.plate}</a></p>" if self.links else ""

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
