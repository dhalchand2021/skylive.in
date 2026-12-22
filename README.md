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

## MIMIC · Apprendre une suite de clics

Ouvrez **MIMIC** dans le panneau de Vox ou par un clic droit sur le corbeau. Pour découvrir le fonctionnement sans autorisation supplémentaire, choisissez **Atelier de test**.

1. Cliquez sur **Observer**, puis sur **+1**, **+5** et **×2**. Le résultat doit être 12.
2. Cliquez sur **Arrêter**. Vérifiez la liste, donnez un nom à la procédure et cliquez sur **Enregistrer**.
3. Sélectionnez **Reproduire** puis **Démarrer**. L’atelier repart de zéro. **Arrêter** annule les prochaines étapes sans annuler les actions déjà réalisées.
4. Cliquez sur **+** pour commencer une autre procédure. La bibliothèque permet de rouvrir les procédures sauvegardées. La corbeille supprime la procédure sélectionnée.

<img src="assets/vox-mimic.png" width="370" alt="MIMIC après la reproduction du calcul dans l’atelier">

### Avec une application Mac

Ouvrez l’application, choisissez-la dans MIMIC et autorisez Accessibilité à la demande. Déplacez le panneau pour dégager les boutons. L’observation suspend la session normale de Vox. Une nouvelle demande la reconnectera. Revenez au même état avant chaque lecture. Dans Calculatrice, effacez le résultat précédent avant de lancer une séquence.

Ce prototype enregistre jusqu’à 60 clics simples en cinq minutes dans une seule application. Il vérifie les boutons, cases à cocher et boutons radio accessibles par macOS. Les pauses enregistrées sont bornées entre 0,6 et 5 secondes. La lecture est automatique dans l’atelier et Calculatrice d’Apple. Ailleurs, vérifiez la fenêtre et le document avant de valider chaque clic. Un bouton de même nom au même emplacement peut concerner un autre document. MIMIC ne vérifie pas le résultat métier de l’action.

Le clavier, un défilement, un glisser ou un changement d’application interrompent la démonstration externe. Les étapes déjà reconnues restent visibles. Échap ou le bouton **Arrêter** interrompent la lecture. Ne rejouez pas une suite incomplète. Les frappes, les champs de texte et les images de l’écran ne sont pas enregistrés. Les libellés de boutons peuvent contenir des informations privées. Nommez et enregistrez uniquement les procédures que vous souhaitez conserver. Le fichier local non chiffré se trouve dans `~/Library/Application Support/KOREV Vox/MIMIC/procedures.json`.

Pour tester le cycle complet hors ligne dans un répertoire temporaire, depuis la racine du dépôt après compilation, exécutez la commande suivante.

```sh
"app/build/KOREV Vox.app/Contents/MacOS/KOREV Vox" --mimic-test "$(mktemp -d)"
```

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
