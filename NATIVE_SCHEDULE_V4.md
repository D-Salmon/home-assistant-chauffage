# Planning des vannes — v4.0.0

Dans **Réglages → Planning des vannes**, activez la synchronisation. La carte convertit le planning Home Assistant choisi en sept programmes propres à chaque pièce. Elle les envoie uniquement aux vannes Zigbee2MQTT identifiées comme SONOFF TRV-ZBT, puis attend que les sept journées et le groupe actif soient relus avant de placer la vanne en mode `auto`.

La carte continue à piloter le relais de chaudière à partir de `running_state`. Les consignes temporaires, le mode Absence, la pause de fenêtre et les corrections d'anticipation utilisent momentanément le mode `heat`; la vanne revient ensuite en `auto`. Un changement de consigne fait directement sur la vanne reste une consigne temporaire de trois heures.

Si une vanne n'est pas compatible, si une journée dépasse douze changements, ou si la synchronisation ne se confirme pas après trois essais, la carte conserve le pilotage direct des consignes. Un écart durable entre la consigne calculée et celle affichée en mode `auto` provoque aussi le retour au pilotage direct. Le statut est visible dans **Pièces**.

Le réglage **Smart temperature control** reste indépendant du planning interne. Il se règle dans Zigbee2MQTT. La synchronisation utilise le groupe de planning interne 1 et le remplace sur les vannes concernées. Elle nécessite Zigbee2MQTT et Home Assistant pour la synchronisation et le relais chaudière.
