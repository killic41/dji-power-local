# DJI Power Local

Intégration Home Assistant qui lit les stations **DJI Power** (1000, 1000 V2, 1000 Mini,
2000, Auro 2000 Elite) en **Bluetooth local**, sans cloud. Elle est en lecture seule.

Protocole d'après la documentation 0BSD de
[zuyan9/ha-dji-power-ble](https://github.com/zuyan9/ha-dji-power-ble/blob/main/docs/protocol.md).
Projet non officiel, sans lien avec DJI.

## Ce que tu obtiens, par station

| Entité | Détail |
| --- | --- |
| Batterie | % de charge |
| Puissance d'entrée / de sortie | W totaux |
| Sortie AC, Sortie DC, Sortie USB | W |
| Entrée secteur, Entrée solaire, Entrée SDC | W |
| Autonomie restante / Temps de recharge | durée |
| Température batterie | °C |
| En charge, Sortie AC activée | marche/arrêt |
| Batterie d'extension N | %, avec cycles, capacité et température en attributs |
| Diagnostic | cycles, capacité nominale, limites de charge/décharge, firmware, cloud DJI, charge de maintenance, **État de la connexion** |

« État de la connexion » reste lisible même quand la station est injoignable. Elle dit
pourquoi, par exemple « station introuvable en Bluetooth » ou « clé refusée ».

## Installation

1. Dans HACS → ⋮ → **Dépôts personnalisés**, ajoute
   `https://github.com/killic41/dji-power-local` (type : Intégration), installe
   **DJI Power Local** puis redémarre Home Assistant.
   Sans HACS : copie le dossier `custom_components/dji_power_local` dans
   `/config/custom_components/` et redémarre.
2. Vérifie que Home Assistant a redémarré.
3. **Une station n'accepte qu'une seule connexion Bluetooth.** Pour chaque station que tu
   bascules, désactive son entrée dans **DJI Power BLE** (Paramètres → Appareils et
   services → DJI Power BLE → ⋮ → Désactiver) et ferme l'app DJI Home.
4. Paramètres → Appareils et services → Ajouter → **DJI Power Local**. Choisis la station.
   Si elle était déjà configurée dans DJI Power BLE, le nom et la **clé d'appairage sont
   repris automatiquement**.

## Tests

```bash
pip install pytest-homeassistant-custom-component
pytest
```
