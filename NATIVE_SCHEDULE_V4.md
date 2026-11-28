# Planning des vannes — v4.0.1

Dans **Réglages → Planning des vannes**, activez la synchronisation. La carte convertit le planning Home Assistant choisi en sept programmes propres à chaque pièce. Elle les envoie uniquement aux vannes Zigbee2MQTT identifiées comme SONOFF TRV-ZBT, puis attend que les sept journées et le groupe actif soient relus avant de placer la vanne en mode `auto`.

La carte continue à piloter le relais de chaudière à partir de `running_state`. Quand l'anticipation adaptative est activée, elle mesure la vitesse de montée et de descente de température de chaque pièce sur les 7 ou 14 derniers jours. Elle avance les changements de consigne dans le programme propre à chaque vanne (par défaut de 30 minutes tant que les mesures ne suffisent pas). Ce calcul peut déplacer un changement sur la veille, y compris du dimanche au lundi. Les consignes temporaires, le mode Absence et la pause de fenêtre utilisent momentanément le mode `heat` ou `off`; la vanne revient ensuite en `auto`. Un changement de consigne fait directement sur la vanne reste une consigne temporaire de trois heures.

Si une vanne n'est pas compatible, si une journée dépasse douze changements, ou si la synchronisation ne se confirme pas après trois essais, la carte conserve le pilotage direct des consignes. Un écart durable entre la consigne calculée et celle affichée en mode `auto` provoque aussi le retour au pilotage direct. Le statut est visible dans **Pièces**.

Le réglage **Smart temperature control** reste indépendant du planning interne. Il se règle dans Zigbee2MQTT. La synchronisation utilise le groupe de planning interne 1 et le remplace sur les vannes concernées. Elle nécessite Zigbee2MQTT et Home Assistant pour la synchronisation et le relais chaudière.

Le planning Home Assistant est relu au plus toutes les 60 secondes et les consignes sont vérifiées toutes les 15 secondes. Un changement du planning ou de l'estimation d'anticipation déclenche l'envoi du nouveau programme. Une lecture de contrôle des sept journées et du groupe actif est demandée à chaque vanne toutes les 30 minutes. Le statut « Planning vanne » dans **Pièces** indique si la vanne est réellement en mode Auto ; la main sur son écran signifie qu'elle est encore en mode manuel.

