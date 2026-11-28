# Eco-Wind — symulator telemetrii farmy

Uruchom `Uruchom.bat` w tym folderze. Na tym komputerze skrypt może użyć Pythona dołączonego do Codex; na innym potrzebny jest Python 3.10 lub nowszy z Tkinter. Można też wykonać `python app.py` w katalogu programu. Program nie wymaga dodatkowych bibliotek.

## Obsługa

Wybierz turbinę w tabeli, a po prawej zobaczysz jej parametry i jednostki. Kliknij **Jeden krok** albo **Start automatyczny**. Na pasku sterowania w zakładce **Telemetria farmy** możesz ustawić cel wiatru 0–30 m/s; wiatr w modelu zmienia się stopniowo. Przyciski w górnym panelu wywołują anomalię lub utratę łączności wybranej turbiny. Reset przywraca stan początkowy i usuwa historię z pamięci.

W zakładce telemetrii podgląd pokazuje dokument JSON z danymi wybranej turbiny i temat, na którym może zostać opublikowany. Przy utracie łączności tej turbiny nie powstaje wiadomość. Podgląd nie oznacza, że broker otrzymał dane.

W zakładce **Ręczna zmiana danych** wybierz turbinę, wpisz wartości przy wybranych parametrach i kliknij **Zastosuj wartości**. Puste pole przywraca automatyczne generowanie danego parametru. Wartości obowiązują od następnego kroku i pozostają aktywne do ich usunięcia lub resetu. Przycisk usuwania przywraca automatykę wszystkich parametrów wybranej turbiny. Ręczne pola są oznaczane w wynikach oraz w eksporcie CSV i JSON.

Wartości powiązane, których nie ustawiono ręcznie, są w miarę możliwości przeliczane z ręcznych danych. Niezależne nadpisanie kilku powiązanych wielkości może jednak dać niespójne wyniki. Ręcznie ustawiona energia pozostaje stała, dopóki nie przywrócisz dla niej automatyki; następnie licznik rośnie od tej wartości.

**Zapisz wyniki** eksportuje historię do JSON albo CSV. JSON zawiera również symulowane komunikaty i zdarzenia; CSV zawiera kolumny parametrów z jednostkami w nazwach pól. Zachowywanych jest ostatnich 500 kroków i 1000 zdarzeń. W razie potrzeby zapisz dane przed resetem lub przed przekroczeniem limitu historii.

## Telemetria API

Zakładka **Telemetria API** pokazuje urządzenia i ich parametry ze scenariusza 7. Dane są pobierane po uruchomieniu i automatycznie co 10 sekund, także podczas korzystania z innych zakładek. Przycisk **Odśwież** uruchamia dodatkowe pobranie bez zmiany harmonogramu. Wybierz urządzenie, aby zobaczyć jego parametry i JSON. Przy błędzie pozostaje ostatni zestaw z oznaczeniem **Dane nieaktualne**.

## Model i założenia

Dane symulatora są generowane — nie pochodzą z urządzeń. Zakładka Telemetria API pokazuje dane pobrane z zewnętrznego API. To uproszczony model 40 turbin o mocy znamionowej 3 MW i napięciu międzyfazowym 690 V. Dane obejmują m.in. wiatr, temperaturę i ciśnienie, obroty, kąty łopat i gondoli, moc czynną i bierną, napięcie, prąd, częstotliwość, energię, temperatury, drgania, alarmy oraz poglądowy wynik anomalii. Wiatr, produkcja, prąd i przyrost energii są ze sobą powiązane. Parametry i progi nie są kalibrowane do konkretnej turbiny.

Jeden krok oznacza **10 sekund czasu modelu**, niezależnie od ustawionego w oknie odstępu pomiędzy krokami. Powtarzalny zegar symulacji zaczyna się 1 stycznia 2025 r. UTC. Energia zaczyna się od zera i narasta według modelowanej mocy. Dostępność to odsetek kroków bez wymuszonej anomalii; nie jest wskaźnikiem gotowości rzeczywistej farmy.

W modelu utrata łączności nie zatrzymuje turbiny. Wartości wyświetlane podczas rozłączenia to dostępny symulatorowi wewnętrzny stan urządzenia, a nie odebrana telemetria. Program nie steruje PLC.

## Wysyłka JSON do MQTT

W zakładce **Połączenie MQTT** podaj adres i port własnego brokera, a następnie wybierz TLS, certyfikat CA i ewentualnie certyfikat oraz klucz klienta zgodnie z jego konfiguracją. Login i hasło są opcjonalne i nie są zapisywane w eksporcie. Kliknij **Połącz**, a po połączeniu wykonuj kolejne kroki symulacji lub włącz tryb automatyczny. Połączenie i wysyłka nie rozpoczynają się samoczynnie po uruchomieniu aplikacji.

Każda symulowana turbina z łącznością wysyła w każdym kroku jeden dokument JSON na temat `ecowind/zone-a/turbina-XX/telemetry`, np. `ecowind/zone-a/turbina-01/telemetry`. Ładunek zawiera wszystkie wyświetlane parametry telemetryczne, znaczniki czasu symulacji, listę ręcznie zmienionych pól, `schema_version: 1` oraz `source: symulacja`. Wartości mają jednostki określone w nazwach pól, np. `active_power_kw`, `wind_speed_ms` i `energy_kwh`. Dane te są generowane, również gdy zostaną wysłane do rzeczywistego brokera.

Broker musi obsługiwać MQTT 5 oraz zezwalać tożsamości klienta symulatora na publikowanie na tych tematach. Jedno połączenie publikuje dane wszystkich symulowanych turbin; nie zastępuje to odrębnych tożsamości prawdziwych urządzeń. Folder `mqtt` zawiera przykładowe testowe ustawienia Mosquitto z osobną tożsamością `symulator-farmy`. W przypadku innego brokera jego administrator musi ustawić odpowiednie uprawnienia; wcześniejsze reguły dopuszczające tylko `status` i `anomaly_score` nie wystarczą.

Program używa MQTT 5 i QoS 1. Przyjęcie do wysłania nie jest potwierdzeniem odbioru przez aplikację docelową. Przy utracie łącza odczyty wygenerowane podczas rozłączenia nie są celowo wysyłane później; jednak wiadomości już oczekujące na potwierdzenie mogą zostać ponowione po wznowieniu, więc odbiorca może zobaczyć duplikaty. Kolejka ma limit 100 komunikatów. Konfigurację z rzeczywistym brokerem trzeba sprawdzić po jego podłączeniu.

Symulowane wyniki i alarmy nie służą do wyznaczania progów zabezpieczeń ani oceny bezpieczeństwa rzeczywistej turbiny.

Testy modelu: `python -m unittest -v test_engine`.
