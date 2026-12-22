# Tokenotch, version « Relief liquide »

La consommation Claude dans la barre des menus du Mac : semaine, mois (estimé) et session de 5 heures.

Adaptation de [ChathurangaBW/tokenotch](https://github.com/ChathurangaBW/tokenotch) (licence MIT, voir `LICENSE`) :
interface en français et thème « Relief liquide », sombre ou clair selon l'apparence du Mac. Les fonctions sont les mêmes.
Projet non officiel, sans lien avec Anthropic.

## Installer

Il faut macOS 14 ou plus récent, [Claude Code](https://code.claude.com) et un abonnement Claude.

```sh
xcode-select --install   # une seule fois, si ce n'est pas déjà fait
./build.sh               # compile et installe dans ~/Applications
open ~/Applications/Tokenotch.app
```

L'app s'inscrit à l'ouverture de session ; cela se désactive dans le menu de l'engrenage.
Ne la fais pas tourner en même temps que la version d'origine : elles partagent le dossier
`~/Library/Application Support/Tokenotch`.

## Lire les jauges

- **Semaine** et **Session** sont les chiffres de Claude.
- **Mois** est une estimation : Claude n'a pas de limite mensuelle. Elle démarre au premier lancement.
- Le repère vertical montre le temps écoulé. Une jauge qui s'arrête avant est dans le rythme.
- Vert : tout va bien. Sable : la limite approche (75 %). Orange : presque atteinte (90 %).
- Dans la barre des menus : `S` semaine, `M` mois, `5h` session.

## Développement

`./test.sh` lance les tests, `./build.sh --zip` prépare une archive. Les couleurs et les reliefs sont dans `Sources/Theme.swift`.
`--open`, `--dark`, `--light` et `--snapshot <dossier>` servent aux aperçus.
