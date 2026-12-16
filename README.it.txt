Monitora il tuo inverter solare Deye direttamente sulla rete locale — senza account cloud, senza dipendere da Internet.

Questa app comunica con la chiavetta datalogger Wi-Fi Solarman tramite il protocollo SolarmanV5 sulla porta TCP 8899 e legge il tuo inverter ogni 60 secondi (regolabile).

MODELLI SUPPORTATI
- Microinverter Deye 2 MPPT (SUN600G3 / SUN800G3 / SUN1000G3)
- Microinverter Deye 4 MPPT (SUN2000G3)
- Inverter di stringa Deye (monofase, 2 o 4 MPPT)
- Inverter ibrido Deye con batteria (monofase)
- Inverter ibrido Deye trifase SG04LP3 (SUN-8K / SUN-10K / SUN-12K-SG04LP3-EU)
- Inverter ibrido Deye trifase alta tensione SG01HP3 (da SUN-5K a SUN-25K-SG01HP3-EU)
- SOFAR G3 ibrido trifase (ESI-T1 / HYD-3PH), beta, tramite il driver separato Inverter SOFAR

REQUISITI
- Homey Pro (firmware 13.0 o successivo)
- Chiavetta datalogger Wi-Fi Solarman collegata alla rete locale
- Porta TCP 8899 raggiungibile da Homey (non bloccata da un firewall)

DATI DISPONIBILI
A seconda del modello:
- Potenza di uscita AC in tempo reale (W)
- Potenza, tensione e corrente per stringa FV (PV1–PV4)
- Tensione, corrente e frequenza di rete
- Temperatura dell'inverter
- Produzione giornaliera e totale (kWh)
- Potenza di carica e scarica, tensione, corrente e stato di carica della batteria (modelli ibridi)
- Potenza ed energia prelevate / immesse in rete (modelli ibridi)
- Consumo dei carichi (modelli ibridi)
- Stato di guasto / allarme

HOMEY ENERGY
Completamente integrato con Homey Energy. Gli inverter ibridi creano tre dispositivi — inverter, batteria e contatore di rete — così produzione solare, carica/scarica della batteria e prelievo/immissione in rete compaiono ognuno correttamente nella dashboard Energy.

FLOW
Trigger per avvio/arresto della produzione solare, carica/scarica della batteria, prelievo/immissione in rete, interruzione/ritorno della rete, nuovi guasti, logger offline/online e ogni aggiornamento dei dati, più condizioni per guasti, livello e carica della batteria, immissione e produzione.

ABBINAMENTO
1. Apri Homey e aggiungi un nuovo dispositivo (Inverter Deye, o Inverter SOFAR per SOFAR)
2. Lascia vuoto il campo IP per trovare automaticamente i logger nella rete, oppure inserisci l'indirizzo IP
3. Il numero di serie del logger viene rilevato automaticamente (oppure inseriscilo dall'etichetta)
4. Il modello di inverter viene rilevato automaticamente — confermalo o cambialo
5. Le capabilities vengono configurate automaticamente per il tuo modello

NOTE
- Solo comunicazione locale — non servono il cloud Deye né SolarmanCloud. L'app e il cloud Solarman continuano a funzionare in parallelo.
- La ricerca automatica usa un broadcast UDP sulla porta 48899 (protocollo di discovery Solarman).
- Gli inverter di stringa e i microinverter si spengono di notte: è normale, non viene mostrato come errore, e i valori giornalieri possono essere azzerati a mezzanotte.
- Definizioni degli inverter basate sul progetto open source home_assistant_solarman.
