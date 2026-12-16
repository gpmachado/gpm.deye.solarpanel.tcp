Überwache deinen Deye-Solarwechselrichter direkt im lokalen Netzwerk — ohne Cloud-Konto, ohne Abhängigkeit vom Internet.

Diese App spricht mit dem Solarman-WLAN-Datenlogger über das SolarmanV5-Protokoll auf TCP-Port 8899 und liest deinen Wechselrichter alle 60 Sekunden aus (einstellbar).

UNTERSTÜTZTE MODELLE
- Deye Mikro-Wechselrichter 2 MPPT (SUN600G3 / SUN800G3 / SUN1000G3)
- Deye Mikro-Wechselrichter 4 MPPT (SUN2000G3)
- Deye String-Wechselrichter (einphasig, 2 oder 4 MPPT)
- Deye Hybrid-Wechselrichter mit Batterie (einphasig)
- Deye Hybrid-Wechselrichter dreiphasig SG04LP3 (SUN-8K / SUN-10K / SUN-12K-SG04LP3-EU)
- Deye Hybrid-Wechselrichter dreiphasig Hochvolt SG01HP3 (SUN-5K bis SUN-25K-SG01HP3-EU)
- SOFAR G3 Hybrid dreiphasig (ESI-T1 / HYD-3PH), Beta, über den eigenen Treiber SOFAR Wechselrichter

VORAUSSETZUNGEN
- Homey Pro (Firmware 13.0 oder neuer)
- Solarman-WLAN-Datenlogger im lokalen Netzwerk
- TCP-Port 8899 von Homey aus erreichbar (nicht durch eine Firewall blockiert)

VERFÜGBARE DATEN
Je nach Modell:
- Aktuelle AC-Ausgangsleistung (W)
- Leistung, Spannung und Strom je PV-String (PV1–PV4)
- Netzspannung, -strom und -frequenz
- Wechselrichtertemperatur
- Tages- und Gesamtproduktion (kWh)
- Lade- und Entladeleistung, Spannung, Strom und Ladezustand der Batterie (Hybridmodelle)
- Leistung und Energie von Netzbezug / Einspeisung (Hybridmodelle)
- Verbrauch der Hauslast (Hybridmodelle)
- Fehler- / Alarmstatus

HOMEY ENERGY
Vollständig in Homey Energy integriert. Hybrid-Wechselrichter erhalten drei Geräte — Wechselrichter, Batterie und Netzzähler —, damit Solarproduktion, Laden/Entladen der Batterie und Netzbezug/Einspeisung jeweils korrekt im Energy-Dashboard erscheinen.

FLOWS
Auslöser für Start/Stopp der Solarproduktion, Laden/Entladen der Batterie, Netzbezug/Einspeisung, Netzausfall/-rückkehr, neue Fehler, Logger offline/online und jede Datenaktualisierung, dazu Bedingungen für Fehler, Batteriestand und Laden, Einspeisung und Produktion.

KOPPELN
1. Öffne Homey und füge ein neues Gerät hinzu (Deye Wechselrichter, oder SOFAR Wechselrichter für SOFAR)
2. Lass das IP-Feld leer, um Logger im Netzwerk automatisch zu finden, oder gib die IP-Adresse selbst ein
3. Die Seriennummer des Loggers wird automatisch erkannt (oder vom Aufkleber eingeben)
4. Das Wechselrichtermodell wird automatisch erkannt — bestätigen oder ändern
5. Die Capabilities werden automatisch für dein Modell eingerichtet

HINWEISE
- Nur lokale Kommunikation — keine Deye-Cloud oder SolarmanCloud nötig. Solarman-App und -Cloud funktionieren parallel weiter.
- Die automatische Suche nutzt einen UDP-Broadcast auf Port 48899 (Solarman-Discovery-Protokoll).
- String- und Mikro-Wechselrichter schalten sich nachts ab: Das ist normal, wird nicht als Fehler angezeigt, und die Tageswerte können um Mitternacht zurückgesetzt werden.
- Wechselrichter-Definitionen basieren auf dem Open-Source-Projekt home_assistant_solarman.
