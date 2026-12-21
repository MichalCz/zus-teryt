# Polski TERYT, kody pocztowe i oddziały ZUS

Projekt pozwala sprawdzić, czy na podstawie kodu pocztowego można wskazać oddział ZUS. Skrypty pobierają dane TERYT, punkty adresowe PRG oraz wykazy jednostek ZUS i urzędów skarbowych do lokalnych baz SQLite. Po imporcie można bez połączenia z internetem zestawić dane adresowe z opublikowanym przez ZUS zasięgiem terytorialnym oddziałów i prześledzić wynik dopasowania.

Polecenia uruchamiaj z tego katalogu przy użyciu Pythona 3.10 lub nowszego. Skrypty importujące dane urzędów i jednostek ZUS korzystają z bibliotek do odczytu arkuszy wymienionych w `requirements.txt`. Import kodów pocztowych dla całego kraju wymaga też programu `unzip` z obsługą Deflate64 i ZIP64 (sprawdź `unzip -v`) oraz wolnego miejsca w katalogu docelowym na pobierane archiwum (około 564 MB w czasie testów) i nową bazę danych.

```sh
python -m pip install -r requirements.txt
python import_teryt.py
python import_zus.py
python import_tax_offices.py
python import_postcodes.py
python -m unittest discover -v
```

| Skrypt | Oficjalne źródło danych | Domyślny plik wynikowy i tabele |
| --- | --- | --- |
| `import_teryt.py` | [Pełne pliki eTERYT (GUS)](https://eteryt.stat.gov.pl/eTeryt/rejestr_teryt/udostepnianie_danych/baza_teryt/uzytkownicy_indywidualni/pobieranie/pliki_pelne.aspx), aktualne wersje podstawowe | `data/teryt.sqlite`: `terc`, `simc`, `ulic` |
| `import_zus.py` | [Arkusz z wykazem jednostek ZUS](https://www.zus.pl/o-zus/kontakt/oddzialy-inspektoraty-biura-terenowe), publikowany w domenie `zus.pl`, nie `gov.pl` | `data/zus.sqlite`: `zus_offices` (główny adres każdej jednostki) |
| `import_tax_offices.py` | [Arkusz z danymi teleadresowymi jednostek KAS](https://www.gov.pl/web/kas/dane-teleadresowe-jednostek-kas), tylko jednostki `US` i `WUS` | `data/tax_offices.sqlite`: `tax_offices` |
| `import_postcodes.py` | [Ogólnopolskie punkty adresowe PRG (GUGiK)](https://www.geoportal.gov.pl/pl/dane/panstwowy-rejestr-granic-prg/) | `data/postcodes.sqlite`: `postcode_teryt(postcode, terc, simc, address_count)` |

Wszystkie skrypty importu obsługują opcje `--output PATH` i `--force`. Aby sprawdzić, czy dane się zmieniły, uruchom ponownie to samo polecenie. Przy bezpośrednim pobieraniu skrypty wysyłają warunkowe żądanie GET (z użyciem `ETag` lub `Last-Modified`, jeśli są dostępne), a jeśli serwer zwróci plik, porównują jego sumę SHA-256. Skrypty importujące dane urzędów i jednostek ZUS najpierw ustalają adres aktualnie opublikowanego załącznika. W przypadku GUS skrypt korzysta z formularza zamiast pobierania warunkowego: pobiera trzy archiwa i sprawdza, czy ich pliki CSV zmieniły się bajt po bajcie, zanim przebuduje bazę.

Każda baza wynikowa zawiera czas importu `imported_at` w UTC i pozostałe informacje o przebiegu importu w tabeli `import_metadata`. Tabela `import_sources` zawiera adresy URL żądań i końcowe adresy URL, dostępne znaczniki HTTP oraz sumy SHA-256. Jeśli dane się nie zmieniły, baza i czas importu pozostają bez zmian. Nieudana aktualizacja nie zastępuje ostatniej poprawnie zapisanej bazy. Nie uruchamiaj równolegle kilku importów zapisujących do tego samego pliku.

Tabela kodów pocztowych pokazuje powiązania **zaobserwowane w punktach adresowych PRG**. Jeden kod pocztowy może odpowiadać kilku kodom TERC i SIMC. Rekordy bez poprawnego kodu pocztowego lub kodu gminy są pomijane. Puste pole `simc` oznacza brak poprawnego identyfikatora miejscowości. Kody są zapisywane jako tekst, z zachowaniem zer wiodących.

```sql
SELECT terc, simc, address_count
FROM postcode_teryt
WHERE postcode = '00-001'
ORDER BY address_count DESC;
```

W trakcie testów udało się utworzyć wszystkie cztery bazy z oficjalnych danych. Ogólnopolski import dał 73 864 powiązania dla 20 549 kodów pocztowych. W osobnym pomiarze archiwum ZIP pobierało się z prędkością około 0,36 MB/s (około 26 minut dla 564 MB przy tej prędkości). Po 10 minutach przetwarzanie danych jeszcze się nie rozpoczęło. Ponowne uruchomienie po udanym imporcie, bez zmian u źródła, zajęło 0,15 s i nie zmieniło czasu importu.

## Sprawdzanie przypisań do oddziałów ZUS bez połączenia z internetem

Pobierz oficjalny arkusz ZUS z linku w tabeli powyżej. Użyj tej samej wersji, z której powstała baza ZUS: skrypt porównuje sumę SHA-256 arkusza z zapisem w `data/zus.sqlite`. Poniższe polecenia korzystają wyłącznie z plików lokalnych i nie odpytują wyszukiwarki ZUS.

```sh
python audit_zus.py --workbook /sciezka/do/oficjalnego-arkusza-zus.xls
python lookup_zus.py 16-400 --explain
```

Skrypt zapisuje w `data/zus_audit.sqlite` numery wierszy arkusza, oryginalne opisy zasięgu terytorialnego, możliwe kody TERYT i wyniki dopasowania. Łączy nazwy z obszarów działania opublikowanych przez ZUS z identyfikatorami TERYT i sprawdza wszystkie powiązania danego kodu pocztowego zaobserwowane w PRG. Wskazuje oddział tylko wtedy, gdy wszystkie powiązania wskazują ten sam oddział. Nie wybiera inspektoratu, nie rozstrzyga na podstawie liczby adresów i nie wysyła zapytania do ZUS, gdy danych brakuje.

Opcja `--explain` pokazuje poszczególne powiązania dla kodu pocztowego i wyniki ich sprawdzenia. Kod zakończenia `1` oznacza brak rozstrzygnięcia lub brak kodu w danych; `2` oznacza nieprawidłowe dane wejściowe lub błąd pliku audytu.

## Zastrzeżenia

To nieoficjalny eksperyment, niepowiązany z instytucjami publikującymi dane i nieprzeznaczony do użytku produkcyjnego. Tabela kodów pocztowych nie jest oficjalnym wykazem ich przypisań. Wynik pokazuje zgodność z pobranymi publikacjami, a nie formalną właściwość urzędu lub oddziału dla danego adresu. Powtarzające się nazwy, niepełne powiązania lub brak danych pozwalających odróżnić dzielnice mogą uniemożliwić wskazanie oddziału. Właściwość urzędu lub oddziału potwierdź w odpowiedniej instytucji.

## Licencja

Kod w repozytorium jest udostępniony na [licencji MIT](LICENSE). Licencja nie obejmuje danych źródłowych. Warunki korzystania z tych danych podają ich wydawcy.
