Surveillez votre onduleur solaire Deye directement sur votre réseau local — sans compte cloud, sans dépendance à Internet.

Cette app dialogue avec la clé d'enregistrement Wi-Fi Solarman via le protocole SolarmanV5 sur le port TCP 8899 et lit votre onduleur toutes les 60 secondes (réglable).

MODÈLES PRIS EN CHARGE
- Micro-onduleur Deye 2 MPPT (SUN600G3 / SUN800G3 / SUN1000G3)
- Micro-onduleur Deye 4 MPPT (SUN2000G3)
- Onduleur string Deye (monophasé, 2 ou 4 MPPT)
- Onduleur hybride Deye avec batterie (monophasé)
- Onduleur hybride Deye triphasé SG04LP3 (SUN-8K / SUN-10K / SUN-12K-SG04LP3-EU)
- Onduleur hybride Deye triphasé haute tension SG01HP3 (SUN-5K à SUN-25K-SG01HP3-EU)
- SOFAR G3 hybride triphasé (ESI-T1 / HYD-3PH), bêta, via le pilote séparé Onduleur SOFAR

PRÉREQUIS
- Homey Pro (firmware 13.0 ou plus récent)
- Clé d'enregistrement Wi-Fi Solarman connectée à votre réseau local
- Port TCP 8899 accessible depuis Homey (non bloqué par un pare-feu)

DONNÉES DISPONIBLES
Selon le modèle :
- Puissance de sortie AC en temps réel (W)
- Puissance, tension et courant par string PV (PV1–PV4)
- Tension, courant et fréquence du réseau
- Température de l'onduleur
- Production du jour et totale (kWh)
- Puissance de charge et de décharge, tension, courant et état de charge de la batterie (modèles hybrides)
- Puissance et énergie soutirées / injectées sur le réseau (modèles hybrides)
- Consommation de la maison (modèles hybrides)
- État de défaut / alarme

HOMEY ENERGY
Entièrement intégré à Homey Energy. Les onduleurs hybrides créent trois appareils — onduleur, batterie et compteur réseau — pour que la production solaire, la charge/décharge de la batterie et le soutirage/l'injection réseau apparaissent chacun correctement dans le tableau de bord Energy.

FLOWS
Déclencheurs pour le début/la fin de la production solaire, la charge/décharge de la batterie, le soutirage/l'injection réseau, la coupure/le retour du réseau, les nouveaux défauts, le logger hors ligne/en ligne et chaque mise à jour des données, ainsi que des conditions pour les défauts, le niveau et la charge de la batterie, l'injection et la production.

APPAIRAGE
1. Ouvrez Homey et ajoutez un nouvel appareil (Onduleur Deye, ou Onduleur SOFAR pour SOFAR)
2. Laissez le champ IP vide pour trouver automatiquement les loggers sur votre réseau, ou saisissez l'adresse IP
3. Le numéro de série du logger est détecté automatiquement (ou saisissez-le depuis l'étiquette)
4. Le modèle d'onduleur est détecté automatiquement — confirmez-le ou changez-le
5. Les capabilities sont configurées automatiquement pour votre modèle

REMARQUES
- Communication locale uniquement — ni cloud Deye ni SolarmanCloud nécessaires. L'app et le cloud Solarman continuent de fonctionner en parallèle.
- La recherche automatique utilise un broadcast UDP sur le port 48899 (protocole de découverte Solarman).
- Les onduleurs string et micro s'éteignent la nuit : c'est normal, ce n'est pas affiché comme une erreur, et les valeurs du jour peuvent être remises à zéro à minuit.
- Définitions des onduleurs basées sur le projet open source home_assistant_solarman.
