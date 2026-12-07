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
const languageSelectors = [$('homeLanguage'), $('callLanguage')];
const digits = text => text.trim().replace(/^\+/, '').replace(/[\s()-]/g, '');
const validPhone = text => /^[1-9]\d{6,14}$/.test(text);
const textAt = (id, text) => { $(id).textContent = text; };

function showPage(next) {
  page = next;
  for (const section of ['home','settings','call']) $(section).hidden = section !== next;
  updateControls();
  window.scrollTo(0,0);
}
function selectLanguage(code) {
  preferredLanguage = code;
  for (const select of languageSelectors) select.value = code;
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
  }
}
function updateControls() {
  const online = socket?.readyState === 1;
  const hasAccount = !!account || linked;
  $('accountLink').hidden = page !== 'home';
  textAt('accountLink', hasAccount ? '账号设置' : '关联账号');
  $('linkPanel').hidden = hasAccount || account === null;
  $('pair').disabled = pairing || !!call || !online;
  $('reload').disabled = !hasAccount || !online || loading;
  $('chooseNumber').disabled = !hasAccount;
  const hasLanguage = !!$('homeLanguage').value;
  for (const select of languageSelectors) select.disabled = !hasLanguage || !!call || awaitingEnd;
  $('audio').disabled = $('video').disabled = !online || checking || !linked || !selected || !hasLanguage || !!call || awaitingEnd;
  $('key').disabled = !!call;
  $('callBack').disabled = !!call;
  $('dialActions').hidden = !!call;
  $('hangup').hidden = !call;
  $('stage').hidden = call?.mode !== 'video';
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
  textAt('callTitle','选择通话方式');
  $('keyPanel').open = !$('key').value.trim();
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
    case 'account': {
      const next = text || '';
      if (next !== account) {
        linked = false;
        people = []; selected = null; loading = refreshPending = false;
        clearTimeout(contactTimer); contactTimer = null;
        textAt('contactNote',''); $('search').value = ''; recentOnly = false; visibleCount = 50;
        if (page==='call') { hangup(''); showPage('home'); }
        account = next;
        renderContacts();
      }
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
      if(page==='settings') showPage('home');
      if (!loading) requestContacts();
      break;
    case 'offline':
      linked = pairing = false;
      connectionNote(text || 'WhatsApp 已断开，重新连接后即可拨打。', !!account);
      if (call) hangup('WhatsApp 已断开，本次通话已结束。');
      break;
    case 'contacts':
      if ((!account && !linked) || (data.account !== undefined && data.account !== account)) break;
      people = Array.isArray(data.contacts) ? data.contacts : [];
      finishContactRead(''); break;
    case 'contactsChanged': refreshLater(); break;
    case 'contactsError':
      finishContactRead(text || '联系人读取失败，请刷新。'); break;
    case 'dialing': case 'live':
      if(call){ call.sending=true; textAt('status',text); } break;
    case 'keyframe':
      if(call) call.keyframe=true; break;
    case 'in': case 'out':
      if(call) textAt(kind,text); break;
    case 'ended':
      textAt('code','');
      if(page==='call') textAt('status',text);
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
    if(call && !awaitingEnd) textAt('status','连接已断开，请重新连接后拨打。');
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
    if (!call) return;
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
  if(call!==current || !current.sending || socket.readyState!==1 || socket.bufferedAmount>500000) return;
  const buf = new Uint8Array(bytes.byteLength+1);
  buf[0]=type; buf.set(bytes,1); socket.send(buf);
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
function showFrame(current,data) {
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
        } finally {frame.close();}
      },
      error:()=>{current.decoder=null;}
    });
    current.decoder.configure({codec:'avc1.42E01F'});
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
  current.encoder=new VideoEncoder({
    output:chunk=>{
      const bytes=new Uint8Array(chunk.byteLength); chunk.copyTo(bytes); packet(current,2,bytes);
    },
    error:()=>{if(call===current) hangup('视频编码中断，请重新拨打。');}
  });
  current.encoder.configure(config);
  const graphics=canvas.getContext('2d');
  let frames=0;
  current.timer=setInterval(()=>{
    if(!current.sending || current.encoder.encodeQueueSize>1) return;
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
    if(!current.sending) return;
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
  if (!selected || !linked || checking || socket?.readyState !== 1 || call || awaitingEnd) return;
  const language = $('callLanguage').selectedOptions[0];
  if (!language?.value) return;
  const key=$('key').value.trim();
  if(!key) {
    $('keyPanel').open=true; $('key').focus(); textAt('status','先输入火山同传 API Key，再发起通话。'); return;
  }
  const current={mode,language:language.value,keyframe:true,nextPlay:0,dialSent:false,sending:false};
  call=current;
  textAt('callTitle',mode==='audio'?'语音通话':'视频通话');
  textAt('status',mode==='audio'?'正在开启麦克风…':'正在开启麦克风和摄像头…');
  textAt('out','等待发言'); textAt('in','等待对方发言');
  textAt('outLanguage','客户听到的' + language.textContent);
  $('captions').hidden=false; $('keyPanel').open=false; updateControls();
  try {
    await prepare(current);
    if(call!==current) return;
    const destination=selected.id ? {target:selected.id} : {number:selected.number};
    current.dialSent=send({cmd:'dial',...destination,key,mode,language:current.language});
    if(!current.dialSent) throw Error('连接已断开，请重新连接');
  } catch(error) {
    if(call!==current) return;
    textAt('status','无法开始通话：'+error.message); stopMedia();
  }
}
function changeFilter(recent) {
  recentOnly=recent; visibleCount=50; renderContacts();
}
for (const select of languageSelectors) select.onchange = () => selectLanguage(select.value);
$('openPair').onclick=$('accountLink').onclick=()=>showPage('settings');
$('settingsBack').onclick=$('callBack').onclick=()=>showPage('home');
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
