# Eco-Wind — symulator telemetrii farmy

Ta kopia zawiera odświeżony interfejs. Dane i rejestr zdarzeń są przechowywane w katalogach tej kopii.

Uruchom `Uruchomienie.bat` w głównym folderze projektu. Na tym komputerze skrypt może użyć Pythona dołączonego do Codex; na innym potrzebny jest Python 3.10 lub nowszy z Tkinter i pakietem `cryptography` (`python -m pip install -r Dokumentacja/requirements.txt`). Można też wykonać `python Aplikacja/app.py` z katalogu głównego projektu.

W folderze głównym znajdują się trzy pliki uruchamiające: `Uruchomienie.bat`, `Administracja.bat` i `Symulator lokalny.bat`. Kod programu jest w `Aplikacja/`, testy w `Testy/`, wytrenowany model ML w `modele/`, a instrukcja i zależności w `Dokumentacja/`. Istniejące `Raporty/`, `ustawienia/`, `dane_archiwalne/`, `vendor/` i `mqtt/` pozostają w katalogu głównym. Wszystkie testy można uruchomić poleceniem `python Testy/uruchom_testy.py`.

## Analiza uczenia maszynowego (ML)

Aplikacja zawiera niezależny, hybrydowy moduł uczenia maszynowego napisany w czystym Pythonie (bez dodatkowych zależności `pip` ponad `cryptography`), działający w SCADA po odbiorze telemetrii z lokalnego brokera MQTT:

- **Nienadzorowany detektor anomalii (`IsolationForest`)** — uczony wyłącznie na próbkach pracy normalnej, wykrywa zarówno znane awarie, jak i wcześniej niewidziane odchylenia poza rozkładem (OOD).
- **Nadzorowany klasyfikator wieloklasowy (`RandomForestClassifier`)** — rozpoznaje konkretne scenariusze awarii turbin (`gearbox_overheat`, `gearbox_resonance`, `generator_overheat`, `pitch_fault`, `grid_disconnect`), stacji transformatorowej (`failure`, `communication_failure`, `cyberattack`) oraz manipulacji telemetrią (`telemetry_replay`, `telemetry_spoof`, `telemetry_drop`), korzystając wyłącznie z cech pomiarowych, relacji fizycznych oraz stanu czasowego (bez odczytu etykiet symulatora).
- **Integracja z SCADA i GUI** — dla rekordów bez własnej flagi `is_anomaly` (np. z lokalnego symulatora) moduł ML dostarcza flagę `is_anomaly`, metrykę `ml_anomaly_score` (dostępną na kafelkach i wykresach) oraz rozpoznaną klasę w `edge_ai` i `ml_analysis`, dzięki czemu aktywują się alarmy oraz automatyczne raporty incydentów w `Raporty/Incydenty/`. Dla zewnętrznych API dostarczających własną flagę `is_anomaly` oryginalna ocena API pozostaje nienaruszona, a predykcja ML jest pokazywana porównawczo w zakładce **Analiza ML**.
- **Plik modelu i ponowny trening** — gotowy model znajduje się w `modele/eco_wind_ml_model.json`. Można go przetrenować z poziomu zakładki **Analiza ML** (przycisk **Przetrenuj model**) albo z wiersza poleceń: `python Aplikacja/train_ml.py`.

## Administracja i lokalny broker

Uruchom osobno `Administracja.bat`. Wpisz nazwę i pełny adres HTTP/HTTPS API, sprawdź połączenie, a następnie wybierz **Zapisz i wybierz**. Można zapisać wiele serwerów i wrócić do wcześniej wybranego. API musi zwracać poprawny status, `scenario_id: scenariusz_7` oraz dane urządzeń w formacie obsługiwanym przez aplikację. Wybór jest zapisywany w `ustawienia/serwery.json` i uwzględniany automatycznie w głównej aplikacji. Po zmianie źródła poprzednie kafelki i serie są czyszczone, trwające raporty incydentów zamykane jako przerwane, a spóźniona odpowiedź poprzedniego serwera jest odrzucana. Wpisywane adresy są przechowywane w pliku jako zwykły tekst; nie należy umieszczać w nich haseł lub tokenów.

Główna aplikacja automatycznie uruchamia dostarczony w `vendor/mosquitto` broker Eclipse Mosquitto 2.1.4 dla Windows x64 i łączy się z nim. Broker nasłuchuje wyłącznie na **127.0.0.1:1883**. Wymaga użytkownika `ecowind` i losowego hasła, zachowanego między uruchomieniami w `%LOCALAPPDATA%\EcoWind\broker\credentials.json`; w zakładce MQTT można je podejrzeć przyciskiem **Pokaż hasło**. Hasło jest przechowywane w tym pliku w postaci jawnej, dlatego dostęp do profilu użytkownika powinien być ograniczony. Reguła MQTT zezwala temu użytkownikowi na odczyt i zapis `ecowind/#`. Trwała baza brokera znajduje się w tym samym katalogu. Po zamknięciu aplikacji broker jest zamykany i zapisuje bazę. W razie zajętego portu lub innego błędu zakładka MQTT pokazuje problem; aplikacja nie przejmuje obcego procesu. Dane symulowane zaczynają być publikowane po wykonaniu kroku lub włączeniu symulacji automatycznej.

Broker działa tylko na komputerze lokalnym i wymaga TLS z weryfikacją lokalnego certyfikatu oraz logowania. Lokalna aplikacja używa tego samego zabezpieczenia dla mostu telemetrii API i połączenia w zakładce MQTT. Przy pierwszym uruchomieniu tworzony jest unikatowy certyfikat i klucz w `%LOCALAPPDATA%\EcoWind\tls`; certyfikat jest zaufany tylko przez skonfigurowane połączenia aplikacji, nie jest instalowany w systemowym magazynie zaufania. Nie udostępniaj klucza ani nie przenoś go z projektem. Ustawienia dla odbiorców z innych komputerów, indywidualnych kont i pracy jako niezależna usługa wymagają odrębnej konfiguracji. Folder `mqtt` zawiera starszą, oddzielną konfigurację laboratoryjną Docker/mTLS i nie jest potrzebny do uruchomienia lokalnego brokera.

## Lokalny symulator telemetrii

1. W `Administracja.bat` wybierz na liście **Symulator lokalny** i kliknij **Zapisz i wybierz**, albo użyj przycisku **Wybierz lokalne API**. Dotychczasowe serwery pozostają na liście.
2. Uruchom `Uruchomienie.bat`. Główna aplikacja automatycznie uruchomi symulator w tle, pobierze jego odpowiedzi i przekaże je przez lokalny broker MQTT. Dane są odświeżane co sekundę podczas pracy SCADA; osobne okno symulatora nie musi być otwarte.
3. W administracji wybierz WT-01, WT-04 albo stację transformatorową i scenariusz, a następnie kliknij **Zastosuj scenariusz**. W oknie `Symulator lokalny.bat` kliknięcie kafelka scenariusza w danym urządzeniu uruchamia go od razu. Podświetlenie i podpis „Aktywny” wskazują stan już zastosowany. Okno symulatora służy do sterowania scenariuszami; dane telemetryczne wyświetla aplikacja SCADA. Powrót do **Pracy normalnej** kończy symulowaną anomalię.

Serwer symulatora nasłuchuje wyłącznie na `127.0.0.1:8765` i obsługuje HTTPS z weryfikacją lokalnego certyfikatu. Stary adres HTTP symulatora jest podczas odczytu ustawień automatycznie zamieniany na HTTPS, z zachowaniem wybranego źródła. Jeśli symulator był już uruchomiony w osobnym oknie, SCADA korzysta z istniejącego serwera HTTPS, a po jego zatrzymaniu uruchamia własny; podczas przełączenia dane mogą na chwilę stać się archiwalne. Zmiana źródła na inne API lub zamknięcie SCADA zatrzymuje tylko symulator uruchomiony przez SCADA. Jeśli port jest zajęty przez inny program, aplikacja zgłasza problem i nie traktuje go jako symulatora. HTTPS chroni transmisję, nie szyfruje zapisanych raportów; dostęp do lokalnego HTTPS nie wymaga osobnego logowania.

Dla każdej turbiny dostępne są cztery dodatkowe scenariusze awarii:

- **Przegrzanie przekładni** — rośnie temperatura oleju, a model zmniejsza obroty i moc.
- **Przegrzanie generatora** — rośnie temperatura uzwojenia, a model ogranicza obroty i moc.
- **Usterka ustawiania łopat** — rzeczywisty kąt łopat odbiega od zadanego, stan napędu wskazuje błąd, a obroty i moc maleją.
- **Odłączenie od sieci** — symulowane zabezpieczenie zatrzymuje wirnik, ustawia łopaty w pozycji zatrzymania, otwiera wyłącznik i obniża moc do zera. Łączność telemetryczna z turbiną pozostaje aktywna.

Symulowana moc farmy jest odpowiednio zmniejszana. Dane obejmują dodatkowo temperaturę uzwojenia generatora, zadany kąt łopat i stan ich ustawiania. Po wybraniu pracy normalnej urządzenie wraca do wartości bazowych. Scenariusze są syntetyczne: wartości służą wyłącznie do demonstracji, nie są progami diagnostycznymi ani progami zabezpieczeń rzeczywistej turbiny.

Dobór rodzajów problemów i obserwowanych wielkości oparto na [przeglądzie układów napędowych i monitorowania turbin](https://wes.copernicus.org/articles/7/387/2022/), [omówieniu awarii łożysk przekładni (DOE)](https://www.energy.gov/cmei/systems/articles/zeroing-no-1-cause-wind-turbine-gearbox-failures) oraz [opisie układu ustawiania łopat (DOE)](https://www.energy.gov/cmei/systems/explore-wind-turbine-text-version) i [opisie wyłączenia przy zaniku sieci (DOE)](https://www.energy.gov/cmei/systems/windexchange/small-wind-guidebook). Kierunki zmian są uproszczonym modelem; konkretne wartości nie pochodzą z tych źródeł. Przebiegi pracy normalnej WT-01 pochodzą z lokalnych raportów incydentów.

Dla obu turbin dostępne są trzy scenariusze manipulacji telemetrią: **Fałszowanie danych** zmienia zgłaszany odczyt wiatru, **Powtarzanie odczytów** wielokrotnie podaje tę samą wcześniejszą próbkę, a **Usuwanie odczytów** pomija prędkość wiatru i moc czynną w przesyłanej telemetrii. Scenariusze są również dostępne dla stacji transformatorowej: fałszowanie zaniża zgłaszaną moc farmy, powtarzanie przesyła dawną próbkę jej parametrów, a usuwanie pomija moc farmy i liczbę turbin online. Czas pakietu oznacza czas otrzymania generowanego odczytu. Są to przykładowe dane syntetyczne; scenariusze nie wykonują rzeczywistych ataków ani nie zmieniają infrastruktury.

Stacja ma dwa scenariusze awarii: **Zanik zasilania stacji** pokazuje zerową moc farmy i łącze w stanie OFFLINE; **Awaria łączności stacji** pokazuje zerowe wykorzystanie łącza, brak turbin online i ponawianie połączeń, przy zachowanej mocy farmy oraz zasilaniu. Liczba turbin online oznacza w tym modelu turbiny dostępne przez łącze stacji, a same turbiny zachowują własne symulowane odczyty. Informacje diagnostyczne są nadal przesyłane do SCADA symulowaną drogą nadzorczą, aby można było obserwować awarię.

Wszystkie rekordy tego serwera są oznaczone jako symulacja, a główna aplikacja wyświetla napis **SYMULACJA**. Symulator stale wysyła pełne próbki parametrów; scenariusz zmienia wyłącznie odczyty i rzeczywiste stany modelowanych elementów. `operation_mode` zawsze wynosi `normal`, a odpowiedź nie zawiera nazwy wybranego scenariusza, flagi `is_anomaly`, alertów ani wygenerowanych wyników klasyfikacji TinyML. Brak flagi oznacza stan oczekujący na analizę, a nie potwierdzenie braku anomalii. Scenariusz pozostaje widoczny operatorowi w panelu symulatora i zapisany w jego konfiguracji, ale nie jest przekazywany przez API ani MQTT. Dopóki niezależny model nie dostarczy oceny, raporty incydentów oparte na `is_anomaly` nie powstaną dla tego źródła; trwała historia pomiarów nadal jest zapisywana. Zewnętrzne API zachowują własne flagi i dotychczasowe raportowanie. Normalne wartości WT-01 pochodzą z zapisanych próbek incydentu, a wzorce WT-04 i stacji z lokalnego zapisu archiwalnego. Symulator dodaje do liczbowych pomiarów WT-04 i stacji powolne, syntetyczne zmiany; zmiany mocy farmy są powiązane ze zmianami mocy WT-04. Stany urządzeń i liczba turbin online pozostają stabilne w pracy normalnej. Czasy emitowanych próbek są bieżące, aby można je było oglądać na wykresach, natomiast są to dane testowe. Nowa sesja symulatora rozpoczyna się od pracy normalnej. Otwarcie panelu dla już działającego symulatora ani automatyczne przejęcie działającej sesji nie zmieniają jej scenariusza.

## Obsługa

Zakładka **Telemetria API** wyświetla dane pobrane z serwera i przekazane przez lokalny broker MQTT. W zakładce **Połączenie MQTT** dostępne są ustawienia brokera oraz przyciski **Jeden krok** i **Start automatyczny** sterujące generowaniem symulowanych danych do MQTT. Reset przywraca stan początkowy symulacji i usuwa jej historię z pamięci.

Przycisk **Zapisz wyniki…** w zakładce MQTT eksportuje historię symulacji do JSON albo CSV. JSON zawiera również symulowane komunikaty i zdarzenia; CSV zawiera kolumny parametrów z jednostkami w nazwach pól. Zachowywanych jest ostatnich 500 kroków i 1000 zdarzeń.

## Raporty pomiarów

Katalog `Raporty/Historia pomiarów/` zawiera oddzielny folder dla każdego urządzenia z telemetrii API. Są już przygotowane foldery dla WT-01, WT-04 i stacji transformatorowej; dla kolejnych urządzeń folder powstanie automatycznie. Każdy odebrany przez MQTT bieżący rekord jest dopisywany do pliku danego urządzenia jako osobny wiersz JSON Lines. Wiersz zawiera pełny rekord pomiaru, oryginalny czas pomiaru w rekordzie, czas odbioru UTC, czas zestawu i identyfikator źródła. Dane symulacji MQTT nie są zapisywane jako pomiary API.

Okresy raportów trwają dwie minuty od uruchomienia rejestru; zmiana serwera rozpoczyna nowy okres. Nazwa pliku zawiera lokalną datę, godzinę i nazwę urządzenia. Plik powstaje po pierwszym odczycie w danym okresie: jeśli brak danych urządzenia lub połączenia, nie powstają puste raporty ani sztuczne próbki. Gdy API zwróci ten sam rekord ponownie, zapisywana jest kolejna odebrana odpowiedź. Ponowne uruchomienie nie nadpisuje wcześniejszych raportów. Historia nie jest automatycznie usuwana.

Zapis odbywa się w tle i jest opróżniany podczas normalnego zamykania aplikacji. Błąd zapisu jest sygnalizowany w oknie; w takiej sytuacji historia może być niepełna. Dane z kafelków oznaczonych jako archiwalne nie są dopisywane jako nowe pomiary.

## Rejestr anomalii i incydentów

Wewnętrzne zdarzenia anomalii lub utraty łączności symulowanej turbiny mogą być zapisywane do `Raporty/Incydenty/incydenty.jsonl`. Przy resecie aktywne zdarzenia symulacji są zamykane w rejestrze. Interfejs nie udostępnia przycisków ręcznego wywoływania tych zdarzeń. Rejestr nie jest usuwany przez reset aplikacji; plik powstaje przy pierwszym zdarzeniu, a nowe wpisy są dopisywane na końcu.

Rejestrowane są także zmiany flagi `is_anomaly` w odebranych danych API: pierwsze zaobserwowanie wartości `true` oraz późniejsze zaobserwowanie `false`. Powtarzające się aktywne odczyty nie tworzą kolejnych wpisów. Brak wartości, brak urządzenia w odpowiedzi oraz błąd pobrania nie oznaczają zakończenia anomalii. Stan obserwacji API jest przechowywany w pamięci: po restarcie aktywna anomalia może zostać ponownie zapisana jako nowo zaobserwowana.

Każde urządzenie jest sprawdzane niezależnie. Nawet pojedyncza flaga `is_anomaly: true` powoduje zapis początku zdarzenia dla danego urządzenia oraz wyświetlenie czerwonego podsumowania w górnej części okna. Przy braku danych lub błędzie komunikat wskazuje nieaktualność i nie potwierdza zakończenia incydentu. Aplikacja reaguje na flagę otrzymaną z API; nie wyznacza anomalii przez samodzielne ustawianie progu dla `anomaly_score`.

Każda linia pliku jest osobnym obiektem JSON z czasem zapisu UTC, rodzajem, źródłem (`symulacja` albo `api`), identyfikatorem urządzenia i stanem (`poczatek` albo `koniec`). Dla symulacji zapisywany jest również krok i czas symulacji, a dla API czas próbki przekazany przez serwer, jeśli jest dostępny. Czas zapisu to czas zaobserwowania zmiany przez aplikację; czas próbki API nie musi oznaczać faktycznego początku zdarzenia. Jeśli plik nie może zostać zapisany, aplikacja ostrzega użytkownika.

Po wykryciu anomalii API tworzony jest również osobny raport w `Raporty/Incydenty/`. Zawiera pełne odebrane dane telemetryczne wszystkich urządzeń z dostępnych pięciu minut przed wykryciem, przez czas trwania anomalii i pięć minut po jej potwierdzonym zakończeniu. Zdarzenia oraz fazy przed, w trakcie i po anomalii są wyraźnie oznaczone. Kolejne odpowiedzi dopisywane są na bieżąco, a nie dopiero po upływie całego okna. Oddzielne lub nakładające się anomalie mają osobne raporty. Wcześniejsze pliki pozostają w oryginalnym katalogu `rejestr_zdarzen` i ich kopie znajdują się w nowym katalogu incydentów.

Okna czasowe liczone są od zaobserwowania zdarzeń przez aplikację. Oryginalne czasy próbek z API pozostają w danych. Pełne pięć minut danych przed anomalią jest dostępne dopiero po odpowiednio długiej pracy aplikacji; przerwy w pobieraniu również powodują luki. Zamknięcie aplikacji przed końcem okna przerywa zbieranie i zostaje oznaczone w raporcie. Brak urządzenia, flagi lub połączenia nie oznacza automatycznego końca anomalii. Pliki są w formacie JSON Lines: każda linia jest osobnym obiektem JSON i można ją otworzyć w edytorze tekstu.

Bufor przed anomalią zawiera maksymalnie 1200 odpowiedzi lub informacji o błędzie; jeśli przy bardzo częstym odświeżaniu limit skróci pięciominutową historię, raport to zaznaczy. Zapis pliku odbywa się w tle. W przypadku błędu zapisu aplikacja wyświetla ostrzeżenie, a dane w raporcie mogą być niepełne.

Kod zapisu incydentów znajduje się w `Raporty/Konfiguracja/`. Testy projektu: `python Testy/uruchom_testy.py`.

## Telemetria API

Zakładka **Telemetria API** pokazuje urządzenia i ich parametry ze scenariusza 7. Każde urządzenie ma własną grupę kafelków z wartościami, statusem i czasem odczytu. Początkowo wykres jest pusty. Kliknięcie kafelka włącza jego serię oraz pokazuje JSON urządzenia po prawej; ponowne kliknięcie wyłącza tylko tę serię. Jeśli była ostatnią wybraną, wykres staje się pusty. Dane są pobierane po uruchomieniu i automatycznie co sekundę, także podczas korzystania z innych zakładek. Przycisk **Odśwież** uruchamia dodatkowe pobranie bez zmiany harmonogramu. Żądania są wykonywane w tle i nie nakładają się. Przy błędzie API lub utracie połączenia z brokerem pozostaje ostatni zestaw z oznaczeniem danych jako archiwalnych; nieaktualne serie znikają z wykresu.

Na każdej karcie pod nazwą znajduje się data pomiaru, a w prawym górnym rogu dostępna ocena anomalii. Odczyty archiwalne są oznaczone obok daty. „Brak oceny” oznacza, że źródło nie dostarczyło oceny; nie jest to potwierdzenie prawidłowej pracy. Dla danych archiwalnych bieżący stan urządzenia jest nieznany.

Każda prawidłowa odpowiedź API przechodzi przez lokalny broker, zanim zostanie użyta w aplikacji: API → publikacja MQTT → subskrypcja MQTT → kafelki, wykresy i rejestr incydentów. Komplet odpowiedzi jest publikowany jako JSON na temacie `ecowind/api/scenariusz_7/telemetry`, z QoS 1 i bez flagi retain. Obiekt wiadomości zawiera `version`, `session`, `request_id` oraz `payload`; w `payload.data` znajduje się lista urządzeń z aktualnej odpowiedzi API. Kafelki archiwalne nie są dopisywane do publikowanej listy. Pole `payload._source_id` identyfikuje wybrane źródło bez ujawniania jego adresu. Odbiorcy powinni uwzględniać możliwość powtórzeń MQTT QoS 1 i sprawdzać czasy pomiarów.

Połączenie telemetrii API z lokalnym brokerem jest niezależne od ręcznych ustawień połączenia dla symulacji. Jeśli broker jest niedostępny, aplikacja nie omija go przy wyświetlaniu nowych danych API. Broker działa wraz z aplikacją i nie odpytuje serwera samodzielnie po jej zamknięciu.

Przy domyślnym źródle widok zawiera również ostatnie znane urządzenia ze wcześniejszego zapisu `dane_archiwalne/scenariusz_7.json`: WT-01, WT-04 i stację transformatorową. Jeśli serwer nie zwraca danego urządzenia, jego kafelki pozostają widoczne jako **archiwalne** wraz z oryginalnym czasem pomiaru. Nie jest to bieżący odczyt ani potwierdzenie łączności z urządzeniem. Jeśli urządzenie ponownie pojawi się w odpowiedzi, aplikacja zastąpi archiwalny rekord aktualnym. Archiwalne odczyty nie powodują zapisu nowych anomalii.

Brak oznaczenia **Dane archiwalne** oznacza obecność rekordu w ostatniej prawidłowej odpowiedzi serwera, a nie gwarancję świeżości pomiaru. Czas odczytu znajduje się pod nazwą urządzenia. Po błędzie pobierania wszystkie odczyty są oznaczane jako archiwalne.

## Wykresy API

Pod kafelkami znajduje się jeden wykres oraz panel JSON o tej samej wysokości. Wybór kafelka turbiny pokazuje tylko jej serię; wybranie tego samego parametru drugiej turbiny dodaje drugą serię. Inny parametr zastępuje wcześniejszy wybór, aby nie łączyć różnych jednostek na jednej skali. Jeśli wybrane urządzenie ma dane archiwalne albo brak pomiaru w oknie wykresu, jego seria nie jest rysowana. Gdy oba kafelki są wybrane, a jedna turbina ma aktualny pomiar, widoczna jest tylko jej seria. Wybór parametru stacji lub innego urządzenia pokazuje jego serię. Kolory i legenda rozróżniają urządzenia oraz wskazują aktualność i stan anomalii. Parametry tekstowe i logiczne mają oś stanów. Oś automatycznie przesuwa okno ostatnich 20 sekund według czasu komputera; starsze próbki są usuwane z historii w pamięci.

Oś czasu pokazuje rzeczywisty czas pomiaru w UTC. Wykres przesuwa się płynnie, a linie parametrów liczbowych są wygładzane między rzeczywistymi pomiarami bez tworzenia dodatkowych ekstremów; wartości pośrednie są interpolacją. Przy zmianie parametru linie stopniowo się wygaszają, a przy pojawieniu się bieżących pomiarów rozjaśniają. Po utracie urządzenia, parametru lub odpowiedzi API nieaktualna seria znika natychmiast, także z animacji. Dane archiwalne pozostają w kafelkach i JSON, lecz nie są rysowane. Po wznowieniu pomiarów zaczyna się nowa seria. Brak urządzenia lub odpowiedzi API nie potwierdza zakończenia anomalii. Status „aktualny” oznacza obecność w odpowiedzi, a nie gwarancję świeżości znacznika czasu.

WT-04 korzysta z tej samej odpowiedzi API scenariusza 7 co pozostałe urządzenia. Jeżeli w odpowiedzi nie ma `wt_04_node`, aplikacja nie ma źródła jego bieżących pomiarów: karta pozostaje oznaczona jako nieaktualna, a wykres automatycznie wznowi aktualizowanie po powrocie urządzenia w danych serwera.

Historia pozostaje wyłącznie w pamięci aplikacji: maksymalnie 20 sekund i 600 próbek na urządzenie. Zamknięcie aplikacji czyści historię wykresów.

## Model i założenia

Dane symulatora są generowane — nie pochodzą z urządzeń. Zakładka Telemetria API pokazuje dane pobrane z zewnętrznego API i odebrane przez lokalny broker. To uproszczony model 40 turbin o mocy znamionowej 3 MW i napięciu międzyfazowym 690 V. Dane obejmują m.in. wiatr, temperaturę i ciśnienie, obroty, kąty łopat i gondoli, moc czynną i bierną, napięcie, prąd, częstotliwość, energię, temperatury, drgania, alarmy oraz poglądowy wynik anomalii. Wiatr, produkcja, prąd i przyrost energii są ze sobą powiązane. Parametry i progi nie są kalibrowane do konkretnej turbiny.

Jeden krok oznacza **10 sekund czasu modelu**, niezależnie od ustawionego w oknie odstępu pomiędzy krokami. Powtarzalny zegar symulacji zaczyna się 1 stycznia 2025 r. UTC. Energia zaczyna się od zera i narasta według modelowanej mocy. Dostępność to odsetek kroków bez wymuszonej anomalii; nie jest wskaźnikiem gotowości rzeczywistej farmy.

W modelu utrata łączności nie zatrzymuje turbiny. Wartości zapisywane podczas rozłączenia to dostępny symulatorowi wewnętrzny stan urządzenia, a nie odebrana telemetria. Program nie steruje PLC.

## Wysyłka JSON do MQTT

W zakładce **Połączenie MQTT** domyślnie używany jest automatycznie uruchamiany lokalny broker opisany powyżej. Po połączeniu wykonuj kolejne kroki symulacji lub włącz tryb automatyczny. Aby użyć innego brokera, rozłącz lokalne połączenie i podaj adres, port oraz wymagane przez niego TLS, certyfikaty i dane logowania. Login i hasło nie są zapisywane w eksporcie wyników.

Każda symulowana turbina z łącznością wysyła w każdym kroku jeden dokument JSON na temat `ecowind/zone-a/turbina-XX/telemetry`, np. `ecowind/zone-a/turbina-01/telemetry`. Ładunek zawiera parametry telemetryczne modelu, znaczniki czasu symulacji, listę ręcznie zmienionych pól, `schema_version: 1` oraz `source: symulacja`. Wartości mają jednostki określone w nazwach pól, np. `active_power_kw`, `wind_speed_ms` i `energy_kwh`. Dane te są generowane, również gdy zostaną wysłane do rzeczywistego brokera.

Broker musi obsługiwać MQTT 5 oraz zezwalać tożsamości klienta symulatora na publikowanie na tych tematach. Jedno połączenie publikuje dane wszystkich symulowanych turbin; nie zastępuje to odrębnych tożsamości prawdziwych urządzeń. Folder `mqtt` zawiera przykładowe testowe ustawienia Mosquitto z osobną tożsamością `symulator-farmy`. W przypadku innego brokera jego administrator musi ustawić odpowiednie uprawnienia; wcześniejsze reguły dopuszczające tylko `status` i `anomaly_score` nie wystarczą.

Program używa MQTT 5 i QoS 1. Przyjęcie do wysłania nie jest potwierdzeniem odbioru przez aplikację docelową. Przy utracie łącza odczyty wygenerowane podczas rozłączenia nie są celowo wysyłane później; jednak wiadomości już oczekujące na potwierdzenie mogą zostać ponowione po wznowieniu, więc odbiorca może zobaczyć duplikaty. Kolejka ma limit 100 komunikatów. Konfigurację z rzeczywistym brokerem trzeba sprawdzić po jego podłączeniu.

Symulowane wyniki i alarmy nie służą do wyznaczania progów zabezpieczeń ani oceny bezpieczeństwa rzeczywistej turbiny.

Testy projektu: `python Testy/uruchom_testy.py`.
