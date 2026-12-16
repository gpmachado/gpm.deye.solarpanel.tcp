Følg med på Deye-solvekselretteren din direkte i det lokale nettverket — uten skykonto og uten avhengighet av internett.

Appen snakker med Solarmans Wi-Fi-dataloggerpinne via SolarmanV5-protokollen på TCP-port 8899 og leser av vekselretteren hvert 60. sekund (justerbart).

STØTTEDE MODELLER
- Deye mikrovekselretter 2 MPPT (SUN600G3 / SUN800G3 / SUN1000G3)
- Deye mikrovekselretter 4 MPPT (SUN2000G3)
- Deye strengvekselretter (enfase, 2 eller 4 MPPT)
- Deye hybridvekselretter med batteri (enfase)
- Deye hybridvekselretter trefase SG04LP3 (SUN-8K / SUN-10K / SUN-12K-SG04LP3-EU)
- Deye hybridvekselretter trefase høyvolt SG01HP3 (SUN-5K til SUN-25K-SG01HP3-EU)
- SOFAR G3 hybrid trefase (ESI-T1 / HYD-3PH), beta, via den egne driveren SOFAR Vekselretter

KRAV
- Homey Pro (fastvare 13.0 eller nyere)
- Solarmans Wi-Fi-dataloggerpinne koblet til det lokale nettverket
- TCP-port 8899 tilgjengelig fra Homey (ikke blokkert av en brannmur)

TILGJENGELIGE DATA
Avhengig av modell:
- Gjeldende AC-uteffekt (W)
- Effekt, spenning og strøm per PV-streng (PV1–PV4)
- Nettspenning, -strøm og -frekvens
- Vekselretterens temperatur
- Daglig og total produksjon (kWh)
- Batteriets lade- og utladeeffekt, spenning, strøm og ladenivå (hybridmodeller)
- Effekt og energi for kjøpt / solgt strøm (hybridmodeller)
- Husets forbruk (hybridmodeller)
- Feil- / alarmstatus

HOMEY ENERGY
Fullt integrert med Homey Energy. Hybridvekselrettere får tre enheter — vekselretter, batteri og nettmåler — slik at solproduksjon, lading/utlading av batteriet og kjøpt/solgt strøm hver for seg vises riktig i Energy-oversikten.

FLOWS
Utløsere for start/stopp av solproduksjon, lading/utlading av batteriet, kjøpt/solgt strøm, strømbrudd/strømmen tilbake, nye feil, logger frakoblet/tilkoblet og hver dataoppdatering, pluss betingelser for feil, batterinivå og lading, eksport og produksjon.

PARING
1. Åpne Homey og legg til en ny enhet (Deye Vekselretter, eller SOFAR Vekselretter for SOFAR)
2. La IP-feltet stå tomt for å finne loggere i nettverket automatisk, eller skriv inn IP-adressen selv
3. Loggerens serienummer finnes automatisk (eller skriv det inn fra klistremerket)
4. Vekselrettermodellen gjenkjennes automatisk — bekreft eller endre den
5. Capabilities settes opp automatisk for modellen din

MERKNADER
- Kun lokal kommunikasjon — verken Deye-skyen eller SolarmanCloud trengs. Solarman-appen og skyen fortsetter å virke ved siden av.
- Automatisk søk bruker en UDP-broadcast på port 48899 (Solarmans discovery-protokoll).
- Streng- og mikrovekselrettere slår seg av om natten: det er normalt, vises ikke som feil, og dagsverdiene kan nullstilles ved midnatt.
- Vekselretterdefinisjonene bygger på åpen kildekode-prosjektet home_assistant_solarman.
