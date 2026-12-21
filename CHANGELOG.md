# Historique

## 4.6.2 — Position du bouton Historique

- Dans la fiche de la pièce, le bouton Historique des températures est placé juste au-dessus de Réglages de la pièce.
- Aucun changement des courbes ni du pilotage du chauffage.

## 4.6.1 — Historique depuis l’accueil

- Bouton Historique des températures dans la fiche de chaque pièce ouverte depuis l’accueil.
- Retour direct à la même pièce et conservation de l’accès depuis Pièces.
- Aucune modification du pilotage du chauffage ni de la régulation PID.

## 4.6.0 — Standard et PID direct

- Les réglages du radiateur proposent désormais Standard et PID direct adaptatif.
- Les pièces en PID expérimental passent au PID direct au chargement. Les plafonds, pauses, plannings et consignes sont conservés.
- Les pièces déjà en Standard ou en PID direct gardent leur mode.

## 4.5.1 — Reprise du PID direct après fermeture

- Sous la consigne, le PID direct peut rétablir une ouverture de chauffe positive quand la tête reste au repos à 0 %.
- La reprise respecte le plafond de la pièce, les pauses, les défauts et le mode OFF. Elle laisse le réglage au repos à 0 %.
- La pièce ne sollicite la chaudière qu’après confirmation de la chauffe et d’un réglage positif.

## 4.5.0 — PID adaptatif

- Plafond indépendant par pièce pour les deux PID, de 1 à 100 %, avec 100 % par défaut.

- PID direct avec apprentissage thermique par pièce, anticipation de l’inertie et cumul conditionné par le relais.
- Les deux PID ferment à la consigne et calculent par pas de 1 %. Les écarts de 1 ou 2 points sont filtrés pendant trois minutes entre deux ouvertures positives.

## 4.4.0 — PID direct par pièce

- Choix indépendant de 0 à 100 % pour les TRV-ZBT en chauffe. Les réglages existants sont conservés.
- Fermeture prioritaire à la consigne, filtrage des petits mouvements et exclusion des demandes chaudière à 0 %.

## 4.3.6 — 19 décembre 2026

- Les boutons Accueil et Reprendre le planning restent côte à côte. Le bandeau de chaque pièce affiche le pourcentage réglé pour la chauffe ou le repos selon l’état signalé. Un tiret indique une valeur inconnue. Ce réglage ne mesure pas la position mécanique.

## 4.3.5 — 19 décembre 2026

- Bouton OFF dans chaque fiche de pièce. L’arrêt annule la dérogation et reste enregistré après redémarrage. « Reprendre le planning » réactive la programmation sous réserve des pauses externes (fenêtre, interrupteur).
- Lors du passage de la vanne du mode Auto au mode Chauffage, le module attend cinq secondes après le dernier réglage pour prendre en compte la consigne manuelle pendant trois heures. Les protections contre les retours du planning restent actives.

## 4.3.4 — 18 décembre 2026

- Trois blocs repliables indépendamment et boutons de validation en bas de page.
- Déplacement du bloc « Pilotage et anticipation » dans **Pièces → Modifier** pour chaque vanne enregistrée.
- Accès direct aux réglages de la pièce depuis la fiche de consigne temporaire.
- Actualisation du diagnostic sans effacer la saisie ni refermer les journaux. Les actions de synchronisation et de remise à zéro attendent que les changements en cours soient enregistrés ou annulés.

## 4.3.3 — 16 décembre 2026

- La vérification des programmes ignore les créneaux identiques consécutifs renvoyés par les vannes. Les changements d’heure ou de température restent détectés.

## 4.3.2 — 16 décembre 2026

- Suppression de l’anticipation d’arrêt dans toutes les pièces et dans les programmes des vannes. Les baisses de consigne suivent le planning.
- Conservation de l’anticipation du démarrage et des mesures déjà acquises.
- Deux choix visibles dans « Régulation du radiateur », avec une aide « ? » pour la compatibilité et le choix de la sonde.

## 4.3.1 — 16 décembre 2026

- Choix par pièce entre la régulation standard par défaut et un PID expérimental pour SONOFF TRV-ZBT via Zigbee2MQTT.
- Modulation de l’ouverture pendant la chauffe uniquement. Le fonctionnement proportionnel exige une ouverture au repos déjà réglée à 0 %.
- Affichage du réglage dans la fiche de la pièce. Le retour en mode standard demande la restauration de l’ouverture de chauffe initiale.
- Essais en simulation uniquement. Commencez par une pièce et vérifiez les valeurs remontées dans Zigbee2MQTT.

## 4.3.0 — 16 décembre 2026

- Le tag distinct v4.3.0 contient une variante TPI qui modifie aussi la position au repos. En cas d’utilisation de cette variante, désactivez la régulation proportionnelle avant migration et vérifiez les deux positions dans Zigbee2MQTT avant d’activer le PID.

## 4.2.11 — 15 décembre 2026

- Une consigne remontée par une vanne pendant l’envoi de son programme ou dans les 60 secondes suivant l’envoi ou sa confirmation ne crée plus de dérogation. La protection est propre à chaque pièce.
- Les changements stables écartés apparaissent dans **Historique de synchronisation**, avec la consigne reçue et la consigne attendue.
- Pendant cette fenêtre, une manipulation de la molette peut aussi être ignorée. Utilisez la fiche de la pièce pour appliquer immédiatement une consigne temporaire. Les dérogations en cours restent inchangées.

## 4.2.10 — 14 décembre 2026

- En mode Auto, le module vérifie également le programme remonté par la vanne pour éviter de confondre une transition automatique avec une dérogation de trois heures.
- Pendant dix minutes après expiration, un retour de la même consigne ne relance plus la dérogation. Pour réappliquer volontairement cette température pendant ce délai, utilisez la fiche de la pièce.
- Dans Chauffage, ouvrez une pièce puis « Journal des dérogations ». Les 20 derniers événements sont conservés par pièce à partir de cette mise à jour. La mention « Vanne » indique une valeur observée, sans certitude sur une manipulation physique.

## 4.2.9 — 13 décembre 2026

- Filtre les retours de consigne et les transitions anticipées avant de créer une dérogation.
- Conserve le réglage à la molette, y compris avec un planning natif confirmé. Une nouvelle consigne stable pendant cinq secondes sur la vanne peut créer une dérogation de trois heures. En Auto, le programme natif doit être actif et confirmé. La provenance du changement est déduite des valeurs reçues. Une valeur identique à une consigne automatique récente peut être ignorée. Dans ce cas, utilisez la fiche de la pièce.

## 4.2.8 — 8 décembre 2026

- Pondère les vitesses de chauffe et de refroidissement selon la récence, la proximité de la température extérieure, la température intérieure de départ et l’écart de consigne.
- Mémorise la consigne active dans les nouveaux échantillons tout en conservant la compatibilité avec l’historique existant.
- Apprend, après trois arrêts observés, le délai et le dépassement de température causés par la chaleur résiduelle du radiateur afin d’affiner l’anticipation d’arrêt.

## 4.2.7 — 8 décembre 2026

- Sélectionne automatiquement `remote_temperature` sur une vanne dès qu’un capteur externe et son entrée `external_temperature_input` sont associés à la pièce.
- Relit la source réellement confirmée par Zigbee2MQTT, affiche son état dans le diagnostic et empêche par sécurité la demande chaudière tant que la source externe n’est pas confirmée.
- Rétablit `local_temperature` lorsque le capteur externe est retiré de la configuration de la pièce.

## 4.2.6 — 8 décembre 2026

- Désactive le bouton de resynchronisation pendant une dérogation et affiche clairement « Retour au planning nécessaire ».
- Refuse également côté intégration toute demande de resynchronisation native tant qu’une dérogation est active, afin d’éviter une commande sans effet.

## 4.2.5 — 8 décembre 2026

- Affiche dans Réglages la température extérieure et le nom du capteur lorsqu’une entité est configurée, y compris son indisponibilité éventuelle.
- Affiche la version du fichier de carte réellement chargé afin de rendre visible un éventuel cache navigateur ancien.
- Signale explicitement « Fenêtre ouverte » sur l’accueil pour une pièce mise en pause par son détecteur.
- Maintient les noms de pièces sur une seule ligne et réduit l’encombrement des icônes, espacements et poignées sur smartphone.

## 4.2.4 — 8 décembre 2026

- Ferme immédiatement une vanne en mode Auto lorsqu’un capteur de fenêtre ou un autre déclencheur de pause devient actif.
- Ferme également la vanne si Home Assistant démarre alors que le déclencheur est déjà actif, puis restaure le planning natif dès sa désactivation.
- Annule les ordres de reprise en attente et revérifie le capteur avant de remettre la vanne en Auto afin d’éviter une réouverture intempestive.

## 4.2.3 — 8 décembre 2026

- Ignore toutes les variations de consigne remontées par une vanne en mode Auto afin qu’un événement automatique, même retardé, ne puisse plus créer une fausse dérogation.
- Réserve la création d’une dérogation en mode Auto aux demandes explicites effectuées depuis la carte Home Assistant.

## 4.2.2 — 7 décembre 2026

- Empêche une ancienne consigne automatique du planning précédent d’être interprétée comme une dérogation pendant la synchronisation du nouveau planning.
- Invalide la confirmation, annule les envois en cours et reconstruit les programmes des vannes dès que le planning actif change.

## 4.2.1 — 7 décembre 2026

- Masque réellement l’infobulle de l’historique avant toute interaction, supprimant le pavé noir vide à l’ouverture.
- Stabilise la courbe pendant les rafraîchissements Home Assistant et améliore le suivi du doigt par capture du pointeur.

## 4.2.0 — 7 décembre 2026

- Actualise en direct le diagnostic détaillé d’une pièce lorsque son état, son anticipation ou sa synchronisation change.
- Ajoute un journal persistant des vingt derniers envois, confirmations, demandes manuelles et erreurs de synchronisation par vanne.
- Affiche une frise des consignes calculées pour les prochaines 24 heures.
- Regroupe les alertes de santé des vannes : indisponibilité, dernier contact, MQTT, synchronisation et batterie faible lorsqu’elle est exposée.
- Permet de remettre à zéro l’apprentissage d’une pièce et de reconstruire son programme natif avec l’estimation par défaut.
- Ajoute sur les courbes d’historique un curseur vertical tactile et à la souris avec l’heure, la température mesurée et la consigne.

## 4.1.0 — 7 décembre 2026

- Affiche sur chaque pièce un badge Auto, Manuel, Dérogation, Pause, Synchronisation ou Erreur.
- Montre les anticipations de chauffe et d’arrêt, leur niveau de confiance, les horaires HA et ceux réellement envoyés à la vanne.
- Permet de consulter les sept journées du programme natif et de forcer la resynchronisation d’une vanne compatible.
- Rend l’apprentissage progressif : estimation par défaut jusqu’à trois vitesses valides, mélange jusqu’à six, puis estimation adaptative complète.
- Ajoute un réglage indépendant pour désactiver l’arrêt anticipé sans couper l’anticipation de chauffe.
- Actualise immédiatement les libellés des interrupteurs et corrige l’explication de l’envoi MQTT hebdomadaire.

## 4.0.4 — 7 décembre 2026

- Réduit le bandeau bleu ou rouge de l’accueil, le nom de l’installation et la zone d’état du chauffage.
- Fiabilise le glisser-déposer des pièces à la souris comme sur écran tactile.

## 3.2.55 — 27 novembre 2026

- Replie l’explication de l’entrée `External temperature` derrière le bouton d’aide « ? ».

## 3.2.54 — 27 novembre 2026

- Masque l’entrée `External temperature` tant que la pièce utilise le capteur interne de la vanne.
- Affiche immédiatement cette entrée lorsqu’un capteur de température externe est choisi et la vide lors du retour au capteur interne.

## 3.2.53 — 27 novembre 2026

- Ajoute, dans chaque pièce, un capteur de température externe et l’entrée `number.*external_temperature_input` de la vanne.
- Transmet automatiquement la mesure en °C à la vanne Sonoff, l’utilise pour l’affichage et l’apprentissage, et signale une source indisponible.
- Conserve la configuration existante : les pièces sans capteur externe continuent d’utiliser la mesure interne de leur vanne.

## 3.2.13 — 7 novembre 2026

- Met à jour immédiatement l’accueil après l’enregistrement des réglages, notamment du capteur extérieur, sans recharger la page.
- Agrandit le texte des quatre boutons de navigation de la carte.

## 3.2.12 — 7 novembre 2026

- Crée ou actualise automatiquement l’URL de la ressource Lovelace avec la version installée après redémarrage, pour éviter le cache d’une ancienne carte.
- Préserve les autres ressources et laisse les configurations YAML ou anciennes ressources ambiguës à l’administrateur.
- Affiche la température du capteur extérieur choisi dans une tuile à côté de l’état du chauffage, uniquement quand sa mesure est disponible.

## 3.2.11 — 7 novembre 2026

- Réorganise l’accueil mobile autour d’un grand bandeau, de l’état de la chaudière et d’une liste de pièces plus lisible.
- Conserve le changement bleu/rouge du bandeau selon l’état du relais.

## 3.2.10 — 7 novembre 2026

- Permet de modifier le nom de maison dans les réglages de la carte et le conserve après redémarrage.
- Passe le bandeau d’accueil au rouge quand le relais chaudière est allumé, puis au bleu lorsqu’il s’arrête.

## 3.2.9 — 6 novembre 2026

- Ajoute une nouvelle adresse de chargeur Lovelace pour contourner sûrement le cache persistant du navigateur. La ressource se remplace une seule fois ; le chemin reste ensuite stable.


## 3.2.8 — 6 novembre 2026

- Force le rechargement des modules de carte à chaque version pour éviter qu’un navigateur conserve une ancienne carte après mise à jour.


## 3.2.7 — 6 novembre 2026

- Ajoute un nom de maison configurable dans les options de l’intégration.
- Affiche le nombre de vannes en demande et anime l’icône des pièces qui chauffent.


## 3.2.6 — 6 novembre 2026

- Renomme « Repos minimal du relais » en « Délai minimal avant relance du chauffage ».


## 3.2.5 — 6 novembre 2026

- Renomme le délai de surveillance en « depuis la dernière communication avec la vanne ».


## 3.2.4 — 6 novembre 2026

- Accepte les horaires saisis avec l’heure seule, par exemple `7`, et les normalise en `07:00`.
- Affiche des exemples de saisie dans les champs Début et Fin des plages.

## 3.2.3 — 6 novembre 2026

- Renomme le réglage du dernier contact pour préciser qu’il s’agit de la dernière communication de la vanne.
- Place les textes d’aide de la carte derrière un bouton « ? », visible au besoin.


## 3.2.2 — 6 novembre 2026

- Explications dans les réglages sur l’anticipation et le capteur extérieur, ainsi que sur les quatre temporisations chaudière (confirmation, arrêt, repos du relais et ancienneté du dernier contact).

## 3.2.1 — 6 novembre 2026

- URL Lovelace stable sans numéro de version ; les fichiers de cartes ne reçoivent plus le cache d’un mois après redémarrage HA.
- Le guide demande de remplacer une ancienne ressource versionnée une dernière fois, puis la ressource restera permanente.
- Ajout de l’icône de l’intégration dans ses fichiers de marque Home Assistant, aux formats 256 et 512 pixels.

## 3.2.0 — 6 novembre 2026

- Apprentissage glissant individuel par pièce des vitesses de chauffe et de refroidissement, conservé lorsque le chauffage est désactivé.
- Anticipation de montée de consigne et arrêt anticipé avant les transitions vers un profil plus frais, avec capteur extérieur facultatif.
- Pause d’une pièce par entité `binary_sensor`, `input_boolean` ou `switch`, active tant que l’entité est à `on`.
- Réglage dans l’interface de l’apprentissage sur 7 ou 14 jours ; actualisation des cartes embarquées et guide HACS.

## 3.1.2 — 6 novembre 2026

- Reconstruit les cartes embarquées avec le contraste corrigé et les effets de survol ; nouvelle version d’URL pour invalider le cache du navigateur.
- Accentue l’éclairage, l’ombre et le léger déplacement au survol ; focus clavier visible.

## 3.1.0 — 6 novembre 2026

- Installation depuis HACS comme dépôt personnalisé de type Intégration ; Home Assistant 2025.7 minimum déclaré.
- Cartes de chauffage et de planning embarquées dans le dossier de l’intégration.
- Chargement automatique des cartes, sans copie dans `www` ni ajout manuel de ressources de tableau de bord.
- Guide de première installation HAOS/HACS et lien direct vers le dépôt dans HACS.
- Tests de cohérence du paquet, d’enregistrement, de rechargement et de préservation des autres modules frontend.
- Tests locaux réussis ; installation réelle via HACS et essais sur chaudière restant à effectuer.

## 3.0.0 — 6 novembre 2026

- Intégration locale avec registre persistant de pièces.
- Ajout, modification et retrait de vannes depuis la carte, sans noms d’entités codés en dur.
- Une seule liste utilisée pour le tableau de bord, les températures et la coordination chaudière.
- Quatre profils par pièce et dérogations avec échéance conservée.
- Sélection des assistants Planning et du relais depuis les réglages.
- Contrôle des droits administrateur et des modifications concurrentes.
- Envois aux vannes en arrière-plan, arrêt chaudière indépendant de cette file.
- Guide de migration V2 → V3. Les anciens fichiers sont conservés mais ne doivent pas être exécutés en parallèle.
- Tests de logique, du pilote HA simulé et des formulaires dans un DOM simulé. Validation sur matériel restant à effectuer.

## 2.0.0

- Configurations YAML pour huit vannes, quatre profils par pièce et éditeur de planning.
