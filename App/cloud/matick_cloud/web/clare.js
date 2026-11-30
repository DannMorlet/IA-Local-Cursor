import {CLAIRE_STATES,frameCoordinates,normalizeSpeechText,clamp,chooseSpanishVoice} from "./clare_behavior.mjs?v=20261121-vozlimpia1";

const $=id=>document.getElementById(id);
const dock=$("clare-widget");
const sprite=$("clare-sprite");
const fallback=$("clare-fallback");
const status=$("clare-status");
const message=$("clare-message");
const toggle=$("clare-toggle");
const prefersReduced=window.matchMedia("(prefers-reduced-motion: reduce)");
let atlasUrl=null;
let atlasReady=false;
let animation="idle";
let frame=0;
let duration=0;
let direction=1;
let spriteX=0;
let dragging=null;
let activeUtterance=null;
// Arranca oculta: solo se muestra si la Mini-Clare flotante del escritorio está apagada (evita el parpadeo al abrir).
let liveVisible=false;
let desktopPetVisible=false;
let petRequestActive=false;
let lastPetSummary="";
let petSize=112;
let selectedVoiceId="";
try{selectedVoiceId=localStorage.getItem("matick-clare-voice")||"";}catch{}
// Una sola vez: Mini Clare pasa a la voz natural mexicana (Dalia). Las voces de Windows siguen en Configuración → Voz.
let migrarVozNatural=false;
try{if(localStorage.getItem("matick-clare-voz-natural")!=="1"){selectedVoiceId="neural:dalia";localStorage.setItem("matick-clare-voice",selectedVoiceId);localStorage.setItem("matick-clare-voz-natural","1");migrarVozNatural=true;}}catch{}
if(migrarVozNatural){
  const guardar=()=>{const tk=window.matickApp?.state?.token;if(!tk){setTimeout(guardar,1500);return;}
    fetch("/v1/mascota/escritorio",{method:"POST",headers:{"Authorization":"Bearer "+tk,"Content-Type":"application/json"},body:JSON.stringify({voice:"neural:dalia"})}).catch(()=>{});};
  setTimeout(guardar,1200);
}
try{petSize=clamp(Number(localStorage.getItem("matick-clare-size"))||112,56,192);}catch{}

function sayStatus(value){ status.textContent=value; }
function chatMessage(value){ message.textContent=value; }
function renderFrame(){
  if(!atlasReady) return;
  const data=frameCoordinates(animation,frame,petSize);
  sprite.style.width=data.width;
  sprite.style.height=data.height;
  sprite.style.backgroundSize=data.backgroundSize;
  sprite.style.backgroundPosition=data.backgroundPosition;
  sprite.style.transform="translateX("+spriteX.toFixed(1)+"px)";
}
function animate(name){
  animation=CLAIRE_STATES[name]?name:"idle";
  frame=0;
  duration=CLAIRE_STATES[animation].frames;
  renderFrame();
}
function tick(){
  if(!atlasReady||document.hidden||prefersReduced.matches)return;
  frame++;
  if(duration>0){
    duration--;
    if(animation==="running-right"||animation==="running-left"){
      spriteX=clamp(spriteX+direction*7,-65,65);
    }
    if(duration===0) {
      animation="idle";
      spriteX=0;
    }
  } else if(frame%90===0) {
    animation="waving";
    duration=CLAIRE_STATES.waving.frames;
  }
  renderFrame();
}
const timer=setInterval(tick,155);
window.addEventListener("pagehide",()=>{
  clearInterval(timer);
  detenerVoz();
  if(atlasUrl?.startsWith("blob:")) URL.revokeObjectURL(atlasUrl);
});
function setVisible(visible){
  liveVisible=Boolean(visible);
  dock.hidden=!liveVisible;
  toggle.setAttribute("aria-pressed",String(liveVisible));
  toggle.setAttribute("aria-label",liveVisible?"Ocultar Mini Clare":"Mostrar Mini Clare");
  if(liveVisible) animate("waving");
  window.dispatchEvent(new CustomEvent("matick:clare-widget-visibility",{detail:{visible:liveVisible}}));
}
$("clare-toggle").addEventListener("click",()=>setVisible(!liveVisible));
$("clare-sidebar").addEventListener("click",()=>setVisible(!liveVisible));
$("clare-close").addEventListener("click",()=>setVisible(false));
$("clare-wave").addEventListener("click",()=>{
  animate("waving");
  chatMessage("¡Hola! 🐾 Aquí estoy acompañándote en Matick.");
});
$("clare-jump").addEventListener("click",()=>{
  animate("jumping");
  chatMessage("¡Yuju! 🐾 Estoy brincando.");
});
$("clare-walk").addEventListener("click",()=>{
  direction=spriteX<0?1:-1;
  if(Math.abs(spriteX)<2)direction=1;
  animate(direction>0?"running-right":"running-left");
  duration=12;
  chatMessage("¡Voy de paseo por tu pantalla! 🐾");
});
$("clare-objetivo")?.addEventListener("click",()=>{
  animate("waving");
  if(typeof window.matickAbrirObjetivos==="function")window.matickAbrirObjetivos();
  else chatMessage("Abre 🎯 Objetivos para dejarme trabajando por horas hasta terminar.");
});
window.addEventListener("matick:objetivo-progreso",event=>{
  const o=event.detail;
  if(!o||!o.activo||vozAudio||activeUtterance)return;
  sayStatus("🎯 Objetivo · ciclo "+(o.ciclo||0)+(o.duracion?" · "+o.duracion:""));
});
let lastThoughtsSig="";
function renderClareThoughts(list){
  const box=$("clare-thoughts");
  if(!box)return;
  const active=Array.isArray(list)?list.filter(p=>p&&p.activo&&p.titulo).slice(0,7):[];
  const sig=JSON.stringify(active);
  if(sig===lastThoughtsSig)return;
  lastThoughtsSig=sig;
  if(!active.length){box.hidden=true;box.textContent="";return;}
  box.hidden=false;
  box.textContent="";
  const head=document.createElement("div");
  head.className="clare-thoughts-head";
  const dot=document.createElement("span");
  dot.className="clare-thoughts-dot";
  const htxt=document.createElement("span");
  htxt.textContent="Mini-Clare · "+active.length+(active.length===1?" pensamiento":" pensamientos simultáneos");
  head.append(dot,htxt);
  box.appendChild(head);
  active.forEach((p,idx)=>{
    const row=document.createElement("div");
    row.className="clare-thought-item";
    const num=document.createElement("span");
    num.className="clare-thought-num";
    num.textContent=(idx+1)+".";
    const title=document.createElement("span");
    title.className="clare-thought-title";
    title.textContent=String(p.titulo||"");
    const st=document.createElement("span");
    st.className="clare-thought-state";
    st.textContent=String(p.estado||"");
    row.append(num,title,st);
    box.appendChild(row);
  });
}
window.addEventListener("matick:pensamientos",event=>renderClareThoughts(event.detail));
// ---------- Voz natural (neuronal es-MX, frase por frase; Piper sin internet; Windows como último recurso) ----------
let vozGen=0;
let vozAudio=null;
let ultimoTextoDicho="";
let ultimoDichoEn=0;
let activeAskAbort=null;
function vozNatural(){
  if(!selectedVoiceId)return "dalia";
  if(selectedVoiceId.startsWith("neural:"))return selectedVoiceId.slice(7)||"dalia";
  return "";                                                      // eligió una voz de Windows
}
function partirFrases(t){
  const limpio=String(t||"")
    .replace(/```[\s\S]*?```/g," ")
    .replace(/^\s*[-=_*~+#/:|.─━═┄┅┈┉·•\s]{3,}\s*$/gm," ")
    .replace(/[─━│┃┌┐└┘├┤┬┴┼═║╔╗╚╝╠╣╦╩╬▀▄█▌▐░▒▓■□▪▫◆◇●○•]+/g," ")
    .replace(/([=_~*+|/\\^<>#@$%`\-:])\1+/g," ")
    .replace(/(\d)\s*=\s*(\d)/g,"$1 igual a $2")
    .replace(/[=#*_~|<>\\\[\]]+/g," ")
    .replace(/\s*\n+\s*/g,"\n").trim();
  const crudas=limpio.match(/[^.!?…\n]+(?:[.!?…]+["'”»)]*|\n|$)/g)||[];
  const out=[];
  for(let f of crudas){
    f=f.replace(/\n/g," ").trim();
    if(!f||!/[\p{L}\p{N}]/u.test(f))continue;
    while(f.length>260){let c=Math.max(f.lastIndexOf(", ",260),f.lastIndexOf("; ",260));if(c<60)c=f.lastIndexOf(" ",260);if(c<1)c=260;out.push(f.slice(0,c+1).trim());f=f.slice(c+1).trim();}
    const prev=out[out.length-1];
    if(prev&&prev.length<28&&!/[?!]["'”»)]*$/.test(prev)&&prev.length+f.length<260)out[out.length-1]=prev+" "+f;else if(f)out.push(f);
  }
  return out;
}
async function pedirAudio(frase,voz){
  const tk=window.matickApp?.state?.token;
  if(!tk)throw new Error("sin conexión con Matick");
  const sig=typeof AbortSignal!=="undefined"&&typeof AbortSignal.timeout==="function"?AbortSignal.timeout(8000):undefined;
  const r=await fetch("/v1/voz",{method:"POST",signal:sig,headers:{"Authorization":"Bearer "+tk,"Content-Type":"application/json"},body:JSON.stringify({texto:frase,voz})});
  if(!r.ok)throw new Error("voz "+r.status);
  return URL.createObjectURL(await r.blob());
}
function tocar(url,gen){
  return new Promise(resolve=>{
    if(gen!==vozGen){URL.revokeObjectURL(url);resolve(false);return;}
    const a=new Audio(url);vozAudio=a;
    a.playbackRate=ritmoLectura();
    const fin=ok=>{a.onended=a.onerror=null;URL.revokeObjectURL(url);if(vozAudio===a)vozAudio=null;resolve(ok);};
    a.onplay=()=>{if(gen===vozGen){animate("waving");sayStatus("Mini-Clare está hablando…");}};
    a.onended=()=>fin(true);a.onerror=()=>fin(false);
    a.play().catch(()=>fin(false));
  });
}
function detenerVoz(){
  vozGen++;
  if(vozAudio){try{vozAudio.pause();}catch{}vozAudio=null;}
  if(window.speechSynthesis)speechSynthesis.cancel();
  activeUtterance=null;
}
async function hablarNatural(texto,voz){
  const gen=++vozGen;
  if(vozAudio){try{vozAudio.pause();}catch{}vozAudio=null;}
  if(window.speechSynthesis)speechSynthesis.cancel();
  activeUtterance=null;
  const frases=partirFrases(texto).slice(0,40);
  if(!frases.length)return true;
  // Primera frase corta para pedir antes un fragmento de audio; la latencia depende del motor.
  if(frases[0].length>75){
    const f=frases[0], coma=f.indexOf(", ",25);
    let corte=(coma>=25&&coma<75)?coma+1:f.lastIndexOf(" ",70);
    if(corte<25)corte=70;
    frases.splice(0,1,f.slice(0,corte).trim(),f.slice(corte).trim());
  }
  const pedidos=[];
  const pedir=i=>{if(i<frases.length&&!pedidos[i])pedidos[i]=pedirAudio(frases[i],voz).catch(e=>e);return pedidos[i];};
  pedir(0);pedir(1);
  let alguna=false;
  for(let i=0;i<frases.length;i++){
    const url=await pedir(i);
    if(gen!==vozGen){if(typeof url==="string")URL.revokeObjectURL(url);return true;}
    pedir(i+1);pedir(i+2);                                         // la siguiente se genera mientras suena esta
    if(url instanceof Error){if(!alguna&&i===0)throw url;continue;}
    alguna=(await tocar(url,gen))||alguna;
    if(gen!==vozGen)return true;
  }
  if(gen===vozGen){sayStatus("Lista para ayudarte.");animate("idle");}
  return alguna;
}
function ritmoLectura(){
  const rate=Number(localStorage.getItem("matick-voz-ritmo"));
  return [0.75,1,1.25,1.5,2].includes(rate)?rate:1;
}
function speak(value,{force=false}={}){
  const limpio=normalizeSpeechText(String(value||""),300);
  const ahora=Date.now();
  if(!force&&limpio&&limpio===ultimoTextoDicho&&(ahora-ultimoDichoEn)<4000){
    return false; // Evita doble audio cuando llegan simultáneamente assistant-message y /v1/en-vivo voz
  }
  if(limpio){ultimoTextoDicho=limpio;ultimoDichoEn=ahora;}
  const natural=vozNatural();
  if(natural&&typeof value==="string"&&value.trim()){
    const crudo=value.slice(0,3000);
    chatMessage(normalizeSpeechText(crudo,500));
    hablarNatural(crudo,natural).catch(()=>sayStatus("No se pudo reproducir la voz de Mini-Clare."));
    return true;
  }
  return speakWindows(value);
}
function speakWindows(value){
  const text=normalizeSpeechText(value,500);
  if(!text){sayStatus("Escribe algo para que Clare lo diga.");return false;}
  if(!window.speechSynthesis||!window.SpeechSynthesisUtterance) {
    sayStatus("La voz no está disponible en este navegador. Clare puede moverse y escribir.");
    return false;
  }
  // Chromium devuelve getVoices()=[] hasta que dispara "voiceschanged": el primer saludo salía con la voz por defecto.
  const go=voices=>{
    try {
      activeUtterance=null;
      speechSynthesis.cancel();
      const utterance=new SpeechSynthesisUtterance(text);
      utterance.lang="es-MX";
      utterance.rate=ritmoLectura();
      utterance.pitch=1.08;
      const voice=chooseSpanishVoice(voices,selectedVoiceId);
      if(voice)utterance.voice=voice;
      utterance.onstart=()=>{if(activeUtterance!==utterance)return;animate("waving");sayStatus("Mini-Clare está hablando…");};
      utterance.onend=()=>{if(activeUtterance!==utterance)return;activeUtterance=null;sayStatus("Lista para ayudarte.");animate("idle");};
      utterance.onerror=()=>{if(activeUtterance!==utterance)return;activeUtterance=null;sayStatus("No se pudo reproducir la voz. Revisa el audio de Windows.");};
      activeUtterance=utterance;
      chatMessage(text);
      speechSynthesis.speak(utterance);
      return true;
    }catch {
      sayStatus("El sintetizador de voz no pudo iniciarse.");
      return false;
    }
  };
  const now=speechSynthesis.getVoices();
  if(now.length) return go(now);
  voicesReady().then(go);
  return true;
}
function voicesReady(){
  return new Promise(resolve=>{
    let done=false;
    const finish=()=>{
      if(done)return;done=true;
      speechSynthesis.removeEventListener("voiceschanged",finish);
      resolve(speechSynthesis.getVoices());
    };
    speechSynthesis.addEventListener("voiceschanged",finish);
    setTimeout(finish,1500);
  });
}
async function leerStreamMascota(resp,onEvent){
  const reader=resp.body.getReader();
  const dec=new TextDecoder();
  let buf="",ev="",dataLines=[];
  const flush=()=>{
    if(!dataLines.length)return;
    const raw=dataLines.join("\n");
    dataLines=[];
    let parsed=raw;
    try{parsed=JSON.parse(raw);}catch{}
    onEvent(ev||"message",parsed);
    ev="";
  };
  while(true){
    const {value,done}=await reader.read();
    if(done)break;
    buf+=dec.decode(value,{stream:true});
    const lines=buf.split(/\r?\n/);
    buf=lines.pop()||"";
    for(const l of lines){
      if(!l){flush();continue;}
      if(l.startsWith(":"))continue;
      if(l.startsWith("event:"))ev=l.slice(6).trim();
      else if(l.startsWith("data:"))dataLines.push(l.slice(5).trim());
    }
  }
  flush();
}
async function pedirAClare(){
  const input=$("clare-text");
  const askBtn=$("clare-ask");
  const raw=String(input?.value||"").trim();
  if(!raw){sayStatus("Escribe una orden o pregunta para Mini-Clare.");input?.focus();return;}
  const tk=window.matickApp?.state?.token;
  if(!tk){sayStatus("Conecta Matick primero para que Mini-Clare responda.");return;}
  if(activeAskAbort){try{activeAskAbort.abort();}catch{} activeAskAbort=null;petRequestActive=false;}
  const ac=new AbortController();
  activeAskAbort=ac;
  petRequestActive=true;
  if(askBtn)askBtn.disabled=true;
  if(input)input.value="";
  detenerVoz();
  animate("waiting");
  sayStatus("Mini-Clare pensando…");
  chatMessage("Pensando…");
  renderClareThoughts([
    {titulo:"🐾 Mini-Clare · Petición en curso",estado:raw.slice(0,85),activo:true},
    {titulo:"🧠 Analizando intención",estado:"Evaluando contexto y memoria reciente",activo:true},
    {titulo:"🎯 Modelo de Decisión",estado:"Clasificando ruta óptima en ~45 ms",activo:true},
    {titulo:"📚 Memoria y RAG Local",estado:"Consultando colecciones y recuerdos de Morlet",activo:true},
    {titulo:"🛠️ Herramientas y Escritorio",estado:"Lista para actuar con MCP / Visión si se requiere",activo:true},
    {titulo:"⚡ Motor de Inferencia",estado:"Generando respuesta en español mexicano",activo:true}
  ]);
  let acumulado="",finalMsg="";
  try{
    const resp=await fetch("/v1/mascota/pedir",{
      method:"POST",signal:ac.signal,
      headers:{"Authorization":"Bearer "+tk,"Content-Type":"application/json","Accept":"text/event-stream"},
      body:JSON.stringify({texto:raw,stream:true,auto_agent:true,hablar:false})
    });
    if(!resp.ok){
      let err="HTTP "+resp.status;
      try{const j=await resp.json();err=j.error||err;}catch{}
      throw new Error(err);
    }
    const ctype=(resp.headers.get("Content-Type")||"").toLowerCase();
    if(ctype.includes("text/event-stream")&&resp.body){
      await leerStreamMascota(resp,(ev,d)=>{
        if(ev==="actividad"&&d&&typeof d==="object"){
          const txt=normalizeSpeechText(String(d.texto||""),72);
          if(txt&&d.tipo!=="respuesta"&&d.tipo!=="razonamiento")sayStatus(txt);
          if(d.tipo==="herramienta")animate("running");
        }else if(ev==="token"&&d&&d.canal==="respuesta"){
          acumulado+=String(d.texto||"");
          const vis=normalizeSpeechText(acumulado,240);
          if(vis)chatMessage(vis);
        }else if(ev==="fin"&&d&&typeof d==="object"){
          finalMsg=String(d.content||acumulado||"").trim();
        }else if(ev==="error"){
          throw new Error((d&&d.error)||"Error al responder");
        }
      });
    }else{
      const data=await resp.json();
      finalMsg=String(data?.content||"").trim();
    }
    const limpio=normalizeSpeechText(finalMsg||acumulado,500);
    if(limpio){
      chatMessage(limpio.slice(0,210)+(limpio.length>210?"…":""));
      lastPetSummary=limpio;
      animate("waving");
      sayStatus("Lista para ayudarte.");
      if($("clare-autoread")?.checked)speak(finalMsg||limpio);
    }else{
      sayStatus("Sin respuesta visible.");animate("idle");
    }
  }catch(err){
    if(err?.name==="AbortError"){sayStatus("Petición detenida.");animate("idle");}
    else{
      const m=String(err?.message||"No pude completar la petición");
      chatMessage("No pude hacerlo: "+m.slice(0,160));
      sayStatus("Error: "+m.slice(0,90));
      animate("failed");
    }
  }finally{
    if(activeAskAbort===ac){activeAskAbort=null;petRequestActive=false;}
    if(askBtn)askBtn.disabled=false;
    setTimeout(()=>renderClareThoughts([]),1800);
  }
}
$("clare-ask")?.addEventListener("click",pedirAClare);
$("clare-text")?.addEventListener("keydown",event=>{
  if(event.key==="Enter"&&!event.shiftKey&&!event.isComposing){
    event.preventDefault();
    pedirAClare();
  }
});
$("clare-speak").addEventListener("click",()=>speak($("clare-text").value,{force:true}));
$("clare-stop-voice").addEventListener("click",()=>{
  if(activeAskAbort){try{activeAskAbort.abort();}catch{} activeAskAbort=null;petRequestActive=false;}
  detenerVoz();
  sayStatus("Detenido.");
});
$("clare-autoread").addEventListener("change",()=>{
  try{localStorage.setItem("matick-clare-autoread",String($("clare-autoread").checked));}catch{}
  window.dispatchEvent(new CustomEvent("matick:pet-read-mode",{detail:{enabled:$("clare-autoread").checked}}));
  sayStatus($("clare-autoread").checked?
    "Leeré tus respuestas en voz alta, con voz en español de México cuando esté disponible.":
    "Lectura automática desactivada.");
});
try{$("clare-autoread").checked=localStorage.getItem("matick-clare-autoread")!="false";}catch{$("clare-autoread").checked=true;}
window.addEventListener("matick:assistant-thinking",()=>{
  sayStatus("Pensando…");
  chatMessage("Pensando…");
  animate("idle");
});
window.addEventListener("matick:assistant-progress",event=>{
  const progress=normalizeSpeechText(event.detail?.status,48);
  if(!progress)return;
  sayStatus(progress);
  chatMessage(progress);
  if(progress==="Observando"||progress==="Analizando imagen…")animate("waving");
  else if(progress==="Pensando…"||progress==="Preparando herramientas…")animate("idle");
});
window.addEventListener("matick:clare-size",event=>{
  petSize=clamp(Number(event.detail?.size)||112,56,192);
  renderFrame();
});
window.addEventListener("matick:clare-voice",event=>{
  selectedVoiceId=typeof event.detail?.voice==="string"?event.detail.voice:"";
  try{localStorage.setItem("matick-clare-voice",selectedVoiceId);}catch{}
  detenerVoz();
  sayStatus(selectedVoiceId?"Voz de Mini-Clare actualizada.":"Voz automática en español seleccionada.");
});
window.addEventListener("matick:assistant-message",event=>{
  if(petRequestActive||window.matickAudioMode?.()==="live")return;
  const reply=normalizeSpeechText(event.detail?.text,500);
  if(!reply)return;
  chatMessage(reply.slice(0,175)+(reply.length>175?"…":""));
  sayStatus("Respuesta lista");
  animate("waving");
  const summary=vozNatural()?String(event.detail?.summary||event.detail?.text||"").slice(0,700):normalizeSpeechText(event.detail?.summary||reply,150);
  if(summary)lastPetSummary=summary;
  if(event.detail?.live || ($("clare-autoread").checked && (liveVisible||desktopPetVisible)))speak(summary);
});
window.addEventListener("matick:desktop-pet-speak-summary",()=>{
  if(!petRequestActive&&window.matickAudioMode?.()!=="live")speak(lastPetSummary);
});
window.addEventListener("matick:desktop-pet-visibility",event=>{
  desktopPetVisible=event.detail?.visible===true;
  setVisible(!desktopPetVisible);
});
window.addEventListener("matick:desktop-pet-command",event=>{
  const command=event.detail?.command;
  if(command==="saludar"){
    animate("waving");chatMessage("¡Hola, Mi Lord! ¿En qué te ayudo?");
  }else if(command==="brincar"){
    chatMessage("¡Yuju! 🐾");
  }else if(command==="caminar"){
    chatMessage("Voy contigo; puedes arrastrarme por la pantalla.");
  }else if(command==="detener"){
    detenerVoz();sayStatus("Voz detenida.");
  }else if(command==="alternar-lectura"){
    const control=$("clare-autoread");control.checked=!control.checked;control.dispatchEvent(new Event("change"));
  }else if(command==="hablar-texto"){
    speak(event.detail?.text||"");
  }
});
// Sin subir archivos privados a Matick Studio LM: todo queda en el navegador o en la carpeta Drive sincronizada.
function dbOpen(){
  return new Promise((resolve,reject)=>{
    if(!window.indexedDB){reject(new Error("Almacenamiento local no disponible"));return;}
    const request=indexedDB.open("MatickMiniClareLocal",1);
    request.onupgradeneeded=()=>{
      if(!request.result.objectStoreNames.contains("assets"))
        request.result.createObjectStore("assets");
    };
    request.onsuccess=()=>resolve(request.result);
    request.onerror=()=>reject(request.error);
  });
}
async function dbRead(){
  const db=await dbOpen();
  try{
    return await new Promise((resolve,reject)=>{
      const tx=db.transaction("assets","readonly");
      const req=tx.objectStore("assets").get("spritesheet-extended");
      req.onsuccess=()=>resolve(req.result||null);
      req.onerror=()=>reject(req.error);
    });
  }finally{db.close();}
}
async function dbWrite(file){
  const db=await dbOpen();
  try{
    await new Promise((resolve,reject)=>{
      const tx=db.transaction("assets","readwrite");
      tx.objectStore("assets").put(file,"spritesheet-extended");
      tx.oncomplete=()=>resolve();
      tx.onerror=()=>reject(tx.error);
      tx.onabort=()=>reject(tx.error);
    });
  }finally{db.close();}
}
function imageCheck(src){
  return new Promise((resolve,reject)=>{
    const image=new Image();
    image.onload=()=>{
      if(image.naturalWidth===1536&&image.naturalHeight===2288)resolve(image);
      else reject(new Error("El atlas debe medir 1536 × 2288 píxeles."));
    };
    image.onerror=()=>reject(new Error("No se pudo cargar el atlas de Mini Clare."));
    image.src=src;
  });
}
function recolorClareAtlas(image){
  const canvas=document.createElement("canvas");
  canvas.width=image.naturalWidth;canvas.height=image.naturalHeight;
  const context=canvas.getContext("2d",{willReadFrequently:true});
  if(!context)throw new Error("No se pudo preparar el atlas amarillo de Mini Clare.");
  context.drawImage(image,0,0);
  const pixels=context.getImageData(0,0,canvas.width,canvas.height);
  const data=pixels.data;
  for(let i=0;i<data.length;i+=4){
    if(data[i+3]===0)continue;
    const r=data[i],g=data[i+1],b=data[i+2];
    const low=Math.min(r,g,b),high=Math.max(r,g,b);
    if(low<150||high-low>42)continue;
    const light=(r*.2126+g*.7152+b*.0722)/255;
    data[i]=Math.min(255,Math.round(255*light));
    data[i+1]=Math.min(255,Math.round(226*light));
    data[i+2]=Math.min(255,Math.round(72*light));
  }
  context.putImageData(pixels,0,0);
  return new Promise((resolve,reject)=>canvas.toBlob(blob=>{
    if(blob)resolve(URL.createObjectURL(blob));
    else reject(new Error("No se pudo crear el atlas amarillo de Mini Clare."));
  },"image/png"));
}
async function useAtlas(src){
  const image=await imageCheck(src);
  const recolored=await recolorClareAtlas(image);
  if(atlasUrl?.startsWith("blob:"))URL.revokeObjectURL(atlasUrl);
  atlasUrl=recolored;
  atlasReady=true;
  fallback.hidden=true;
  sprite.style.backgroundImage='url("'+atlasUrl+'")';
  sprite.setAttribute("aria-label","Mini Clare animada, con traje amarillo y patitas");
  animate("waving");
  sayStatus("Mini-Clare amarilla lista; conservé su apariencia y animaciones. 🐾");
}
async function restoreAtlas(){
  // El paquete portable incluye este recurso con la aplicación.
  try{
    await useAtlas("/app/spritesheet-extended.png");
    return;
  }catch{}
  // Si la aplicación se ejecuta sin el recurso empaquetado, conservar la importación local.
  try{
    const blob=await dbRead();
    if(blob){
      const url=URL.createObjectURL(blob);
      try{await useAtlas(url);return;}
      finally{URL.revokeObjectURL(url);}
    }
  }catch {}
  sayStatus("No se encontró la imagen de Mini-Clare en esta copia.");
}
$("clare-import").addEventListener("click",()=>$("clare-file").click());
$("clare-file").addEventListener("change",async()=>{
  const file=$("clare-file").files?.[0];
  if(!file)return;
  $("clare-file").value="";
  if(file.type!=="image/png"||file.size>8*1024*1024){
    sayStatus("Elige spritesheet-extended.png (PNG de hasta 8 MB).");
    return;
  }
  const url=URL.createObjectURL(file);
  try{
    await useAtlas(url);
    try{await dbWrite(file);sayStatus("Mini-Clare se cargó y quedó guardada solo en este navegador.");}
    catch{sayStatus("Mini-Clare se cargó, pero el navegador no permitió guardarla.");}
  }catch(error){
    sayStatus(error.message);
  }finally{URL.revokeObjectURL(url);}
});
// Permite arrastrar el widget sin moverlo fuera de la pantalla de Windows.
const header=$("clare-drag");
header.addEventListener("pointerdown",event=>{
  if(event.target.closest("button"))return;
  const box=dock.getBoundingClientRect();
  dragging={x:event.clientX,y:event.clientY,left:box.left,top:box.top};
  header.setPointerCapture(event.pointerId);
});
header.addEventListener("pointermove",event=>{
  if(!dragging)return;
  const maxLeft=Math.max(0,window.innerWidth-dock.offsetWidth);
  const maxTop=Math.max(0,window.innerHeight-dock.offsetHeight);
  dock.style.left=clamp(dragging.left+event.clientX-dragging.x,0,maxLeft)+"px";
  dock.style.top=clamp(dragging.top+event.clientY-dragging.y,0,maxTop)+"px";
  dock.style.right="auto";
  dock.style.bottom="auto";
});
header.addEventListener("pointerup",()=>dragging=null);
header.addEventListener("pointercancel",()=>dragging=null);
window.addEventListener("resize",()=>{
  if(!dock.style.left)return;
  dock.style.left=clamp(parseFloat(dock.style.left),0,Math.max(0,window.innerWidth-dock.offsetWidth))+"px";
  dock.style.top=clamp(parseFloat(dock.style.top),0,Math.max(0,window.innerHeight-dock.offsetHeight))+"px";
});
restoreAtlas();
