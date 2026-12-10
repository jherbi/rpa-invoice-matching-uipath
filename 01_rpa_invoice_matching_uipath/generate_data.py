"""
Generate fictional test data for the RPA invoice matching project.

Creates (in the output directory, default: ./data):
  erp.db                  SQLite database of the mock ERP: suppliers, products,
                          purchase orders (PO), goods receipts (GR) and postings
  invoices/*.xml          purchase invoices in a simplified structure modelled on
                          the Polish KSeF FA(3) e-invoice schema (content in Polish)
  expected_results.csv    expected outcome for every invoice, used to measure
                          the robot's accuracy

All companies, tax IDs, products and amounts are fictional.
The same --seed always produces the same data set.

Usage:
  python generate_data.py
  python generate_data.py --invoices 200 --seed 7 --output-dir data
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent
SETTINGS = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))

# Buyer (our company). Fictional name and address.
BUYER = {
    "tax_id": "7792433421",
    "name": "Elektro-Sieć Demo S.A.",
    "address": "ul. Testowa 10, 60-001 Poznań",
}

SUPPLIER_NAMES = [
    "Voltrix Electronics", "Nordwave Audio", "Polar Home Appliances", "Kestrel Computers",
    "Brightline Displays", "Amberfield AGD", "Cobalt Mobile", "Lumina Lighting",
    "Tervo Gaming", "Hexacore Components", "Silverleaf Kitchen", "Orbis Smart Home",
    "Granite Storage", "Pixelpeak Cameras", "Meridian Cables", "Zenith Power",
    "Aurora Wearables", "Bluefjord Sound", "Quantis Printers", "Vertex Networking",
    "Redwood Appliances", "Skyline Drones", "Ironclad Peripherals", "Helios Solar Tech",
    "Northpeak Fitness Tech", "Cascade Coffee Machines", "Onyx Gaming Gear", "Riverstone TV",
    "Falcon Smart Devices", "Juniper Audio Lab",
]
LEGAL_FORMS = ["Sp. z o.o.", "S.A.", "Sp. z o.o. Sp.k."]
CITIES = ["Poznań", "Warszawa", "Wrocław", "Gdańsk", "Kraków", "Bydgoszcz", "Szczecin", "Katowice"]
WAREHOUSES = ["WH-01", "WH-02"]

# Product category (Polish, shown on invoices) -> purchase price range in PLN
CATEGORIES = {
    "Telewizor": (900, 4900), "Smartfon": (420, 3500), "Laptop": (1300, 5600),
    "Słuchawki": (55, 900), "Pralka": (840, 2800), "Lodówka": (1050, 4200),
    "Ekspres do kawy": (350, 2450), "Monitor": (350, 2100), "Konsola": (1050, 2100),
    "Odkurzacz": (210, 1750), "Drukarka": (210, 1400), "Router": (70, 630),
}


@dataclass(frozen=True)
class Scenario:
    code: str
    expected: str  # POST or EXCEPTION
    description: str
    weight: int


SCENARIOS = [
    Scenario("OK", "POST", "Invoice matches PO and goods receipt", 50),
    Scenario("OK_NAME_TYPO", "POST", "Supplier name has a typo, tax ID is correct", 8),
    Scenario("OK_MISSING_TAX_ID", "POST", "No supplier tax ID, supplier must be matched by name (fuzzy)", 4),
    Scenario("OK_WITHIN_TOLERANCE", "POST", "Unit price slightly higher than PO but within tolerance", 6),
    Scenario("PRICE_ABOVE_TOLERANCE", "EXCEPTION", "Unit price higher than PO beyond tolerance", 8),
    Scenario("QTY_ABOVE_RECEIPT", "EXCEPTION", "Invoiced quantity higher than quantity received", 6),
    Scenario("MISSING_PO", "EXCEPTION", "Invoice has no purchase order number", 4),
    Scenario("UNKNOWN_PO", "EXCEPTION", "Purchase order number does not exist in ERP", 2),
    Scenario("DUPLICATE", "EXCEPTION", "Same invoice sent twice (duplicate)", 3),
]

SCHEMA = """
CREATE TABLE suppliers (
    id INTEGER PRIMARY KEY,
    tax_id TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    city TEXT,
    payment_terms_days INTEGER
);
CREATE TABLE products (
    id INTEGER PRIMARY KEY,
    ean TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    category TEXT,
    vat_rate INTEGER
);
CREATE TABLE purchase_orders (
    po_number TEXT PRIMARY KEY,
    supplier_id INTEGER REFERENCES suppliers(id),
    order_date TEXT,
    status TEXT
);
CREATE TABLE po_lines (
    po_number TEXT REFERENCES purchase_orders(po_number),
    line_no INTEGER,
    product_id INTEGER REFERENCES products(id),
    ordered_qty INTEGER,
    unit_price_net REAL,
    PRIMARY KEY (po_number, line_no)
);
CREATE TABLE goods_receipts (
    gr_number TEXT PRIMARY KEY,
    po_number TEXT REFERENCES purchase_orders(po_number),
    receipt_date TEXT,
    warehouse TEXT
);
CREATE TABLE gr_lines (
    gr_number TEXT REFERENCES goods_receipts(gr_number),
    product_id INTEGER REFERENCES products(id),
    received_qty INTEGER
);
-- Filled by the mock ERP when the robot posts an invoice
CREATE TABLE postings (
    document_number TEXT PRIMARY KEY,
    supplier_tax_id TEXT,
    invoice_number TEXT,
    po_number TEXT,
    invoice_date TEXT,
    net_amount REAL,
    vat_amount REAL,
    gross_amount REAL,
    posted_at TEXT,
    posted_by TEXT,
    UNIQUE (supplier_tax_id, invoice_number)
);
"""


def make_tax_id(rng: random.Random) -> str:
    """Polish NIP with a valid check digit."""
    weights = [6, 5, 7, 2, 3, 4, 5, 6, 7]
    while True:
        digits = [rng.randint(1, 9)] + [rng.randint(0, 9) for _ in range(8)]
        check = sum(d * w for d, w in zip(digits, weights)) % 11
        if check != 10:
            return "".join(map(str, digits)) + str(check)


def make_ean13(rng: random.Random) -> str:
    """EAN-13 with Polish prefix 590 and a valid check digit."""
    digits = [5, 9, 0] + [rng.randint(0, 9) for _ in range(9)]
    total = sum(d * (3 if i % 2 else 1) for i, d in enumerate(digits))
    return "".join(map(str, digits)) + str((10 - total % 10) % 10)


def add_typo(name: str, rng: random.Random) -> str:
    """Change a company name the way people do: drop legal form, caps, 0 for O, swapped letters."""
    variants = [
        lambda n: n.split(" Sp.")[0].split(" S.A.")[0],
        lambda n: n.upper(),
        lambda n: n.replace("o", "0", 1) if "o" in n else n + " ",
        lambda n: n[:3] + n[4] + n[3] + n[5:],
    ]
    return rng.choice(variants)(name)


def build_database(db_path: Path, rng: random.Random, po_count: int):
    db = sqlite3.connect(db_path)
    db.executescript(SCHEMA)

    suppliers = []
    for i, base in enumerate(SUPPLIER_NAMES, 1):
        suppliers.append((i, make_tax_id(rng), f"{base} {rng.choice(LEGAL_FORMS)}",
                          rng.choice(CITIES), rng.choice([14, 21, 30, 45, 60])))
    db.executemany("INSERT INTO suppliers VALUES (?,?,?,?,?)", suppliers)

    products, price_by_product, supplier_by_product = {}, {}, {}
    product_id = 1
    for s in suppliers:
        brand = s[2].split()[0]
        for _ in range(3):
            category = rng.choice(list(CATEGORIES))
            low, high = CATEGORIES[category]
            name = f"{brand} {category} {rng.choice('ABCDEFGHKMXZ')}{rng.randint(100, 999)}"
            products[product_id] = (product_id, make_ean13(rng), name, category, 23)
            price_by_product[product_id] = round(rng.uniform(low, high), 2)
            supplier_by_product[product_id] = s[0]
            product_id += 1
    db.executemany("INSERT INTO products VALUES (?,?,?,?,?)", products.values())

    start = date(2026, 10, 1)
    orders = []
    for i in range(1, po_count + 1):
        supplier = rng.choice(suppliers)
        po_number = f"PO/2026/{i:05d}"
        order_date = start + timedelta(days=rng.randint(0, 55))
        own_products = [p for p, s in supplier_by_product.items() if s == supplier[0]]
        lines = [
            (po_number, line_no, p, rng.choice([2, 4, 5, 6, 10, 12, 20, 24, 50]), price_by_product[p])
            for line_no, p in enumerate(rng.sample(own_products, rng.randint(1, 3)), 1)
        ]
        gr_number = f"PZ/2026/{i:05d}"
        db.execute("INSERT INTO purchase_orders VALUES (?,?,?,?)",
                   (po_number, supplier[0], order_date.isoformat(), "RECEIVED"))
        db.executemany("INSERT INTO po_lines VALUES (?,?,?,?,?)", lines)
        db.execute("INSERT INTO goods_receipts VALUES (?,?,?,?)",
                   (gr_number, po_number, (order_date + timedelta(days=rng.randint(2, 7))).isoformat(),
                    rng.choice(WAREHOUSES)))
        db.executemany("INSERT INTO gr_lines VALUES (?,?,?)", [(gr_number, l[2], l[3]) for l in lines])
        orders.append({"po_number": po_number, "supplier": supplier, "order_date": order_date, "lines": lines})
    db.commit()
    db.close()
    return orders, products


def invoice_xml(invoice_number, issue_date, supplier, po_number, lines, products,
                supplier_name=None, omit_tax_id=False) -> str:
    """Render one invoice. Element names follow the KSeF FA(3) structure, content is Polish."""
    net = round(sum(round(qty * price, 2) for _, qty, price in lines), 2)
    vat = round(net * 0.23, 2)
    gross = round(net + vat, 2)
    rows = []
    for i, (product_id, qty, price) in enumerate(lines, 1):
        product = products[product_id]
        rows.append(f"""    <FaWiersz>
      <NrWierszaFa>{i}</NrWierszaFa>
      <GTIN>{product[1]}</GTIN>
      <P_7>{escape(product[2])}</P_7>
      <P_8A>szt.</P_8A>
      <P_8B>{qty}</P_8B>
      <P_9A>{price:.2f}</P_9A>
      <P_11>{qty * price:.2f}</P_11>
      <P_12>23</P_12>
    </FaWiersz>""")
    tax_id_xml = "" if omit_tax_id else f"\n      <NIP>{supplier[1]}</NIP>"
    order_xml = f"""
    <WarunkiTransakcji>
      <Zamowienia>
        <NrZamowienia>{po_number}</NrZamowienia>
      </Zamowienia>
    </WarunkiTransakcji>""" if po_number else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!-- Simplified structure modelled on KSeF FA(3). Fictional data. -->
<Faktura>
  <Naglowek>
    <KodFormularza kodSystemowy="FA (3)" wersjaSchemy="1-0E">FA</KodFormularza>
    <WariantFormularza>3</WariantFormularza>
    <DataWytworzeniaFa>{issue_date.isoformat()}T08:00:00Z</DataWytworzeniaFa>
  </Naglowek>
  <Podmiot1>
    <DaneIdentyfikacyjne>{tax_id_xml}
      <Nazwa>{escape(supplier_name or supplier[2])}</Nazwa>
    </DaneIdentyfikacyjne>
    <Adres><KodKraju>PL</KodKraju><AdresL1>{escape(supplier[3])}</AdresL1></Adres>
  </Podmiot1>
  <Podmiot2>
    <DaneIdentyfikacyjne>
      <NIP>{BUYER['tax_id']}</NIP>
      <Nazwa>{escape(BUYER['name'])}</Nazwa>
    </DaneIdentyfikacyjne>
    <Adres><KodKraju>PL</KodKraju><AdresL1>{escape(BUYER['address'])}</AdresL1></Adres>
  </Podmiot2>
  <Fa>
    <KodWaluty>PLN</KodWaluty>
    <P_1>{issue_date.isoformat()}</P_1>
    <P_2>{invoice_number}</P_2>
    <P_13_1>{net:.2f}</P_13_1>
    <P_14_1>{vat:.2f}</P_14_1>
    <P_15>{gross:.2f}</P_15>
    <RodzajFaktury>VAT</RodzajFaktury>
{chr(10).join(rows)}{order_xml}
  </Fa>
</Faktura>
"""


def generate(invoice_count: int, seed: int, output_dir: Path) -> list[dict]:
    rng = random.Random(seed)
    if output_dir.exists():
        shutil.rmtree(output_dir)
    (output_dir / "invoices").mkdir(parents=True)

    orders, products = build_database(output_dir / "erp.db", rng, po_count=invoice_count)
    tolerance = SETTINGS["price_tolerance_percent"]

    results, postable, used_numbers = [], [], set()
    for i, order in enumerate(orders, 1):
        supplier = order["supplier"]
        scenario = rng.choices(SCENARIOS, [s.weight for s in SCENARIOS])[0]
        if scenario.code == "DUPLICATE" and not postable:
            scenario = SCENARIOS[0]
        file_name = f"invoice_{i:03d}.xml"

        if scenario.code == "DUPLICATE":
            original = rng.choice(postable)
            source = (output_dir / "invoices" / original["file"]).read_text(encoding="utf-8")
            (output_dir / "invoices" / file_name).write_text(source, encoding="utf-8")
            results.append({**original, "file": file_name, "scenario": scenario.code,
                            "expected_result": scenario.expected,
                            "description": f"{scenario.description} (copy of {original['file']})"})
            continue

        lines = [(product_id, qty, price) for _, _, product_id, qty, price in order["lines"]]
        po_number, supplier_name, omit_tax_id = order["po_number"], None, False
        invoice_number = f"FV/{rng.randint(100, 999)}/{order['order_date'].month:02d}/2026"
        while (supplier[1], invoice_number) in used_numbers:  # keep invoice numbers unique per supplier
            invoice_number = f"FV/{rng.randint(100, 999)}/{order['order_date'].month:02d}/2026"
        used_numbers.add((supplier[1], invoice_number))
        issue_date = order["order_date"] + timedelta(days=rng.randint(3, 10))

        if scenario.code == "OK_NAME_TYPO":
            supplier_name = add_typo(supplier[2], rng)
        elif scenario.code == "OK_MISSING_TAX_ID":
            omit_tax_id, supplier_name = True, add_typo(supplier[2], rng)
        elif scenario.code == "OK_WITHIN_TOLERANCE":
            product_id, qty, price = lines[0]
            lines[0] = (product_id, qty, round(price * (1 + tolerance / 100 * 0.5), 2))
        elif scenario.code == "PRICE_ABOVE_TOLERANCE":
            product_id, qty, price = lines[0]
            lines[0] = (product_id, qty, round(price * rng.uniform(1.05, 1.15), 2))
        elif scenario.code == "QTY_ABOVE_RECEIPT":
            product_id, qty, price = lines[0]
            lines[0] = (product_id, qty + rng.randint(1, 3), price)
        elif scenario.code == "MISSING_PO":
            po_number = None
        elif scenario.code == "UNKNOWN_PO":
            po_number = f"PO/2026/{rng.randint(90000, 99999)}"

        (output_dir / "invoices" / file_name).write_text(
            invoice_xml(invoice_number, issue_date, supplier, po_number, lines, products,
                        supplier_name, omit_tax_id),
            encoding="utf-8")
        row = {"file": file_name, "invoice_number": invoice_number, "supplier_tax_id": supplier[1],
               "po_number": po_number or "", "scenario": scenario.code,
               "expected_result": scenario.expected, "description": scenario.description}
        results.append(row)
        if scenario.expected == "POST":
            postable.append(row)

    with open(output_dir / "expected_results.csv", "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(results[0]), delimiter=";")
        writer.writeheader()
        writer.writerows(results)
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--invoices", type=int, default=100, help="number of invoices (default: 100)")
    parser.add_argument("--seed", type=int, default=42, help="random seed (default: 42)")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data", help="output directory (default: data)")
    args = parser.parse_args()

    results = generate(args.invoices, args.seed, args.output_dir)
    to_post = sum(r["expected_result"] == "POST" for r in results)
    print(f"Generated {len(results)} invoices: {to_post} to post, {len(results) - to_post} exceptions.")
    print(f"Output: {args.output_dir.resolve()}")


if __name__ == "__main__":
    main()
