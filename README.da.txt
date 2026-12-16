Følg din Deye-solcelleinverter direkte på dit lokale netværk — uden skykonto og uden afhængighed af internettet.

Appen taler med Solarmans Wi-Fi-dataloggerstik via SolarmanV5-protokollen på TCP-port 8899 og aflæser inverteren hvert 60. sekund (kan justeres).

UNDERSTØTTEDE MODELLER
- Deye mikroinverter 2 MPPT (SUN600G3 / SUN800G3 / SUN1000G3)
- Deye mikroinverter 4 MPPT (SUN2000G3)
- Deye stringinverter (enfaset, 2 eller 4 MPPT)
- Deye hybridinverter med batteri (enfaset)
- Deye hybridinverter trefaset SG04LP3 (SUN-8K / SUN-10K / SUN-12K-SG04LP3-EU)
- Deye hybridinverter trefaset højvolt SG01HP3 (SUN-5K til SUN-25K-SG01HP3-EU)
- SOFAR G3 hybrid trefaset (ESI-T1 / HYD-3PH), beta, via den separate driver SOFAR Inverter

KRAV
- Homey Pro (firmware 13.0 eller nyere)
- Solarmans Wi-Fi-dataloggerstik forbundet til dit lokale netværk
- TCP-port 8899 tilgængelig fra Homey (ikke blokeret af en firewall)

TILGÆNGELIGE DATA
Afhængigt af model:
- Aktuel AC-udgangseffekt (W)
- Effekt, spænding og strøm pr. PV-string (PV1–PV4)
- Netspænding, -strøm og -frekvens
- Inverterens temperatur
- Daglig og samlet produktion (kWh)
- Batteriets op- og afladningseffekt, spænding, strøm og ladetilstand (hybridmodeller)
- Effekt og energi for købt / solgt strøm (hybridmodeller)
- Husets forbrug (hybridmodeller)
- Fejl- / alarmstatus

HOMEY ENERGY
Fuldt integreret med Homey Energy. Hybridinvertere får tre enheder — inverter, batteri og netmåler — så solproduktion, op-/afladning af batteriet og købt/solgt strøm hver især vises korrekt i Energy-oversigten.

FLOWS
Udløsere for start/stop af solproduktion, op-/afladning af batteriet, købt/solgt strøm, strømsvigt/strømmen tilbage, nye fejl, logger offline/online og hver dataopdatering, plus betingelser for fejl, batteriniveau og opladning, eksport og produktion.

PARRING
1. Åbn Homey og tilføj en ny enhed (Deye Inverter, eller SOFAR Inverter til SOFAR)
2. Lad IP-feltet stå tomt for at finde loggere på netværket automatisk, eller indtast IP-adressen selv
3. Loggerens serienummer findes automatisk (eller indtast det fra mærkaten)
4. Invertermodellen genkendes automatisk — bekræft eller skift den
5. Capabilities sættes automatisk op til din model

BEMÆRKNINGER
- Kun lokal kommunikation — hverken Deye-skyen eller SolarmanCloud er nødvendig. Solarman-appen og skyen fortsætter med at virke ved siden af.
- Automatisk søgning bruger en UDP-broadcast på port 48899 (Solarmans discovery-protokol).
- String- og mikroinvertere slukker om natten: det er normalt, vises ikke som fejl, og dagsværdierne kan nulstilles ved midnat.
- Inverterdefinitionerne bygger på open source-projektet home_assistant_solarman.
