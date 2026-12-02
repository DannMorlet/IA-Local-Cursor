// Escena de bienvenida: Mini Clare (izquierda) y Mini Leon (derecha) gesticulan como personas mientras hablan.
// Cada turno llega con su «gesto» (lo elige el propio modelo según el contexto, o se infiere del texto) en el evento
// «matick:mascota-habla» que clare.js emite justo cuando su voz empieza y termina de sonar.
const $=id=>document.getElementById(id);
const reduced=window.matchMedia("(prefers-reduced-motion: reduce)");
const EMOJI={saludar:"👋",asentir:"👍",negar:"✋",pensar:"🤔",reir:"😂",sorprenderse:"😮",celebrar:"🎉",
             explicar:"💬",senalar:"👉",encoger_hombros:"🤷",animar:"💪"};
// Cómo reacciona quien escucha según el gesto de quien habla (personas reales se contagian la risa o la sorpresa).
const REACCION={reir:"reir",sorprenderse:"sorprenderse",celebrar:"celebrar",saludar:"saludar",negar:"pensar",
                pensar:"escuchar",explicar:"asentir",senalar:"asentir",encoger_hombros:"pensar",animar:"animar",asentir:"asentir"};
const PISTAS=[["celebrar",/\b(listo|quedó|lo logramos|éxito|felicidades|perfecto|bravo)\b|🎉/i],
  ["reir",/\b(ja(ja)+|je(je)+|qué risa|chistoso)\b|😂|🤣/i],["sorprenderse",/\b(wow|órale|no manches|en serio|increíble|qué padre)\b|!{2,}/i],
  ["saludar",/\b(hola|qué onda|buenas|bienvenid\w*|adiós|nos vemos)\b/i],["negar",/\b(no creo|mejor no|para nada|ni modo)\b/i],
  ["pensar",/\b(mmm|hmm|a ver|déjame pensar|quizá|tal vez)\b|\?\s*$/i],["asentir",/^(sí|va|sale|claro|de acuerdo|exacto)\b/i],
  ["encoger_hombros",/\b(no sé|quién sabe|depende|ni idea)\b/i]];
function inferir(texto){for(const [g,re] of PISTAS)if(re.test(String(texto||"").trim()))return g;return "explicar";}

const actores={};
function crearActor(quien,raiz,cuerpo,lado){
  raiz.classList.add("actor",lado==="izq"?"actor-izq":"actor-der");
  raiz.dataset.quien=quien;
  cuerpo.classList.add("actor-cuerpo");
  const globo=document.createElement("div");globo.className="actor-globo";globo.setAttribute("aria-live","polite");
  const reac=document.createElement("div");reac.className="actor-reaccion";reac.setAttribute("aria-hidden","true");
  raiz.append(globo,reac);
  actores[quien]={raiz,cuerpo,globo,reac,lado,timers:[]};
}
function montar(){
  const marca=$("welcome-mark"),clareBtn=$("welcome-clare"),clareSprite=$("welcome-clare-sprite");
  if(!marca||!clareBtn||!clareSprite||marca.dataset.escena)return false;
  marca.dataset.escena="1";marca.classList.add("escena-duo");
  crearActor("Mini Clare",clareBtn,clareSprite,"izq");
  const leon=document.createElement("button");
  leon.type="button";leon.id="welcome-leon";leon.className="welcome-leon";
  leon.setAttribute("aria-label","Mini Leon te saluda (haz clic para que te salude)");
  const img=document.createElement("img");img.src="/app/mini-leon-personaje.png?v=20261201-duopets2";img.alt="";img.draggable=false;
  leon.appendChild(img);clareBtn.after(leon);
  crearActor("Mini Leon",leon,img,"der");
  leon.addEventListener("click",()=>gesto("Mini Leon","saludar",1600));
  return true;
}
function limpiar(a){a.timers.forEach(clearTimeout);a.timers=[];}
function quitarGestos(a){for(const c of [...a.raiz.classList])if(c.startsWith("g-")||c==="habla"||c==="escucha")a.raiz.classList.remove(c);}
function gesto(quien,g,ms=1800,{reaccion=true}={}){
  const a=actores[quien];if(!a)return;
  quitarGestos(a);void a.raiz.offsetWidth;          // reinicia la animación aunque se repita el mismo gesto
  a.raiz.classList.add("g-"+g);
  if(reaccion&&EMOJI[g]){
    a.reac.textContent=g==="senalar"&&a.lado==="der"?"👈":EMOJI[g];
    a.reac.classList.remove("ver");void a.reac.offsetWidth;a.reac.classList.add("ver");
  }
  if(quien==="Mini Clare"){                          // sus propios cuadros del sprite: saluda o brinca
    const btn=$("welcome-clare");
    if(g==="saludar"||g==="animar")btn?.dispatchEvent(new MouseEvent("mouseenter"));
    if(g==="celebrar"||g==="sorprenderse")btn?.dispatchEvent(new MouseEvent("click",{bubbles:false}));
  }
  a.timers.push(setTimeout(()=>a.raiz.classList.remove("g-"+g),ms));
}
// ---- Que los globos respeten su espacio: nunca se salen del área visible ni tapan al otro ni al letrero ----
function areaVisible(el){   // el primer contenedor que recorta (overflow) es el límite real; si no hay, la ventana
  for(let p=el.parentElement;p&&p!==document.body;p=p.parentElement){
    const s=getComputedStyle(p);
    if(/(hidden|clip|auto|scroll)/.test(s.overflowX+" "+s.overflow))return p.getBoundingClientRect();
  }
  return {left:0,right:innerWidth,top:0};
}
function reservarArriba(a,px){   // con globo arriba, la escena baja lo justo para que no tape el letrero de arriba
  a.reserva=px;
  const marca=a.raiz.parentElement;
  const max=Math.max(0,...Object.values(actores).map(x=>x.reserva||0));
  if(marca)marca.style.paddingTop=max?max+"px":"";
}
function colocarGlobo(a,texto){
  const g=a.globo,margen=14;
  g.classList.remove("arriba");g.style.maxWidth="";g.style.removeProperty("--desp");
  const caja=areaVisible(a.raiz.parentElement),r=a.raiz.getBoundingClientRect();
  const libre=a.lado==="izq"?r.left-caja.left-margen:caja.right-r.right-margen;
  if(libre>=150){                                   // cabe a un lado: ancho recortado a lo que hay
    g.style.maxWidth=Math.min(240,Math.floor(libre))+"px";
    reservarArriba(a,0);return;
  }
  // No cabe a un lado: arriba de su cabeza, sin pasar a la mitad del hueco hacia el otro ni salirse del área.
  const otro=Object.values(actores).find(x=>x!==a);
  let ancho=Math.min(240,r.width+60);
  if(otro){const ro=otro.raiz.getBoundingClientRect();
           const hueco=a.lado==="izq"?ro.left-r.right:r.left-ro.right;
           ancho=Math.min(240,r.width+Math.max(0,hueco)-12);}
  ancho=Math.max(140,Math.min(ancho,caja.right-caja.left-2*margen));
  const centro=r.left+r.width/2;
  let desp=0;
  if(centro-ancho/2<caja.left+margen)desp=caja.left+margen-(centro-ancho/2);
  if(centro+ancho/2>caja.right-margen)desp=(caja.right-margen)-(centro+ancho/2);
  g.style.maxWidth=Math.floor(ancho)+"px";g.style.setProperty("--desp",Math.round(desp)+"px");
  g.classList.add("arriba");
  g.textContent=texto;const alto=g.offsetHeight;g.textContent="";   // se mide con el texto completo
  reservarArriba(a,alto+10);
}
function ocultarGlobo(a){a.globo.classList.remove("ver");reservarArriba(a,0);}
addEventListener("resize",()=>{for(const a of Object.values(actores))if(a.globo.classList.contains("ver"))colocarGlobo(a,a.globo.textContent);});
function escribirGlobo(a,texto,durMs){
  const total=String(texto||"").trim();if(!total){ocultarGlobo(a);return;}
  colocarGlobo(a,total);
  a.globo.textContent="";a.globo.classList.add("ver");
  const paso=Math.max(18,Math.min(90,durMs/Math.max(total.length,1)));
  let i=0;
  const tick=()=>{i=Math.min(total.length,i+2);a.globo.textContent=total.slice(0,i)+(i<total.length?"…":"");
                  a.globo.scrollTop=a.globo.scrollHeight;   // si dice mucho, se ven sus últimas líneas
                  if(i<total.length)a.timers.push(setTimeout(tick,paso*2));};
  tick();
}
let hablando=null,ultimaVida=Date.now();
// Lo que dicen también aparece en su globo del ESCRITORIO (ventanas flotantes de Mini-Clare y Mini Leon).
function globoEscritorio(quien,texto){
  const tk=window.matickApp?.state?.token,limpio=String(texto||"").replace(/\s+/g," ").trim().slice(0,240);
  if(!tk||!limpio)return;
  const [ruta,cuerpo]=quien==="Mini Leon"?["/v1/sala",{accion:"leon_escritorio",summary:limpio}]
                                          :["/v1/mascota/escritorio",{summary:limpio,options:[],options_kind:""}];
  fetch(ruta,{method:"POST",headers:{"Authorization":"Bearer "+tk,"Content-Type":"application/json"},body:JSON.stringify(cuerpo)}).catch(()=>{});
}
function alHablar(ev){
  const d=ev.detail||{};const quien=d.quien==="Mini Leon"?"Mini Leon":"Mini Clare";
  const otro=quien==="Mini Leon"?"Mini Clare":"Mini Leon";
  const a=actores[quien],b=actores[otro];if(!a||!b)return;
  if(d.fase==="inicio"){
    const g=d.gesto||inferir(d.texto);
    const dur=d.duracionMs||Math.min(14000,1400+String(d.texto||"").length*65);
    hablando=quien;ultimaVida=Date.now();
    globoEscritorio(quien,d.texto);
    limpiar(a);limpiar(b);quitarGestos(a);quitarGestos(b);
    a.raiz.classList.add("habla");
    gesto(quien,g,Math.min(dur,3200));
    a.timers.push(setTimeout(()=>{if(hablando===quien)a.raiz.classList.add("habla");},Math.min(dur,3200)+20));
    escribirGlobo(a,d.texto,dur);
    ocultarGlobo(b);
    b.raiz.classList.add("escucha");                  // el otro voltea, escucha y reacciona
    const r=REACCION[g]||"asentir";
    if(r!=="escuchar")b.timers.push(setTimeout(()=>{gesto(otro,r,1500,{reaccion:["reir","sorprenderse","celebrar","saludar"].includes(r)});
                                                    b.raiz.classList.add("escucha");},700+Math.random()*700));
    if(dur>5000)b.timers.push(setTimeout(()=>{gesto(otro,"asentir",1200,{reaccion:false});b.raiz.classList.add("escucha");},dur*0.6));
    if(d.sinVoz)a.timers.push(setTimeout(()=>alHablar({detail:{...d,fase:"fin"}}),dur));
  }else if(d.fase==="fin"){
    if(hablando===quien)hablando=null;
    a.raiz.classList.remove("habla");b.raiz.classList.remove("escucha");
    a.timers.push(setTimeout(()=>{if(hablando!==quien)ocultarGlobo(a);},1400));
    ultimaVida=Date.now();
  }
}
// Vida cuando nadie habla: respiran (CSS) y de vez en cuando se miran o hacen un gesto pequeño.
function vida(){
  if(hablando||reduced.matches||document.hidden||Date.now()-ultimaVida<7000)return;
  ultimaVida=Date.now();
  const quien=Math.random()<.5?"Mini Clare":"Mini Leon";
  const g=["mirar","mirar","asentir","pensar","saludar"][Math.floor(Math.random()*5)];
  if(g==="mirar"){const a=actores[quien];if(!a)return;a.raiz.classList.add("g-mirar");a.timers.push(setTimeout(()=>a.raiz.classList.remove("g-mirar"),1800));}
  else gesto(quien,g,1500,{reaccion:false});
}
window.addEventListener("matick:mascota-habla",alHablar);
setInterval(vida,2500);
if(!montar())   // la bienvenida aún no existe: montar en cuanto aparezca
  new MutationObserver((_,obs)=>{if(montar())obs.disconnect();}).observe(document.body,{childList:true,subtree:true});
window.matickEscena={gesto,inferir};
