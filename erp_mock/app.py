"""
Mock ERP system (like Symfonia, Comarch XL) for the RPA invoice matching project.
Simplified functionality and UI for the purpose of showcasing the UiPath automation system with API connection.
Built with Cluade Code assistance.

A small web application that imitates the purchase invoice module of an ERP.
The UiPath robot uses it in two ways:
  - REST API  GET /api/purchase-orders/<po_number> -> reads a purchase order with its goods receipt
  - Web UI    /invoices/new -> posts an invoice through a form (UI automation)

Realistic behaviour the robot has to handle:
  - login with a session that expires after N minutes
  - random response latency (wait for elements, never use fixed delays)
  - occasional "503 Service unavailable" on posting (System Exception + retry)
  - duplicate invoice rejected with an error message (Business Exception)

The user interface is in Polish, because it simulates an ERP used by a Polish company.

Run from the repository root:
  pip install -r requirements.txt
  python erp_mock/app.py -> http://127.0.0.1:5000
"""
from __future__ import annotations

import json
import os
import random
import sqlite3
import time
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path

from flask import Flask, redirect, render_template, request, session, url_for
from jinja2 import DictLoader

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
DB_PATH = Path(os.environ.get("ERP_DB_PATH", ROOT / "data" / "erp.db"))

# HTML templates (Polish UI). Kept inline so the whole mock ERP is a single file.
TEMPLATES = {
    "base.html": """\
<!doctype html>
<html lang="pl">
<head>
  <meta charset="utf-8">
  <title>{% block title %}{% endblock %} – DemoERP</title>
  <style>
    body { font-family: "Segoe UI", Arial, sans-serif; margin: 0; background: #f3f4f6; color: #111; }
    header { background: #1f2937; color: #fff; padding: 12px 24px; display: flex; justify-content: space-between; }
    header a { color: #cbd5e1; margin-left: 16px; }
    main { max-width: 900px; margin: 24px auto; background: #fff; padding: 24px; border-radius: 8px; }
    label { display: block; margin-top: 12px; font-weight: 600; }
    input { padding: 6px 8px; width: 280px; border: 1px solid #9ca3af; border-radius: 4px; }
    button { margin-top: 18px; padding: 8px 18px; background: #2563eb; color: #fff; border: 0; border-radius: 4px; cursor: pointer; }
    .error { background: #fee2e2; color: #991b1b; padding: 10px; border-radius: 4px; margin-bottom: 12px; }
    .success { background: #dcfce7; color: #166534; padding: 10px; border-radius: 4px; margin-bottom: 12px; }
    table { border-collapse: collapse; width: 100%; }
    td, th { border-bottom: 1px solid #e5e7eb; padding: 6px; text-align: left; font-size: 14px; }
  </style>
</head>
<body>
<header>
  <b>DemoERP · Moduł zakupów</b>
  {% if session.get("user") %}
  <span>Zalogowany: <span id="logged-user">{{ session["user"] }}</span>
    <a id="nav-new-invoice" href="{{ url_for('new_invoice') }}">Nowa faktura</a>
    <a id="nav-postings" href="{{ url_for('postings') }}">Zaksięgowane</a>
    <a id="nav-logout" href="{{ url_for('logout') }}">Wyloguj</a>
  </span>
  {% endif %}
</header>
<main>
{% block content %}{% endblock %}
</main>
</body>
</html>
""",
    "login.html": """\
{% extends "base.html" %}
{% block title %}Logowanie{% endblock %}
{% block content %}
<h2>Logowanie</h2>
{% if error %}<div class="error" id="msg-error">{{ error }}</div>{% endif %}
<form method="post">
  <label for="username">Login</label>
  <input id="username" name="username" autocomplete="off">
  <label for="password">Hasło</label>
  <input id="password" name="password" type="password">
  <br><button id="btn-login" type="submit">Zaloguj</button>
</form>
{% endblock %}
""",
    "invoice_form.html": """\
{% extends "base.html" %}
{% block title %}Nowa faktura{% endblock %}
{% block content %}
<h2>Księgowanie faktury zakupowej</h2>
{% if error %}<div class="error" id="msg-error">{{ error }}</div>{% endif %}
<form method="post" id="invoice-form">
  {% for field, label in fields %}
  <label for="{{ field }}">{{ label }}</label>
  <input id="{{ field }}" name="{{ field }}" value="{{ values.get(field, '') }}">
  {% endfor %}
  <br><button id="btn-post" type="submit">Zaksięguj</button>
</form>
{% endblock %}
""",
    "invoice_posted.html": """\
{% extends "base.html" %}
{% block title %}Zaksięgowano{% endblock %}
{% block content %}
<div class="success" id="msg-success">
  Faktura zaksięgowana. Numer dokumentu: <b id="document-number">{{ document_number }}</b>
</div>
<a id="link-next-invoice" href="{{ url_for('new_invoice') }}">Wprowadź kolejną fakturę</a>
{% endblock %}
""",
    "postings.html": """\
{% extends "base.html" %}
{% block title %}Zaksięgowane{% endblock %}
{% block content %}
<h2>Zaksięgowane faktury ({{ rows|length }})</h2>
<table id="postings-table">
  <tr><th>Dokument</th><th>NIP</th><th>Faktura</th><th>PO</th><th>Brutto</th><th>Kiedy</th></tr>
  {% for r in rows %}
  <tr>
    <td>{{ r["document_number"] }}</td><td>{{ r["supplier_tax_id"] }}</td><td>{{ r["invoice_number"] }}</td>
    <td>{{ r["po_number"] }}</td><td>{{ "%.2f"|format(r["gross_amount"]) }}</td><td>{{ r["posted_at"] }}</td>
  </tr>
  {% endfor %}
</table>
{% endblock %}
""",
    "service_unavailable.html": """\
{% extends "base.html" %}
{% block title %}Błąd{% endblock %}
{% block content %}
<div class="error" id="msg-service-unavailable">Serwer chwilowo niedostępny (503). Spróbuj ponownie.</div>
{% endblock %}
""",
}

app = Flask(__name__)
app.jinja_loader = DictLoader(TEMPLATES)
app.secret_key = "mock-erp-for-testing-only"
app.permanent_session_lifetime = timedelta(minutes=SETTINGS["erp_session_timeout_minutes"])

# Form fields: (field id used by the robot's selectors, label shown to the user)
INVOICE_FIELDS = [
    ("supplier_tax_id", "NIP dostawcy"),
    ("invoice_number", "Numer faktury"),
    ("invoice_date", "Data faktury (RRRR-MM-DD)"),
    ("po_number", "Numer zamówienia (PO)"),
    ("net_amount", "Kwota netto"),
    ("vat_amount", "Kwota VAT"),
    ("gross_amount", "Kwota brutto"),
]

PO_QUERY = """
SELECT po.po_number, gr.gr_number, s.tax_id, s.name AS supplier_name,
       p.ean, p.name AS product_name, pl.ordered_qty, pl.unit_price_net,
       COALESCE(gl.received_qty, 0) AS received_qty
FROM purchase_orders po
JOIN suppliers s           ON s.id = po.supplier_id
JOIN po_lines pl           ON pl.po_number = po.po_number
JOIN products p            ON p.id = pl.product_id
LEFT JOIN goods_receipts gr ON gr.po_number = po.po_number
LEFT JOIN gr_lines gl       ON gl.gr_number = gr.gr_number AND gl.product_id = pl.product_id
WHERE po.po_number = ?
ORDER BY pl.line_no
"""


def get_db() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def simulate_latency() -> None:
    low, high = SETTINGS["erp_latency_ms"]
    time.sleep(random.randint(low, high) / 1000)


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("user"):
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapper


def parse_amount(value: str) -> float:
    return float(value.replace(",", ".").replace(" ", ""))


# web UI

@app.route("/")
def index():
    return redirect(url_for("new_invoice"))


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        simulate_latency()
        if (request.form.get("username") == SETTINGS["erp_username"]
                and request.form.get("password") == SETTINGS["erp_password"]):
            session.permanent = True
            session["user"] = request.form["username"]
            return redirect(request.args.get("next") or url_for("new_invoice"))
        error = "Nieprawidłowy login lub hasło."
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/invoices/new", methods=["GET", "POST"])
@login_required
def new_invoice():
    simulate_latency()
    error, values = None, {}
    if request.method == "POST":
        values = {field: request.form.get(field, "").strip() for field, _ in INVOICE_FIELDS}
        if random.randint(1, 100) <= SETTINGS["erp_failure_rate_percent"]:
            return render_template("service_unavailable.html"), 503
        error = validate_invoice(values)
        if not error:
            document_number = post_invoice(values)
            return render_template("invoice_posted.html", document_number=document_number)
    return render_template("invoice_form.html", fields=INVOICE_FIELDS, values=values, error=error)


@app.route("/invoices")
@login_required
def postings():
    with get_db() as db:
        rows = db.execute("SELECT * FROM postings ORDER BY document_number DESC").fetchall()
    return render_template("postings.html", rows=rows)


def validate_invoice(v: dict) -> str | None:
    """Return a Polish error message shown in the UI, or None when the invoice is valid."""
    if any(not v[field] for field, _ in INVOICE_FIELDS):
        return "Wszystkie pola są wymagane."
    try:
        datetime.strptime(v["invoice_date"], "%Y-%m-%d")
        net, vat, gross = (parse_amount(v[f]) for f in ("net_amount", "vat_amount", "gross_amount"))
    except ValueError:
        return "Niepoprawny format daty lub kwoty."
    if abs(net + vat - gross) > 0.02:
        return "Suma netto + VAT nie zgadza się z kwotą brutto."
    with get_db() as db:
        if not db.execute("SELECT 1 FROM suppliers WHERE tax_id = ?", (v["supplier_tax_id"],)).fetchone():
            return "Nie znaleziono dostawcy o podanym NIP."
        if not db.execute("SELECT 1 FROM purchase_orders WHERE po_number = ?", (v["po_number"],)).fetchone():
            return "Nie znaleziono zamówienia o podanym numerze."
        if db.execute("SELECT 1 FROM postings WHERE supplier_tax_id = ? AND invoice_number = ?",
                      (v["supplier_tax_id"], v["invoice_number"])).fetchone():
            return "Faktura o tym numerze od tego dostawcy jest już zaksięgowana (duplikat)."
    return None


def post_invoice(v: dict) -> str:
    with get_db() as db:
        next_no = db.execute("SELECT COUNT(*) FROM postings").fetchone()[0] + 1
        document_number = f"KZ/2026/{next_no:05d}"
        db.execute(
            "INSERT INTO postings VALUES (?,?,?,?,?,?,?,?,?,?)",
            (document_number, v["supplier_tax_id"], v["invoice_number"], v["po_number"], v["invoice_date"],
             parse_amount(v["net_amount"]), parse_amount(v["vat_amount"]), parse_amount(v["gross_amount"]),
             datetime.now().isoformat(timespec="seconds"), session["user"]))
    return document_number


# API

@app.route("/api/purchase-orders/<path:po_number>")
def api_purchase_order(po_number: str):
    """Purchase order with goods receipt quantities. Requires header X-Api-Key."""
    if request.headers.get("X-Api-Key") != SETTINGS["erp_api_key"]:
        return {"error": "Missing or invalid API key"}, 401
    simulate_latency()
    with get_db() as db:
        rows = db.execute(PO_QUERY, (po_number,)).fetchall()
    if not rows:
        return {"error": f"Purchase order {po_number} not found"}, 404
    first = rows[0]
    return {
        "po_number": first["po_number"],
        "gr_number": first["gr_number"],
        "supplier": {"tax_id": first["tax_id"], "name": first["supplier_name"]},
        "lines": [
            {"ean": r["ean"], "product_name": r["product_name"], "ordered_qty": r["ordered_qty"],
             "unit_price_net": r["unit_price_net"], "received_qty": r["received_qty"]}
            for r in rows
        ],
    }


if __name__ == "__main__":
    if not DB_PATH.exists():
        raise SystemExit(f"Database not found: {DB_PATH}\nRun first: python generate_data.py")
    app.run(host="127.0.0.1", port=5000, debug=False)
