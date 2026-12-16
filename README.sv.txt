Övervaka din Deye-solväxelriktare direkt i ditt lokala nätverk — utan molnkonto och utan beroende av internet.

Appen pratar med Solarmans Wi-Fi-dataloggersticka via SolarmanV5-protokollet på TCP-port 8899 och läser av växelriktaren var 60:e sekund (justerbart).

MODELLER SOM STÖDS
- Deye mikroväxelriktare 2 MPPT (SUN600G3 / SUN800G3 / SUN1000G3)
- Deye mikroväxelriktare 4 MPPT (SUN2000G3)
- Deye strängväxelriktare (enfas, 2 eller 4 MPPT)
- Deye hybridväxelriktare med batteri (enfas)
- Deye hybridväxelriktare trefas SG04LP3 (SUN-8K / SUN-10K / SUN-12K-SG04LP3-EU)
- Deye hybridväxelriktare trefas högvolt SG01HP3 (SUN-5K till SUN-25K-SG01HP3-EU)
- SOFAR G3 hybrid trefas (ESI-T1 / HYD-3PH), beta, via den separata drivrutinen SOFAR Växelriktare

KRAV
- Homey Pro (firmware 13.0 eller senare)
- Solarmans Wi-Fi-dataloggersticka ansluten till ditt lokala nätverk
- TCP-port 8899 nåbar från Homey (inte blockerad av en brandvägg)

TILLGÄNGLIGA DATA
Beroende på modell:
- Aktuell AC-uteffekt (W)
- Effekt, spänning och ström per PV-sträng (PV1–PV4)
- Nätspänning, -ström och -frekvens
- Växelriktarens temperatur
- Daglig och total produktion (kWh)
- Batteriets laddnings- och urladdningseffekt, spänning, ström och laddningsnivå (hybridmodeller)
- Effekt och energi för köpt / såld el (hybridmodeller)
- Husets förbrukning (hybridmodeller)
- Fel- / larmstatus

HOMEY ENERGY
Helt integrerad med Homey Energy. Hybridväxelriktare får tre enheter — växelriktare, batteri och nätmätare — så att solproduktion, laddning/urladdning av batteriet och köpt/såld el var för sig visas rätt i Energy-panelen.

FLOWS
Utlösare för start/stopp av solproduktion, laddning/urladdning av batteriet, köpt/såld el, strömavbrott/ström tillbaka, nya fel, logger offline/online och varje datauppdatering, samt villkor för fel, batterinivå och laddning, export och produktion.

PARKOPPLING
1. Öppna Homey och lägg till en ny enhet (Deye Växelriktare, eller SOFAR Växelriktare för SOFAR)
2. Lämna IP-fältet tomt för att hitta loggrar i nätverket automatiskt, eller ange IP-adressen själv
3. Loggerns serienummer hittas automatiskt (eller ange det från etiketten)
4. Växelriktarmodellen identifieras automatiskt — bekräfta eller ändra den
5. Capabilities ställs in automatiskt för din modell

ANMÄRKNINGAR
- Endast lokal kommunikation — varken Deye-molnet eller SolarmanCloud behövs. Solarman-appen och molnet fortsätter att fungera parallellt.
- Automatisk sökning använder en UDP-broadcast på port 48899 (Solarmans discoveryprotokoll).
- Sträng- och mikroväxelriktare stängs av på natten: det är normalt, visas inte som fel, och dagsvärdena kan nollställas vid midnatt.
- Växelriktardefinitionerna bygger på open source-projektet home_assistant_solarman.
