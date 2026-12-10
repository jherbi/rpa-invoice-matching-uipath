# RPA Invoice Matching Bot (UiPath)

> **EN summary:** UiPath robot that processes purchase invoices (KSeF FA(3)-style XML), performs a
> 3-way match against purchase orders and goods receipts, posts matching invoices in an ERP and routes
> discrepancies to accounts payable. Built with REFramework, Orchestrator queues, REST API and UI automation.
> Includes a mock ERP and a fictional test data generator.

Robot RPA do automatycznego księgowania faktur zakupowych. Robot pobiera faktury w formacie wzorowanym
na KSeF FA(3), uzgadnia je z zamówieniem (PO) i przyjęciem towaru (PZ), zgodne księguje w systemie ERP,
a faktury z rozbieżnościami przekazuje do księgowości z opisem przyczyny. Wszystkie dane są fikcyjne.

> Status: w budowie. Wyniki, schemat i nagranie zostaną uzupełnione po ukończeniu robota.

## Zawartość

| Plik | Do czego służy |
| --- | --- |
| `config.json` | Ustawienia: tolerancja ceny, login i klucz API do ERP, opóźnienia i awarie atrapy |
| `generate_data.py` | Tworzy `data/`: bazę `erp.db`, 100 faktur w `invoices/` i `expected_results.csv` |
| `erp_mock/app.py` | Atrapa ERP: logowanie, formularz księgowania (UI po polsku) i REST API zamówień |

## Uruchomienie (Windows, PowerShell)

```
pip install -r requirements.txt
python generate_data.py
python erp_mock/app.py
```

Atrapa ERP działa pod http://127.0.0.1:5000 (login i hasło w `config.json`).
API: `GET /api/purchase-orders/<nr_po>` z nagłówkiem `X-Api-Key`.
Ponowne `python generate_data.py` tworzy dane od nowa.

## Jak działa robot

1. **Dispatcher** czyta faktury XML z folderu i dodaje je do kolejki w UiPath Orchestrator.
2. **Performer** (REFramework) przetwarza kolejkę po jednej fakturze:
   - pobiera zamówienie i przyjęcie towaru z ERP przez REST API,
   - sprawdza 5 reguł: numer PO, dostawca (NIP lub fuzzy matching nazwy), cena w tolerancji,
     ilość nie większa niż przyjęta, brak duplikatu,
   - zgodną fakturę księguje przez formularz w ERP (automatyzacja UI),
   - niezgodną oznacza jako Business Exception z opisem przyczyny.

## Scenariusze testowe

| Scenariusz | Oczekiwany wynik |
| --- | --- |
| OK | Zaksięguj |
| OK_NAME_TYPO – literówka w nazwie dostawcy, NIP poprawny | Zaksięguj |
| OK_MISSING_TAX_ID – brak NIP, dostawca rozpoznany po nazwie | Zaksięguj |
| OK_WITHIN_TOLERANCE – cena wyższa, ale w tolerancji | Zaksięguj |
| PRICE_ABOVE_TOLERANCE – cena ponad tolerancję | Wyjątek |
| QTY_ABOVE_RECEIPT – zafakturowano więcej, niż przyjęto | Wyjątek |
| MISSING_PO / UNKNOWN_PO – brak lub nieznany numer zamówienia | Wyjątek |
| DUPLICATE – ta sama faktura drugi raz | Wyjątek |

## Technologie

UiPath Studio (C#), REFramework, Orchestrator (kolejki, assety), HTTP/JSON, XML, UI automation,
Python (Flask, SQLite).

## Wyniki

_Do uzupełnienia: skuteczność robota względem `expected_results.csv`, czas przetworzenia 100 faktur, link do nagrania._
