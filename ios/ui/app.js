'use strict';
const $ = id => document.getElementById(id);
const ticket = location.hash.slice(1);
history.replaceState(null, '', '/');
let ws, linked = false, media, ctx, capture, mic, muted, encoder, decoder, timer;
let active = false, sending = false, keyframe = true, nextPlay = 0, tick = 0;
const status = s => $('status').textContent = s;
const digits = value => value.trim().replace(/^\+/, '').replace(/[\s()-]/g, '');
function refresh() {
  $('dial').disabled = !linked || active;
  $('pair').disabled = active || ws?.readyState !== 1;
  $('end').disabled = !active;
}
function connect() {
  ws = new WebSocket('ws://' + location.host + '/bridge?ticket=' + encodeURIComponent(ticket));
  ws.binaryType = 'arraybuffer';
  ws.onopen = () => refresh();
  ws.onclose = () => { stopMedia(); linked = false; refresh(); setTimeout(connect, 1000); };
  ws.onmessage = message => {
    if (typeof message.data !== 'string') {
      const bytes = new Uint8Array(message.data);
      if (bytes[0] === 1) play(bytes.slice(1));
      if (bytes[0] === 2) showFrame(bytes.subarray(1));
      return;
    }
    const {kind,text} = JSON.parse(message.data);
    if(kind === 'code') { $('code').textContent = '配对码 ' + text; status('请在测试号中确认关联'); }
    else if(kind === 'linked') { linked = true; $('code').textContent = ''; status(text); }
    else if(kind === 'keyframe') keyframe = true;
    else if(kind === 'in' || kind === 'out') $(kind).textContent = text;
    else if(kind === 'error' || kind === 'ended') { status(text); stopMedia(); }
    else if(kind !== 'status' || !claimStatus) status(text);
    if(kind === 'dialing' || kind === 'live') sending = true;
    if(kind === 'error' || kind === 'ended') claimStatus = true;
    refresh();
  };
}
let claimStatus = false;
function send(cmd) { if(ws.readyState === 1) ws.send(JSON.stringify(cmd)); }
function packet(type, bytes) {
  if (!sending || ws.readyState !== 1 || ws.bufferedAmount > 500000) return;
  const buf = new Uint8Array(bytes.byteLength + 1);
  buf[0] = type; buf.set(bytes,1); ws.send(buf);
}
function stopMedia() {
  active = sending = false;
  clearInterval(timer); timer = null;
  if(capture) { capture.onaudioprocess = null; capture.disconnect(); capture = null; }
  mic?.disconnect(); muted?.disconnect(); mic = muted = null;
  media?.getTracks().forEach(t => t.stop()); media = null;
  $('local').srcObject = null;
  if(encoder && encoder.state !== 'closed') encoder.close();
  if(decoder && decoder.state !== 'closed') decoder.close();
  encoder = decoder = null;
  if(ctx) ctx.close().catch(()=>{}); ctx = null; nextPlay = 0; refresh();
}
function mediaError(message) { status(message); claimStatus = true; send({cmd:'end'}); stopMedia(); }
function play(bytes) {
  if(!ctx || bytes.length < 2) return;
  const samples = new Int16Array(bytes.buffer,0,bytes.length >> 1);
  const buffer = ctx.createBuffer(1,samples.length,16000);
  const f = buffer.getChannelData(0); for(let i=0;i<f.length;i++) f[i]=samples[i]/32768;
  const node=ctx.createBufferSource(); node.buffer=buffer; node.connect(ctx.destination);
  nextPlay=Math.max(nextPlay,ctx.currentTime+.015); node.start(nextPlay); nextPlay+=buffer.duration;
}
function showFrame(data) {
  if(!active) return;
  let idr = false;
  for(let i=2;i<data.length-1;i++) if(data[i]===1 && data[i-1]===0 && data[i-2]===0 && (data[i+1]&31)===5) { idr=true; break; }
  if(!decoder || decoder.state==='closed') {
    if(!idr) return;
    decoder=new VideoDecoder({output:frame=>{const c=$('remote');c.width=frame.displayWidth;c.height=frame.displayHeight;c.getContext('2d').drawImage(frame,0,0);frame.close();},error:()=>{decoder=null;}});
    decoder.configure({codec:'avc1.42E01F'});
  }
  try { decoder.decode(new EncodedVideoChunk({type:idr?'key':'delta',timestamp:Math.round(performance.now()*1000),data})); } catch { if(decoder?.state!=='closed') decoder?.close(); decoder=null; }
}
async function prepare() {
  if(!window.VideoEncoder || !window.VideoDecoder || !navigator.mediaDevices) throw Error('此系统 WebKit 缺少视频编解码或摄像头支持');
  ctx=new AudioContext(); await ctx.resume();
  media=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true},video:{facingMode:{ideal:'environment'},width:{ideal:640},height:{ideal:480},frameRate:{ideal:15}}});
  if(!active) throw Error('测试已取消');
  const local=$('local'); local.srcObject=media;await local.play();
  const canvas=document.createElement('canvas');
  const wide=local.videoWidth>=local.videoHeight;
  canvas.width=wide?640:480;canvas.height=wide?480:640;
  const config={codec:'avc1.42E01F',width:canvas.width,height:canvas.height,framerate:15,bitrate:600000,avc:{format:'annexb'},latencyMode:'realtime'};
  if(!(await VideoEncoder.isConfigSupported(config)).supported) throw Error('此设备不支持所需的 H.264 编码');
  encoder=new VideoEncoder({output:chunk=>{const b=new Uint8Array(chunk.byteLength);chunk.copyTo(b);packet(2,b);},error:()=>mediaError('视频编码中断，请重拨')});
  encoder.configure(config); keyframe=true; tick=0;
  const graphics=canvas.getContext('2d');
  timer=setInterval(()=>{if(!sending||!encoder||encoder.encodeQueueSize>1)return;graphics.drawImage(local,0,0,canvas.width,canvas.height);
    const frame=new VideoFrame(canvas,{timestamp:Math.round(performance.now()*1000)});try{encoder.encode(frame,{keyFrame:keyframe || tick++ % 15 === 0});keyframe=false;}finally{frame.close();}},1000/15);
  mic=ctx.createMediaStreamSource(media);capture=ctx.createScriptProcessor(2048,1,1);muted=ctx.createGain();muted.gain.value=0;
  let phase=0,sum=0,count=0;
  capture.onaudioprocess=e=>{if(!sending)return;const a=e.inputBuffer.getChannelData(0);const out=[];
    for(const v of a){sum+=v;count++;phase+=16000;if(phase>=ctx.sampleRate){out.push(Math.round(Math.max(-1,Math.min(.99996,sum/count))*32768));phase-=ctx.sampleRate;sum=count=0;}}
    packet(1,new Uint8Array(Int16Array.from(out).buffer));};
  mic.connect(capture);capture.connect(muted);muted.connect(ctx.destination);
}
$('pair').onclick=()=>{claimStatus=false;status('连接中…');send({cmd:'pair',number:digits($('own').value)});};
$('dial').onclick=async()=>{
  const number=digits($('peer').value),key=$('key').value.trim();
  if(!/^[1-9]\d{6,14}$/.test(number)||!key){status('请填写对方号码和火山同传 API Key');return;}
  if(!confirm('向 +' + number + ' 发起测试视频？请先确认对方同意语音翻译。'))return;
  active=true;claimStatus=false;refresh();status('正在检查摄像头、麦克风和视频编码');
  try{await prepare();if(active)send({cmd:'dial',number,key});}catch(e){status('无法开始：'+e.message);stopMedia();}
};
$('end').onclick=()=>{send({cmd:'end'});stopMedia();};
connect();

