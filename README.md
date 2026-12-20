# Ma maison — Chauffage Home Assistant

**Version 4.5.1 · PID direct par pièce**

## Essayer la régulation proportionnelle

Dans **Pièces → Modifier → Régulation du radiateur**, choisissez **PID direct · Adaptatif** et enregistrez. Les autres pièces conservent leur réglage. Commencez par une seule pièce, de préférence avec une sonde externe. Le bloc **Pilotage et anticipation** de cette même page indique le réglage lu ou le motif du retour au fonctionnement standard.

Le module nécessite une [SONOFF TRV-ZBT](https://www.zigbee2mqtt.io/devices/TRV-ZBT.html) identifiée par Zigbee2MQTT, une ouverture de chauffe comprise entre 0 et 100 % et une ouverture au repos déjà à 0 %. Laissez ce module seul commander le réglage d’ouverture. Le planning, les dérogations et le bouton OFF restent disponibles.

**PID direct** utilise la température interne ou la sonde externe de la pièce. Tant que la vanne signale une chauffe, il calcule une ouverture de 0 % au plafond choisi au point près. Si la tête reste au repos avec une ouverture de chauffe à 0 % et que la température passe sous la consigne, le PID direct recalcule ce réglage en mode Auto ou Heat. Il conserve le plafond de la pièce et laisse l’ouverture au repos à 0 %. Une pause, une fenêtre ouverte configurée comme déclencheur, le mode OFF ou un défaut empêchent cette reprise. Il peut dépasser le réglage initial. À consigne constante, le calcul se fait chaque minute. Les deux PID calculent au point près. Pour limiter les mouvements du moteur, un écart de 1 ou 2 points entre deux valeurs positives doit persister trois minutes dans le même sens. La fermeture et la reprise depuis zéro échappent à ce filtre. Les commandes restent espacées d’une minute, sauf fermeture prioritaire. À la consigne ou au-dessus, la fermeture a priorité sur la temporisation. Une pièce à 0 % ne demande plus la chaudière, même si la vanne signale encore une chauffe. La demande reprend après confirmation d’un réglage positif et du retour de la vanne en chauffe. Les autres pièces et les temporisations du relais restent indépendantes.

Le PID direct suspend le cumul de l’écart quand le relais est arrêté, inconnu ou que l’ouverture est nulle. Le relais ne confirme pas la combustion. Une montée de température réduit la demande avec une projection sur quatre minutes, limitée à 0,5 °C. Cette correction peut fermer la vanne avant la consigne et ne change aucun horaire du planning.

Chaque pièce conserve des moyennes de chauffe sur cinq minutes par plage d’ouverture (1–33, 34–66, 67–100 %), de hausse résiduelle sur dix minutes après coupure et de refroidissement sur dix minutes (extérieur sous 8 °C, dès 8 °C ou inconnu). Chaque moyenne intervient après trois observations dans sa catégorie. Les données persistent après redémarrage. La remise à zéro de l’apprentissage de la pièce efface aussi ces moyennes. Ces réglages restent à valider sur plusieurs cycles réels.

La vanne décide toujours du passage en chauffe ou au repos. Le module ne force ni la température ni l’ouverture au repos pour déclencher la chauffe. Si Home Assistant s’arrête brutalement à 0 %, vérifiez le réglage de chauffe dans Zigbee2MQTT avant de compter sur le thermostat local.

Le mode **Proportionnelle · PID expérimental** utilise l’écart à la consigne, son cumul et la vitesse d’évolution de la température. Il ajuste uniquement `heating_valve_position` pendant la chauffe, par pas de 1 %. Les deux PID utilisent le **plafond d’ouverture en chauffe** de la pièce (1 à 100 %, par défaut 100 % pour les pièces nouvelles et existantes). Le réglage lu sur la vanne sert uniquement à restaurer la valeur initiale en quittant le PID. La vanne garde son thermostat et ferme au repos. Le pourcentage indique un réglage, sans mesure du débit ni de la position réelle du moteur.

Pour revenir en arrière, choisissez **Standard**. Le module demande le rétablissement de l’ouverture de chauffe initiale. Vérifiez cette valeur dans Zigbee2MQTT, notamment après une coupure de communication ou avant de retirer la vanne. En cas d’arrêt brutal de Home Assistant, la dernière ouverture de chauffe envoyée peut subsister.

Cette implémentation indépendante s’inspire du [PID de Better Thermostat](https://github.com/KartoffelToby/better_thermostat/blob/2.0.1/docs/Configuration/algorithms.md). Elle n’utilise ni auto-réglage ni pilotage forcé de l’ouverture au repos.

Une intégration locale conserve une seule liste de pièces pour l’affichage, les consignes et la coordination chaudière. Le nombre de vannes n’est plus fixé à huit. Interface mobile inspirée de Home + Control pour des TRV Zigbee2MQTT et un relais chaudière à contact sec.

## Fonctionnalités

- Quatre températures indépendantes par pièce : **Confort, Éco, Nuit et Absent**.
- **Réglages → Capteur extérieur** : si un capteur °C est choisi et disponible, sa température apparaît à côté de l’état du chauffage sur l’accueil.
- **Réglages → Nom de la maison** : le bandeau d’accueil reprend le nom enregistré. Il devient rouge quand le relais chaudière est allumé et revient au bleu à l’arrêt.
- **Pièces → Ajouter une vanne** : choisir une entité climate et le nom de la pièce. Ajout/retrait pris en compte sans redémarrage.
- **Pièces → Capteurs facultatifs** : associer un capteur de pièce en °C à l’entrée `External temperature` d’une Sonoff TRV2/TRV-ZBT. La mesure est synchronisée automatiquement et la source `remote_temperature` est activée puis contrôlée sur la vanne.
- Mode **Planning** ou profil permanent pour chaque pièce, notamment Absent pour une chambre peu occupée.
- Consigne manuelle temporaire avec durée réglable et retour au planning ; échéance conservée après redémarrage.
- Liste de plannings sélectionnée dans les réglages, avec les noms d’entités de votre choix.
- Éditeur graphique des plages : choix du jour, début, fin, profil, copie vers d’autres jours, validation avant enregistrement.
- Bouton **Absent** pour toute la maison, avec la température Absent de chaque pièce.
- Coordination chaudière : une demande valide suffit ; temporisations, contrôle périodique, exclusions des vannes indisponibles et notifications.
- Seul le démarrage de la chauffe peut être avancé. Les baisses de consigne suivent les horaires du planning dans toutes les pièces.
- Badge Auto, Manuel, Dérogation, Pause ou Erreur sur chaque pièce, avec niveau de confiance de l’apprentissage et comparaison entre l’horaire HA et l’horaire anticipé envoyé.
- Synchronisation du planning hebdomadaire des Sonoff TRV-ZBT compatibles, aperçu des sept jours et bouton de resynchronisation par vanne.
- Journal des envois et confirmations MQTT, différences par journée et aperçu des consignes calculées pour les prochaines 24 heures.
- Alertes de santé par pièce avec batterie faible lorsqu’elle est publiée par la vanne, ainsi qu’une remise à zéro indépendante de l’apprentissage.
- Courbe d’historique interactive : déplacer la souris ou le doigt pour afficher un trait vertical, l’heure, la température mesurée et la consigne.
- Pause par pièce avec un capteur d’ouverture, un interrupteur d’aide ou un switch : la pièce est suspendue tant que l’entité est active.

Un radiateur de salle de bain reste ouvert et chauffe avec le circuit. Il ne nécessite pas d’entité de commande supplémentaire.

## Installation

Sur Home Assistant **2025.7 ou ultérieur**, avec HACS installé :

1. [Ouvrir le dépôt dans HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=D-Salmon&repository=home-assistant-chauffage&category=integration), puis télécharger **Ma maison - Chauffage**. Autre chemin : HACS → Dépôts personnalisés → URL de ce dépôt → type Intégration.
2. Redémarrer HA, puis ajouter l’intégration **Ma maison - Chauffage** dans Appareils et services.
3. La ressource JavaScript est ajoutée automatiquement au redémarrage. Recharger la page et ajouter la carte. Si elle n’est pas listée, choisir **Manuel** et saisir `type: custom:ma-maison-chauffage-card`. Choisir ensuite le relais, les plannings et les vannes.

Les deux cartes sont téléchargées avec l’intégration. La ressource JavaScript est créée ou actualisée automatiquement en mode de ressources Lovelace stockées ; aucun fichier n’est à copier. Button Card et les anciens packages ne sont pas nécessaires. Les commandes nécessitent un compte administrateur HA dans cette version.

Le [guide d’installation détaillé](GUIDE-V3.md) couvre aussi l’installation de HACS sur HAOS, la création des plannings et l’installation manuelle. **Première installation : aucune migration à faire.** Les [configurations V2](GUIDE-CHAUFFAGE.md) sont conservées pour référence, mais ne doivent pas commander le relais en parallèle.

| Fichier | Fonction |
|---|---|
| [Intégration](custom_components/ma_maison_chauffage/) | Registre persistant et coordination dynamique |
| [Cartes embarquées](custom_components/ma_maison_chauffage/assets/) | Fichiers installés et chargés automatiquement avec l’intégration |
| [Carte dynamique](www/ma-maison-chauffage-card.js) | Accueil, gestion des pièces, profils et réglages |
| [Tableau de bord minimal](configuration/tableau-de-bord-dynamique.yaml) | Exemple facultatif ; ajout de carte possible depuis l’interface |
| [Éditeur de planning](configuration/chauffage-planning-card.js) | Carte personnalisée pour modifier les plages |

## État de validation et limites

Les profils, temporisations, ajouts/retraits, stockage, droits, formulaires, apprentissage progressif, journal de synchronisation, alertes, frise 24 heures, historique interactif et compilation du planning natif sont couverts par des tests locaux. La validation finale du réseau Zigbee, des vannes et de la chaudière doit être réalisée sur l’installation Home Assistant réelle.

Retirer une pièce arrête sa gestion sans changer sa dernière consigne physique. Mettre la vanne sur OFF dans HA pour arrêter ce radiateur. Les associations et températures V2 doivent être reportées via l’interface ; l’import n’est pas automatique.

Les horaires sont communs aux pièces en mode Planning ; les températures sont propres à chaque pièce. Les profils permanents restent prioritaires. Une nouvelle consigne stable pendant cinq secondes sur la vanne peut créer une dérogation de trois heures. En Auto, le programme natif doit être actif et confirmé. La provenance du changement est déduite des valeurs reçues. Une valeur identique à une consigne automatique récente peut être ignorée. Dans ce cas, utilisez la fiche de la pièce.

Pour une température externe Sonoff via Zigbee2MQTT, activez l’entité `external_temperature_input` et sélectionnez-la avec le capteur de la pièce. L’intégration transmet la mesure, sélectionne automatiquement `remote_temperature` sur la vanne et contrôle sa confirmation MQTT ; aucune automation séparée n’est nécessaire. Si le capteur externe est retiré de la pièce, la vanne revient sur `local_temperature`. Voir la [fiche Zigbee2MQTT de la TRV-ZBT](https://www.zigbee2mqtt.io/devices/TRV-ZBT.html).

HA doit fonctionner pour envoyer les ordres. Ce projet ne fournit pas d’arrêt autonome du relais en cas de panne de HA, du réseau Zigbee ou de Zigbee2MQTT. Les détails des temporisations, des défauts et des essais matériels sont dans le guide.

L’anticipation de cette intégration apprend les variations de température observées par chaque pièce. Elle privilégie les observations récentes réalisées dans des conditions thermiques proches. Elle ne reproduit pas l’apprentissage propriétaire Netatmo. Le projet n’est affilié ni à Legrand, ni à Netatmo, ni à Sonoff.

## Développement et tests

Prérequis : Python 3.11+ et une version Node.js compatible avec la dépendance de test happy-dom. Depuis la racine du dépôt :

```sh
python -m pip install -r requirements-dev.txt
npm ci --ignore-scripts
python tests/test_dynamic.py
python tests/test_frontend_bundle.py
npm test
```

Tests de compatibilité des anciens fichiers V2 :

```sh
python tests/test_chauffage.py
node tests/test_dashboard.cjs
node tests/test_planning_card.cjs
```

Les tests vérifient notamment les priorités des quatre profils, les dérogations expirées après redémarrage, les temporisations chaudière, les références d’entités et les routes du tableau de bord. L’éditeur est testé pour les chevauchements, les conflits d’édition et les plages se terminant à 24:00. Les tests du paquet vérifient les cartes embarquées, leur version et leur enregistrement sans modifier les autres modules du frontend.

Après modification d’une carte source, régénérer les copies embarquées et les inclure dans le commit :

```sh
python scripts/build_frontend.py
python tests/test_frontend_bundle.py
```

Pour régénérer les anciens fichiers **V2 uniquement** :

```sh
python scripts/build_chauffage.py
```

Cette commande réécrit les anciens fichiers avec huit entités d’exemple. Elle ne configure pas la version 3. Les dépendances npm ne servent qu’aux tests ; elles ne sont pas nécessaires sur HA.

## Sources

- [Home Assistant — Schedule](https://www.home-assistant.io/integrations/schedule/)
- [Zigbee2MQTT — TRV-ZBT](https://www.zigbee2mqtt.io/devices/TRV-ZBT.html)
- [Zigbee2MQTT — MINI-ZBD](https://www.zigbee2mqtt.io/devices/MINI-ZBD.html)
- [Button Card](https://custom-cards.github.io/button-card/)

Les fichiers ne contiennent que des noms d’entités d’exemple. Ne pas y ajouter de jetons d’accès, mots de passe ou exports privés de Home Assistant.
