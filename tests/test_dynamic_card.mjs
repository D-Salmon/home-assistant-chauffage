import assert from 'node:assert/strict';
import fs from 'node:fs';
import { Window } from 'happy-dom';

const window = new Window({url:'http://ha.test'});
const clone=x=>JSON.parse(JSON.stringify(x));
let model={revision:0,rooms:[],settings:{enabled:false,absent:false,relay:'switch.boiler',schedules:[],active_schedule:'',confirm_seconds:30,stop_seconds:30,minimum_off:180,freshness_minutes:120,native_schedule_enabled:false,anticipation_enabled:true,anticipation_window_days:14,outdoor_sensor:'',temperature_sets:{},house_name:'Ma maison'}};
let calls=[];
const liveStatus={};
function states(){
  const result={
    'sensor.registry':{entity_id:'sensor.registry',attributes:{integration:'ma_maison_chauffage',configuration:clone(model),status:{rooms:model.rooms.map(r=>({id:r.id,current_temperature:19,temperature:20,profile:r.mode,...liveStatus[r.id]})),relay:'off',faults:[]}}},
    'switch.boiler':{entity_id:'switch.boiler',attributes:{friendly_name:'Chaudière'}},
    'schedule.week':{entity_id:'schedule.week',attributes:{friendly_name:'Semaine'}},
    'sensor.outdoor':{entity_id:'sensor.outdoor',state:'8.5',attributes:{friendly_name:'Extérieur',unit_of_measurement:'°C'}},
    'binary_sensor.window':{entity_id:'binary_sensor.window',state:'on',attributes:{friendly_name:'Fenêtre Valentine',device_class:'window'}},
    'number.valve_0_external_temperature_input':{entity_id:'number.valve_0_external_temperature_input',state:'19',attributes:{friendly_name:'Vanne 0 External temperature'}}
  };
  for(let i=0;i<22;i++)result['climate.valve_'+i]={entity_id:'climate.valve_'+i,attributes:{friendly_name:'Vanne '+i,temperature:20}};
  return result;
}
const hass={
  states:states(),
  async callWS(message){assert.equal(message.type,'get_states');return Object.values(states());},
  async callService(domain,service,data){
    assert.equal(domain,'ma_maison_chauffage');assert.equal(service,'command');
    calls.push(clone(data));
    if(data.revision!==model.revision)throw Error('Les réglages ont changé ailleurs.');
    const p=data.payload;
    if(data.operation==='save_room'){
      if(p.id){const room=model.rooms.find(r=>r.id===p.id),{resume_override,...fields}=p;Object.assign(room,fields);if(resume_override)room.override=null;}
      else model.rooms.push({id:'room_'+model.revision,mode:'planning',last_seen:'',override:null,...p,
        temperatures:p.temperatures||{confort:20,eco:17,nuit:17,absent:14}});
    }else if(data.operation==='remove_room')model.rooms=model.rooms.filter(r=>r.id!==p.id);
    else if(data.operation==='settings')model.settings={...model.settings,...p};
    else if(data.operation==='override')model.rooms.find(r=>r.id===p.id).override={temperature:p.temperature,until:Date.now()/1000+p.hours*3600};
    else if(data.operation==='valve_off'){const room=model.rooms.find(r=>r.id===p.id);room.valve_off=true;room.override=null;}
    else if(data.operation==='resume'){const room=model.rooms.find(r=>r.id===p.id);room.mode=p.mode;room.override=null;delete room.valve_off;}
    model.revision++;
  }
};
window.eval(fs.readFileSync('custom_components/ma_maison_chauffage/assets/ma-maison-chauffage-card.js','utf8'));
const card=window.document.createElement('ma-maison-chauffage-card');
window.document.body.append(card);
card.setConfig({type:'custom:ma-maison-chauffage-card'});card.hass=hass;
const q=s=>{const e=card.shadowRoot.querySelector(s);assert(e,'Missing '+s);return e;};
const all=s=>[...card.shadowRoot.querySelectorAll(s)];
const settle=async()=>{for(let i=0;i<4;i++)await new Promise(r=>setImmediate(r));assert.equal(card.busy,false);};
function submit(selector){q(selector).dispatchEvent(new window.Event('submit',{bubbles:true,cancelable:true}));}
function input(selector,value){q(selector).value=value;q(selector).dispatchEvent(new window.Event('input',{bubbles:true}));}

assert.equal(all('.outdoor-tile').length,0);
model.settings.outdoor_sensor='sensor.outdoor';hass.states=states();card.hass=hass;
assert.equal(q('.outdoor-tile strong').textContent,'8,5 °C');
hass.states['sensor.outdoor'].state='unavailable';card.hass=hass;
assert.equal(all('.outdoor-tile').length,0);
model.settings.outdoor_sensor='';hass.states=states();card.hass=hass;

q('[data-nav="manage"]').click();q('#add').click();
assert.equal(all('.room-diagnostics').length,0);
assert.equal(q('#external-temperature-field').hidden,true);
input('#external-temperature-sensor','sensor.outdoor');assert.equal(q('#external-temperature-field').hidden,false);
assert.equal(q('#external-temperature-field .help').open,false);
input('#external-temperature-input','number.valve_0_external_temperature_input');
input('#external-temperature-sensor','');assert.equal(q('#external-temperature-field').hidden,true);assert.equal(q('#external-temperature-input').value,'');
assert.equal(q('.room-regulation .help summary').textContent,'?');
assert.equal(q('.room-regulation .help').open,false);
assert.match(q('.room-regulation .hint').textContent,/TRV-ZBT/);
assert.ok(q('#reg-standard').checked);assert.ok(q('#pid-limit-field').hidden);
assert.deepEqual(all('.reg-options input').map(el=>el.value),['standard','pid_direct']);
q('#reg-direct').click();
assert.equal(q('#pid-limit-field').hidden,false);
assert.equal(q('#pid-limit').value,'100');
input('#pid-limit','63');
input('#room-name','Chambre enfant');input('#room-entity','climate.valve_0');
submit('#room-form');await settle();
assert.equal(model.rooms.length,1);assert.equal(model.rooms[0].regulation,'pid_direct');assert.equal(model.rooms[0].temperatures.absent,14);assert.equal(model.rooms[0].mode,'planning');
assert.equal(card.view,'home');assert.equal(all('[data-room]').length,1);
assert.equal(q('.control-badge').textContent.trim(),'Manuel');
liveStatus[model.rooms[0].id]={override_history:[{at:1700000000,old:19,new:22,source:'valve',until:1700010800}],native_schedule:'active',anticipation_minutes:45,learning_samples:7,next_transition_at:Date.now()/1000+3600,next_transition_target:20,native_next_at:Date.now()/1000+900,native_next_target:20,native_program:{weekly_schedule_monday:'00:00/17 06:15/20'},native_differences:['mardi'],native_sync_history:[{at:Date.now()/1000-60,status:'attempt',message:'Envoi du programme, tentative 1.'},{at:Date.now()/1000,status:'success',message:'Programme confirmé.'}],timeline:[{at:Date.now()/1000,target:17,profile:'Éco',source:'native'},{at:Date.now()/1000+3600,target:20,profile:'Confort',source:'native'}],health:[{severity:'warning',message:'Batterie faible : 18 %'}],battery:18};
hass.states=states();card.hass=hass;
assert.equal(q('.control-badge').textContent.trim(),'Auto');
model.rooms[0].pause_entity='binary_sensor.window';liveStatus[model.rooms[0].id].paused=true;hass.states=states();card.hass=hass;
assert.equal(q('.control-badge').textContent.trim(),'Fenêtre ouverte');
assert.equal(q('.room-copy small').textContent,'Fenêtre ouverte');
model.rooms[0].pause_entity='';liveStatus[model.rooms[0].id].paused=false;hass.states=states();card.hass=hass;
q('[data-room]').click();assert.equal(all('#mode').length,0);
assert.equal(q('[data-nav="home"]').getAttribute('aria-pressed'),'true');
q('[data-nav="home"]').click();assert.equal(card.view,'home');
assert.equal(q('[data-nav="home"]').getAttribute('aria-pressed'),'true');
q('[data-room]').click();
assert.equal(q('.room-detail .hero-title h2').textContent,'Chambre enfant');
assert.equal(q('.room-detail .hero-status .valve-opening b').textContent,'—');
for(const [action,value] of [['heating',75],['idle',0]]){
  hass.states=states();
  Object.assign(hass.states['sensor.registry'].attributes.status.rooms[0],{hvac_action:action,configured_opening:value});
  card.hass=hass;
  assert.equal(q('.valve-opening b').textContent,value+' %');
  assert.equal(q('.room-detail .hero').classList.contains('heating'),action==='heating');
}
assert.equal(q('#valve-power').textContent.trim(),'OFF');
q('#valve-power').click();await settle();
assert.equal(calls.at(-1).operation,'valve_off');
assert.equal(calls.at(-1).payload.id,model.rooms[0].id);
assert.equal(q('#valve-power').textContent.trim(),'Reprendre le planning');
q('#valve-power').click();await settle();
assert.equal(calls.at(-1).operation,'resume');
assert.equal(q('#valve-power').textContent.trim(),'OFF');
assert.equal(q('.room-detail-temperature strong').textContent,'19 °C');
assert.equal(q('.room-detail-target strong').textContent,'20 °C');
assert.equal(q('.room-detail-override h3').textContent,'Consigne temporaire');
assert.equal(all('.room-diagnostics').length,0);
assert.equal(q('.room-detail-override button[type="submit"]').disabled,true);
assert.equal(q('#temperature-dial').getAttribute('aria-disabled'),'true');
assert.equal(q('#override-minus').disabled,true);assert.equal(q('#override-plus').disabled,true);
hass.states=states();hass.states['sensor.registry'].attributes.status.rooms[0].current_temperature=21;card.hass=hass;
assert.equal(q('.room-detail-temperature strong').textContent,'21 °C');
q('.room-settings-link').click();
assert.equal(card.view,'edit');assert.equal(q('#room-name').value,'Chambre enfant');
assert.equal(all('.edit-room-page .room-diagnostics').length,1);
assert.equal(all('#override-form').length,0);
assert.deepEqual(all('#room-form > details').map(d=>d.open),[true,false,false]);
assert.ok(q('.room-diagnostics + .settings-actions'));
q('.room-diagnostics').open=true;
assert.match(q('.room-diagnostics').textContent,/45 min/);
assert.match(q('.room-diagnostics').textContent,/Fiable · 7 mesure/);
assert.match(q('.room-diagnostics').textContent,/Aperçu des prochaines 24 heures/);
assert.match(q('.room-diagnostics').textContent,/Journal des dérogations/);
assert.match(q('.override-log').textContent,/Vanne.*19.*22/);
assert.match(q('.room-diagnostics').textContent,/Historique de synchronisation/);
assert.match(q('.room-diagnostics').textContent,/Batterie faible : 18 %/);
q('.override-log').open=true;q('.timeline-details').open=false;
liveStatus[model.rooms[0].id].anticipation_minutes=52;hass.states=states();card.hass=hass;
assert.match(q('.room-diagnostics').textContent,/52 min/);
assert.equal(q('.override-log').open,true);assert.equal(q('.timeline-details').open,false);
q('[data-reset-learning]').click();assert.match(q('[data-reset-learning]').textContent,/Confirmer/);q('[data-reset-learning]').click();await settle();assert.equal(calls.at(-1).operation,'reset_learning');
assert.equal(all('#absent').length,0);
q('#cancel').click();q('[data-room]').click();
q('#resume').click();await settle();assert.equal(calls.at(-1).operation,'resume');assert.equal(calls.at(-1).payload.mode,'planning');
q('[data-nav="manage"]').click();q('[data-edit]').click();assert.equal(all('#mode').length,0);assert.ok(q('#reg-direct').checked);
assert.equal(q('#pid-limit').value,'63');
q('#reg-direct').click();submit('#room-form');await settle();
assert.equal(model.rooms[0].regulation,'pid_direct');assert.equal(model.rooms[0].pid_max_opening,63);
q('[data-nav="manage"]').click();q('[data-edit]').click();
assert.ok(q('#reg-direct').checked);q('#reg-standard').click();submit('#room-form');await settle();assert.equal(model.rooms[0].regulation,'standard');await settle();assert.equal(model.rooms[0].temperatures.eco,17);assert.equal(card.view,'home');
model.settings.native_schedule_enabled=true;hass.states=states();card.hass=hass;q('[data-nav="manage"]').click();
assert(q('.health-panel'));
assert.match(q('.valve-diagnostics').textContent,/Horaire envoyé à la vanne/);
q('[data-resync]').click();await settle();assert.equal(calls.at(-1).operation,'resync_native');
model.settings.enabled=true;hass.states=states();card.hass=hass;
q('[data-nav="home"]').click();q('[data-room]').click();
assert.equal(q('.room-detail-override button[type="submit"]').disabled,false);
assert.equal(q('#temperature-dial').getAttribute('aria-disabled'),'false');
q('#override-plus').click();assert.equal(q('#override-temp').value,'20.5');
q('#override-minus').click();assert.equal(q('#override-temp').value,'20');
q('#temperature-dial').dispatchEvent(new window.KeyboardEvent('keydown',{key:'ArrowUp',bubbles:true}));
assert.equal(q('#override-temp').value,'20.5');
assert.equal(q('#temperature-dial').getAttribute('aria-valuenow'),'20.5');
input('#override-temp','25');assert.equal(q('#override-plus').disabled,true);
q('#override-minus').click();assert.equal(q('#override-temp').value,'24.5');
input('#override-temp','21');input('#hours','2');submit('#override-form');await settle();
assert.deepEqual(calls.at(-1).payload,{id:model.rooms[0].id,temperature:21,hours:2});
assert.equal(card.view,'home');assert.equal(q('.setpoint').textContent,'21 °C');q('[data-room]').click();
assert.match(q('.valve-feedback').textContent,/Consigne demandée : 21 °C.*climate\.valve_0 : 20 °C/);
hass.states=states();hass.states['climate.valve_0'].attributes.temperature=21;card.hass=hass;
assert.match(q('.valve-feedback').textContent,/Les valeurs correspondent dans Home Assistant/);
assert.equal(q('.room-detail .override-until').textContent.includes('Consigne active jusqu’au'),true);
assert.equal(q('#resume').textContent,'Retour au planning');
assert.equal(all('#room-form').length,0);
q('[data-nav="manage"]').click();q('[data-edit]').click();
assert.equal(q('[data-resync]').disabled,true);
assert.match(q('#resync-override-warning').textContent,/Retour au planning nécessaire/);
q('#cancel').click();q('[data-room]').click();
q('#resume').click();await settle();assert.equal(calls.at(-1).operation,'resume');assert.equal(model.rooms[0].override,null);
assert.equal(model.rooms[0].mode,'planning');
assert.equal(card.view,'home');assert.equal(all('[data-room]').length,1);
q('[data-nav="manage"]').click();q('[data-edit]').click();input('#room-name','Nom annulé');
const beforeActions=calls.length;
liveStatus[model.rooms[0].id].battery=73;hass.states=states();card.hass=hass;
assert.match(q('.battery-state').textContent,/73 %/);
q('[data-resync]').click();q('[data-reset-learning]').click();q('[data-reset-learning]').click();await settle();
assert.equal(calls.length,beforeActions);assert.equal(q('#room-name').value,'Nom annulé');
assert.match(q('#message').textContent,/Enregistrez ou annulez/);
q('#cancel').click();assert.equal(all('[data-room]').length,1);
model.rooms[0].mode='confort';model.revision++;hass.states=states();card.hass=hass;q('[data-room]').click();
assert.equal(q('.room-detail-override button[type="submit"]').disabled,false);
input('#override-temp','22');submit('#override-form');await settle();
assert.equal(model.rooms[0].mode,'confort');assert.equal(card.view,'home');q('[data-room]').click();
assert.equal(q('#resume').textContent,'Retour au planning');
q('#resume').click();await settle();
assert.equal(model.rooms[0].mode,'planning');
assert.equal(model.rooms[0].override,null);
assert.equal(card.view,'home');

// The rendered list follows the registry, not eight hard-coded rows.
for(let i=1;i<20;i++)model.rooms.push({id:'extra_'+i,name:'Room '+i,entity:'climate.valve_'+i,temperatures:{confort:20,eco:17,nuit:17,absent:14},mode:'planning',last_seen:'',override:null});
model.revision++;hass.states=states();card.hass=hass;q('[data-nav="home"]').click();assert.equal(all('[data-room]').length,20);
q('[data-nav="manage"]').click();q('[data-edit]').click();
assert(!all('#room-entity option').some(o=>o.value==='climate.valve_1'));
input('#room-name','<img src=x onerror=alert(1)>');submit('#room-form');await settle();
assert.equal(card.view,'home');
assert.equal(all('img').length,0);assert(card.shadowRoot.textContent.includes('<img src=x onerror=alert(1)>'));

// An external state refresh must not discard an unsaved form or its revision.
q('[data-nav="manage"]').click();q('[data-edit]').click();input('#room-name','My unsaved name');const revision=card.formRevision;
model.revision++;hass.states=states();card.hass=hass;
assert.equal(q('#room-name').value,'My unsaved name');assert.equal(card.formRevision,revision);
submit('#room-form');await settle();assert(q('#message').textContent.includes('changé ailleurs'));assert.equal(q('#room-name').value,'My unsaved name');
q('#cancel').click();
q('[data-nav="manage"]').click();q('[data-remove]').click();
assert.equal(model.rooms.length,20);q('#confirm-remove').click();await settle();assert.equal(model.rooms.length,19);
assert.equal(card.view,'home');
assert(!calls.some(c=>c.operation==='settings'&&c.payload.enabled===true));

// Bind arbitrary schedule entities via settings, without editing YAML.
model.settings.outdoor_sensor='sensor.outdoor';hass.states=states();card.hass=hass;
q('[data-nav="settings"]').click();assert.equal(q('#native-schedule-title').textContent,'Planning dans les vannes activé');
assert.equal(q('.outdoor-setting-value strong').textContent,'8,5 °C');
assert.equal(q('.outdoor-setting-value small').textContent,'Extérieur');
assert.equal(q('#card-version').textContent,JSON.parse(fs.readFileSync('custom_components/ma_maison_chauffage/manifest.json','utf8')).version);
q('#native-schedule-enabled').checked=false;q('#native-schedule-enabled').dispatchEvent(new window.Event('change',{bubbles:true}));assert.equal(q('#native-schedule-title').textContent,'Planning dans les vannes désactivé');
q('#native-schedule-enabled').checked=true;q('#native-schedule-enabled').dispatchEvent(new window.Event('change',{bubbles:true}));assert.equal(q('#native-schedule-title').textContent,'Planning dans les vannes activé');
assert.equal(all('#anticipation-cooling-enabled').length,0);q('#schedules option').selected=true;
submit('#settings-form');await settle();assert.equal(model.settings.active_schedule,'schedule.week');
assert.equal(card.view,'home');
q('#absent').click();await settle();assert.equal(model.settings.absent,true);
assert.equal(all('[data-room]').length,19);

// The history cursor follows the graph and exposes the nearest time and values.
card.view='history';card.selected=model.rooms[0].id;const historyNow=Date.now();card.historyStart=new Date(historyNow-86400000);card.historyEnd=new Date(historyNow);card.historyData=[{lu:(historyNow-3600000)/1000,a:{current_temperature:19,temperature:21}},{lu:historyNow/1000,a:{current_temperature:20,temperature:21}}];card.render();
assert(q('.history-cursor').hasAttribute('hidden'));assert.equal(window.getComputedStyle(q('.history-tooltip')).display,'none');
const historyChart=q('.history-chart'),historyHit=q('.history-hit');historyHit.getBoundingClientRect=()=>({left:0,width:320,top:0,height:170,right:320,bottom:170});historyHit.dispatchEvent(new window.PointerEvent('pointerdown',{bubbles:true,cancelable:true,clientX:20,pointerId:7,pointerType:'touch'}));historyHit.dispatchEvent(new window.PointerEvent('pointermove',{bubbles:true,cancelable:true,clientX:315,pointerId:7,pointerType:'touch'}));assert(!q('.history-cursor').hasAttribute('hidden'));assert.match(q('.history-tooltip').textContent,/Mesurée : 20 °C/);assert.match(q('.history-tooltip').textContent,/Consigne : 21 °C/);
hass.states=states();card.hass=hass;assert.equal(q('.history-chart'),historyChart);assert(!q('.history-cursor').hasAttribute('hidden'));
console.log('PASS: DOM simulé — ajout, profils, 20 pièces, échappement HTML, formulaires préservés, conflits, retrait confirmé et plannings.');
await window.happyDOM.close();
