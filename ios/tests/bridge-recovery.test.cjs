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
  get selectedOptions() { return this.children.filter(option => option.value === this.value); }
  setAttribute() {}
  getContext() { return {drawImage() {}, clearRect() {}}; }
}

function openPage(hash, previousState = null, runtime = {}) {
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
    send(value) { commands.push(typeof value === 'string' ? JSON.parse(value) : value); }
    close() { this.readyState = 3; this.onclose?.({}); }
  }
  const window = { scrollTo() {}, addEventListener() {}, ...runtime.window };
  const document = { getElementById: get, createElement: () => new Element(), addEventListener() {}, visibilityState: 'visible' };
  vm.runInNewContext(script, {
    window, document, location, history, Option, WebSocket, URL,
    clearTimeout() {}, setTimeout() { return 1; }, clearInterval() {}, ...runtime, window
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

test('video sends a keyframe on pickup while translation connects and reports actual send and render separately', async () => {
  let tick, output, decode, render, capture;
  const encodes = [];
  class VideoEncoder {
    static async isConfigSupported() { return {supported:true}; }
    constructor(options) { output=options.output; }
    encodeQueueSize = 0;
    configure() {}
    encode(frame, options) { encodes.push(options.keyFrame); }
    close() {}
  }
  class VideoDecoder {
    constructor(options) { render=options.output; }
    configure() {}
    decode(chunk) { decode=chunk; }
    close() {}
  }
  class VideoFrame { close() {} }
  class EncodedVideoChunk { constructor(init) { Object.assign(this,init); } }
  const node = () => ({connect() {},disconnect() {}});
  class AudioContext {
    sampleRate = 48000;
    async resume() {}
    async close() {}
    createMediaStreamSource() { return node(); }
    createScriptProcessor() { return capture=node(); }
    createGain() { return {...node(),gain:{}}; }
  }
  const codecs = {VideoEncoder,VideoDecoder,VideoFrame,EncodedVideoChunk};
  const navigator = {mediaDevices:{getUserMedia:async () => ({getTracks:()=>[]})}};
  const page = openPage('#'+ticket,null,{
    ...codecs,window:codecs,AudioContext,navigator,performance,
    setInterval(fn) { tick=fn; return 1; }
  });
  page.get('local').play = async () => {};
  openCustomer(page);
  await page.get('video').onclick();
  assert.equal(page.commands.at(-1).cmd,'dial');
  for (const phase of ['dialing','ringing']) { page.emit(phase); tick(); }
  assert.deepEqual(encodes,[]);
  page.socket.onmessage({data:Uint8Array.of(2,0,0,0,1,0x65).buffer});
  page.socket.onmessage({data:Uint8Array.of(1,0,0).buffer});
  assert.equal(decode,undefined);
  assert.match(page.get('videoStatus').textContent,/尚未收到/);
  page.emit('accepted'); tick();
  assert.deepEqual(encodes,[true]);
  const chunk = type => ({type,byteLength:5,copyTo(bytes) { bytes.set([0,0,0,1,type==='key'?0x65:0x41]); }});
  const videos = () => page.commands.filter(value => value[0] === 2);
  output(chunk('key'));
  assert.equal(videos().length,1);
  assert.match(page.get('videoStatus').textContent,/尚未提交.*尚未收到/);
  capture.onaudioprocess({inputBuffer:{getChannelData:()=>Float32Array.of(0,0,0)}});
  assert.ok(!page.commands.some(value => value[0] === 1));
  page.emit('videoSent');
  assert.match(page.get('videoStatus').textContent,/已提交.*尚未收到/);
  page.socket.bufferedAmount=600000;
  output(chunk('delta'));
  page.socket.bufferedAmount=0;
  output(chunk('delta'));
  assert.equal(videos().length,1);
  tick(); assert.equal(encodes.at(-1),true);
  output(chunk('key')); assert.equal(videos().length,2);
  page.socket.onmessage({data:Uint8Array.of(2,0,0,0,1,0x65).buffer});
  assert.equal(decode.type,'key');
  assert.match(page.get('videoStatus').textContent,/已收到对方视频，尚未显示/);
  render({displayWidth:640,displayHeight:480,close() {}});
  assert.match(page.get('videoStatus').textContent,/已提交.*已显示对方画面/);
  page.emit('ended',{text:'通话已结束'});
  assert.equal(page.get('videoStatus').hidden,false);
  assert.match(page.get('videoStatus').textContent,/已显示对方画面/);
  await page.get('audio').onclick();
  assert.equal(page.get('videoStatus').hidden,true);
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

test('the header reads the installed native bundle version and build', () => {
  const agent = {userAgent:'Mozilla/5.0 AppleWebKit/605.1.15 ShengqiaoIOS/9.8.7-123'};
  const page = openPage('#' + ticket, null, {navigator:agent});
  assert.equal(page.get('appVersion').textContent, 'v9.8.7 (123)');
  assert.equal(page.get('appVersion').hidden, false);
  assert.equal(openPage('#' + ticket).get('appVersion').textContent, '');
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

test('a local socket interruption is independent of a completed or pending model check', () => {
  for (const completed of [true,false]) {
    const page = openPage('#' + ticket);
    openCustomer(page);
    page.get('testSpeech').onclick();
    const probe = page.commands.at(-1);
    if (completed) page.emit('speechTest', {id:probe.id,language:'ar',done:true,out:{state:'ok'},in:{state:'ok'}});
    page.socket.close();
    assert.match(page.get('connectionNote').textContent, /声桥连接中断/);
    assert.match(page.get('serviceStatus').textContent, completed ? /上次双向测试通过/ : /尚未手动测试/);
    assert.doesNotMatch(page.get('callServiceStatus').textContent, /中断|失败/);
  }
});

test('submitting a call keeps microphone frames local until the peer has accepted and translation is ready', async () => {
  let capture, stopped = false;
  const node = () => ({ connect() {}, disconnect() {} });
  class AudioContext {
    sampleRate = 48000;
    async resume() {}
    async close() {}
    createMediaStreamSource() { return node(); }
    createScriptProcessor() { capture = node(); return capture; }
    createGain() { return { ...node(), gain: {} }; }
  }
  const track = { stop() { stopped = true; } };
  const navigator = {mediaDevices: {getUserMedia: async () => ({getTracks: () => [track]})}};
  const page = openPage('#' + ticket, null, {AudioContext, navigator});
  openCustomer(page);
  await page.get('audio').onclick();
  assert.equal(page.commands.at(-1).cmd, 'dial');
  const sample = {inputBuffer: {getChannelData: () => Float32Array.of(0, 0, 0)}};
  for (const [kind, text] of [
    ['dialing','等待对方设备回执'],
    ['ringing','已收到设备回执'],
    ['accepted','对方已接听，正在连接翻译']
  ]) {
    page.emit(kind, {text});
    assert.equal(page.get('status').textContent, text);
    assert.equal(page.get('callServiceStatus').textContent, '火山同传 · 本次双向翻译预检通过');
    capture.onaudioprocess(sample);
    assert.equal(page.commands.at(-1).cmd, 'dial');
    assert.equal(page.get('captions').hidden, true);
  }
  page.emit('sendReady', {text:'对方已接听，翻译已就绪，可以先说话'});
  assert.equal(page.get('callServiceStatus').textContent, '火山同传 · 本次双向翻译已就绪');
  assert.equal(page.get('captions').hidden, false);
  capture.onaudioprocess(sample);
  assert.equal(page.commands.at(-1)[0], 1);
  page.emit('live', {text:'已收到对方音频，双向翻译已就绪'});
  page.emit('dialing', {text:'等待回执'});
  assert.equal(page.get('status').textContent, '已收到对方音频，双向翻译已就绪');
  assert.equal(page.get('captions').hidden, false);
  capture.onaudioprocess(sample);
  assert.equal(page.commands.at(-1)[0], 1);
  page.emit('ended', {text:'对方已挂断'});
  page.emit('ended', {text:'通话已结束'});
  assert.equal(page.get('status').textContent, '对方已挂断');
  assert.equal(stopped, true);
  assert.equal(capture.onaudioprocess, null);

  stopped = false;
  await page.get('audio').onclick();
  page.emit('dialing', {text:'等待对方设备回执'});
  page.emit('ended', {text:'未收到对方设备回执，呼叫已结束'});
  assert.equal(page.get('status').textContent, '未收到对方设备回执，呼叫已结束');
  assert.equal(page.get('captions').hidden, true);
  assert.equal(page.get('audio').disabled, false);
  assert.equal(stopped, true);

  await page.get('audio').onclick();
  page.emit('accepted', {text:'对方已接听，正在连接'});
  page.emit('offline', {text:'WhatsApp 连接中断'});
  assert.equal(page.commands.some(c => c.cmd === 'end'), false);
  assert.equal(page.get('hangup').hidden, false);
  page.emit('ended', {text:'已接听，语音线路建立失败。'});
  assert.equal(page.get('status').textContent, '已接听，语音线路建立失败。');

  page.emit('linked', {text:'WhatsApp 已连接'});
  await page.get('audio').onclick();
  page.emit('sendReady', {text:'翻译已就绪'});
  page.socket.close();
  assert.equal(page.get('status').textContent, '对方已接听，翻译已就绪，尚未收到对方语音。声桥本机连接中断，通话已结束。');
});
