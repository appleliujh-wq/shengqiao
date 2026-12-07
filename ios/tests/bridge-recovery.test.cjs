const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '../ui/app.js'), 'utf8');
const languages = [{ code: 'es', name: '西班牙语' }, { code: 'ar', name: '阿拉伯语' }];
const customer = { id: '101@lid', name: 'Sample Contact', number: '', lastActive: 0 };
const ticket = 'synthetic-bridge-ticket';

// Model the native page's language selects and only the DOM operations needed by
// the calling UI. No network, browser installation, account, or service key is needed.
class Element {
  constructor() {
    this.children = [];
    this.value = '';
    this.textContent = '';
    this.classList = { toggle() {}, contains() { return false; } };
  }
  replaceChildren() { this.children = []; this.value = ''; }
  append(...elements) { this.children.push(...elements); }
  add(option) {
    this.children.push(option);
    if (this.children.length === 1) this.value = option.value;
  }
  get options() { return this.children; }
  setAttribute() {}
}

function openPage(hash, previousState = null) {
  const location = new URL('http://127.0.0.1:12345/' + hash);
  const history = {
    state: previousState,
    replaceState(state, title, relativeURL) {
      this.state = state;
      location.href = new URL(relativeURL, location).href;
    }
  };
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  };
  class Option {
    constructor(text, value) { this.textContent = text; this.value = value; }
  }
  for (const id of ['homeLanguage', 'callLanguage', 'settingsLanguage']) {
    for (const { code, name } of languages) get(id).add(new Option(name, code));
  }
  let socket;
  const commands = [];
  class WebSocket {
    static OPEN = 1;
    constructor(url) {
      this.url = url;
      this.readyState = 1;
      socket = this;
    }
    send(value) { commands.push(JSON.parse(value)); }
    close() { this.readyState = 3; this.onclose?.({}); }
  }
  const window = { scrollTo() {}, addEventListener() {} };
  const document = { getElementById: get, createElement: () => new Element(), addEventListener() {}, visibilityState: 'visible' };
  vm.runInNewContext(script, {
    window, document, location, history, Option, WebSocket, URL,
    clearTimeout() {}, setTimeout() { return 1; }
  });
  socket?.onopen?.({});
  const emit = (kind, fields = {}) => socket.onmessage({ data: JSON.stringify({ kind, ...fields }) });
  return { get, socket, history, location, emit, commands };
}

function openCustomer(page) {
  page.emit('languages', { languages });
  page.emit('account', { text: '100@s.whatsapp.net' });
  page.emit('linked', { text: '测试号已连接' });
  page.emit('contacts', { contacts: [customer] });
  page.get('list').children[0].onclick();
  const language = page.get('callLanguage');
  language.value = 'ar';
  language.onchange();
  page.get('key').value = 'test-input';
}

test('returning to contacts after a bridge interruption keeps the directory and language, and prevents dialing offline', () => {
  const page = openPage('#' + ticket);
  openCustomer(page);
  page.socket.close();
  assert.equal(page.get('audio').disabled, true);
  assert.equal(page.get('video').disabled, true);
  assert.equal(page.get('callLanguage').value, 'ar');
  assert.equal(page.get('key').value, 'test-input');
  page.get('callBack').onclick();
  assert.equal(page.get('home').hidden, false);
  assert.equal(page.get('homeLanguage').value, 'ar');
  assert.equal(page.get('list').children.length, 1);
});

test('reloading the same history entry restores the bridge credential after its launch fragment is removed', () => {
  const first = openPage('#' + ticket);
  openCustomer(first);
  assert.equal(first.location.hash, '');
  const reloaded = openPage(first.location.hash, first.history.state);
  assert.equal(new URL(reloaded.socket.url).searchParams.get('ticket'), ticket);
  assert.doesNotMatch(JSON.stringify(first.history.state), /test-input|Sample Contact/);
  openCustomer(reloaded);
  assert.equal(reloaded.get('callName').textContent, customer.name);
});

test('offline contacts remain visible only for the current account', () => {
  const page = openPage('#' + ticket);
  openCustomer(page);
  page.emit('offline');
  assert.equal(page.get('audio').disabled, true);
  page.get('callBack').onclick();
  page.get('list').children[0].onclick();
  assert.equal(page.get('call').hidden, false);
  assert.equal(page.get('callName').textContent, customer.name);
  page.emit('account', { text: '' });
  assert.equal(page.get('home').hidden, false);
  assert.equal(page.get('list').children.length, 0);
  page.emit('account', { text: '200@s.whatsapp.net' });
  page.emit('contacts', { account: '100@s.whatsapp.net', contacts: [customer] });
  assert.equal(page.get('list').children.length, 0);
});

test('checking both translation directions works before pairing, and changing settings invalidates the result', () => {
  const page = openPage('#' + ticket);
  page.emit('languages', { languages });
  page.emit('account', { text: '' });
  assert.equal(page.get('settings').hidden, false);
  page.get('key').value = 'test-service-fixture';
  page.get('key').oninput();
  const selection = page.get('settingsLanguage');
  selection.value = 'ar';
  selection.onchange();
  assert.equal(page.commands.some(c => c.cmd === 'testSpeech'), false);
  page.get('testSpeech').onclick();
  const probe = page.commands.at(-1);
  assert.deepEqual([probe.cmd, probe.language, probe.key], ['testSpeech', 'ar', 'test-service-fixture']);
  const update = (id, incoming) => page.emit('speechTest', {
    id, language: 'ar', done: true, out: {state:'ok'}, in: incoming
  });
  update(probe.id, {state:'error', message:'测试服务拒绝连接'});
  assert.match(page.get('testIn').textContent, /测试服务拒绝连接/);
  assert.match(page.get('testOut').textContent, /已连通/);
  page.get('testSpeech').onclick();
  const retry = page.commands.at(-1);
  assert.notEqual(retry.id, probe.id);
  update(probe.id, {state:'ok'});
  assert.equal(page.get('testSpeech').disabled, true);
  update(retry.id, {state:'ok'});
  assert.match(page.get('serviceStatus').textContent, /通过/);
  selection.value = 'es';
  selection.onchange();
  assert.doesNotMatch(page.get('serviceStatus').textContent, /通过/);
  assert.equal(page.commands.some(c => c.cmd === 'pair' || c.cmd === 'dial'), false);
});
