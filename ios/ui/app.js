'use strict';
const $ = id => document.getElementById(id);
const ticket = location.hash.slice(1) || history.state?.bridgeTicket;
if (location.hash && ticket) history.replaceState({bridgeTicket:ticket}, '', '/');

let socket, account = null, linked = false, pairing = false;
let reconnectTimer, probeTimer, checking = false, retryDelay = 1000;
let page = 'home', people = [], recentOnly = false, visibleCount = 50;
let selected = null, call = null, contactTimer, loading = false, refreshPending = false;
let awaitingEnd = false;
let preferredLanguage = 'es';
let settingsReturn = 'home';
let testId = 0, testTimer, speechTest;
const vault = window.webkit?.messageHandlers?.shengqiaoKey;
let keyEdited = false, keyStored = false, vaultBusy = false;
const languageSelectors = [$('homeLanguage'), $('callLanguage'), $('settingsLanguage')];
const callPhases = ['dialing','ringing','accepted','sendReady','live'];
const canSendMedia = current => current.phase === 'sendReady' || current.phase === 'live';
const peerAccepted = current => current.phase === 'accepted' || canSendMedia(current);
const canSendVideo = current => current.mode === 'video' && peerAccepted(current);
const digits = text => text.trim().replace(/^\+/, '').replace(/[\s()-]/g, '');
const validPhone = text => /^[1-9]\d{6,14}$/.test(text);
const textAt = (id, text) => { if ($(id).textContent !== text) $(id).textContent = text; };
const bundleVersion = /\bShengqiaoIOS\/(\d+(?:\.\d+){0,2})-([\da-z.]+)(?=\s|$)/i.exec(globalThis.navigator?.userAgent || '');
if (bundleVersion) {
  textAt('appVersion','v' + bundleVersion[1] + ' (' + bundleVersion[2] + ')');
  $('appVersion').hidden = false;
}

function showPage(next) {
  page = next;
  for (const section of ['home','settings','call']) $(section).hidden = section !== next;
  updateControls();
  window.scrollTo(0,0);
}
function selectLanguage(code) {
  if (preferredLanguage !== code) clearSpeechTest();
  preferredLanguage = code;
  for (const select of languageSelectors) select.value = code;
  updateControls();
}
function populateLanguages(languages, emptyLabel) {
  for (const select of languageSelectors) {
    select.replaceChildren();
    for (const language of languages) select.add(new Option(language.name, language.code));
    if (!languages.length) select.add(new Option(emptyLabel, ''));
  }
  if (languages.length) {
    const preferred = languages.find(language => language.code === preferredLanguage);
    const fallback = languages.find(language => language.code === 'es') || languages[0];
    selectLanguage((preferred || fallback).code);
  } else clearSpeechTest();
}
function openSettings() {
  settingsReturn = page === 'call' && selected ? 'call' : 'home';
  showPage('settings');
}
function clearSpeechTest(note='') {
  if (speechTest?.pending) send({cmd:'cancelSpeechTest',id:speechTest.id});
  clearTimeout(testTimer);
  speechTest = note ? {note} : null;
}
function renderService() {
  const key = $('key').value.trim();
  const language = Array.from($('settingsLanguage').options).find(x => x.value === preferredLanguage)?.textContent || '客户语言';
  let state = key ? '尚未手动测试' : '尚未设置';
  if (speechTest?.pending) state = '正在测试…';
  else if (speechTest?.verified) state = '上次双向测试通过 · ' + speechTest.time;
  else if (speechTest?.note) state = speechTest.note;
  textAt('serviceStatus',state);
  textAt('homeServiceStatus','火山同传 · ' + state);
  let callService = state;
  if (call && callPhases.includes(call.phase)) {
    callService = canSendMedia(call) ? '本次双向翻译已就绪' : '本次双向翻译预检通过';
  }
  textAt('callServiceStatus','火山同传 · ' + callService);
  for (const [id, label, result] of [['testOut','普通话 → ' + language,speechTest?.out],['testIn',language + ' → 普通话',speechTest?.in]]) {
    const status = result?.state === 'ok' ? '已连通' : result?.state === 'error' ? result.message || '连接失败' : speechTest?.pending ? '测试中…' : '未测试';
    textAt(id,label + '　' + status);
    $(id).classList.toggle('problem',result?.state === 'error');
  }
  $('serviceStatus').classList.toggle('problem',!!speechTest?.note);
  $('testSpeech').disabled = !key || !$('settingsLanguage').value || socket?.readyState !== 1 || !!call || !!speechTest?.pending;
  textAt('testSpeech',speechTest?.pending ? '正在测试…' : '测试连接');
  $('keyStorage').hidden = !vault;
  $('forgetKey').hidden = !keyStored;
  $('rememberKey').disabled = $('forgetKey').disabled = vaultBusy || !!call;
}
function testSpeech() {
  const key = $('key').value.trim(), language = $('settingsLanguage').value;
  if (!key || !language || call || speechTest?.pending) return;
  const id = String(++testId);
  if (!send({cmd:'testSpeech',id,key,language})) {
    clearSpeechTest();
    connectionNote('声桥本机连接中断，重连后可测试翻译。',true);
  } else {
    speechTest = {id,language,pending:true};
    testTimer = setTimeout(() => {
      if (speechTest?.id !== id || !speechTest.pending) return;
      clearSpeechTest('测试超时，请检查网络后重试。');
      updateControls();
    },30000);
  }
  updateControls();
}
function receiveSpeechTest(data) {
  if (!speechTest?.pending || data.id !== speechTest.id || data.language !== speechTest.language) return;
  speechTest.out = data.out;
  speechTest.in = data.in;
  if (!data.done) return;
  clearTimeout(testTimer);
  speechTest.pending = false;
  speechTest.verified = data.out?.state === 'ok' && data.in?.state === 'ok';
  if (speechTest.verified) {
    speechTest.time = new Date().toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'});
    if ($('rememberKey').checked) storeKey();
  } else {
    speechTest.note = data.out?.state === 'ok' || data.in?.state === 'ok' ? '仅一个方向连接成功' : '连接测试失败';
  }
}
async function loadKey() {
  if (!vault) return;
  vaultBusy = true; updateControls();
  try {
    const saved = await vault.postMessage({action:'read'});
    keyStored = typeof saved === 'string' && !!saved;
    if (keyStored && !keyEdited) {
      $('key').value = saved;
      $('rememberKey').checked = true;
      textAt('keyStorageNote','已从此 iPhone 的钥匙串读取。');
    }
  } catch { textAt('keyStorageNote','读取钥匙串失败，仍可手动填写。'); }
  finally { vaultBusy = false; updateControls(); }
}
async function storeKey() {
  if (!vault || vaultBusy || !$('rememberKey').checked || !speechTest?.verified) return;
  const key = $('key').value.trim();
  vaultBusy = true; updateControls();
  try {
    await vault.postMessage({action:'save',key});
    keyStored = true;
    textAt('keyStorageNote',key === $('key').value.trim() ? '此 iPhone 已记住已验证的 Key。' : '已保存上次通过测试的 Key，当前输入仍需测试。');
  } catch { textAt('keyStorageNote','保存失败，本次仍可使用；可重新测试后保存。'); }
  finally { vaultBusy = false; updateControls(); }
}
async function forgetKey(clearField) {
  if (!vault || vaultBusy) return;
  vaultBusy = true; updateControls();
  try {
    await vault.postMessage({action:'delete'});
    keyStored = false;
    $('rememberKey').checked = false;
    if (clearField) { keyEdited = true; $('key').value = ''; clearSpeechTest(); }
    textAt('keyStorageNote',clearField ? '已忘记此 Key。' : '仅在本次使用。');
  } catch {
    $('rememberKey').checked = keyStored;
    textAt('keyStorageNote','删除已记住的 Key 失败，请重试。');
  } finally { vaultBusy = false; updateControls(); }
}
function updateControls() {
  const online = socket?.readyState === 1;
  const hasAccount = !!account || linked;
  $('accountLink').hidden = page !== 'home';
  textAt('settingsBack',settingsReturn === 'call' && selected ? '‹ 返回通话' : '‹ 返回联系人');
  const accountStatus = linked ? 'WhatsApp 已连接' : account ? 'WhatsApp 已关联，等待连接。' : account === null ? '正在读取账号状态…' : '尚未关联 WhatsApp';
  textAt('accountStatus',accountStatus);
  textAt('homeAccountStatus',accountStatus);
  $('pairFields').hidden = linked;
  $('viewPeople').hidden = !linked || settingsReturn === 'call';
  $('linkPanel').hidden = hasAccount || account === null;
  $('pair').disabled = pairing || !!call || !online;
  $('reload').disabled = !hasAccount || !online || loading;
  $('chooseNumber').disabled = !hasAccount;
  const hasLanguage = !!$('homeLanguage').value;
  for (const select of languageSelectors) select.disabled = !hasLanguage || !!call || awaitingEnd;
  $('audio').disabled = $('video').disabled = !online || checking || !linked || !selected || !hasLanguage || !!call || awaitingEnd || !!speechTest?.pending;
  $('key').disabled = !!call;
  $('callService').disabled = !!call || awaitingEnd;
  $('callBack').disabled = !!call;
  $('dialActions').hidden = !!call;
  $('hangup').hidden = !call;
  $('stage').hidden = call?.mode !== 'video';
  renderService();
}
function send(command) {
  if (socket?.readyState !== 1) return false;
  socket.send(JSON.stringify(command));
  return true;
}
function connectionNote(message, retry=false) {
  textAt('connectionNote',message);
  $('connectionBar').hidden = !message;
  $('reconnect').hidden = !retry;
}
function recentDate(seconds) {
  if (!seconds) return '';
  return new Intl.DateTimeFormat('zh-CN',{month:'short',day:'numeric'}).format(new Date(seconds*1000));
}
function initials(person) {
  const name = (person.name || '').trim();
  return name && !/^\+?[\d\s()-]+$/.test(name) ? Array.from(name)[0] : '#';
}
function displayName(person) {
  return person.name || (person.number ? '+' + person.number : 'WhatsApp 联系人');
}
function renderContacts() {
  const query = $('search').value.trim().toLocaleLowerCase();
  const lookup = digits(query);
  const filtered = people.filter(p => {
    const matches = !query || displayName(p).toLocaleLowerCase().includes(query) ||
      (lookup && p.number?.includes(lookup));
    return matches && (!recentOnly || Number(p.lastActive)>0);
  });
  $('all').setAttribute('aria-pressed', String(!recentOnly));
  $('recent').setAttribute('aria-pressed', String(recentOnly));
  const list = $('list');
  list.replaceChildren();
  for (const [index, person] of filtered.slice(0,visibleCount).entries()) {
    const item = document.createElement('button');
    item.className = 'person';
    const avatar = document.createElement('span');
    avatar.className = 'avatar ' + ['','b','c'][index%3];
    avatar.setAttribute('aria-hidden','true');
    avatar.textContent = initials(person);
    const copy = document.createElement('span');
    copy.className = 'copy';
    const name = document.createElement('strong');
    name.textContent = displayName(person);
    copy.append(name);
    if (person.number && name.textContent !== '+' + person.number) {
      const number = document.createElement('small');
      number.textContent = '+' + person.number;
      copy.append(number);
    }
    item.append(avatar,copy);
    if (recentOnly) {
      const date = document.createElement('small');
      date.textContent = recentDate(person.lastActive);
      item.append(date);
    }
    const arrow = document.createElement('span');
    arrow.className = 'arrow';
    arrow.setAttribute('aria-hidden','true');
    arrow.textContent = '›';
    item.append(arrow);
    item.onclick = () => choose(person);
    list.append(item);
  }
  if (filtered.length > visibleCount) {
    const more = document.createElement('button');
    more.textContent = '显示更多';
    more.onclick = () => { visibleCount += 50; renderContacts(); };
    list.append(more);
  }
  let empty = '';
  if (linked && !filtered.length && !loading) {
    if (query) empty = '没有匹配的联系人。';
    else if (recentOnly) empty = '暂无已同步的最近会话，可在“全部”中选择联系人。';
    else empty = '暂未同步到联系人。稍后刷新，或用号码拨打。';
  }
  textAt('empty',empty);
  $('empty').hidden = !empty;
}
function requestContacts() {
  if ((!account && !linked) || call) return;
  if (loading) { refreshPending = true; return; }
  if (!send({cmd:'contacts'})) return;
  loading = true;
  textAt('contactNote','正在读取已同步的联系人…');
  updateControls();
  renderContacts();
}
function finishContactRead(note) {
  loading = false;
  textAt('contactNote',note);
  renderContacts();
  if (refreshPending) {
    refreshPending = false;
    refreshLater();
  }
}
function choose(person) {
  if ((!account && !linked) || call) return;
  selected = person;
  textAt('callName',displayName(person));
  textAt('callNumber',person.number && selected.name !== '+'+person.number ? '+'+person.number : '');
  textAt('callAvatar',initials(person));
  textAt('status','');
  $('videoStatus').hidden = true;
  textAt('callTitle','选择通话方式');
  $('captions').hidden = true;
  showPage('call');
}
function setPairStatus(message, failed=false) {
  textAt('pairStatus',message);
  $('pairStatus').classList.toggle('problem',failed);
}
function refreshLater() {
  if (contactTimer) return;
  contactTimer=setTimeout(() => { contactTimer=null; requestContacts(); },350);
}
function receiveEvent(data) {
  const {kind,text} = data;
  switch(kind) {
    case 'pong':
      clearTimeout(probeTimer); checking=false; break;
    case 'languages':
      populateLanguages(data.languages || [], '暂无可用语言');
      break;
    case 'speechTest':
      receiveSpeechTest(data);
      break;
    case 'account': {
      const next = text || '';
      const firstAccount = account === null;
      if (next !== account) {
        linked = false;
        people = []; selected = null; loading = refreshPending = false;
        clearTimeout(contactTimer); contactTimer = null;
        textAt('contactNote',''); $('search').value = ''; recentOnly = false; visibleCount = 50;
        if (page==='call') { hangup(''); showPage('home'); }
        account = next;
        renderContacts();
      }
      if (firstAccount && !next && page === 'home') openSettings();
      if (!linked) connectionNote(account ? '正在连接 WhatsApp，可以先选联系人和语言。' : '', !!account);
      if (account && !loading) requestContacts();
      break;
    }
    case 'code':
      textAt('code','配对码 ' + text);
      setPairStatus('请在官方 WhatsApp 中确认本次关联。');
      break;
    case 'linked':
      linked = true; pairing = false;
      connectionNote('');
      textAt('code',''); setPairStatus(text);
      if (!loading) requestContacts();
      break;
    case 'offline':
      linked = pairing = false;
      connectionNote(text || 'WhatsApp 已断开，重新连接后即可拨打。', !!account && !call);
      if (call && !call.dialSent) {
        stopMedia();
        textAt('status','WhatsApp 连接已断开，尚未发出本次呼叫。');
      }
      break;
    case 'contacts':
      if ((!account && !linked) || (data.account !== undefined && data.account !== account)) break;
      people = Array.isArray(data.contacts) ? data.contacts : [];
      finishContactRead(''); break;
    case 'contactsChanged': refreshLater(); break;
    case 'contactsError':
      finishContactRead(text || '联系人读取失败，请刷新。'); break;
    case 'dialing': case 'ringing': case 'accepted': case 'sendReady': case 'live':
      if (call?.dialSent && callPhases.indexOf(kind) >= callPhases.indexOf(call.phase)) {
        call.phase = kind;
        if (canSendMedia(call)) $('captions').hidden = false;
        if (text) textAt('status',text);
      }
      break;
    case 'keyframe':
      if(call) call.keyframe=true; break;
    case 'videoSent':
      if (call && canSendVideo(call) && !call.videoSent) {
        call.videoSent = true;
        showVideoStatus(call);
      }
      break;
    case 'in': case 'out':
      if(call) textAt(kind,text); break;
    case 'ended':
      textAt('code','');
      if (call && page==='call') textAt('status',text || '通话已结束。');
      stopMedia(); break;
    case 'error':
      textAt('code','');
      if (!linked && account) connectionNote(text || 'WhatsApp 连接失败，请重试。',true);
      if(pairing || page==='settings') { pairing=false; setPairStatus(text,true); }
      else if(page==='call'){ textAt('status',text); stopMedia(); }
      else textAt('contactNote',text);
      break;
    case 'status':
      if (page==='call' && call) textAt('status',text);
      else if(!pairing && !linked && !$('pairStatus').classList.contains('problem')) setPairStatus(text);
      break;
  }
  updateControls();
}
function resetConnectionState() {
  if (speechTest?.pending) clearSpeechTest();
  clearTimeout(reconnectTimer);
  clearTimeout(probeTimer);
  clearTimeout(contactTimer);
  contactTimer = null;
  linked = false;
  pairing = false;
  loading = false;
  refreshPending = false;
  checking = false;
  awaitingEnd = false;
}
function connect() {
  resetConnectionState();
  if (!ticket) {
    updateControls();
    connectionNote('请从 iPhone 主屏幕重新打开声桥，以恢复本机连接。');
    return;
  }
  const previous = socket;
  const conn = new WebSocket('ws://' + location.host + '/bridge?ticket=' + encodeURIComponent(ticket));
  socket = conn;
  previous?.close();
  conn.binaryType='arraybuffer';
  updateControls();
  connectionNote('正在连接声桥…',true);
  // A socket can appear open after suspension without delivering its account state.
  reconnectTimer=setTimeout(() => { if (socket === conn) connect(); },8000);
  conn.onopen=() => {
    if (socket !== conn) return;
    send({cmd:'ping'});
    updateControls();
  };
  conn.onclose=() => {
    if (socket !== conn) return;
    socket = null;
    if(call && !awaitingEnd) {
      const lastStage = {
        accepted:'对方已接听，正在建立通话连接。',
        sendReady:'对方已接听，翻译已就绪，尚未收到对方语音。',
        live:'通话线路已连通，双向翻译已就绪。'
      }[call.phase];
      textAt('status',(lastStage || '') + '声桥本机连接中断，通话已结束。');
    }
    if(pairing) setPairStatus('连接已断开，请重新关联。',true);
    stopMedia();
    resetConnectionState();
    textAt('code',''); textAt('contactNote','');
    connectionNote('声桥连接中断，正在重连。',true);
    renderContacts(); updateControls();
    reconnectTimer=setTimeout(connect,retryDelay);
    retryDelay=Math.min(retryDelay*2,8000);
  };
  conn.onmessage=event=>{
    if (socket !== conn) return;
    if (typeof event.data==='string') {
      const data=JSON.parse(event.data);
      if (data.kind==='account' || data.kind==='linked') {
        clearTimeout(reconnectTimer);
        retryDelay=1000;
      }
      receiveEvent(data);
      return;
    }
    if (!call || !peerAccepted(call)) return;
    const bytes = new Uint8Array(event.data);
    if (bytes[0]===1) play(call,bytes.slice(1));
    if (bytes[0]===2 && call.mode==='video') showFrame(call,bytes.subarray(1));
  };
}
function checkConnection() {
  if (document.hidden || call || pairing) return;
  if (!socket || socket.readyState > 1) { connect(); return; }
  if (socket.readyState !== 1) return;
  clearTimeout(probeTimer);
  checking=true; updateControls();
  probeTimer=setTimeout(() => {
    if (!document.hidden && !call && !pairing) connect();
  },8000);
  send({cmd:'ping'});
}
function packet(current,type,bytes) {
  const ready = type === 2 ? canSendVideo(current) : canSendMedia(current);
  if(call!==current || !ready || socket?.readyState!==1 || socket.bufferedAmount>500000) return false;
  const buf = new Uint8Array(bytes.byteLength+1);
  buf[0]=type; buf.set(bytes,1); socket.send(buf);
  return true;
}
function stopMedia() {
  const current=call;
  if (!current) return;
  call=null;
  clearInterval(current.timer);
  if(current.capture){ current.capture.onaudioprocess=null; current.capture.disconnect(); }
  current.mic?.disconnect(); current.muted?.disconnect();
  current.stream?.getTracks().forEach(track=>track.stop());
  if(current.mode==='video'){
    $('local').srcObject=null;
    for(const codec of [current.encoder,current.decoder]) if(codec && codec.state!=='closed') codec.close();
    $('remote').getContext('2d').clearRect(0,0,$('remote').width,$('remote').height);
  }
  if(current.ctx) current.ctx.close().catch(()=>{});
  updateControls();
}
function hangup(message) {
  if(!call) return;
  if (call.dialSent) { awaitingEnd=true; send({cmd:'end'}); }
  stopMedia(); textAt('status',message);
}
function play(current,bytes) {
  if(!current.ctx || bytes.length<2) return;
  const samples=new Int16Array(bytes.buffer,bytes.byteOffset,bytes.length>>1);
  const buffer=current.ctx.createBuffer(1,samples.length,16000);
  const output=buffer.getChannelData(0);
  for(let i=0;i<output.length;i++) output[i]=samples[i]/32768;
  const node=current.ctx.createBufferSource();
  node.buffer=buffer; node.connect(current.ctx.destination);
  current.nextPlay=Math.max(current.nextPlay,current.ctx.currentTime+.015);
  node.start(current.nextPlay); current.nextPlay+=buffer.duration;
}
function showVideoStatus(current) {
  const outgoing = current.videoSent ? '本机画面已提交通话模块' : '本机画面尚未提交';
  const incoming = current.videoDrawn ? '已显示对方画面' : current.videoReceived ? '已收到对方视频，尚未显示' : '尚未收到对方画面';
  textAt('videoStatus',outgoing + ' · ' + incoming);
}
function showFrame(current,data) {
  if (!current.videoReceived && data.length) {
    current.videoReceived = true;
    showVideoStatus(current);
  }
  let key=false;
  for(let i=2;i<data.length-1;i++){
    if(data[i]===1 && data[i-1]===0 && data[i-2]===0 && (data[i+1]&31)===5){key=true;break;}
  }
  if(!current.decoder || current.decoder.state==='closed'){
    if(!key) return;
    current.decoder=new VideoDecoder({
      output:frame=>{
        try {
          if(call!==current) return;
          const canvas=$('remote');
          canvas.width=frame.displayWidth; canvas.height=frame.displayHeight;
          canvas.getContext('2d').drawImage(frame,0,0);
          if (!current.videoDrawn) {
            current.videoDrawn = true;
            showVideoStatus(current);
          }
        } finally {frame.close();}
      },
      error:()=>{current.decoder=null;}
    });
    current.decoder.configure({codec:'avc1.42E01F',optimizeForLatency:true});
  }
  try { current.decoder.decode(new EncodedVideoChunk({type:key?'key':'delta',timestamp:Math.round(performance.now()*1000),data})); }
  catch { if(current.decoder && current.decoder.state!=='closed') current.decoder.close(); current.decoder=null; }
}
async function startVideo(current) {
  const local=$('local'); local.srcObject=current.stream; await local.play();
  if(call!==current) return;
  const canvas=document.createElement('canvas');
  const landscape=local.videoWidth>=local.videoHeight;
  canvas.width=landscape?640:480; canvas.height=landscape?480:640;
  const config={codec:'avc1.42E01F',width:canvas.width,height:canvas.height,framerate:15,bitrate:600000,avc:{format:'annexb'},latencyMode:'realtime'};
  if(!(await VideoEncoder.isConfigSupported(config)).supported) throw Error('此设备不支持所需的 H.264 编码');
  if(call!==current) return;
  // If the local socket drops an access unit, resume at a fresh keyframe
  // rather than feeding dependent pictures to a decoder missing their reference.
  let needsKeyChunk = true;
  current.encoder=new VideoEncoder({
    output:chunk=>{
      if (call !== current) return;
      if (needsKeyChunk && chunk.type !== 'key') {
        current.keyframe = true;
        return;
      }
      const bytes=new Uint8Array(chunk.byteLength);
      chunk.copyTo(bytes);
      needsKeyChunk = !packet(current,2,bytes);
      if (needsKeyChunk) current.keyframe = true;
    },
    error:()=>{if(call===current) hangup('视频编码中断，请重新拨打。');}
  });
  current.encoder.configure(config);
  const graphics=canvas.getContext('2d');
  let frames=0;
  current.timer=setInterval(()=>{
    if(!canSendVideo(current) || current.encoder.encodeQueueSize>1) return;
    graphics.drawImage(local,0,0,canvas.width,canvas.height);
    const frame=new VideoFrame(canvas,{timestamp:Math.round(performance.now()*1000)});
    try {
      current.encoder.encode(frame,{keyFrame:current.keyframe || frames%15===0});
      current.keyframe=false; frames++;
    } finally {frame.close();}
  },1000/15);
}
async function prepare(current) {
  const video=current.mode==='video';
  if(!navigator.mediaDevices?.getUserMedia) throw Error('此设备无法使用麦克风');
  if(video && (!window.VideoEncoder || !window.VideoDecoder || !window.VideoFrame)) throw Error('此设备缺少视频编解码支持，可尝试语音通话');
  current.ctx=new AudioContext();
  await current.ctx.resume();
  if(call!==current) return;
  const stream=await navigator.mediaDevices.getUserMedia({
    audio:{channelCount:1,echoCancellation:true},
    video:video ? {facingMode:{ideal:'environment'},width:{ideal:640},height:{ideal:480},frameRate:{ideal:15}} : false
  });
  if(call!==current){stream.getTracks().forEach(t=>t.stop());return;}
  current.stream=stream;
  if(video) await startVideo(current);
  if(call!==current) return;
  const {ctx}=current;
  current.mic=ctx.createMediaStreamSource(stream);
  current.capture=ctx.createScriptProcessor(2048,1,1);
  current.muted=ctx.createGain(); current.muted.gain.value=0;
  let phase=0,sum=0,count=0;
  current.capture.onaudioprocess=event=>{
    if(!canSendMedia(current)) return;
    const out=[];
    for(const value of event.inputBuffer.getChannelData(0)){
      sum+=value; count++; phase+=16000;
      if(phase>=ctx.sampleRate){
        out.push(Math.round(Math.max(-1,Math.min(.99996,sum/count))*32768));
        phase-=ctx.sampleRate; sum=count=0;
      }
    }
    packet(current,1,new Uint8Array(Int16Array.from(out).buffer));
  };
  current.mic.connect(current.capture); current.capture.connect(current.muted); current.muted.connect(ctx.destination);
}
async function dial(mode) {
  if (!selected || !linked || checking || socket?.readyState !== 1 || call || awaitingEnd || speechTest?.pending) return;
  const language = $('callLanguage').selectedOptions[0];
  if (!language?.value) return;
  const key=$('key').value.trim();
  if(!key) {
    openSettings(); $('key').focus(); return;
  }
  const current={mode,language:language.value,keyframe:true,nextPlay:0,dialSent:false,phase:'preparing'};
  call=current;
  $('videoStatus').hidden = mode !== 'video';
  if (mode === 'video') showVideoStatus(current);
  textAt('callTitle',mode==='audio'?'语音通话':'视频通话');
  textAt('status',mode==='audio'?'正在开启麦克风…':'正在开启麦克风和摄像头…');
  textAt('out','等待发言'); textAt('in','等待对方发言');
  textAt('outLanguage','客户听到的' + language.textContent);
  $('captions').hidden=true; updateControls();
  try {
    await prepare(current);
    if(call!==current) return;
    const destination=selected.id ? {target:selected.id} : {number:selected.number};
    current.dialSent=send({cmd:'dial',...destination,key,mode,language:current.language});
    if(!current.dialSent) throw Error('连接已断开，请重新连接');
    textAt('status','正在准备 WhatsApp 呼叫…');
  } catch(error) {
    if(call!==current) return;
    textAt('status','无法开始通话：'+error.message); stopMedia();
  }
}
function changeFilter(recent) {
  recentOnly=recent; visibleCount=50; renderContacts();
}
for (const select of languageSelectors) select.onchange = () => selectLanguage(select.value);
$('openPair').onclick=$('accountLink').onclick=$('callService').onclick=openSettings;
$('settingsBack').onclick=()=>showPage(settingsReturn === 'call' && selected ? 'call' : 'home');
$('viewPeople').onclick=$('callBack').onclick=()=>showPage('home');
$('testSpeech').onclick=testSpeech;
$('key').oninput=()=>{
  keyEdited=true;
  clearSpeechTest();
  textAt('keyStorageNote',$('rememberKey').checked ? '通过测试后将记住当前 Key。' : '');
  updateControls();
};
$('rememberKey').onchange=()=>{
  if ($('rememberKey').checked) {
    if (speechTest?.verified) storeKey();
    else textAt('keyStorageNote','通过测试后将记住当前 Key。');
  } else if (keyStored) forgetKey(false);
  else textAt('keyStorageNote','仅在本次使用。');
};
$('forgetKey').onclick=()=>forgetKey(true);
$('recent').onclick=()=>changeFilter(true);
$('all').onclick=()=>changeFilter(false);
$('search').oninput=()=>{visibleCount=50;renderContacts();};
$('reload').onclick=requestContacts;
$('reconnect').onclick=()=>{
  if (socket?.readyState===1 && account && !linked) {
    send({cmd:'pair',number:''});
    connectionNote('正在重新连接已关联的 WhatsApp 账号。',true);
    checkConnection();
  } else connect();
};
$('chooseNumber').onclick=()=>{
  const number=digits($('peer').value);
  if(!validPhone(number)){textAt('manualError','请填写含国家区号的完整号码。'); return;}
  textAt('manualError',''); choose({name:'+'+number,number});
};
$('pair').onclick=()=>{
  textAt('code','');
  const number=digits($('own').value);
  if(number && !validPhone(number)){ setPairStatus('请输入含国家区号的号码。',true); return; }
  pairing=send({cmd:'pair',number});
  setPairStatus(pairing?'正在连接 WhatsApp…':'连接暂未就绪，请稍后重试。');
  updateControls();
};
$('audio').onclick=()=>dial('audio');
$('video').onclick=()=>dial('video');
$('end').onclick=()=>hangup('已挂断');
window.addEventListener('pagehide',()=>hangup('已挂断'));
window.addEventListener('pageshow',event=>{ if(event.persisted) checkConnection(); });
document.addEventListener('visibilitychange',checkConnection);
showPage('home');
connect();
loadKey();
