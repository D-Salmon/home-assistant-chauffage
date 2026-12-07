const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const registry = new Map();
const listeners = new Map();
const browserWindow = {
  customCards: [],
  addEventListener(type, listener) { listeners.set(type, listener); },
  removeEventListener(type, listener) { if (listeners.get(type) === listener) listeners.delete(type); },
};
const rows = [];
const parent = {
  insertBefore(item, before) {
    rows.splice(rows.indexOf(item), 1);
    rows.splice(before ? rows.indexOf(before) : rows.length, 0, item);
  },
};
const nodeList = nodes => ({
  length: nodes.length,
  forEach: fn => nodes.forEach(fn),
  [Symbol.iterator]: function* () { yield* nodes; },
});
function row(id) {
  return {
    dataset: {sortId: id}, parentElement: parent,
    classList: {add() {}, remove() {}},
    get nextSibling() { return rows[rows.indexOf(this) + 1] || null; },
    getBoundingClientRect() { return {top: rows.indexOf(this) * 50, height: 50, bottom: (rows.indexOf(this) + 1) * 50}; },
  };
}
rows.push(row('r1'), row('r2'));
const handles = rows.map(item => ({
  dataset: {sortHandle: item.dataset.sortId},
  closest: () => item,
  setPointerCapture() {}, hasPointerCapture: () => false,
}));
class HTMLElement {
  attachShadow() {
    this.shadowRoot = {
      innerHTML: '', querySelector: () => null,
      querySelectorAll: selector => nodeList(selector === '[data-sort-id]' ? rows : selector === '[data-sort-handle]' ? handles : []),
    };
    return this.shadowRoot;
  }
}
vm.runInNewContext(fs.readFileSync('www/ma-maison-chauffage-card.js', 'utf8'), {
  HTMLElement, window: browserWindow, customElements: {
    get: name => registry.get(name), define: (name, value) => registry.set(name, value),
  },
});
const card = new (registry.get('ma-maison-chauffage-card'))();
card.config = {};
card.model = {
  revision: 1,
  rooms: rows.map(item => ({id: item.dataset.sortId, name: item.dataset.sortId, entity: `climate.${item.dataset.sortId}`,
    mode: 'planning', temperatures: {confort: 20, eco: 17, nuit: 17, absent: 14}})),
  settings: {enabled: true, absent: false, schedules: [], active_schedule: '', house_name: 'Maison', relay: 'switch.boiler'},
};
card.status = {rooms: [], faults: [], relay: 'off'};
card._hass = {states: {'switch.boiler': {state: 'off'}}};
let sent;
card.command = (...args) => { sent = args; };
card.render();
let renders = 0;
const render = card.render.bind(card);
card.render = () => { renders++; render(); };
const drag = handles[0];
drag.onpointerdown({pointerType: 'touch', pointerId: 1, clientY: 25, preventDefault() {}});
assert.equal(typeof listeners.get('pointermove'), 'function', 'The gesture must keep tracking outside the handle');
listeners.get('pointermove')({clientX: 20, clientY: 80, preventDefault() {}});
card.hass = {states: {
  'sensor.heating': {entity_id: 'sensor.heating', attributes: {
    integration: 'ma_maison_chauffage', configuration: card.model, status: card.status,
  }},
  'switch.boiler': {state: 'off'},
}};
assert.equal(renders, 0, 'A Home Assistant update must not replace the dragged row');
listeners.get('pointerup')();
assert.equal(card.sorting, false);
assert.equal(listeners.has('pointermove'), false);
assert.deepEqual(rows.map(item => item.dataset.sortId), ['r2', 'r1']);
assert.equal(sent[0], 'reorder_rooms');
assert.deepEqual(Array.from(sent[1].ids), ['r2', 'r1']);
console.log('room reorder pointer gesture OK');
