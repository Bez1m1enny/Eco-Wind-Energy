# Eco-Wind — symulator telemetrii farmy

Ta kopia zawiera odświeżony interfejs. Dane i rejestr zdarzeń są przechowywane w katalogach tej kopii.

Uruchom `Uruchom.bat` w tym folderze. Na tym komputerze skrypt może użyć Pythona dołączonego do Codex; na innym potrzebny jest Python 3.10 lub nowszy z Tkinter. Można też wykonać `python app.py` w katalogu programu. Program nie wymaga dodatkowych bibliotek.

## Obsługa

Zakładka **Telemetria API** wyświetla dane pobrane z serwera. W zakładce **Połączenie MQTT** dostępne są ustawienia brokera oraz przyciski **Jeden krok** i **Start automatyczny** sterujące generowaniem symulowanych danych do MQTT. Reset przywraca stan początkowy symulacji i usuwa jej historię z pamięci.

Przycisk **Zapisz wyniki…** w zakładce MQTT eksportuje historię symulacji do JSON albo CSV. JSON zawiera również symulowane komunikaty i zdarzenia; CSV zawiera kolumny parametrów z jednostkami w nazwach pól. Zachowywanych jest ostatnich 500 kroków i 1000 zdarzeń.

## Rejestr anomalii i incydentów

Wewnętrzne zdarzenia anomalii lub utraty łączności symulowanej turbiny mogą być zapisywane do `rejestr_zdarzen/incydenty.jsonl`. Przy resecie aktywne zdarzenia symulacji są zamykane w rejestrze. Interfejs nie udostępnia przycisków ręcznego wywoływania tych zdarzeń. Rejestr nie jest usuwany przez reset aplikacji; plik powstaje przy pierwszym zdarzeniu, a nowe wpisy są dopisywane na końcu.

Rejestrowane są także zmiany flagi `is_anomaly` w odebranych danych API: pierwsze zaobserwowanie wartości `true` oraz późniejsze zaobserwowanie `false`. Powtarzające się aktywne odczyty nie tworzą kolejnych wpisów. Brak wartości, brak urządzenia w odpowiedzi oraz błąd pobrania nie oznaczają zakończenia anomalii. Stan obserwacji API jest przechowywany w pamięci: po restarcie aktywna anomalia może zostać ponownie zapisana jako nowo zaobserwowana.

Każde urządzenie jest sprawdzane niezależnie. Nawet pojedyncza flaga `is_anomaly: true` powoduje zapis początku zdarzenia dla danego urządzenia oraz wyświetlenie czerwonego podsumowania w górnej części okna. Przy braku danych lub błędzie komunikat wskazuje nieaktualność i nie potwierdza zakończenia incydentu. Aplikacja reaguje na flagę otrzymaną z API; nie wyznacza anomalii przez samodzielne ustawianie progu dla `anomaly_score`.

Każda linia pliku jest osobnym obiektem JSON z czasem zapisu UTC, rodzajem, źródłem (`symulacja` albo `api`), identyfikatorem urządzenia i stanem (`poczatek` albo `koniec`). Dla symulacji zapisywany jest również krok i czas symulacji, a dla API czas próbki przekazany przez serwer, jeśli jest dostępny. Czas zapisu to czas zaobserwowania zmiany przez aplikację; czas próbki API nie musi oznaczać faktycznego początku zdarzenia. Jeśli plik nie może zostać zapisany, aplikacja ostrzega użytkownika.

Po wykryciu anomalii API tworzony jest również osobny raport w `rejestr_zdarzen/telemetria/`. Zawiera pełne odebrane dane telemetryczne wszystkich urządzeń z dostępnych pięciu minut przed wykryciem, przez czas trwania anomalii i pięć minut po jej potwierdzonym zakończeniu. Zdarzenia oraz fazy przed, w trakcie i po anomalii są wyraźnie oznaczone. Kolejne odpowiedzi dopisywane są na bieżąco, a nie dopiero po upływie całego okna. Oddzielne lub nakładające się anomalie mają osobne raporty.

Okna czasowe liczone są od zaobserwowania zdarzeń przez aplikację. Oryginalne czasy próbek z API pozostają w danych. Pełne pięć minut danych przed anomalią jest dostępne dopiero po odpowiednio długiej pracy aplikacji; przerwy w pobieraniu również powodują luki. Zamknięcie aplikacji przed końcem okna przerywa zbieranie i zostaje oznaczone w raporcie. Brak urządzenia, flagi lub połączenia nie oznacza automatycznego końca anomalii. Pliki są w formacie JSON Lines: każda linia jest osobnym obiektem JSON i można ją otworzyć w edytorze tekstu.

Bufor przed anomalią zawiera maksymalnie 1200 odpowiedzi lub informacji o błędzie; jeśli przy bardzo częstym odświeżaniu limit skróci pięciominutową historię, raport to zaznaczy. Zapis pliku odbywa się w tle. W przypadku błędu zapisu aplikacja wyświetla ostrzeżenie, a dane w raporcie mogą być niepełne.

Moduł funkcji znajduje się w `rejestr_zdarzen/logger.py`. Testy rejestru: `python -m unittest -v test_rejestr_zdarzen test_incident_integration`.

## Telemetria API

Zakładka **Telemetria API** pokazuje urządzenia i ich parametry ze scenariusza 7. Każde urządzenie ma własną grupę kafelków z wartościami, statusem i czasem odczytu. Początkowo wykres jest pusty. Kliknięcie kafelka włącza jego serię oraz pokazuje JSON urządzenia po prawej; ponowne kliknięcie wyłącza tylko tę serię. Jeśli była ostatnią wybraną, wykres staje się pusty. Dane są pobierane po uruchomieniu i automatycznie co sekundę, także podczas korzystania z innych zakładek. Przycisk **Odśwież** uruchamia dodatkowe pobranie bez zmiany harmonogramu. Żądania są wykonywane w tle i nie nakładają się. Przy błędzie pozostaje ostatni zestaw z oznaczeniem danych jako archiwalnych.

Widok zawiera również ostatnie znane urządzenia ze wcześniejszego zapisu `dane_archiwalne/scenariusz_7.json`: WT-01, WT-04 i stację transformatorową. Jeśli serwer nie zwraca danego urządzenia, jego kafelki pozostają widoczne jako **archiwalne** wraz z oryginalnym czasem pomiaru. Nie jest to bieżący odczyt ani potwierdzenie łączności z urządzeniem. Jeśli urządzenie ponownie pojawi się w odpowiedzi, aplikacja zastąpi archiwalny rekord aktualnym. Archiwalne odczyty nie powodują zapisu nowych anomalii.

Oznaczenie **Aktualny** oznacza obecność rekordu w ostatniej prawidłowej odpowiedzi serwera, a nie gwarancję świeżości pomiaru. Czas odczytu znajduje się pod nazwą urządzenia. Po błędzie pobierania wszystkie odczyty są oznaczane jako archiwalne.

## Wykresy API

Pod kafelkami znajduje się jeden wykres oraz panel JSON o tej samej wysokości. Wybór kafelka turbiny pokazuje tylko jej serię; wybranie tego samego parametru drugiej turbiny dodaje drugą serię. Inny parametr zastępuje wcześniejszy wybór, aby nie łączyć różnych jednostek na jednej skali. Jeśli wybrane urządzenie ma dane archiwalne albo brak pomiaru w oknie wykresu, jego seria nie jest rysowana. Gdy oba kafelki są wybrane, a jedna turbina ma aktualny pomiar, widoczna jest tylko jej seria. Wybór parametru stacji lub innego urządzenia pokazuje jego serię. Kolory i legenda rozróżniają urządzenia oraz wskazują aktualność i stan anomalii. Parametry tekstowe i logiczne mają oś stanów. Oś automatycznie przesuwa okno ostatnich 20 sekund według czasu komputera; starsze próbki są usuwane z historii w pamięci.

Oś czasu pokazuje rzeczywisty czas pomiaru w UTC. Wykres przesuwa się płynnie, a linie parametrów liczbowych są wygładzane między rzeczywistymi pomiarami bez tworzenia dodatkowych ekstremów; wartości pośrednie są interpolacją. Przy zmianie parametru linie stopniowo się wygaszają, a przy pojawieniu się bieżących pomiarów rozjaśniają. Po utracie urządzenia, parametru lub odpowiedzi API nieaktualna seria znika natychmiast, także z animacji. Dane archiwalne pozostają w kafelkach i JSON, lecz nie są rysowane. Po wznowieniu pomiarów zaczyna się nowa seria. Brak urządzenia lub odpowiedzi API nie potwierdza zakończenia anomalii. Status „aktualny” oznacza obecność w odpowiedzi, a nie gwarancję świeżości znacznika czasu.

WT-04 korzysta z tej samej odpowiedzi API scenariusza 7 co pozostałe urządzenia. Jeżeli w odpowiedzi nie ma `wt_04_node`, aplikacja nie ma źródła jego bieżących pomiarów: karta pozostaje oznaczona jako nieaktualna, a wykres automatycznie wznowi aktualizowanie po powrocie urządzenia w danych serwera.

Historia pozostaje wyłącznie w pamięci aplikacji: maksymalnie 20 sekund i 600 próbek na urządzenie. Zamknięcie aplikacji czyści historię wykresów.

## Model i założenia

Dane symulatora są generowane — nie pochodzą z urządzeń. Zakładka Telemetria API pokazuje dane pobrane z zewnętrznego API. To uproszczony model 40 turbin o mocy znamionowej 3 MW i napięciu międzyfazowym 690 V. Dane obejmują m.in. wiatr, temperaturę i ciśnienie, obroty, kąty łopat i gondoli, moc czynną i bierną, napięcie, prąd, częstotliwość, energię, temperatury, drgania, alarmy oraz poglądowy wynik anomalii. Wiatr, produkcja, prąd i przyrost energii są ze sobą powiązane. Parametry i progi nie są kalibrowane do konkretnej turbiny.

Jeden krok oznacza **10 sekund czasu modelu**, niezależnie od ustawionego w oknie odstępu pomiędzy krokami. Powtarzalny zegar symulacji zaczyna się 1 stycznia 2025 r. UTC. Energia zaczyna się od zera i narasta według modelowanej mocy. Dostępność to odsetek kroków bez wymuszonej anomalii; nie jest wskaźnikiem gotowości rzeczywistej farmy.

W modelu utrata łączności nie zatrzymuje turbiny. Wartości zapisywane podczas rozłączenia to dostępny symulatorowi wewnętrzny stan urządzenia, a nie odebrana telemetria. Program nie steruje PLC.

## Wysyłka JSON do MQTT

W zakładce **Połączenie MQTT** podaj adres i port własnego brokera, a następnie wybierz TLS, certyfikat CA i ewentualnie certyfikat oraz klucz klienta zgodnie z jego konfiguracją. Login i hasło są opcjonalne i nie są zapisywane w eksporcie. Kliknij **Połącz**, a po połączeniu wykonuj kolejne kroki symulacji lub włącz tryb automatyczny. Połączenie i wysyłka nie rozpoczynają się samoczynnie po uruchomieniu aplikacji.

Każda symulowana turbina z łącznością wysyła w każdym kroku jeden dokument JSON na temat `ecowind/zone-a/turbina-XX/telemetry`, np. `ecowind/zone-a/turbina-01/telemetry`. Ładunek zawiera parametry telemetryczne modelu, znaczniki czasu symulacji, listę ręcznie zmienionych pól, `schema_version: 1` oraz `source: symulacja`. Wartości mają jednostki określone w nazwach pól, np. `active_power_kw`, `wind_speed_ms` i `energy_kwh`. Dane te są generowane, również gdy zostaną wysłane do rzeczywistego brokera.

Broker musi obsługiwać MQTT 5 oraz zezwalać tożsamości klienta symulatora na publikowanie na tych tematach. Jedno połączenie publikuje dane wszystkich symulowanych turbin; nie zastępuje to odrębnych tożsamości prawdziwych urządzeń. Folder `mqtt` zawiera przykładowe testowe ustawienia Mosquitto z osobną tożsamością `symulator-farmy`. W przypadku innego brokera jego administrator musi ustawić odpowiednie uprawnienia; wcześniejsze reguły dopuszczające tylko `status` i `anomaly_score` nie wystarczą.

Program używa MQTT 5 i QoS 1. Przyjęcie do wysłania nie jest potwierdzeniem odbioru przez aplikację docelową. Przy utracie łącza odczyty wygenerowane podczas rozłączenia nie są celowo wysyłane później; jednak wiadomości już oczekujące na potwierdzenie mogą zostać ponowione po wznowieniu, więc odbiorca może zobaczyć duplikaty. Kolejka ma limit 100 komunikatów. Konfigurację z rzeczywistym brokerem trzeba sprawdzić po jego podłączeniu.

Symulowane wyniki i alarmy nie służą do wyznaczania progów zabezpieczeń ani oceny bezpieczeństwa rzeczywistej turbiny.

Testy modelu: `python -m unittest -v test_engine`.
