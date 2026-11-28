# Eco-Wind – laboratorium MQTT z mTLS i ACL

To samodzielne laboratorium uruchamia prawdziwy broker Eclipse Mosquitto oraz testujących go klientów MQTT 5. Identyfikator klienta używany w ACL jest odczytywany z pola CN jego certyfikatu. Reguły obejmują 40 turbin i cztery pozostałe role zgodnie z przekazanym przykładem. Nie jest to system produkcyjny, PLC ani implementacja rzeczywistych sieci strefowych.

## Wymagania i uruchomienie

Potrzebny jest działający Docker Desktop z Compose i dostęp do obrazów kontenerów. W PowerShell, w katalogu `mqtt`:

```powershell
docker compose up --build -d
docker compose ps -a
docker compose logs init
docker compose logs broker
```

Pierwszy start generuje w prywatnym wolumenie Dockera testowy CA oraz oddzielny certyfikat dla brokera i każdego z 45 klientów, w tym symulatora farmy. Generowanie może potrwać. Broker nasłuchuje na porcie `127.0.0.1:8883`; połączenie wymaga TLS 1.3 i certyfikatu klienta, bez logowania hasłem. Materiał jest zachowywany w wolumenie przy ponownym uruchomieniu. Certyfikaty wygasają po 30 dniach.

## Połączenie symulatora farmy

Konto `symulator-farmy` może publikować wyłącznie `ecowind/zone-a/+/telemetry`. To pojedyncza tożsamość testowa obejmująca wiele symulowanych turbin, odrębna od 40 tożsamości ESP32; nie dowodzi izolacji rzeczywistych urządzeń. Obie role SCADA mogą odczytywać te tematy. Dla istniejącego wolumenu uruchom usługi ponownie z `docker compose up --build --force-recreate -d`: zadanie `init` doda brakujący certyfikat symulatora do istniejącego testowego CA.

Po starcie skopiuj do osobnego katalogu tylko pliki potrzebne symulatorowi:

```powershell
New-Item -ItemType Directory -Force -Path .\credentials | Out-Null
docker compose cp broker:/lab/pki/ca.crt .\credentials\ca.crt
docker compose cp broker:/lab/pki/symulator-farmy.crt .\credentials\symulator.crt
docker compose cp broker:/lab/pki/symulator-farmy.key .\credentials\symulator.key
```

W aplikacji podaj `localhost`, port `8883`, TLS i powyższe trzy pliki. Certyfikat klienta określa tożsamość, więc nazwa użytkownika i hasło nie są tu wymagane. Klucz prywatny jest sekretem i powinien być usunięty po testach. Faktyczne uruchomienie brokera Docker i współpraca z tymi nowymi regułami nie zostały tu sprawdzone.

## Uruchomienie testów

```powershell
docker compose exec --user mosquitto broker python3 /lab-scripts/test_mqtt.py
docker compose logs broker
```

Test bez certyfikatu musi być odrzucony; z ważnym certyfikatem sprawdza publikację własnego statusu turbiny 01 i jego odbiór w SCADA, odrzucenie publikacji turbiny 01 do statusu turbiny 02 (PUBACK MQTT 5 `0x87`), własny status turbiny 02, brak dostarczenia tego statusu turbinie 01 oraz poprawną publikację i odbiór modelu OTA dla turbiny 01. W logu brokera należy odszukać `Denied PUBLISH` i temat turbiny 02. MQTT 5 jest ważny dla czytelnego kodu odmowy; w MQTT 3.1.1 wynik może wyglądać inaczej. Test sprawdza rzeczywisty brak dostarczenia przy niedozwolonym odczycie, ponieważ broker może zaakceptować samą subskrypcję, a ACL zastosować do dostarczania wiadomości.

Na komputerze przygotowującym ten zestaw Docker i Mosquitto nie były dostępne, dlatego powyższych testów integracyjnych ani logu odmowy nie wykonano. Nie sprawdzono również działania w MQTTX, fizycznego ESP32 ani wydajności 40 jednoczesnych urządzeń. Wynik zależy od uruchomienia powyższych poleceń na komputerze z Dockerem.

## Połączenie z MQTTX

Po starcie można skopiować tylko wybraną tożsamość na komputer, np. dla turbiny 01:

```powershell
New-Item -ItemType Directory -Force -Path .\credentials | Out-Null
docker compose cp broker:/lab/pki/ca.crt .\credentials\ca.crt
docker compose cp broker:/lab/pki/esp32-turbina-01.crt .\credentials\client.crt
docker compose cp broker:/lab/pki/esp32-turbina-01.key .\credentials\client.key
```

W MQTTX ustaw host `localhost`, port `8883`, TLS, CA `ca.crt`, certyfikat klienta i jego klucz, z włączoną weryfikacją serwera. Nie ustawiaj nazwy użytkownika ani hasła. Dopuszczony jest np. zapis do `ecowind/zone-a/turbina-01/status`, a zapis do `ecowind/zone-a/turbina-02/status` ma zostać odrzucony. Włącz MQTT 5 i QoS 1, aby zobaczyć potwierdzenie z kodem odmowy. Dokładne nazwy opcji zależą od wersji MQTTX. Klucz w folderze `credentials` jest sekretem; usuń go po użyciu i nie przesyłaj innym.

## Zakończenie

```powershell
docker compose down
```

To zachowuje certyfikaty. Aby nieodwracalnie usunąć wyłącznie wolumen tego laboratorium i wygenerować nowe certyfikaty przy następnym starcie, użyj `docker compose down -v`. Osobno usuń skopiowany folder `credentials`, jeżeli został utworzony.

## Granice laboratorium

- Lokalny CA i wszystkie prywatne klucze klientów znajdują się w jednym wolumenie, aby uprościć testy. Dostęp do kontenera lub uprawnienia administratora Dockera pozwalają je odczytać. W rzeczywistej instalacji CA oraz klucze urządzeń muszą być odseparowane i chronione; laboratorium nie zapewnia dystrybucji, unieważniania ani odnawiania certyfikatów.
- ACL brokera ogranicza tematy MQTT, ale nie tworzy firewalli ani VLAN-ów i nie potwierdza rzeczywistej izolacji stref A–E lub łączności radiowej. Nigdy nie podłączaj tego zestawu do produkcyjnych turbin.
- `dmz-reporter` ma wyłącznie odczyt `ecowind/zone-c/raporty/#`; w przedstawionych regułach nie zdefiniowano podmiotu publikującego raporty, więc ta ścieżka nie ma tu źródła danych.
- Symulacja nie generuje prawdziwych pomiarów, wyników TinyML ani aktualizacji urządzeń; komunikaty testowe są przykładowe.
