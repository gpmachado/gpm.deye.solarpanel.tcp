Monitoruj swój falownik solarny Deye bezpośrednio w sieci lokalnej — bez konta w chmurze i bez zależności od internetu.

Aplikacja komunikuje się z rejestratorem danych Wi-Fi Solarman przez protokół SolarmanV5 na porcie TCP 8899 i odczytuje falownik co 60 sekund (z możliwością zmiany).

OBSŁUGIWANE MODELE
- Mikrofalownik Deye 2 MPPT (SUN600G3 / SUN800G3 / SUN1000G3)
- Mikrofalownik Deye 4 MPPT (SUN2000G3)
- Falownik stringowy Deye (jednofazowy, 2 lub 4 MPPT)
- Falownik hybrydowy Deye z baterią (jednofazowy)
- Falownik hybrydowy Deye trójfazowy SG04LP3 (SUN-8K / SUN-10K / SUN-12K-SG04LP3-EU)
- Falownik hybrydowy Deye trójfazowy wysokonapięciowy SG01HP3 (SUN-5K do SUN-25K-SG01HP3-EU)
- SOFAR G3 hybrydowy trójfazowy (ESI-T1 / HYD-3PH), beta, przez osobny sterownik Falownik SOFAR

WYMAGANIA
- Homey Pro (firmware 13.0 lub nowszy)
- Rejestrator danych Wi-Fi Solarman podłączony do sieci lokalnej
- Port TCP 8899 dostępny z Homey (nieblokowany przez zaporę)

DOSTĘPNE DANE
W zależności od modelu:
- Bieżąca moc wyjściowa AC (W)
- Moc, napięcie i prąd każdego stringu PV (PV1–PV4)
- Napięcie, prąd i częstotliwość sieci
- Temperatura falownika
- Produkcja dzienna i całkowita (kWh)
- Moc ładowania i rozładowania, napięcie, prąd i stan naładowania baterii (modele hybrydowe)
- Moc i energia pobrana z sieci / oddana do sieci (modele hybrydowe)
- Zużycie domu (modele hybrydowe)
- Stan błędu / alarmu

HOMEY ENERGY
Pełna integracja z Homey Energy. Falowniki hybrydowe otrzymują trzy urządzenia — falownik, baterię i licznik sieci — dzięki czemu produkcja solarna, ładowanie/rozładowanie baterii oraz pobór/oddawanie energii do sieci są poprawnie pokazywane osobno w panelu Energy.

FLOW
Wyzwalacze dla rozpoczęcia/zakończenia produkcji solarnej, ładowania/rozładowania baterii, poboru/oddawania energii do sieci, zaniku/powrotu sieci, nowych błędów, loggera offline/online i każdej aktualizacji danych, a także warunki dla błędów, poziomu i ładowania baterii, oddawania energii i produkcji.

PAROWANIE
1. Otwórz Homey i dodaj nowe urządzenie (Falownik Deye, lub Falownik SOFAR dla SOFAR)
2. Zostaw pole IP puste, aby automatycznie znaleźć loggery w sieci, lub wpisz adres IP
3. Numer seryjny loggera jest wykrywany automatycznie (lub wpisz go z naklejki)
4. Model falownika jest wykrywany automatycznie — potwierdź go lub zmień
5. Capabilities są konfigurowane automatycznie dla Twojego modelu

UWAGI
- Tylko komunikacja lokalna — chmura Deye ani SolarmanCloud nie są potrzebne. Aplikacja i chmura Solarman nadal działają równolegle.
- Automatyczne wyszukiwanie używa rozgłoszenia UDP na porcie 48899 (protokół wykrywania Solarman).
- Falowniki stringowe i mikrofalowniki wyłączają się w nocy: to normalne, nie jest pokazywane jako błąd, a wartości dzienne mogą być zerowane o północy.
- Definicje falowników oparte na projekcie open source home_assistant_solarman.
