# Robot RPA do weryfikacji i księgowania faktur zakupowych KSeF (UiPath)

Robot pobiera faktury zakupowe w formacie XML wzorowanym na e-fakturze **KSeF (FA(3))**, sprawdza
je z zamówieniem i przyjęciem towaru, księguje zgodne faktury w ERP, a rozbieżności przekazuje
księgowości z opisem przyczyny w formacie raportu Excel.

## Problem biznesowy

W dziale księgowości każda faktura zakupowa przed zaksięgowaniem musi zostać sprawdzona z dwoma
dokumentami: **zamówieniem** (czy zgadza się dostawca i cena) i **przyjęciem towaru** (czy
zafakturowano tyle, ile faktycznie dotarło). Ręcznie oznacza to:

- otwarcie faktury, wyszukanie zamówienia w ERP i porównywanie pozycji linia po linii,
- przepisanie danych z faktury do formularza księgowania,
- przy setkach faktur miesięcznie: godziny powtarzalnej pracy, ryzyko pomyłki przy przepisywaniu i opóźnienia.

Mój pomiar: **2 minuty 44 sekundy na jedną fakturę**, najszybszą metodą (kopiuj-wklej) wprowadzając wartości do ERP wraz z weryfikacją zgodności zamówienia z fakturą.

## Opis projektu

### 1. Działanie robota

Robot loguje się do ERP i księguje faktury przez formularz w przeglądarce.


![Robot księguje faktury w ERP](docs/images/04_robot.gif)

### 2. Wynik w kolejce Orchestratora

Każda faktura to osobna pozycja w kolejce z własnym statusem. Faktury zaksięgowane mają status
*Successful*, a faktury z rozbieżnościami *Failed* z typem **Business Exception** i opisem przyczyny, gotowym dla księgowości.

![Pozycje kolejki](docs/images/01_orchestrator_queue_results.png)


### 3. Oszczędność czasu

**Scenariusz:** 2 000 faktur miesięcznie, przy 70% faktur księgowanych automatycznie. Pozostałe 30% przekazywane do księgowości z powodem niezgodności, do ręcznej weryfikacji.

![Oszczędność czasu](docs/images/02_presentation.png)

**Czas przetworzenia faktury przez robota jest różny w zależności od mocy obliczeniowej maszyny na której jest uruchomiony.*

### 4. Raport Excel dla księgowości

Na koniec przebiegu robot zapisuje raport Excel z wynikiem każdej faktury: plik, numer faktury,
NIP dostawcy, status (*Zaksięgowana* / *Do wyjaśnienia*) i powód. Księgowość dostaje jedną listę
faktur do wyjaśnienia, z opisem problemu przy każdej, bez logowania do Orchestratora.

![Raport Excel dla księgowości](docs/images/03_excel_report.png)

---

## Szczegóły techniczne

### Przepływ procesu

```mermaid
flowchart TD
    A["Folder z fakturami XML"] --> B["InvoiceDispatcher<br/>odczyt XML"]
    B --> Q[("Kolejka Orchestrator<br/>PurchaseInvoices")]
    Q --> C["InvoicePerformer (REFramework)<br/>logowanie do ERP"]
    C --> D{"Numer PO<br/>na fakturze?"}
    D -- nie --> BE["Business Exception<br/>do wyjaśnienia przez księgowość"]
    D -- tak --> E["Pobranie zamówienia i przyjęcia<br/>REST API ERP"]
    E --> F{"PO istnieje?"}
    F -- nie --> BE
    F -- tak --> G{"Dostawca zgodny?<br/>NIP lub nazwa (Levenshtein ≥ 0.8)"}
    G -- nie --> BE
    G -- tak --> H{"3-way match:<br/>cena maks. 2% wyższa niż w zamówieniu? zafakturowano nie więcej sztuk, niż przyjęto do magazynu?"}
    H -- nie --> BE
    H -- tak --> I["Księgowanie w ERP<br/>formularz w przeglądarce"]
    I --> J{"Odpowiedź ERP"}
    J -- "zaksięgowano" --> S["Successful<br/>numer dokumentu KZ"]
    J -- "błąd walidacji<br/>(np. duplikat)" --> BE
    J -- "awaria 503" --> SE["System Exception<br/>ponowne logowanie i retry"]
    SE --> Q
    S --> R["Raport Excel<br/>dla księgowości"]
    BE --> R
```

1. **InvoiceDispatcher** czyta faktury XML (uproszczona struktura KSeF FA(3): `P_2` numer faktury, `P_13_1`/`P_14_1`/`P_15` kwoty, `FaWiersz` pozycje, `NrZamowienia` numer PO) z folderu i dodaje je do kolejki `PurchaseInvoices`
   (referencja = nazwa pliku, unikalna, więc ta sama faktura nie trafi do kolejki dwa razy).
2. **InvoicePerformer** (REFramework) loguje się do ERP i przetwarza kolejkę po jednej fakturze:
   - pobiera zamówienie i przyjęcie towaru przez REST API (szybki i stabilny odczyt)
   - sprawdza reguły biznesowe (tabela niżej)
   - zgodną fakturę wpisuje do formularza ERP i odczytuje numer dokumentu
   - niezgodną oznacza jako Business Exception
3. Na końcu przebiegu robot tworzy **raport Excel** z wynikiem każdej faktury.

### Reguły biznesowe i obsługa wyjątków

| Sytuacja | Typ wyjątku | Co się dzieje |
| --- | --- | --- |
| Brak numeru zamówienia na fakturze | Business | Faktura do wyjaśnienia, bez ponawiania |
| Zamówienie nie istnieje w ERP (API 404) | Business | j.w. |
| Dostawca niezgodny (NIP, a przy braku NIP nazwa < 80% podobieństwa) | Business | j.w. |
| Cena jednostkowa wyższa niż w PO o więcej niż 2% | Business | j.w., w opisie cena z faktury i z PO |
| Zafakturowano więcej sztuk, niż przyjęto | Business | j.w., w opisie obie ilości |
| ERP odrzuca fakturę (np. duplikat) | Business | Opis błędu przepisany z ERP |
| ERP niedostępny (503), błąd API, brak elementu na stronie | System | Zrzut ekranu, ponowne logowanie, kolejka ponawia pozycję (1 raz) |

Rozróżnienie jest celowe: **Business Exception** to problem z danymi, którego ponowienie nie
naprawi, więc trafia do człowieka. **System Exception** to awaria techniczna, więc robot
próbuje ponownie.

### Scenariusze testowe

Generator tworzy 100 faktur (seed 42), w tym celowo dużo przypadków problematycznych, żeby sprawdzić każdą regułę.

| Scenariusz | Liczba | Oczekiwany wynik |
| --- | --- | --- |
| OK | 56 | Zaksięguj |
| OK_NAME_TYPO: literówka w nazwie dostawcy, NIP poprawny | 6 | Zaksięguj |
| OK_MISSING_TAX_ID: brak NIP, dostawca rozpoznany po nazwie | 5 | Zaksięguj |
| OK_WITHIN_TOLERANCE: cena wyższa, ale w tolerancji | 3 | Zaksięguj |
| PRICE_ABOVE_TOLERANCE: cena ponad tolerancję | 12 | Wyjątek |
| QTY_ABOVE_RECEIPT: zafakturowano więcej, niż przyjęto | 5 | Wyjątek |
| UNKNOWN_PO: nieznany numer zamówienia | 5 | Wyjątek |
| MISSING_PO: brak numeru zamówienia | 2 | Wyjątek |
| DUPLICATE: ta sama faktura drugi raz (odrzuca ją ERP) | 6 | Wyjątek |
| **Razem** | **100** | **70 zaksięguj / 30 wyjątków** |

### Analiza czasu

| | Wartość | Źródło |
| --- | --- | --- |
| Czas ręczny na fakturę | 2:44 min | pomiar: średnia z 5 faktur, najszybsza metoda (kopiuj-wklej) |
| Czas robota na fakturę | ~12 s | pomiar: 100 faktur w 20:02 min |
| Faktury obsłużone w pełni automatycznie | 70% | wynik testu |
| Wolumen | 2 000 faktur / miesiąc | założenie |
| Nadzór nad robotem | 5 h / miesiąc | założenie |

Przy tych założeniach czas pracy księgowości spada z **91 h do 32 h miesięcznie (−65%)**.
Faktury z wyjątkiem są liczone jako pełna obsługa ręczna.

### Uruchomienie

Wymagania: Windows, Python 3.11+, UiPath Studio (Community) z dostępem do Orchestratora, Microsoft Edge z rozszerzeniem UiPath.

**1. Demo ERP i dane testowe**
```
pip install -r requirements.txt
python generate_data.py
python erp_mock/app.py
```
ERP działa pod http://127.0.0.1:5000 (login i hasło w `config.json`).
Ponowne `python generate_data.py` czyści bazę i tworzy te same dane od nowa (przy zatrzymanym ERP).

**2. Orchestrator** (folder Shared)
- kolejka `PurchaseInvoices`: Enforce unique references, Auto retry, Max retries = 1,
- asset `ERP_Login` (Credential): login i hasło do ERP,
- asset `ERP_ApiKey` (Credential): w polu hasła klucz API z `config.json`.

**3. Robot**
- otwórz `uipath/InvoiceDispatcher` i uruchom: 100 faktur trafia do kolejki,
- otwórz `uipath/InvoicePerformer` i uruchom: robot przetwarza kolejkę i zapisuje raport w `Reports/`.

### Struktura repozytorium

| Ścieżka | Zawartość |
| --- | --- |
| `uipath/InvoiceDispatcher/` | Projekt UiPath: odczyt XML i kolejka |
| `uipath/InvoicePerformer/` | Projekt UiPath (REFramework): weryfikacja, księgowanie, raport |
| `erp_mock/app.py` | Demo ERP: logowanie, formularz księgowania, REST API zamówień |
| `generate_data.py` | Generator danych: baza ERP, 100 faktur XML, oczekiwane wyniki |
| `config.json` | Ustawienia Demo ERP i generatora |
| `docs/images/` | Zrzuty ekranu i materiały do README |

### Decyzje projektowe

- **Odczyt przez API, zapis przez UI:** Dane zamówienia robot pobiera przez REST API, bo to szybsze
  i odporne na zmiany wyglądu strony. Księgowanie odbywa się przez formularz, jak w systemach,
  które nie udostępniają API do zapisu.
- **Dispatcher i Performer:** Podział pozwala skalować przetwarzanie na kilka robotów
  i ponawiać pojedyncze faktury bez powtarzania całego przebiegu.
- **Walidacja ERP:** Duplikaty wyłapuje system docelowy, a robot przekazuje
  jego komunikat dalej, zamiast powielać tę logikę u siebie.
- **Bezpieczne dane dostępowe:** Login i klucz API są w assetach typu Credential, nie w kodzie ani w repo.
- **Raport z kolejki:** Raport powstaje z danych Orchestratora, więc zawsze zgadza się z kolejką.

### Ograniczenia i dalszy rozwój

- Optymalizacja czasu wprowadzania danych do formularza (obecnie ~12 s na fakturę)
- Kontrola wygaśnięcia sesji ERP i wylogowanie na końcu przebiegu
- Wysyłka raportu e-mailem do księgowości (narazie generowanie raportu do folderu)
- Odczyt faktur bezpośrednio z KSeF zamiast z folderu.
- Cykliczna praca robota według harmonogramu (w przypadku Demo ERP, generującego dane cyklicznie)

### Technologie

UiPath Studio (C#), REFramework, Orchestrator (kolejki, assety Credential), UI Automation (Edge),
HTTP/JSON, XML (LINQ to XML), Excel, Python (Flask, SQLite).
