const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const registry = new Map();
class HTMLElement {
  attachShadow() {
    this.shadowRoot={innerHTML:'',querySelector:()=>null,querySelectorAll:()=>[]};
    return this.shadowRoot;
  }
}
vm.runInNewContext(fs.readFileSync('www/ma-maison-chauffage-card.js','utf8'),{
  HTMLElement,Date,Intl,window:{customCards:[]},customElements:{get:name=>registry.get(name),define:(name,value)=>registry.set(name,value)}
});
const card=new (registry.get('ma-maison-chauffage-card'))();
const room={id:'r1',name:'Chambre',entity:'climate.chambre',mode:'planning',external_temperature_sensor:'sensor.chambre_temperature',external_temperature_input:'number.chambre_external_temperature_input',temperatures:{confort:21,eco:17,nuit:17,absent:14}};
const settings={house_name:'Maison',relay:'switch.boiler',schedules:[],active_schedule:'',enabled:true,absent:false,anticipation_window_days:14,outdoor_sensor:'sensor.dehors',confirm_seconds:30,stop_seconds:30,minimum_off:60,freshness_minutes:120,temperature_sets:{children:{name:'Pas d’enfants',temperatures:{r1:17.5}}}};
const entity={entity_id:'sensor.registry',attributes:{integration:'ma_maison_chauffage',configuration:{revision:1,rooms:[room],settings},status:{rooms:[{id:'r1',current_temperature:20,temperature:21,target:21,hvac_action:'idle',mqtt_auto_detected:true,temperature_source:'remote_temperature',temperature_source_target:'remote_temperature'}],relay:'off'}}};
card.setConfig({});
card.hass={states:{'sensor.registry':entity,'switch.boiler':{state:'off',attributes:{friendly_name:'Chaudière'}},'climate.chambre':{state:'heat',attributes:{}},'sensor.dehors':{state:'8',attributes:{unit_of_measurement:'°C',friendly_name:'Dehors'}},'sensor.chambre_temperature':{state:'20',attributes:{unit_of_measurement:'°C',friendly_name:'Thermomètre chambre'}},'number.chambre_external_temperature_input':{state:'20',attributes:{friendly_name:'External temperature'}}},callWS:async()=>({})};
card.view='manage';card.render();
assert.match(card.shadowRoot.innerHTML,/class="manage-row"/);
assert.match(card.shadowRoot.innerHTML,/Actuelle <strong>20 °C/);
assert.match(card.shadowRoot.innerHTML,/data-edit="r1"/);
assert.match(card.shadowRoot.innerHTML,/data-history="r1"/);
card.pendingRemove='r1';card.render();
assert.match(card.shadowRoot.innerHTML,/class="manage-row"[\s\S]*class="warning remove-warning"[\s\S]*<\/article>/);
assert.equal((card.shadowRoot.innerHTML.match(/id="confirm-remove"/g)||[]).length,1);
card.pendingRemove=null;
card.view='edit';card.selected='r1';card.render();
assert.match(card.shadowRoot.innerHTML,/Identification/);
assert.match(card.shadowRoot.innerHTML,/Capteurs facultatifs/);
assert.match(card.shadowRoot.innerHTML,/L’état de chauffe est détecté automatiquement via Zigbee2MQTT/);
assert.doesNotMatch(card.shadowRoot.innerHTML,/Options avancées/);
card.status.rooms[0].mqtt_auto_detected=false;card.render();
assert.match(card.shadowRoot.innerHTML,/Topic Zigbee2MQTT non détecté automatiquement/);
assert.match(card.shadowRoot.innerHTML,/Options avancées/);
assert.match(card.shadowRoot.innerHTML,/name="running_state_topic"/);
assert.match(card.shadowRoot.innerHTML,/Température mesurée dans la pièce/);
assert.doesNotMatch(card.shadowRoot.innerHTML,/id="external-temperature-field" hidden/);
assert.match(card.shadowRoot.innerHTML,/value="sensor.chambre_temperature" selected/);
assert.match(card.shadowRoot.innerHTML,/value="number.chambre_external_temperature_input" selected/);
assert.match(card.shadowRoot.innerHTML,/Pilotage et anticipation/);
assert.match(card.shadowRoot.innerHTML,/Source de température/);
assert.match(card.shadowRoot.innerHTML,/>Externe</);
card.view='room';card.selected='r1';card.render();
assert.doesNotMatch(card.shadowRoot.innerHTML,/Pilotage et anticipation/);
assert.match(card.shadowRoot.innerHTML,/Réglages de la pièce/);
assert.match(card.shadowRoot.innerHTML,/class="room-history-button" data-history="r1"[^>]*>.*Historique des températures/);
assert.match(card.shadowRoot.innerHTML,/<\/form>\s*<button type="button" class="room-history-button"[^>]*>[\s\S]*?<\/button>\s*<button type="button" class="room-settings-link"/);
assert.doesNotMatch(card.shadowRoot.innerHTML,/Températures de la pièce/);
assert.doesNotMatch(card.shadowRoot.innerHTML,/name="temperature_(?:confort|eco|set_children)"/);
card.view='settings';card.render();
assert.match(card.shadowRoot.innerHTML,/Plannings et météo/);
assert.match(card.shadowRoot.innerHTML,/class="settings-overview-card outdoor-setting-value"/);
assert.match(card.shadowRoot.innerHTML,/Température extérieure<strong>8 °C/);
assert.ok(card.shadowRoot.innerHTML.includes(`id="card-version">${require("../custom_components/ma_maison_chauffage/manifest.json").version}<`));
assert.match(card.shadowRoot.innerHTML,/\.rooms-panel \.room-copy strong\{white-space:nowrap;overflow:hidden;text-overflow:ellipsis\}/);
assert.match(card.shadowRoot.innerHTML,/Délais de pilotage/);
assert.match(card.shadowRoot.innerHTML,/value="14" selected>14 jours/);
assert.match(card.shadowRoot.innerHTML,/value="sensor.dehors" selected/);
card.view='history';card.selected='r1';
const now=Date.now();
card.historyStart=new Date(now-86400000);card.historyEnd=new Date(now);
card.historyData=[{lu:(now-3600000)/1000,a:{current_temperature:19,temperature:21}},{lu:now/1000,a:{current_temperature:20,temperature:21}}];
card.render();
assert.match(card.shadowRoot.innerHTML,/Historique des températures/);
assert.match(card.shadowRoot.innerHTML,/id="history-back"[^>]*><ha-icon icon="mdi:arrow-left"[^>]*><\/ha-icon><span>Pièces<\/span>/);
assert.match(card.shadowRoot.innerHTML,/class="history-current" points="[^"]+"/);
assert.match(card.shadowRoot.innerHTML,/class="history-target" points="[^"]+"/);
assert.match(card.shadowRoot.innerHTML,/class="history-cursor" hidden/);
assert.match(card.shadowRoot.innerHTML,/class="history-hit"/);
assert.match(card.shadowRoot.innerHTML,/class="history-tooltip" hidden/);
assert.match(card.shadowRoot.innerHTML,/\.history-tooltip\[hidden\]\{display:none\}/);
(async()=>{
  card.historyPeriod='7d';
  card._hass.callWS=async request=>{
    assert.equal(request.type,'history/history_during_period');
    assert.deepEqual(Array.from(request.entity_ids),['climate.chambre']);
    assert.equal(request.no_attributes,false);
    return {'climate.chambre':[{lu:Date.now()/1000,a:{current_temperature:20.5,temperature:21}}]};
  };
  await card.loadRoomHistory();
  assert.equal(card.historyData.length,1);
  assert.match(card.shadowRoot.innerHTML,/7 jours/);
  // Exercise the actual navigation and back-button handlers from both entry points.
  const historyButton={dataset:{history:'r1'}}, backButton={};
  card.shadowRoot.querySelector=selector=>selector==='#history-back'&&card.view==='history'?backButton:null;
  card.shadowRoot.querySelectorAll=selector=>selector==='[data-history]'&&['room','manage'].includes(card.view)?[historyButton]:[];
  card.navigate('room','r1');
  historyButton.onclick();
  assert.equal(card.view,'history');
  assert.equal(card.selected,'r1');
  assert.match(card.shadowRoot.innerHTML,/id="history-back"[^>]*>.*<span>Chambre<\/span>/);
  assert.match(card.shadowRoot.innerHTML,/data-nav="home" aria-pressed="true"/);
  backButton.onclick();
  assert.equal(card.view,'room');
  assert.equal(card.selected,'r1');
  card.navigate('manage');
  historyButton.onclick();
  assert.equal(card.view,'history');
  assert.match(card.shadowRoot.innerHTML,/id="history-back"[^>]*>.*<span>Pièces<\/span>/);
  assert.match(card.shadowRoot.innerHTML,/data-nav="manage" aria-pressed="true"/);
  backButton.onclick();
  assert.equal(card.view,'manage');
  console.log('rooms, settings and history render OK');
})().catch(error=>{console.error(error);process.exitCode=1;});

