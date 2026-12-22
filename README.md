<p align="center"><img src="assets/korev-vox.png" width="112" alt="Corbeau doré de KOREV AI"></p>

# KOREV Vox

**Pilotez votre Mac à la voix ou au clavier.** Vox observe la fenêtre que vous lui montrez, propose une suite d’actions et peut les exécuter avec les autorisations que vous lui accordez.

<p align="center"><img src="assets/vox-onboarding.png" width="620" alt="Choix du modèle dans KOREV Vox avec des comptes de démonstration"></p>

## Premier essai sur Mac

1. Ouvrez **KOREV Vox.app** sur un Mac Apple Silicon. L’interface est en anglais.
2. Choisissez **Use the Demo model** pour découvrir le fonctionnement sans clé API.
3. Lisez le récapitulatif des données partagées. En mode Démo, Vox simule les actions.
4. Pour une session réelle, choisissez votre fournisseur et vérifiez les données qu’il recevra. Le mode privé limite la capture à l’application sélectionnée. Appuyez deux fois sur Échap pour interrompre une tâche.

Le moteur Python est inclus dans la version Mac empaquetée. Le choix du fournisseur détermine quelles données quittent votre ordinateur. Les modèles de transcription locale peuvent nécessiter un téléchargement supplémentaire.

## Développement

La compilation depuis les sources nécessite les outils Swift 6 de macOS et Python 3.11 ou supérieur. Python 3.12 ou 3.13 permet également d’installer la transcription locale.

```sh
make app-adhoc
make open
```

Pour exécuter les tests Swift, lancez `make test-swift`. Pour produire une image disque avec le moteur intégré, lancez `make dmg`. L’application utilise l’identifiant `ai.korev.vox`. La mise à jour intégrée depuis le dépôt d’origine est désactivée.

Les modules Swift, les commandes `freefall`, les variables `FREEFALL_*` et certains répertoires de données conservent leurs noms historiques. Si Freefall est déjà installé, les deux applications peuvent partager des réglages du moteur, des journaux et la mémoire locale. Windows et Linux sont expérimentaux.

## Origine et licence

KOREV Vox est une adaptation de [Freefall](https://github.com/walidboulanouar/freefall) par KOREV AI. Le code d’origine est distribué sous [licence MIT](LICENSE). La [documentation d’origine](FREEFALL-UPSTREAM.md) est conservée pour référence. Ses captures, ses liens de téléchargement et ses instructions de mise à jour concernent Freefall.
