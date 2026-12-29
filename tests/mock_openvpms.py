"""
A stand-in for OpenVPMS, for tests only: the login page, the Reporting menu and the Work In Progress list, with the markup
the real 2.1.1 screen has (ids, nested tables, filters, page arrows) and invented clients.  Like the real one, it opens the
list for one location, sorted by client with ties in no fixed order, and completes a sort by column with the record number.
"""
import html
import json
import random
import threading
import time
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

USER, PASSWORD, PAGE = "Monitor", "mock password", 20

CLIENT = """
<script>
async function act(id, value) {
  const r = await fetch('/openvpms/app/1?serviceId=Echo.Synchronize&active=true', {method: 'POST', body: JSON.stringify({id, value})});
  const t = await r.text();
  setTimeout(() => { document.getElementById('c_root').innerHTML = t; }, 40);
}
document.addEventListener('click', (e) => { const d = e.target.closest('[data-act]'); if (d) act(d.dataset.act); });
document.addEventListener('change', (e) => { if (e.target.dataset.sel) act(e.target.dataset.sel, e.target.value); });
</script>"""


class Clinic:
    def __init__(self, rows, seed=1, change_after=None, no_rights=False, date_field=None, bounces=0):
        self.rows, self.rng, self.change_after, self.no_rights = rows, random.Random(seed), change_after, no_rights
        self.bounces = bounces                   # sign-ins that are accepted and then lost all the same
        self.date_field = date_field             # a From date that can be typed into: the "All" box is off
        self.sessions, self.logouts, self.queries, self.count = {}, 0, 0, 0

    def new_session(self, state):                # state None: a visitor who has not signed in
        self.count += 1
        self.sessions[str(self.count)] = state
        return str(self.count)

    def listing(self, s):
        self.queries += 1
        if self.change_after and self.queries == self.change_after:
            self.rows.pop(0)                     # somebody finalizes an invoice while the list is being read
        rows = [r for r in self.rows if s["location"] == 0 or r["location"]]
        if s["sort"] == "customer":
            rows = sorted(rows, key=lambda r: (r["customer"], self.rng.random()))
        else:
            rows = sorted(rows, key=lambda r: (r[s["sort"]], r["id"]))
        return rows

    def body(self, s):
        menu = lambda act, label: f'<td style="padding:0px;"><div id="c_m_{act}" data-act="{act}" style="cursor:pointer">{label}</div></td>'
        top = "<table><tbody><tr>" + menu("customers", "Customers") + menu("reporting", 'Rep<span style="text-decoration:underline">o</span>rting') + menu("logout", "Logout") + "</tr></tbody></table>"
        if s["screen"] == "customers":
            return top + '<span id="c_87">Customers - Information</span>'
        side = "".join(f'<div><div id="c_s_{a}" data-act="{a}" style="cursor:pointer">{n}</div></div>' for a, n in [("till", "Till Balancing"), ("wip", "Work In Progress"), ("reports", "Reports")])
        if s["screen"] != "wip":
            return top + side + '<span id="c_87">Reporting - Till Balancing</span>'
        rows = self.listing(s)
        pages = max(1, -(-len(rows) // PAGE))
        s["page"] = min(s["page"], pages)
        opt = lambda names, at: "".join(f'<option{" selected" if i == at else ""} value="{i}">{n}</option>' for i, n in enumerate(names))
        out = [top, side, '<span id="c_87">Reporting - Work In Progress</span>',
               '<table><tbody><tr><td><span>Type</span></td><td><select id="c_97">', opt(["All", "Counter Sale", "Credit", "Invoice"], 0),
               '</select></td><td><span>Status</span></td><td><select id="c_99">', opt(["All", "Completed", "In Progress", "On Hold"], 0),
               '</select></td><td><span>All</span><div id="c_102"><img id="c_102_stateicon"></div></td>',
               f'<td><input id="c_105" type="text" value="{self.date_field or "30/12/2026"}"{"" if self.date_field else " readonly"}><select disabled id="c_106|month">', opt(["Jan", "Feb"], 1), '</select></td>',
               '<td><span>Location</span></td><td><select id="c_112" data-sel="location">', opt(["All", "Mock Hospital"], s["location"]), "</select></td></tr></tbody></table>"]
        if not rows:
            return "".join(out) + "<span>No results to display</span>"
        if pages > 1:
            arrow = lambda i, a, f: f'<td><div id="c_{i}" data-act="{a}" style="cursor:pointer"><img id="c_{i}_icon" src="../images/navigation/{f}.png" width="12" height="12"></div></td>'
            out += ['<table><tbody><tr id="c_117_tr"><td><span>Page:</span></td>', arrow(119, "first", "first"), arrow(120, "previous", "previous"),
                    '<td><select id="c_121">', opt([str(i + 1) for i in range(pages)], s["page"] - 1), "</select></td>", arrow(122, "next", "next"), arrow(123, "last", "last"),
                    f'<td><span id="c_124">of {pages}</span></td></tr></tbody></table>']
        def head(name, key):
            if s["sort"] == key and s["clicked"]:
                return f'<td id="c_126_cell_{key}"><div id="c_h_{key}" data-act="sort:{key}"><table id="c_h_{key}_table"><tbody><tr><td><img id="c_h_{key}_icon" width="7" height="7"></td><td></td><td>{name}</td></tr></tbody></table></div></td>'
            return f'<td id="c_126_cell_{key}"><div id="c_h_{key}" data-act="sort:{key}">{name}</div></td>'
        out.append('<div id="c_126"><table id="c_126_table"><tbody><tr id="c_126_tr_header">' + head("Type", "type") + head("Customer", "customer") + head("Status", "status") + head("Date", "day") + head("Amount", "amount") + "</tr>")
        for i, r in enumerate(rows[(s["page"] - 1) * PAGE: s["page"] * PAGE]):
            out.append(f'<tr id="c_126_tr_{i}"><td><span>{r["type"]}</span></td><td><div><table><tbody><tr><td><div style="cursor:pointer">{html.escape(r["customer"])}</div></td></tr></tbody></table></div></td>'
                       f'<td><span>{r["status"]}</span></td><td><span>{r["day"]:%d/%m/%Y}</span></td><td align="right"><span>${r["amount"]:,.2f}</span></td></tr>')
        return "".join(out) + '</tbody></table></div><div id="c_57">Report</div>'

    def act(self, s, act, value):
        if act == "reporting": s["screen"] = "reporting"
        elif act == "wip": s.update(screen="wip", page=1, sort="customer", clicked=False)
        elif act == "location": s.update(location=int(value), page=1)
        elif act == "next": s["page"] += 1
        elif act == "first": s["page"] = 1
        elif act.startswith("sort:"): s.update(sort=act[5:], clicked=True, page=1)


def make_rows(n, seed=3, today=date(2026, 12, 30)):
    """n invented charges; the last one has no location, and many clients have several invoices."""
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        rows.append({"id": i + 1, "type": "Credit" if i == 4 else "Counter Sale" if i == 9 else "Invoice", "customer": f"Client,Number {rng.randint(1, max(2, n // 5))}",
                     "status": "In Progress", "day": today - timedelta(days=rng.choice([0, 1, 2, 3, 9, 20, 45, 200])),
                     "amount": round(rng.uniform(50, 90000), 2), "location": i != n - 1})
    return rows


def serve(clinic):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def send(self, text, code=200, headers=()):
            data = text.encode()
            self.send_response(code)
            for k, v in headers: self.send_header(k, v)
            self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(data)))
            self.end_headers(); self.wfile.write(data)

        def sid(self):
            c = self.headers.get("Cookie", "")
            return c.split("sid=")[1].split(";")[0] if "sid=" in c else None

        def session(self):
            return clinic.sessions.get(self.sid())

        def stale(self):
            self.send("", 302, [("Location", "/openvpms/login"), ("Set-Cookie", f"sid={clinic.new_session(None)}; Path=/")])

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/openvpms/login":
                sid = clinic.new_session(None)
                self.send('<form id="loginForm" action="login" method="post"><input id="username" name="username" type="text"><input name="password" type="password"><input type="submit" value="OK"></form>'
                          + "".join(f'<img src="/openvpms/images/border/{n}.png">' for n in range(9)), headers=[("Set-Cookie", f"sid={sid}; Path=/")])
            elif path.startswith("/openvpms/images/border/"):
                time.sleep(0.35)
                if self.sid() not in clinic.sessions: return self.stale()
                self.send("")
            elif path == "/openvpms/logout":
                clinic.logouts += 1
                clinic.sessions.clear()
                self.send("", 302, [("Location", "/openvpms/login")])
            elif path.startswith("/openvpms/app"):
                s = self.session()
                if s is None: return self.stale()
                if clinic.no_rights:             # the real one shows a blank page and refuses its first request
                    return self.send("<!DOCTYPE html><body>|||<script>fetch('/openvpms/app/1?serviceId=Echo.Synchronize&active=false', {method: 'POST', body: '{}'})</script>")
                self.send(f'<!DOCTYPE html><title>OpenVPMS</title><form id="c_root" onsubmit="return false">{clinic.body(s)}</form>{CLIENT}')
            else:
                self.send("", 404)

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
            if urlsplit(self.path).path == "/openvpms/login":
                f = parse_qs(raw)
                if f.get("username") == [USER] and f.get("password") == [PASSWORD]:
                    clinic.sessions.pop(self.sid(), None)
                    sid = clinic.new_session({"screen": "customers", "page": 1, "sort": "customer", "clicked": False, "location": 1})
                    if clinic.bounces:
                        clinic.bounces -= 1
                        clinic.sessions[sid] = None
                    return self.send("", 302, [("Location", "/openvpms/app/1"), ("Set-Cookie", f"sid={sid}; Path=/")])
                return self.send("", 302, [("Location", "/openvpms/login?status=error")])
            if clinic.no_rights: return self.send("Forbidden", 403)
            s, m = self.session(), json.loads(raw)
            clinic.act(s, m["id"], m.get("value"))
            self.send(clinic.body(s))

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    server.handle_error = lambda *a: None        # a browser that stops loading is no error here
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/openvpms"
