Volg je Deye-zonne-omvormer rechtstreeks via je lokale netwerk — geen cloudaccount, geen afhankelijkheid van internet.

Deze app praat met de Solarman Wi-Fi-datalogger via het SolarmanV5-protocol over TCP-poort 8899 en leest je omvormer elke 60 seconden uit (instelbaar).

ONDERSTEUNDE MODELLEN
- Deye micro-omvormer 2 MPPT (SUN600G3 / SUN800G3 / SUN1000G3)
- Deye micro-omvormer 4 MPPT (SUN2000G3)
- Deye string-omvormer (eenfase, 2 of 4 MPPT)
- Deye hybride omvormer met accu (eenfase)
- Deye hybride omvormer driefase SG04LP3 (SUN-8K / SUN-10K / SUN-12K-SG04LP3-EU)
- Deye hybride omvormer driefase hoogspanning SG01HP3 (SUN-5K tot SUN-25K-SG01HP3-EU)
- SOFAR G3 hybride driefase (ESI-T1 / HYD-3PH), bèta, via de aparte driver SOFAR Omvormer

VEREISTEN
- Homey Pro (firmware 13.0 of hoger)
- Solarman Wi-Fi-datalogger verbonden met je lokale netwerk
- TCP-poort 8899 bereikbaar vanaf Homey (niet geblokkeerd door een firewall)

BESCHIKBARE GEGEVENS
Afhankelijk van het model:
- Actueel AC-uitgangsvermogen (W)
- Vermogen, spanning en stroom per PV-string (PV1–PV4)
- Netspanning, -stroom en -frequentie
- Omvormertemperatuur
- Dag- en totaalproductie (kWh)
- Laad- en ontlaadvermogen, spanning, stroom en laadtoestand van de accu (hybride modellen)
- Vermogen en energie van netafname / teruglevering (hybride modellen)
- Verbruik van de belasting (hybride modellen)
- Storings- / alarmstatus

HOMEY ENERGY
Volledig geïntegreerd met Homey Energy. Hybride omvormers krijgen drie apparaten — omvormer, accu en netmeter — zodat zonne-opwek, laden/ontladen van de accu en netafname/teruglevering elk correct in het Energy-dashboard verschijnen.

FLOWS
Triggers voor start/stop van de zonne-opwek, laden/ontladen van de accu, netafname/teruglevering, netuitval/-herstel, nieuwe storingen, logger offline/online en elke data-update, plus condities voor storingen, accuniveau en laden, teruglevering en productie.

KOPPELEN
1. Open Homey en voeg een nieuw apparaat toe (Deye Omvormer, of SOFAR Omvormer voor SOFAR)
2. Laat het IP-veld leeg om loggers in je netwerk automatisch te vinden, of vul het IP-adres zelf in
3. Het serienummer van de logger wordt automatisch gevonden (of vul het in vanaf de sticker)
4. Het omvormermodel wordt automatisch herkend — bevestig of wijzig het
5. De capabilities worden automatisch ingesteld voor jouw model

OPMERKINGEN
- Alleen lokale communicatie — geen Deye-cloud of SolarmanCloud nodig. De Solarman-app en -cloud blijven gewoon werken.
- Automatisch zoeken gebruikt een UDP-broadcast op poort 48899 (Solarman-discoveryprotocol).
- String- en micro-omvormers gaan 's nachts uit: dat is normaal, wordt niet als fout getoond, en de dagwaarden kunnen om middernacht worden teruggezet.
- Omvormerdefinities gebaseerd op het opensourceproject home_assistant_solarman.
