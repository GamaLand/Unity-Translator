# Guide d’utilisation de UnityTranslator

## Espace de travail

La barre latérale regroupe préparation, traduction/révision et livraison. Faites glisser les séparateurs pour redimensionner la liste et les éditeurs source/traduction étiquetés. En bas, alternez entre **Comparaison des textes** et **Références et vérifications** ; les avertissements restent visibles. **Outils de l’entrée** contient historique, nouveaux candidats, pluriels et suppression du brouillon. **Actions groupées** contient les opérations de page/filtre/projet avec leurs aperçus et confirmations. Enregistrement et approbation humaine restent distincts. Les formulaires défilent dans les petites fenêtres (minimum 900 × 740).

## Contexte de dialogue vérifié

La préparation du pilote affiche la phase des entrées ou du contexte avant toute requête au modèle. Un grand projet peut nécessiter une première vérification du contexte. Annuler arrête la préparation en sécurité ; la fermeture attend le nettoyage. Reprenez le pilote enregistré avec Continuer sans recréer le projet.

Dans les réglages avancés du modèle, **Utiliser les répliques voisines vérifiées** est facultatif et désactivé par défaut. Les segments Ren’Py pris en charge affichent l’ordre source et fournissent jusqu’à deux répliques sources avant et après la cible. Choix, conditions, sauts, appels, syntaxe inconnue et limites de fichiers coupent la fenêtre ; les modèles ne relient que les répliques d’un même bloc. Les tables de termes Unity et les sources sans ordre prouvé restent isolées. La révision montre les références, parfois réduites selon le budget. Changer de mode exige un pilote correspondant examiné. Tâches, traductions, brouillons et approbations existants sont conservés ; un style plus naturel n’est pas garanti.

## Installation et langue

Sous Windows x64, extrayez **toute** l’archive ZIP dans un dossier séparé et lancez
`UnityTranslator.exe`. Le paquet prêt à l’emploi ne nécessite pas Python.
Pour démarrer depuis les sources :

```powershell
uv sync --locked --extra ui
uv run --extra ui unitytranslator gui
```

L’anglais est la langue par défaut. Le menu **Language**, à côté de **Help**, propose
huit langues. Le choix prend effet au prochain démarrage et ne modifie pas les langues
source et cible du projet.

## Traduction

1. **Projet :** choisissez le dossier du jeu, un dossier de projet séparé et les codes
   de langue. Ouvrez un projet existant pour reprendre votre travail.
2. **Textes :** analysez la compatibilité, sélectionnez une source prise en charge et
   extrayez les textes. L’extraction et l’installation ont des compatibilités distinctes.
3. **Modèle :** démarrez LM Studio ou llama-server et chargez vous-même le modèle.
   Indiquez l’adresse locale et l’identifiant du modèle, puis testez la connexion.
   Le test affiche le temps écoulé et la vitesse de réponse, et peut être annulé.
4. **Glossaire :** ajoutez au besoin des noms à conserver, des termes et des règles de style.
5. **Traduction :** examinez d’abord un essai représentatif avant la traduction globale.
   Choisissez entre 1 et 36 requêtes parallèles selon le serveur. La réduction de la
   fenêtre n’arrête pas le travail. La pause attend les requêtes en cours ; l’annulation
   interrompt les tâches du client.
   Fermer l’application ou ouvrir un autre projet met en pause la tâche en cours ;
   reprenez-la explicitement. Si le serveur de modèle reste indisponible, la tâche se
   met en pause sans consommer les essais des entrées.
   Les espaces réservés `%d`, `%s` ou `%(name)s` des textes d’interface Ren'Py et les
   balises de texte personnalisées appariées comme `{shake}…{/shake}` doivent être
   conservés sans changement ; les anciens projets activent ces contrôles en réextrayant
   avec `--format-rules renpy-text-v3`.
   Les balises personnalisées autofermantes que le jeu enregistre, comme `{energy=-5}`,
   doivent aussi rester inchangées. Les nouveaux projets les contrôlent ; les anciens
   projets activent ce contrôle avec `--format-rules renpy-text-v4` ou
   **Mettre à niveau les règles de texte Ren'Py vers renpy-text-v4 lors de cette
   extraction** dans **Textes**.
   S’il reste des tâches de traduction inachevées, le programme les énumère et ne les
   annule qu’avec votre accord, en même temps que l’extraction est enregistrée. Pendant
   l’extraction, **Textes** affiche l’étape en cours (lecture, vérification, comparaison,
   écriture) et sa progression.
   Après cette mise à niveau, une tâche groupée exige un nouveau pilote examiné.
6. **Révision :** comparez, corrigez, enregistrez puis approuvez les traductions.
   L’enregistrement d’un brouillon ne vaut pas approbation. L’approbation par page ne
   concerne que les éléments admissibles sélectionnés. Pour tout approuver, confirmez
   d’abord le nombre et les avertissements, puis saisissez exactement la phrase affichée
   et appuyez sur le dernier bouton. Vous pouvez annuler aux deux étapes. Les brouillons
   et erreurs de format sont exclus ; une liste modifiée bloque toute approbation partielle.

Les nouvelles extractions Ren'Py lisent également les locuteurs écrits sous la forme `mc.name "…"`, `girls[0] "…"` ou `e"…"`, ainsi que les lignes `call … from` ou `label` comportant des espaces supplémentaires. Les projets existants conservent leur lecture précédente jusqu'à ce que vous effectuiez une nouvelle extraction ; les identités d'enregistrements, les traductions et les approbations existantes sont conservées.

**Glossaire** > **Marqueurs de contrôle fixes** protège les littéraux que le code d'un jeu teste dans le texte affiché, comme un choix de menu se terminant par ` (disabled)`. **Trouver des candidats dans des sources vérifiées** les liste avec des preuves de code sans lancer le jeu ; vérifiez chaque ligne, puis enregistrez. Le modèle ne peut pas modifier, déplacer, supprimer ou ajouter un marqueur enregistré, et de telles traductions ne peuvent être ni approuvées ni exportées. L'enregistrement de marqueurs nécessite un nouveau pilote révisé.

**Glossaire** > **Balises de présentation** répertorie les balises textuelles personnalisées Ren'Py d'un jeu qui ne font que colorer ou dimensionner le texte, comme une ligne de condition rouge sous un choix de menu. D'autres balises personnalisées ajoutent une indication de révision, car une balise peut modifier les mots qu'elle englobe. **Rechercher des balises personnalisées dans les sources** compte les balises personnalisées dans les enregistrements du projet sans lancer le jeu ; conservez uniquement les balises qui ne modifient jamais les mots, puis sauvegardez. Les balises sauvegardées restent protégées et vérifiées ; seule leur indication de révision n'est plus affichée pour les nouvelles traductions.

Dans **Glossaire** > **Terminologie**, **S'applique à** limite un terme à tout le texte, à **Interface et menus**, à **Libellés d'interface (texte entier)** (tout le texte visible doit être le terme : Save correspond à un bouton Save mais pas au choix Save money) ou à **Dialogues et narration**. Un terme hors de sa portée n'est ni envoyé au modèle ni signalé comme terme de glossaire manquant. **Appliquer un modèle…** propose un glossaire et un style de départ pour la paire de langues du projet, comme **Visual novel pour adultes en turc** de l'anglais vers le turc. L'aperçu liste les termes à ajouter, les conflits avec vos entrées (les vôtres sont toujours conservées) et les textes de style, et compte les enregistrements qui seront marqués comme concernés. Il indique aussi la marge que chaque texte de style laisse dans une requête avec les réglages de votre dernière tâche et avertit lorsque des enregistrements longs pourraient échouer. L'application crée de nouvelles versions du glossaire et du style, modifiables comme les autres ; **Restaurer le glossaire/style précédent** sélectionne à nouveau les versions d'avant la dernière application et liste ce qui change ; enregistrer ou restaurer un autre glossaire ou style met fin à cette option. Un glossaire avec des termes limités nécessite cette version ou une version ultérieure.

Lorsque des enregistrements en attente répètent le texte les uns des autres, **Démarrer la tâche groupée de traduction** peut envoyer un seul enregistrement par groupe de répétition au modèle. Une fois que chaque enregistrement en file d'attente a terminé, les autres reçoivent sa traduction sans avertissement en tant que candidat de mémoire de traduction non approuvé ; une tâche annulée n'offre rien. **Réutiliser la mémoire de traduction** peut également faire correspondre des lignes Ren'Py identiques par locuteur à travers les instructions. La vitesse et le temps restant sont calculés sur le temps réellement écoulé.

## Sauvegarder, installer et partager

Exportez un JSON ou une sauvegarde du projet. Fermez le jeu, préparez le plan dans
l’onglet d’application au jeu, vérifiez les nouveaux fichiers et autorisez séparément
l’installation. Lancez ensuite le jeu vous-même pour contrôler caractères, mise en page
et sens. Cette intégration reste expérimentale.

Retirez les ajouts depuis le projet qui les a installés. Ne supprimez pas aveuglément
`winhttp.dll`/`doorstop_config.ini` et ne réinitialisez pas l’inventaire d’origine.
Voir le [guide développeur](../docs/installation.md).

Le destinataire d’un ZIP partageable utilise `Kur.cmd` pour choisir le jeu correspondant
et `Kaldir.cmd` pour retirer les ajouts inchangés dont la propriété est vérifiée. Il n’a
besoin ni du modèle ni de UnityTranslator. Conservez les licences et sources incluses.
Tous les jeux Unity ne sont pas compatibles ; les contrôles ne garantissent pas la qualité.
Certains diagnostics techniques restent dans leur langue d’origine.


Les langues source et cible du jeu sont indépendantes de la langue de l’interface. Utilisez ja pour le japonais, it pour l’italien ou pt-BR pour le portugais brésilien ; d’autres codes sont acceptés. La langue source doit être présente dans le jeu. Les colonnes absentes ou ambiguës sont refusées. Le modèle doit prendre en charge la paire. Les langues, validations et règles de style des projets existants sont conservées ; vérifiez les anciennes règles propres à une langue. Testez les polices, la disposition RTL et les pluriels avec un petit patch avant de le partager. L’anglais peut aussi être la langue cible.

## Krypta FM

Pour la version correspondante de Krypta FM, choisissez `en` comme source et `tr` comme cible. Le profil 2 couvre 449 champs dans 34 TextAssets et une grille du journal ; deux sources et d’autres textes d’interface ou d’image restent exclus. Les identifiants et approbations sont conservés.

Après vérification et approbation, fermez le jeu puis examinez sous « Appliquer au jeu » le plan des deux nouveaux fichiers `winhttp.dll` et `doorstop_config.ini`. Le runtime expérimental reste dans le projet séparé ; aucun fichier original n’est remplacé. Retirez les ajouts depuis ce même projet. L’export de textes n’est pas un paquet d’installation ; les ZIP d’installation prennent aussi en charge la version Krypta en→tr correspondante. Le destinataire lance Install.cmd, examine le plan et saisit INSTALL ; Uninstall.cmd retire uniquement les ajouts propres inchangés. La combinaison portable a des tests synthétiques ; son contrôle spécifique en jeu reste à faire. Démarrage/menu, options, passage au jeu, pause et sous-titres ont été observés. Les autres écrans, changements de langue et la mise en page nécessitent une vérification manuelle ; un long libellé peut chevaucher son explication.

Dans les paramètres avancés du modèle, « Raisonnement du modèle » contrôle l'étape de réflexion du modèle. « Par défaut du serveur » conserve le comportement du serveur. « Budget adaptatif (llama.cpp) » permet au modèle de réfléchir proportionnellement à chaque enregistrement : le texte d'interface court reçoit un petit budget de réflexion, tandis que le texte long et les dialogues voisins vérifiés en reçoivent davantage. Cela peut rendre les tâches beaucoup plus rapides sans passer le raisonnement sur « Désactivé ». « Désactivé » désactive la réflexion pour LM Studio et llama.cpp et peut réduire la qualité pour le texte dépendant du contexte. La prise en charge dépend du modèle chargé et du serveur ; une option non prise en charge peut arrêter la tâche. Le rapport pilote montre la quantité de raisonnement effectuée par le modèle. Modifier ce paramètre nécessite un pilote révisé correspondant.

## Traduction Ren'Py

Dans Textes, choisissez le moteur et lancez l’analyse. Un fichier
`game/tl/<langue>/*.rpy` fait lire tout le dossier de langue. Les `.rpy` d’origine,
`_ren.py` vérifiés et archives RPA-3.0 avec sources sont contrôlés selon des contrats
de comportement comparés à Ren'Py 8.1.2 et 8.3.6 ; la version seule ne suffit pas.
Les grands ensembles et conteneurs sans chevauchement sont pris en charge ; les
chemins ou noms de base de sources identiques sont refusés. Le lecteur couvre les
dialogues sur une ligne avec attributs de personnage et temporaires `@`, `nointeract`,
clés explicites `_()` et textes de menu. Le dialogue du menu doit précéder les choix
et ne peut pas être mélangé aux titres. Les groupes voice/nvl, dialogues multilignes,
textes dynamiques, scripts uniquement compilés et textes dans les images restent
exclus. Vérifiez les exclusions signalées. Aucun code de jeu n’est exécuté.
Les grands exports peuvent contenir plusieurs fichiers numérotés ; conservez
l’arborescence exportée complète.

Les ZIP d’installation exigent Ren'Py `8.1.2.23090503` (format 3) ou une famille d’exécution correspondante (format 4, ci-dessous) ; les métadonnées privées de dépôt, d’outils IA ou d’identifiants bloquent le paquet de copie.

Utilisez le modèle, le pilote, les brouillons et la validation humaine habituels.
Les anciennes traductions des modèles restent en lecture seule dans l’historique.
Après approbation, indiquez une langue Ren'Py explicite, par exemple `turkish` ;
le code de langue n’est pas converti automatiquement. Terminez ou abandonnez les
brouillons. L’export natif prépare les fichiers dans le projet ; des traductions
approuvées contradictoires d’une même clé globale bloquent l’export.

**Créer un ZIP d’installation Ren'Py** prépare les traductions approuvées pour la version correspondante avec un seul EXE à la racine. Extrayez le ZIP hors du jeu et lancez `Install.cmd`. Choisissez une seule fois le dossier original, vérifiez le plan puis saisissez `INSTALL`. Le jeu n’est pas copié ; aucun fichier existant n’est remplacé. Les conflits arrêtent l’installation. Seuls traductions, `Play-Translated.cmd` et petits reçus sont ajoutés ; aucune sauvegarde des originaux n’est nécessaire.

Les versions autres que 8.1.2 n’obtiennent un ZIP au format 4 que si leur moteur Ren'Py correspond à une famille d’exécution fournie ; la page Exporter indique la famille et son statut de preuve avant la création du ZIP. Les familles actuelles n’ont que des preuves statiques : l’installation est donc un pilote sur une copie complète du dossier du jeu. Vérifiez d’abord avec `Install.cmd -GameFolder "<copie>" -ReviewOnly` (rien n’est écrit et aucun sélecteur de dossier ne s’ouvre), puis lancez `Install-Pilot.cmd`, choisissez la copie et tapez `PILOT`. Laissez le jeu original intact. Lorsque ses vérifications du moteur correspondent et qu’aucun script du jeu n’entre en conflit avec lui ni ne définit sa propre langue par défaut ou fixe, le ZIP ajoute aussi un petit sélecteur de langue fixe : en jeu, Alt+L bascule entre la langue d’origine non traduite du script et la traduction (pas vers une autre traduction fournie par le jeu), et Ren'Py retient le choix pour les lancements normaux. Alt+L repose uniquement sur le code source du moteur et n’a pas encore été testé dans un jeu en cours d’exécution. `Play-Translated.cmd` sélectionne de nouveau la traduction chaque fois que Ren'Py redémarre le jeu (démarrage, retour au menu principal, fin du jeu), après chaque chargement et lors de la relecture d’une scène ; il n’existe pas de lanceur pour la langue d’origine. Avant `Remove.cmd`, revenez à l’original avec Alt+L et fermez le jeu. `Remove.cmd -GameFolder "<copie>" -ReviewOnly` affiche le plan de retrait sans rien écrire ; supprimez uniquement les fichiers `.rpyc` qu’il liste sous `unowned_compiled_sidecars`, y compris `game/unitytranslator_language_selector.rpyc`. Tant que des fichiers modifiés ou inconnus restent dans le dossier de la traduction, le retrait garde le sélecteur pour qu’Alt+L fonctionne encore ; relancez `Remove.cmd` une fois ces fichiers partis. Si la page Exporter indique qu’aucun sélecteur n’a été ajouté, les lancements normaux de cette copie gardent la traduction jusqu’à ce que `Remove.cmd` retire le correctif ; si elle indique que le jeu fixe une langue, les lancements normaux peuvent utiliser la langue du jeu, et `Play-Translated.cmd` sélectionne toujours la traduction. Les autres versions sont refusées avec la raison.

`Play-Translated.cmd` dans le jeu sélectionne la langue traduite. Les sauvegardes normales restent utilisées. Jouer peut modifier sauvegardes, caches, journaux et bytecode ; le retrait ne restaure pas une ancienne progression.

Gardez le ZIP pour `Remove.cmd`. Fermez le jeu et choisissez le même dossier. Seuls les ajouts propres inchangés sont retirés ; fichiers modifiés/liés/inconnus et reçus restent. Si des `.rpyc` de la traduction ou du sélecteur de langue ont été générés, le retrait s’arrête avant toute suppression et les nomme : examinez/retirez manuellement uniquement ces fichiers puis réessayez. Ne supprimez pas les autres `.rpyc` du jeu. Les anciens ZIP gardent leur méthode de copie complète.

Après une mise à jour du jeu ou de l’AIO, un ZIP existant ne correspond plus : revenez à l’original avec Alt+L si le ZIP l’a ajouté et fermez le jeu, retirez l’ancien correctif avec son propre `Remove.cmd`, mettez le jeu à jour, extrayez et vérifiez de nouveau, puis exportez et installez un nouveau ZIP ; les contrôles du destinataire refusent un jeu modifié (le format 4 compare les empreintes des entrées du jeu liées au ZIP, le format 3 l’inventaire de la version).

Si vous extrayez de nouveau après une mise à jour et que des fichiers de script lus auparavant ont disparu ou sont illisibles, le programme n’enregistre rien, les énumère et vous interroge. La question compte tous les enregistrements qui quitteraient la liste active, y compris des lignes d’autres fichiers qui ne peuvent plus être identifiées avec certitude ; leurs traductions restent dans le projet et reviennent quand le texte redevient lisible. Un pilote examiné reste valable tant qu’au plus 5 % des enregistrements sont nouveaux ou modifiés ; la note de la tâche groupée en indique le nombre. Une tâche qui utilise les dialogues voisins vérifiés et a été préparée avant la mise à jour ne peut pas être reprise : annulez-la et lancez une nouvelle tâche groupée ; les traductions terminées sont conservées. Les autres tâches peuvent être reprises et ignorent les enregistrements dont la source a changé. Si le fichier ou l’archive auquel le projet a d’abord été lié (le premier par nom lors de la première extraction) est absent, l’extraction est refusée jusqu’à son retour.

CLI : `export-renpy-zip --game ... --project ... --language turkish`.

Sur la page Exporter, **Vérifier les polices du jeu** liste les caractères des traductions actuelles et les lettres usuelles de la langue cible absents des fichiers de police du dossier du jeu et de ses archives, ainsi que les lignes de script où ces fichiers sont nommés ; elle lit seulement les fichiers et ne peut pas savoir quelles polices le jeu utilise. Le remplacement des polices n’est pas encore pris en charge ; vérifiez dans le jeu les polices, la disposition et les autres scènes.

Si le rapport du pilote indique une tâche en cours, actualisez-le après son arrêt. Un pilote annulé peut être évalué si tout l’échantillon requis a été tenté et contient des résultats terminés. Cela autorise le travail complet avec les mêmes réglages et sources, sans valider les traductions.

Après évaluation du pilote, les modifications enregistrées du glossaire/style s’appliquent aux nouvelles requêtes sans nouvel essai. Les requêtes en cours gardent leurs règles initiales ; les traductions existantes restent inchangées. Examinez les entrées concernées et relancez explicitement leur traduction si nécessaire. Utiliser les réglages du pilote évalué rétablit le modèle et la génération en conservant le glossaire/style actuel.

Dans Révision, Retraduire les entrées de cette page envoie jusqu’à 200 entrées de la page filtrée visible dans la file commune avec le modèle actuel et le glossaire/style enregistré. Un pilote évalué correspondant est requis. Les brouillons et entrées en cours sont exclus. Le texte validé reste sélectionné ; les nouveaux candidats apparaissent dans l’historique. L’onglet Traduction affiche la progression.

Dans Révision, **Actions groupées** permet d’approuver les traductions non vides exactement identiques à la source ou de remettre les traductions vides en attente. Toutes les pages des filtres actuels sont concernées, avec nombre et exemples avant confirmation. Effacez les filtres pour tout le projet. Brouillons, entrées en file/en cours et approbations existantes sont exclus. Une copie peut rester une phrase non traduite : l’approbation est votre décision explicite. La remise en attente conserve l’historique et n’envoie aucune requête au modèle ; lancez ensuite un travail groupé dans Traduire avec le pilote évalué habituel.

Pour remettre les traductions vides en attente, les entrées des travaux en pause sont autorisées. L’aperçu les compte ; les anciennes entrées seront ignorées à la reprise car la version de travail change. L’historique est conservé. Les autres entrées en file/en cours bloquent toujours l’action ; les correspondances exclues sont distinguées de l’absence de correspondance.

**Actions groupées** > **Réutiliser la mémoire de traduction** permet d'appliquer la traduction approuvée d'un enregistrement à d'autres enregistrements ayant exactement le même texte source, les mêmes règles de texte, la même catégorie, le même contexte et les mêmes voisins de dialogue. Cela couvre l'ensemble du projet, pas seulement les pages filtrées. En option, cela réutilise également les traductions de modèles non approuvées et sans avertissement, réalisées avec les paramètres du modèle, le glossaire et le style actuels, et ajoute des candidats d'historique uniquement aux enregistrements qui possèdent déjà une traduction non approuvée. L'aperçu compte les nouveaux candidats, les conflits (sources avec des traductions différentes ; rien n'est réutilisé pour eux) et les enregistrements ignorés avant que vous ne confirmiez. Les candidats ne sont jamais approuvés et ne remplacent jamais une approbation, un brouillon ou une traduction actuelle ; l'examen et l'historique les étiquettent comme **Mémoire de traduction** avec leur enregistrement source. Un texte source identique peut nécessiter une traduction différente, examinez donc chacun d'eux.

**Actions groupées** > **Lancer le réviseur local** est optionnel et ne s'exécute que lorsque vous confirmez. Démarrez d'abord votre serveur local et chargez le modèle vous-même ; l'application ne démarre jamais ni n'en télécharge un, et s'arrête avec un message si le serveur est inaccessible. Elle envoie chaque traduction actuelle correspondant aux filtres et pas encore révisée avec les mêmes paramètres, par lots de 500, au modèle sélectionné dans **Modèle**, lequel peut seulement ajouter des codes d'erreur (sens, omission, ajout, terminologie, ton, grammaire) et une courte note. La révision et l'historique les affichent en tant que **Réviseur local** avec le modèle qui les a produits. Ils ne modifient jamais le texte, les statuts, les vérifications ou les approbations, et ils restent liés au texte révisé : après une modification, ils ne s'appliquent plus. **Mettre en pause la révision locale** attend les requêtes actives ; **Reprendre la révision locale** poursuit les mêmes enregistrements avec le même modèle. **Annuler la révision locale**, la fermeture du projet ou de l'application, ou un arrêt du serveur conservent les révisions terminées ; relancer le réviseur avec les mêmes filtres et paramètres reprend là où il s'est arrêté. Pendant son exécution, les tâches de traduction et les autres requêtes au modèle attendent ; mettez-le en pause pour les lancer. Les suggestions du modèle peuvent être erronées ; votre révision décide.

Les filtres de révision peuvent également restreindre la liste par préfixe de chemin de fichier, par préfixe de clé d'enregistrement (par exemple `dialogue/start`), par locuteur exact (`narrator` pour la narration), par origine de traduction et par résultat du réviseur local. **Actions groupées** > **Approuver les traductions filtrées** approuve les traductions actuelles de chaque enregistrement correspondant à ces filtres, sur toutes les pages. Les enregistrements marqués « Nécessite une révision » et les enregistrements avec des codes du réviseur local sont exclus, à moins que vous ne les incluiez dans la première boîte de dialogue ; les brouillons, les enregistrements en attente, les problèmes de format ou de marqueur de contrôle et les approbations existantes sont toujours exclus. L'aperçu affiche les filtres, les comptes, les raisons des exclusions et des exemples ; confirmez les avoir vérifiés, puis saisissez la phrase affichée. Si la sélection change avant que vous ne confirmiez, rien n'est approuvé et vous rouvrez l'aperçu. Le projet enregistre quelles traductions chaque approbation de ce type a couvertes. Il n'y a pas d'annulation groupée, vérifiez donc d'abord les filtres et les exemples.
