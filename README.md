# DJI Power Local

Intégration Home Assistant qui lit les stations **DJI Power** (1000, 1000 V2, 1000 Mini,
2000, Auro 2000 Elite). Elle propose deux modes :

| | **Cloud DJI** | **Bluetooth local** |
| --- | --- | --- |
| Portée | partout, la station doit être en Wi-Fi | à portée d'un adaptateur ou d'un proxy Bluetooth |
| Stations | toutes celles du compte, en une fois | une par entrée |
| Internet | nécessaire | pas nécessaire |
| App DJI Home en même temps | oui | non (une seule connexion Bluetooth par station) |
| Fréquence | flux continu (environ 1/s, publié toutes les 5 s) | flux continu |
| Contrainte | reconnexion au compte (captcha) quand le jeton DJI expire | clé d'appairage |

Projet non officiel, sans lien avec DJI. Il repose sur des API rétro-ingéniérées que DJI
peut modifier à tout moment. Sources :
[zuyan9/ha-dji-power-ble](https://github.com/zuyan9/ha-dji-power-ble) (0BSD, protocole
Bluetooth et connexion au compte),
[meinmotion/dji-power](https://github.com/meinmotion/dji-power) (Apache-2.0, API et MQTT
cloud) et [sleikang/dji_power_ble](https://github.com/sleikang/dji_power_ble).

## Ce que tu obtiens, par station

| Entité | Bluetooth | Cloud |
| --- | --- | --- |
| Batterie (%) | ✓ | ✓ |
| Puissance d'entrée / de sortie | ✓ | ✓ |
| Sorties AC, DC, USB ; entrées secteur, SDC | ✓ | ✓ |
| Entrée solaire (détail de l'accessoire SDC) | ✓ | — |
| Autonomie restante / Temps de recharge | ✓ | ✓ |
| Température batterie | ✓ | ✓ |
| En charge, Sortie AC activée | ✓ | ✓ |
| Batteries d'extension | ✓ | — |
| Diagnostic : firmware, limites de charge et de décharge, cycles, capacité | ✓ | ✓ |
| Diagnostic : cloud DJI, charge de maintenance | ✓ | — |
| **État de la connexion** (dit pourquoi une station est injoignable) | ✓ | ✓ |
| Connectée (on/off, pour les cartes et automatisations) | ✓ | ✓ |
| **Commandes** : interrupteurs des sorties (AC, DC, USB), lampe, veille de l'écran, de la station et de la sortie AC | — | ✓ |

### Commandes (mode cloud)

Les interrupteurs de sortie, la lampe et les délais de veille passent par l'API de réglages de DJI Home :
l'intégration relit les réglages de la station, change un seul champ, renvoie le
tout, puis relit pour vérifier. DJI répond souvent « délai dépassé » alors que le
changement est appliqué ; seule la relecture compte. Si la station n'a pas appliqué
la commande, Home Assistant affiche une erreur. Le mode Bluetooth reste en lecture
seule. Aucun réglage de bips n'existe dans l'API : on ne peut pas les couper.

## Installation

1. Dans HACS → ⋮ → **Dépôts personnalisés**, ajoute
   `https://github.com/killic41/dji-power-local` (type : Intégration), installe
   **DJI Power Local** puis redémarre Home Assistant.
   Sans HACS : copie le dossier `custom_components/dji_power_local` dans
   `/config/custom_components/` et redémarre.
2. Paramètres → Appareils et services → Ajouter → **DJI Power Local**, puis choisis le mode.

### Mode cloud

1. Saisis l'e-mail et le mot de passe de ton compte DJI Home. Le mot de passe n'est pas
   enregistré.
2. Recopie le captcha affiché. Si DJI le demande, saisis aussi le code reçu par e-mail.
3. Toutes les stations du compte apparaissent. Quand le jeton DJI expire (au bout de
   quelques jours à quelques semaines), Home Assistant affiche **Réparer** : ressaisis
   le mot de passe et un captcha.

Si tu as déjà un *member token* DJI, tu peux le coller à la place du mot de passe.

### Mode Bluetooth

Une station n'accepte qu'une seule connexion Bluetooth. Désactive son entrée dans
**DJI Power BLE** si tu l'utilises, et ferme l'app DJI Home. Si la station est déjà
configurée dans DJI Power BLE, son nom et sa **clé d'appairage sont repris
automatiquement**.

## Tests

```bash
pip install pytest-homeassistant-custom-component paho-mqtt
pytest
```
