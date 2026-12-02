import {markdownAHtml, markdownATexto} from "./markdown.mjs?v=20261109-excel";
import {buildChatPayload, applyChatResultIfCurrent, modelInventoryPresentation, modelReadiness, modelLoadFeedback, inventoryRequestIsCurrent, loginAttemptIsCurrent, resetForAuthenticatedSession, modelUnloadFeedback, createExclusiveAction} from "./chat_payload.mjs?v=20261118-freellmapi1";
import {mejorarTarjetas3D, abrirModalVisor3D} from "./visor3d.js?v=20261125-3d3";
import {crearLogoFamilia, inferirFamiliaTexto, inicializarExploradorHF} from "./explorar.js?v=20261121-explore2";
window.matickMarkdown = markdownAHtml;
const $ = id => document.getElementById(id);
const isPreferredLocalModel = model => model?.preferred===true;
const preferredLocalModelName = "Matick Gemma 4 E2B Mexicano v5 - Tal (Q5_K_M)";
const AUTOCOMPACT_UMBRAL = 5000;   // Morlet (2026-11-23): compacta al pasar 5,000 tokens
const AUTOCOMPACT_STORAGE_KEY = "matick-autocompact-v1";
const VOCES_NATURALES=[];   // voces neuronales de Mini Clare (GET /v1/voz)
const state = { token:"", models:[], provider:"", inventoryFresh:false, selected:"", lastModel:"", loadedInstances:[], tasks:[], view:"workspace", workMode:true, reasoningMode:true, workThink:true, workVision:true, workAttachments:[], chat:[], previousResponseId:null, conversationModel:null, chatEpoch:0, inventoryRequestId:0, taskRequestId:0, loginRequestId:0, profileRequestId:0, profileReady:false, cudaUpdate:null, securitySettings:{approval_mode:"automatic",sandbox_level:"low"} };
function autocompactActivo() {
  const preferencia=localStorage.getItem(AUTOCOMPACT_STORAGE_KEY);
  return preferencia===null||preferencia==="1";
}
function guardarAutocompact(activo) {
  localStorage.setItem(AUTOCOMPACT_STORAGE_KEY,activo?"1":"0");
}
function resetChatControls() {
  $("send-chat").disabled=false;
  $("home-send").disabled=false;
}
function showMessage(message) {
  $("toast").textContent = String(message);
  $("toast").classList.remove("hidden");
  window.clearTimeout(showMessage.timer);
  showMessage.timer = setTimeout(()=>$("toast").classList.add("hidden"),5500);
}
document.addEventListener("contextmenu",event=>{
  if(!event.target.closest("[data-matick-version]"))return;
  event.preventDefault();event.stopImmediatePropagation();
  showMessage("Morlet · Matick Studio LM v2.0 · 19 de noviembre de 2026");
},true);
function resolveDefaultModel() {
  return state.models.find(item => item.preferred && item.chat_supported !== false)
    || state.models.find(item => item.key === state.lastModel && item.chat_supported !== false)
    || state.models.find(item => /v5.*tal|e2b.*mexicano/i.test(String(item.name || item.relative_path || "")) && item.chat_supported !== false);
}
function updateLoadLastModelButton(busy = $("model-action-status")?.getAttribute("aria-busy") === "true") {
  const button=$("load-last-model");if(!button)return;
  const model=resolveDefaultModel();
  const emb=state.models.find(item=>item.type==="embedding"||/embeddinggemma/i.test(String(item.name||item.relative_path||"")));
  const ready=Boolean(state.token&&state.inventoryFresh&&state.provider==="llama.cpp-local"&&model);
  button.disabled=busy||!ready;button.setAttribute("aria-busy",String(!!busy)); // el ícono gira mientras carga
  const mainName=model?(model.name||model.key):preferredLocalModelName;
  const visName=model?.vision_projector?model.vision_projector.split("/").pop():"mmproj-Matick-Gemma-4-E2B-Mexicano-v5-Tal-Vision-BF16.gguf";
  const embName=emb?(emb.name||"embeddinggemma-2-Q8_0.gguf"):"embeddinggemma-2-Q8_0.gguf";
  // Predeterminados de Morlet (2026-11-23): principal con visión en GPU, Decisión en NPU y Embeddings en CPU.
  const summary=`Se van a cargar:\n1. ${mainName} con visión (GPU RTX 5060)\n2. Embedding Gemma 2 Typed Decision (NPU Intel AI Boost)\n3. Embedding Gemma 2 (CPU)`;
  button.title=ready?summary:
    !state.token?"Conecta Matick para cargar los modelos predeterminados":
    !state.inventoryFresh?"Espera a que Matick termine de consultar el catálogo":
    state.provider!=="llama.cpp-local"?"La carga directa está disponible con el motor local de Matick":
    "No se encontraron los modelos predeterminados en el catálogo local";
  const listEl=$("load-defaults-list");
  if(listEl&&model){
    listEl.replaceChildren();
    const items=[
      ["Principal + Visión: ", `${mainName}`, ` con visión (${visName}) · GPU RTX 5060`],
      ["Decisión: ", "Embedding Gemma 2 Typed Decision", " · NPU Intel AI Boost"],
      ["Embeddings: ", "Embedding Gemma 2", ` (${embName}) · CPU`]
    ];
    for(const [lbl,codeTxt,tail] of items){
      const li=document.createElement("li");
      const st=document.createElement("strong");st.textContent=lbl;
      const cd=document.createElement("code");cd.textContent=codeTxt.replace(/\.gguf\.gguf$/i,".gguf");
      li.append(st,cd,document.createTextNode(tail));
      listEl.append(li);
    }
  }
}
async function api(path, body=undefined, authToken=state.token) {
  if (!authToken) throw new Error("Conecta un token válido");
  const options = { method:body===undefined?"GET":"POST",
    headers:{Authorization:"Bearer "+authToken, Accept:"application/json"} };
  if (body!==undefined) { options.headers["Content-Type"]="application/json"; options.body=JSON.stringify(body); }
  let response;
  try {response=await fetch(path,options);} catch(error) {
    const detail=error instanceof Error&&error.message?": "+error.message:"";
    throw new Error("No se pudo conectar con Matick en "+path+detail+". Verifica que el servidor local siga abierto.");
  }
  let result={};
  try {result=await response.json();} catch {throw new Error("Matick devolvió una respuesta inválida");}
  if (!response.ok) throw new Error(result.error || "Error HTTP "+response.status);
  return result;
}
function view(name, workOverride=null) {
  if(name!=="settings")state.prevView=name;
  state.view=name;
  if(typeof workOverride==="boolean")state.workMode=workOverride;
  else if(name==="workspace")state.workMode=true;
  else if(name==="chat")state.workMode=false;
  for(const item of document.querySelectorAll(".view"))item.classList.toggle("hidden",item.id!=="view-"+name);
  for(const item of document.querySelectorAll(".nav, .rail-button, .mode-tab")){
    const selected=item.classList.contains("mode-tab")
      ? (item.dataset.view==="workspace"?(state.view==="workspace"||(state.view==="chat"&&state.workMode))
        :item.dataset.view==="chat"?(state.view==="chat"&&!state.workMode):item.dataset.view===state.view)
      : item.dataset.view===name;
    item.classList.toggle("active",selected);
    if(item.classList.contains("mode-tab")&&item.dataset.view)item.setAttribute("aria-pressed",String(selected));
    if((item.classList.contains("nav")||item.classList.contains("rail-button"))&&item.dataset.view)
      item.setAttribute("aria-current",selected?"page":"false");
  }
  const vistaTitulo={workspace:"Trabajo",chat:state.workMode?"Trabajo":"Chat",webview:"Vista previa web",models:"Modelos IA",motors:"Motores",tools:"Herramientas MCP",rags:"Conocimiento RAG",graffiti:"Graffiti",settings:"Configuración",office:"Office IA",diseno3d:"Diseño 3D",externos:"Mascota / API",openjarvis:"OpenJarvis",hermes:"Hermes",gemini:"Gemini Studio",reversa:"Reversa Studio",musica:"Música Studio IA","juegos-studio":"Creador de Juegos 3D",orquestador:"Orquestador IA","video-studio":"Video Studio IA",oficina:"Oficina de agentes"}[name]||"Trabajo";
  $("view-name").textContent=vistaTitulo;
  document.title="Morlet · Matick Studio LM v2.0 · "+vistaTitulo;
  if(name==="diseno3d")actualizarDiseno3D();
  if(name==="office")window.matickOffice?.actualizar?.();
  if(name==="motors"){refreshMotors(false);refreshMotoresReales(false);if(!state.learningRuntimeLoaded){state.learningRuntimeLoaded=true;refreshLearningRuntime(false);}window.matickJuegosIA?.refrescar?.();}
  if(name==="rags"&&!state.ragsLoaded){state.ragsLoaded=true;refreshRags(false).catch(()=>null);}
  if(name==="hermes")window.matickHermes?.actualizar?.();
  if(name==="gemini")window.matickGemini?.actualizar?.();
  if(name==="musica")window.matickMusica?.actualizar?.();
  if(name==="juegos-studio")window.matickJuegosStudio?.actualizar?.();
  if(name==="orquestador")window.matickOrquestador?.actualizar?.();
  if(name==="chat")window.matickBajarSiSigue?.($("conversation"));
  if(name==="models"&&$("hub-tab-descubrir")?.classList.contains("activa"))window.matickExplorar?.entrar?.();
  if(name==="settings"&&typeof showSettingsSection==="function")showSettingsSection(state.settingsSection||"general");
  updateComposerModes();
}
$("settings-close")?.addEventListener("click",()=>view(state.prevView||"workspace"));
document.addEventListener("keydown",ev=>{
  if((ev.ctrlKey||ev.metaKey)&&!ev.altKey&&!ev.shiftKey&&ev.key===","){
    ev.preventDefault();
    if(state.view==="settings")view(state.prevView||"workspace");
    else{view("settings");showSettingsSection(state.settingsSection||"general");}
  }
});
const approvalModeLabels={ask:"Pedir aprobación",smart:"Aprobar por mí",automatic:"Ejecutar automáticamente",full:"Acceso completo"};
function updateComposerModes(){
  const toggle=$("reasoning-toggle"),select=$("approval-mode"),note=$("composer-mode-note"),webBtn=$("chat-web-toggle");
  if(!toggle||!select||!note)return;
  if(webBtn){
    webBtn.hidden=Boolean(state.workMode||state.reasoningMode);
    const webOn=Boolean(state.chatWebSearch);
    webBtn.setAttribute("aria-pressed",String(webOn));
    webBtn.textContent=webOn?"🌐 Buscar web · activo":"🌐 Buscar web";
  }
  toggle.disabled=state.workMode;
  toggle.setAttribute("aria-pressed",String(state.reasoningMode));
  toggle.textContent=state.workMode?"⚙ Trabajo · herramientas activas":"⚙ Trabajo · "+(state.reasoningMode?"activado":"apagado");
  const gmLabel=typeof geminiNombreCorto==="function"?geminiNombreCorto(state.geminiModel):"Gemini";
  note.textContent=state.geminiMode
    ?(state.objetivoMode
      ?"✦ "+gmLabel+" + Objetivo activo para el siguiente mensaje."
      :(state.workMode||state.reasoningMode)
      ?"✦ "+gmLabel+" activo en Trabajo: responde con Google Gemini API y ejecuta herramientas reales del PC (sin exigir GGUF local)."
      :"✦ "+gmLabel+" activo en Chat: responde directo con Google Gemini API (sin exigir GGUF local). Activa Trabajo para herramientas.")
    :state.objetivoMode
    ?"Objetivo activo para el siguiente mensaje: trabajará por ciclos hasta completarlo."
    :state.workMode
    ?"Trabajo activo: herramientas locales, habilidades, embeddings, RAG y modelo de decisión al 100 %."
    :state.reasoningMode
    ?"Trabajo activado en este chat: herramientas locales, habilidades, embeddings y modelo de decisión listos."
    :state.chatWebSearch
    ?"Chat normal rápido + 🌐 Búsqueda en internet (solo lectura, sin herramientas del PC, embeddings ni modelo de decisión)."
    :"Chat normal ultra-rápido (sin herramientas del PC, habilidades, embeddings ni modelo de decisión). Activa «Buscar web» o «Trabajo» cuando lo necesites.";
  select.value=state.securitySettings?.approval_mode||"automatic";
}
document.querySelectorAll("[data-view]").forEach(button=>button.addEventListener("click",()=>{
  if(button.classList.contains("mode-tab") && button.dataset.view==="workspace" && state.chat.length)
    view("chat",true);
  else view(button.dataset.view);
}));
function renderizarGaleria3D(data){
  const box=$("design3d-gallery");if(!box)return;
  box.replaceChildren();
  const proyectos=Array.isArray(data?.proyectos)?data.proyectos:[];
  const herrs=Array.isArray(data?.herramientas)?data.herramientas:[];
  const head=document.createElement("div");head.className="design3d-gallery-head";
  const h2=document.createElement("h2");h2.textContent="Modelos 3D creados por Matick";
  const pill=document.createElement("span");pill.className="design3d-tools-pill";
  pill.textContent=herrs.length
    ? herrs.length+" herramienta"+(herrs.length===1?"":"s")+" 3D auto-creada"+(herrs.length===1?"":"s")+": "+herrs.slice(0,4).map(h=>h.nombre).join(", ")
    : "Motor 3D creativo listo · crea herramientas al vuelo";
  head.append(h2,pill);box.append(head);
  if(!proyectos.length){
    const vacio=document.createElement("p");vacio.className="design3d-note";
    vacio.textContent="Todavía no hay modelos en Descargas +\\Modelos 3D\\Blender. Pídele cualquiera en Trabajo o Chat.";
    box.append(vacio);return;
  }
  const grid=document.createElement("div");grid.className="design3d-projects-grid";
  for(const p of proyectos){
    const esFc=p.programa==="freecad";
    const pref=esFc?"/app/freecad":"/app/blender";
    const card=document.createElement("article");card.className="design3d-proj-card";
    if(p.vista){
      const img=document.createElement("img");img.className="design3d-proj-thumb";
      img.src=pref+"/"+p.carpeta+"/"+p.vista;img.alt=p.titulo||"Vista previa 3D";img.loading="lazy";
      card.append(img);
    }
    const tit=document.createElement("strong");tit.textContent=p.titulo||p.carpeta;
    const info=document.createElement("small");
    const bits=[];
    if(esFc)bits.push("FreeCAD");
    if(p.objetos)bits.push(p.objetos+(esFc?" pzas":" obj"));
    if(p.vertices)bits.push(Number(p.vertices).toLocaleString("es-MX")+" vért");
    if(p.bbox_mm&&p.bbox_mm.x&&p.bbox_mm.y&&p.bbox_mm.z)
      bits.push(`${Number(p.bbox_mm.x).toFixed(0)}×${Number(p.bbox_mm.y).toFixed(0)}×${Number(p.bbox_mm.z).toFixed(0)} mm`);
    else if(Array.isArray(p.dimensiones)&&p.dimensiones.length>=3&&p.modo!=="2d")
      bits.push(p.dimensiones.slice(0,3).map(v=>Number(v).toFixed(2)).join("×")+" m");
    if(p.fecha)bits.push(p.fecha);
    info.textContent=bits.join(" · ");
    const acc=document.createElement("div");acc.className="design3d-proj-actions";
    const bVer=document.createElement("button");bVer.type="button";bVer.className="m3d-btn m3d-btn-primary";
    bVer.textContent=p.glb?"🧊 Ver 3D":"👁 Ver";
    bVer.addEventListener("click",()=>abrirModalVisor3D(p));
    const bBl=document.createElement("button");bBl.type="button";bBl.className="m3d-btn";bBl.textContent=esFc?"📐 FreeCAD":"🟠 Blender";
    bBl.addEventListener("click",async()=>{
      const r=await fetch(pref+"/abrir/"+p.carpeta,{headers:{Accept:"application/json"}}).catch(()=>null);
      const d=r?await r.json().catch(()=>({})):{};
      $("design3d-note").textContent=d.mensaje||(esFc?"Abriendo proyecto en FreeCAD…":"Abriendo proyecto en Blender…");
    });
    const bDir=document.createElement("button");bDir.type="button";bDir.className="m3d-btn";bDir.textContent="📁 Carpeta";
    bDir.addEventListener("click",async()=>{
      const r=await fetch(pref+"/carpeta/"+p.carpeta,{headers:{Accept:"application/json"}}).catch(()=>null);
      const d=r?await r.json().catch(()=>({})):{};
      $("design3d-note").textContent=d.mensaje||"Carpeta abierta.";
    });
    acc.append(bVer,bBl,bDir);
    card.append(tit,info,acc);grid.append(card);
  }
  box.append(grid);
}
function pintarMemoria3D(mem){
  const el=$("d3d-memoria-txt");if(!el)return;
  if(!mem){el.textContent="🧠 Memoria Evolutiva 3D: lista para aprender de tus diseños Blender y FreeCAD.";return;}
  const nm=mem.nivel_maestria||{};
  const partes=[];
  if(nm.etiqueta)partes.push(`Nivel ${nm.etiqueta} (${nm.promedio||0}/100)`);
  if(mem.total_proyectos)partes.push(`${mem.total_proyectos} modelos`);
  const cats=(mem.categorias_favoritas||[]).slice(0,2).map(x=>x.nombre);
  if(cats.length)partes.push(cats.join(", "));
  const mats=(mem.materiales_favoritos||[]).slice(0,2);
  if(mats.length)partes.push(mats.join(", "));
  const lecs=(mem.lecciones_blender||0)+(mem.lecciones_freecad||0);
  if(lecs)partes.push(`${lecs} lecciones técnicas`);
  el.textContent=partes.length
    ? "🧠 Memoria Evolutiva 3D: "+partes.join(" · ")
    : "🧠 Memoria Evolutiva 3D: pide «hazme un modelo 3D» o pulsa Sorpréndeme 3D.";
}
function lanzarEnChat(texto){
  const msg=String(texto||"").trim();if(!msg)return;
  view("chat",true);
  const inp=$("prompt"),form=$("chat-form");
  if(inp&&form){inp.value=msg;inp.focus();form.requestSubmit();}
}
async function actualizarDiseno3D(){
  try {
    const [data,proys]=await Promise.all([api("/v1/diseno-3d"),api("/v1/diseno-3d/proyectos").catch(()=>null)]);
    for(const item of data.herramientas||[]){
      const status=$("design3d-"+item.id+"-status");
      if(status)status.textContent=item.instalado?"Disponible · versión "+item.version:"No encontrado en la carpeta de Matick";
      const boton=document.querySelector('[data-open-3d="'+item.id+'"]');if(boton)boton.disabled=!item.instalado;
    }
    if(proys){
      renderizarGaleria3D(proys);
      pintarMemoria3D(proys.memoria||null);
    }else{
      api("/v1/diseno-3d/memoria").then(r=>pintarMemoria3D(r?.memoria)).catch(()=>{});
    }
    $("design3d-note").textContent="Las aplicaciones se abren en su propia ventana; los programas portátiles están en la carpeta de Matick.";
  }catch(error){
    $("design3d-note").textContent="Conecta Matick para consultar las aplicaciones: "+error.message;
  }
}
$("d3d-sorprendeme-btn")?.addEventListener("click",()=>lanzarEnChat("Sorpréndeme con un modelo 3D usando mi memoria 3D"));
$("d3d-sorprendeme-cad-btn")?.addEventListener("click",()=>lanzarEnChat("Sorpréndeme con una pieza CAD en FreeCAD usando mi memoria 3D"));
$("d3d-memoria-limpiar")?.addEventListener("click",async()=>{
  try{
    const r=await api("/v1/diseno-3d/memoria",{accion:"limpiar"});
    pintarMemoria3D(r?.memoria);
    $("design3d-note").textContent=r?.mensaje||"Memoria 3D reiniciada.";
  }catch(error){
    $("design3d-note").textContent="No pude reiniciar la memoria 3D: "+error.message;
  }
});
for(const boton of document.querySelectorAll("[data-open-3d]"))boton.addEventListener("click",async()=>{
  const herramienta=(boton.getAttribute("data-open-3d")||boton.dataset["open-3d"]||"").trim();
  if(!herramienta){$("design3d-note").textContent="No pude abrir la aplicación: herramienta sin identificador.";return;}
  boton.disabled=true;
  try{const data=await api("/v1/diseno-3d/abrir",{herramienta});$("design3d-note").textContent=data.aviso||("Abriendo "+herramienta+"…");}
  catch(error){$("design3d-note").textContent="No pude abrir la aplicación: "+error.message;}
  finally{boton.disabled=false;}
});
// Nube carga la experiencia pública de texto dentro del Navegador de Matick.
const nubeMatick=document.getElementById("nube-matick");
const nubeCloud=document.getElementById("nube-nav");
if(nubeMatick){nubeMatick.textContent="Nube IA";nubeMatick.setAttribute("aria-label","Abrir ChatGPT y Google AI Studio en el navegador persistente de Matick");nubeMatick.title="Abrir o recuperar tus sesiones guardadas de ChatGPT y Google AI Studio";}
if(nubeCloud){nubeCloud.setAttribute("aria-label","Abrir Nube Cloud en Hugging Face");nubeCloud.title="Abre la versión alojada de Matick Nube";}
for(const boton of document.querySelectorAll("[data-externo]")){
  boton.addEventListener("click",()=>{
    const destino=boton.dataset.externo;
    if(boton.id==="nube-matick"){
      window.matickMostrarPanel?.();
      window.dispatchEvent(new Event("matick:mostrar-panel"));
      document.querySelector('[data-rt="nav"]')?.click();
      if(window.matickAbrirPestana){
        window.matickAbrirPestana("https://chatgpt.com/");
        setTimeout(()=>window.matickAbrirPestana("https://aistudio.google.com/prompts/new_chat"),500);
      }else{
        window.open("https://chatgpt.com/","_blank","noopener");
        window.open("https://aistudio.google.com/prompts/new_chat","_blank","noopener");
      }
      return;
    }
    if(boton.id==="nube-nav"){
      if(window.matickAbrirPestana)window.matickAbrirPestana(destino);
      else window.open(destino,"_blank","noopener");
      window.matickMostrarPanel?.();
      window.dispatchEvent(new Event("matick:mostrar-panel"));
      document.querySelector('[data-rt="nav"]')?.click();
      return;
    }
    window.open(destino,"_blank","noopener");
  });
}
function opcionesTelefono(){
  return {codec:$("link-telefono-codec")?.value||$("telefono-codec")?.value||"h264",
    teclado:localStorage.getItem("matick-link-teclado")==="uhid"?"uhid":"sdk",
    portapapeles:localStorage.getItem("matick-link-portapapeles")!=="false",
    conexion:$("link-telefono-conexion")?.value||localStorage.getItem("matick-link-conexion")||"wifi",
    direccion:$("link-telefono-ip")?.value.trim()||localStorage.getItem("matick-link-telefono-ip")||"",
    puerto:$("link-telefono-puerto")?.value||localStorage.getItem("matick-link-telefono-puerto")||"5555",
    puerto_emparejar:$("link-telefono-puerto-emparejar")?.value||"",
    codigo_emparejar:$("link-telefono-codigo")?.value.trim()||""};
}
async function abrirTelefonoPc(){
  const codigo=$("link-telefono-codigo");
  const puertoEmparejar=$("link-telefono-puerto-emparejar");
  try{
    const r=await api("/v1/telefono/abrir",opcionesTelefono());
    showMessage(r.aviso||"Abriendo el teléfono…");
  }catch(error){showMessage("No pude abrir el teléfono: "+error.message);}
  finally{if(codigo)codigo.value="";if(puertoEmparejar)puertoEmparejar.value="";}
}
$("telefono-pc")?.addEventListener("click",async()=>{
  const boton=$("telefono-pc");
  boton.disabled=true;
  try { await abrirTelefonoPc(); }
  finally { boton.disabled=false; }
});
for(const boton of document.querySelectorAll(".ojo-boton")){
  boton.addEventListener("click",async()=>{
    if(boton.disabled)return;
    boton.disabled=true;
    try{await api("/v1/ojo-de-dios/abrir",{});showMessage("Abriendo Ojo de Dios…");}
    catch(error){showMessage("No se pudo abrir Ojo de Dios: "+error.message);}
    finally{boton.disabled=false;}
  });
  boton.addEventListener("contextmenu",event=>{
    event.preventDefault();
    showMessage("Ojo de Dios");
  });
}
async function abrirManguito(){
  try{const r=await api("/v1/manguito/abrir",{});showMessage(r.aviso||"Abriendo Manguito…");}
  catch(error){showMessage("No pude abrir Manguito: "+error.message);}
}
for(const boton of document.querySelectorAll(".manguito-boton"))boton.addEventListener("click",abrirManguito);
async function abrirOpenJarvis(){
  try{const r=await api("/v1/openjarvis/abrir",{modo:"chat"});showMessage(r.aviso||"Abriendo OpenJarvis…");}
  catch(error){showMessage("No pude abrir OpenJarvis: "+error.message);}
}
for(const boton of document.querySelectorAll(".openjarvis-boton"))boton.addEventListener("click",abrirOpenJarvis);
const CFG_SVG={
  general:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.08a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.08a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z"/></svg>',
  apariencia:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 3v18"/><path d="M12 12a4.5 4.5 0 0 0 0-9"/></svg>',
  sistema:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 1v3M15 1v3M9 20v3M15 20v3M20 9h3M20 14h3M1 9h3M1 14h3"/></svg>',
  chat:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
  voz:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><path d="M12 19v3"/></svg>',
  mascota:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="4" r="2"/><circle cx="18" cy="8" r="2"/><circle cx="20" cy="16" r="2"/><path d="M9 10a5 5 0 0 1 5 5v3.5a3.5 3.5 0 0 1-6.84 1.045Q6.52 17.48 4.46 16.84A3.5 3.5 0 0 1 5.5 10Z"/></svg>',
  navegador:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg>',
  computadora:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m4 4 7.07 17 2.51-7.39L21 11.07z"/></svg>',
  atajos:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="5" width="20" height="14" rx="2"/><path d="M6 9h.01M10 9h.01M14 9h.01M18 9h.01M7 13h10"/></svg>',
  api:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="m8 10 2 2-2 2M13 14h3"/></svg>',
  remoto:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.55a11 11 0 0 1 14.08 0"/><path d="M8.53 16.11a6 6 0 0 1 6.95 0"/><circle cx="12" cy="19.5" r="1"/></svg>',
  maticklink:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2.5" y="4" width="12" height="10" rx="2"/><path d="M5.5 17h6M8.5 14v3"/><rect x="16.5" y="7" width="5" height="11" rx="1.2"/></svg>',
  conexiones:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/></svg>',
  agentes:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="8" width="14" height="11" rx="2.5"/><path d="M12 8V4M9.5 13h.01M14.5 13h.01M9.5 16h5"/></svg>',
  modelos:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2 2 7l10 5 10-5-10-5Z"/><path d="m2 17 10 5 10-5"/><path d="m2 12 10 5 10-5"/></svg>',
  motores:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2 5 13h6l-1 9 9-12h-6z"/></svg>',
  camara:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>',
  matickcode:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m16 18 6-6-6-6M8 6l-6 6 6 6"/></svg>',
  seguridad:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/></svg>',
  datos:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.66 3.58 3 8 3s8-1.34 8-3V5"/><path d="M4 12c0 1.66 3.58 3 8 3s8-1.34 8-3"/></svg>',
  registros:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/></svg>',
  acerca:'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 16v-4M12 8h.01"/></svg>'
};
const settingSections=[
  {id:"general",label:"General",desc:"Preferencias globales y actualizaciones de esta copia portable.",group:"",keys:"actualizaciones version github inicio"},
  {id:"apariencia",label:"Apariencia",desc:"Tema visual, tipografía de código y densidad de pasos.",group:"",badge:"Nuevo",keys:"tema claro oscuro colores fuente codigo pasos"},
  {id:"sistema",label:"Sistema",desc:"Estado del equipo, energía y avisos cuando Matick termina.",group:"",keys:"pc activa bateria windows runtime hardware energia"},
  {id:"chat",label:"Chat",desc:"Estilo de respuestas, sugerencias y comportamiento del chat.",group:"",keys:"conversacion estilo salida sugerencias resumen prompts"},
  {id:"voz",label:"Voz",desc:"Voces naturales, velocidad y lectura automática.",group:"",keys:"audio tts dalia piper hablar lectura micrófono microfono mic entrada dictado notas de voz live reconocimiento"},
  {id:"mascota",label:"Mini-Clare",desc:"Tamaño, globos, barra compacta y presencia en el escritorio.",group:"",keys:"clare mascota flotante animacion"},
  {id:"navegador",label:"Navegador",desc:"Control del navegador integrado y sitios permitidos sin preguntar.",group:"",keys:"web sitios internet paginas permisos"},
  {id:"computadora",label:"Uso de la computadora",desc:"Administra cómo usan los modelos otras aplicaciones en esta computadora.",group:"",badge:"Nuevo",titleBadge:"BETA",keys:"escritorio local mouse teclado uitars showui omniparser apunta apps bloqueadas permitidas navegador"},
  {id:"atajos",label:"Atajos",desc:"Combinaciones de teclado activas en Matick Studio LM.",group:"",keys:"teclado ctrl esc comandos"},
  {id:"api",label:"API",desc:"Servidor local OpenAI-compatible, clave y prueba SSE en vivo.",group:"Conexiones",keys:"8787 token clave curl openai stream"},
  {id:"remoto",label:"Remoto y LAN",desc:"Enlace con Morlet Reloj por Wi-Fi, Tailscale y tu celular.",group:"Conexiones",keys:"lan tailscale tunel reloj telefono"},
  {id:"maticklink",label:"Matick Link",desc:"Transmisión de pantalla, visor scrcpy y ADB inalámbrico.",group:"Conexiones",keys:"scrcpy adb codec h264 hevc av1 portapapeles"},
  {id:"conexiones",label:"Conexiones",desc:"Office IA, Diseño 3D, Manguito y conectores activos.",group:"Conexiones",keys:"office genoffice hermesoffice officecli blender freecad manguito conectores"},
  {id:"agentes",label:"Agentes",desc:"Sub-Agentes en paralelo, habilidades, Hermes, OpenJarvis y MCP.",group:"Conexiones",keys:"subagentes mcp hermes openjarvis habilidades"},
  {id:"modelos",label:"Modelos",desc:"FreeLLMAPI, Embedding Gemma 2, Decisión NPU/GPU, UI-TARS, ShowUI-2B y OmniParser.",group:"Modelos y hardware",keys:"freellmapi embedding npu gpu decision karpo uitars showui omniparser"},
  {id:"motores",label:"Motores",desc:"Matick.cpp (Colibrì NVMe + CUDA-Turbo) y gestor de paquetes.",group:"Modelos y hardware",keys:"matick llama colibri nvme cuda vulkan paquetes"},
  {id:"camara",label:"Cámaras",desc:"Cámara Web USB principal y cámara de vigilancia Steren ONVIF.",group:"Modelos y hardware",keys:"webcam steren onvif vigilancia rostro micrófono microfono mic audio"},
  {id:"rendimiento",label:"Rendimiento y telemetría",desc:"Núcleos de CPU para todo Matick, telemetría local y fallos recientes.",group:"Modelos y hardware",badge:"Nuevo",keys:"cpu nucleos hilos procesador telemetria fallos errores eficiencia rendimiento procesos manguito"},
  {id:"revision",label:"Revisión de código",desc:"Explora el código de una carpeta local por lenguaje.",group:"Programación",keys:"code review navegación java javascript kotlin latex python rust swift typescript"},
  {id:"matickcode",label:"Matick Code",desc:"Panel completo de sesiones, código, navegador y Morlet Reloj.",group:"Modelos y hardware",keys:"codigo terminal flujos"},
  {id:"seguridad",label:"Seguridad",desc:"Nivel de permisos, aislamiento y acceso completo a herramientas.",group:"Datos y acceso",keys:"permisos aprobacion sandbox cuentas acceso"},
  {id:"datos",label:"Datos y biblioteca",desc:"Ubicación de RAGs, modelos, Office IA y perfil local.",group:"Datos y acceso",keys:"rags biblioteca perfil carpeta almacenamiento"},
  {id:"registros",label:"Registros",desc:"Actividad reciente en vivo, monitor de API y carpeta de logs.",group:"Datos y acceso",keys:"logs monitor diagnostico errores"},
  {id:"acerca",label:"Acerca de",desc:"Versión v2.0, hardware del ecosistema y ficha de Matick.",group:"Datos y acceso",keys:"version morlet repositorio creditos"}
];
function renderRevision(body) {
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }
  const languages = {Java:["java"],JavaScript:["js","mjs","cjs","jsx"],Kotlin:["kt","kts"],LaTeX:["tex","sty","cls"],Python:["py","pyi"],Rust:["rs"],Swift:["swift"],TypeScript:["ts","tsx","mts","cts"]};

  // --- Tarjeta 1: Lenguajes activos ---
  const cardLang = el("div","settings-card rev-card");
  cardLang.append(
    el("div","settings-group-title","Lenguajes incluidos en la revisión"),
    el("p","hint","Activa o desactiva qué extensiones se filtran al explorar carpetas de código.")
  );
  const langGrid = el("div","rev-lang-grid");
  const files = document.createElement("input");
  files.type = "file";
  files.className = "rev-file-input";
  files.setAttribute("webkitdirectory","");
  files.setAttribute("aria-label","Seleccionar carpeta del proyecto");
  const list = document.createElement("select");
  list.className = "rev-file-list";
  list.size = 8;
  list.setAttribute("aria-label","Archivos del proyecto");
  const preview = el("pre","rev-code-preview","Selecciona una carpeta para previsualizar el código fuente.");
  let selection = [];
  let revision = 0;
  async function read() {
    const id = ++revision;
    const file = selection[list.selectedIndex];
    preview.textContent = file ? "Leyendo archivo…" : "Selecciona un archivo de la lista.";
    if (!file) return;
    try {
      const content = await file.slice(0,128000).text();
      if (id === revision) preview.textContent = content + (file.size > 128000 ? "\nVista previa recortada." : "");
    } catch { if (id === revision) preview.textContent = "No se pudo leer el archivo."; }
  }
  function filter() {
    const extensions = new Set(Object.entries(languages).filter(([name]) => localStorage.getItem("revision-"+name)!=="off").flatMap(([,ext]) => ext));
    selection = Array.from(files.files).filter(f => extensions.has(f.name.split(".").pop().toLowerCase()));
    list.replaceChildren();
    for (const f of selection) list.add(new Option(f.webkitRelativePath));
    if (selection.length) list.selectedIndex = 0;
    read();
  }
  for (const name of Object.keys(languages)) {
    const chip = el("label","rev-lang-chip");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.setAttribute("role","switch");
    input.checked = localStorage.getItem("revision-"+name)!=="off";
    input.onchange = () => { localStorage.setItem("revision-"+name,input.checked?"on":"off"); filter(); };
    chip.append(input, el("span","",name));
    langGrid.append(chip);
  }
  cardLang.append(langGrid);

  // --- Tarjeta 2: Explorador de carpeta ---
  const cardDir = el("div","settings-card rev-card");
  cardDir.append(el("div","settings-group-title","Explorador de proyecto"));
  const pickerRow = el("div","rev-picker-row");
  const btnPick = el("button","cfg-pill-btn","📂 Elegir carpeta del proyecto");
  btnPick.type = "button";
  btnPick.onclick = () => files.click();
  const dirCount = el("span","hint","Sin carpeta cargada");
  files.onchange = () => { filter(); dirCount.textContent = selection.length + " archivo(s) encontrados"; };
  list.onchange = read;
  pickerRow.append(btnPick, dirCount, files);
  const split = el("div","rev-code-split");
  split.append(list, preview);
  cardDir.append(pickerRow, split);

  // --- Tarjeta 3: Repositorio Git ---
  const cardGit = el("div","settings-card rev-card");
  cardGit.append(el("div","settings-group-title","Repositorio Git local"));
  const repo = el("input", "cfg-inline-input rev-full-input");
  repo.placeholder = "Ruta local del repositorio (ej. C:\\IA\\Matick Studio LM)";
  repo.setAttribute("aria-label", repo.placeholder);
  repo.value = localStorage.getItem("revision-repositorio") || "";
  const actions = el("div", "settings-actions");
  const output = el("pre", "rev-code-preview rev-git-out", "Ejecuta una consulta Git para ver el estado del repositorio.");
  let request = 0;
  for (const [key, label] of Object.entries({estado:"Estado Git", cambios:"Cambios", preparados:"Preparados", worktrees:"Worktrees", hooks:"Hooks"})) {
    const button = el("button", "cfg-pill-btn", label);
    button.type = "button";
    button.onclick = async () => {
      const id = ++request;
      const path = repo.value.trim();
      output.textContent = "Consultando…";
      try {
        const result = await api("/v1/revision/git", {ruta:path, accion:key});
        if (id !== request) return;
        localStorage.setItem("revision-repositorio", path);
        output.textContent = result.texto || "Sin resultados.";
      } catch (error) { if (id === request) output.textContent = error.message; }
    };
    actions.append(button);
  }
  cardGit.append(repo, actions, output);

  // --- Tarjeta 4: Integraciones de revisión ---
  const cardGoogle = el("div","settings-card rev-card");
  cardGoogle.append(el("div","settings-group-title","Revisión asistida y búsqueda"));
  const google = el("div","rev-search-bar");
  const drive = el("button","cfg-pill-btn","Conectar Google Drive");
  const gemini = el("button","primary","✦ Revisar en Gemini");
  const search = el("input","cfg-inline-input");
  search.type = "search";
  search.placeholder = "Consulta técnica para Google…";
  search.setAttribute("aria-label",search.placeholder);
  const buscar = el("button","cfg-pill-btn","Buscar");
  for (const button of [drive,gemini,buscar]) button.type = "button";
  drive.onclick = () => window.dispatchEvent(new Event("matick:abrir-drive"));
  gemini.onclick = () => {
    const file = selection[list.selectedIndex];
    if (file && !preview.textContent) { showMessage("Espera a que cargue la vista previa."); return; }
    const prompt = document.getElementById("gm-texto");
    if (file && prompt && !prompt.value.trim()) {
      prompt.value = "Revisa este fragmento de " + file.name + " y sugiere correcciones.\n\n" + preview.textContent;
      prompt.dispatchEvent(new Event("input",{bubbles:true}));
    }
    document.getElementById("gemini-sidebar")?.click();
    prompt?.focus();
  };
  function buscarConsulta() {
    if (search.value.trim()) window.open("https://www.google.com/search?q="+encodeURIComponent(search.value.trim()),"_blank","noopener");
    else search.focus();
  }
  buscar.onclick = buscarConsulta;
  search.onkeydown = event => { if(event.key === "Enter"){event.preventDefault();buscarConsulta();} };
  google.append(gemini, drive, search, buscar);
  cardGoogle.append(google);

  body.append(cardLang, cardDir, cardGit, cardGoogle);
}
const settingAliases={perfil:"datos",cuentas:"seguridad",biblioteca:"datos",manguito:"conexiones"};
const settingsLinks=$("settings-links");
{
  let lastGroup="";
  for(const sec of settingSections){
    if(sec.group&&sec.group!==lastGroup){
      const hdr=document.createElement("div");hdr.className="settings-nav-group";hdr.dataset.group=sec.group;hdr.textContent=sec.group;
      settingsLinks.append(hdr);lastGroup=sec.group;
    }
    const button=document.createElement("button");button.type="button";button.className="settings-link";
    button.dataset.settingsSection=sec.id;button.dataset.group=sec.group||"";
    button.dataset.searchText=(sec.label+" "+sec.desc+" "+(sec.keys||"")).toLocaleLowerCase("es-MX");
    const ico=document.createElement("span");ico.className="settings-link-ico";ico.setAttribute("aria-hidden","true");ico.innerHTML=CFG_SVG[sec.id]||CFG_SVG.general;
    const lbl=document.createElement("span");lbl.className="settings-link-label";lbl.textContent=sec.label;
    button.append(ico,lbl);
    if(sec.badge){const bd=document.createElement("span");bd.className="settings-nav-badge";bd.textContent=sec.badge;button.append(bd);}
    button.addEventListener("click",()=>showSettingsSection(sec.id));
    settingsLinks.append(button);
  }
}
$("matick-link-nav")?.addEventListener("click",()=>{view("settings");showSettingsSection("maticklink");});
$("matick-link-rail")?.addEventListener("click",()=>{view("settings");showSettingsSection("maticklink");});
function settingsRow(label,value,detail=""){
  const row=document.createElement("div");row.className="setting-row";
  const copy=document.createElement("div");const title=document.createElement("strong");title.textContent=label;copy.append(title);
  if(detail){const note=document.createElement("small");note.textContent=detail;copy.append(note);}
  const stateLabel=document.createElement("span");stateLabel.className="setting-value";stateLabel.textContent=value;row.append(copy,stateLabel);return row;
}
const sensitiveActions=new Set(["model.load","model.unload","model.download","app.update.download","app.update.install","cuda.update","learning-runtime.update","app.shutdown","rag.prompt.update","motores.gestionar","motores.llama.install","motores.llama.usar","motores.llama.cambiar"]);
function securityActionNeedsApproval(action){
  const mode=state.securitySettings?.approval_mode||"automatic";
  return mode==="ask"||(mode==="smart"&&sensitiveActions.has(action));
}
// Diálogo propio de Matick (el de window.confirm muestra la dirección 127.0.0.1:8787 y no se puede cambiar).
function pedirAprobacion(texto){
  return new Promise(resolve=>{
    const velo=document.createElement("div");velo.className="matick-velo";
    velo.innerHTML='<div class="matick-dialogo" role="dialog" aria-modal="true" aria-labelledby="matick-dialogo-titulo"><div class="matick-dialogo-titulo" id="matick-dialogo-titulo">Matick Studio LM dice</div><p class="matick-dialogo-texto"></p><div class="matick-dialogo-botones"><button type="button" class="ghost" data-r="0">Cancelar</button><button type="button" class="primary" data-r="1">Aceptar</button></div></div>';
    velo.querySelector(".matick-dialogo-texto").textContent=texto;
    const cerrar=valor=>{velo.remove();document.removeEventListener("keydown",alTeclear);resolve(valor);};
    const alTeclear=e=>{if(e.key==="Escape")cerrar(false);};
    velo.addEventListener("click",e=>{if(e.target===velo){cerrar(false);return;}const b=e.target.closest("button[data-r]");if(b)cerrar(b.dataset.r==="1");});
    document.addEventListener("keydown",alTeclear);
    document.body.append(velo);
    velo.querySelector('button[data-r="1"]').focus();
  });
}
async function secureAction(path,payload,action,label,{alwaysAsk=false}={}){
  if(state.securitySettings?.sandbox_level==="high")throw new Error("El aislamiento estricto está activo: cambia a Compatible para permitir acciones que modifican datos.");
  const required=securityActionNeedsApproval(action);
  if((required||alwaysAsk)&&!(await pedirAprobacion("Matick solicita tu aprobación para: "+label+". ¿Permitir esta acción?")))
    throw new Error("Acción cancelada; no se ejecutó.");
  // Si la persona aceptó el diálogo, la aprobación viaja con la petición (en modo «inteligente» el servidor la exige).
  return api(path,{...payload,...((required||alwaysAsk)?{security_approval:true}:{})});
}
async function refreshSecuritySettings(){
  if(!state.token)return;
  const saved=await api("/v1/security/settings");
  state.securitySettings={approval_mode:saved.approval_mode,sandbox_level:saved.sandbox_level};
  updateComposerModes();
  return saved;
}
function showSecuritySettings(){
  const body=$("settings-body"),card=document.createElement("div");card.className="settings-card";
  card.innerHTML='<div class="settings-group-title">Permisos para acciones de Matick</div><div class="security-options"><label class="security-option"><input type="radio" name="security-mode" value="ask"><span class="security-symbol" aria-hidden="true">✋</span><span class="security-copy"><strong>Pedir aprobación</strong><small>Pregunta antes de cada acción de escritura o ejecución.</small></span><span class="security-switch" aria-hidden="true"></span></label><label class="security-option"><input type="radio" name="security-mode" value="smart"><span class="security-symbol" aria-hidden="true">◇</span><span class="security-copy"><strong>Aprobar por mí</strong><small>La IA revisa acciones delicadas; si duda o no está disponible, pide aprobación manual.</small></span><span class="security-switch" aria-hidden="true"></span></label><label class="security-option"><input type="radio" name="security-mode" value="automatic"><span class="security-symbol" aria-hidden="true">✳</span><span class="security-copy"><strong>Ejecutar automáticamente</strong><small>Ejecuta acciones compatibles dentro de la carpeta permitida; bloquea acciones destructivas y del sistema.</small></span><span class="security-switch" aria-hidden="true"></span></label><label class="security-option"><input type="radio" name="security-mode" value="full"><span class="security-symbol" aria-hidden="true">⬡</span><span class="security-copy"><strong>Acceso completo a herramientas compatibles</strong><small>Automatiza las herramientas de Matick dentro de la carpeta permitida. Conserva límites destructivos, del sistema operativo y UAC; no da acceso de administrador.</small></span><span class="security-switch" aria-hidden="true"></span></label></div><div class="settings-group-title">Aislamiento de acciones</div><div class="security-options"><label class="security-option"><input type="radio" name="security-sandbox" value="low"><span class="security-symbol" aria-hidden="true">▱</span><span class="security-copy"><strong>Compatible</strong><small>Permite herramientas según su política. Matick Code ejecuta código con los permisos de Windows del usuario; no hay aislamiento del sistema.</small></span><span class="security-switch" aria-hidden="true"></span></label><label class="security-option"><input type="radio" name="security-sandbox" value="high"><span class="security-symbol" aria-hidden="true">⬡</span><span class="security-copy"><strong>Estricto · solo lectura</strong><small>Bloquea herramientas de acción del chat y Matick Code; permite búsqueda de archivos. No es una máquina virtual.</small></span><span class="security-switch" aria-hidden="true"></span></label></div><div class="settings-actions"><button type="button" class="ghost" id="security-refresh">Actualizar estado</button><button type="button" class="primary" id="security-save">Guardar seguridad</button></div><p id="security-save-status" class="hint" role="status" aria-live="polite"></p>';
  body.append(card);
  const status=document.createElement("div");status.className="settings-card";status.innerHTML='<div class="settings-group-title">Esta computadora</div><div class="security-runtime-row"><span><strong>Python</strong><small>Runtime integrado; el código solo se ejecuta mediante herramientas MCP autorizadas.</small></span><span class="setting-value" id="security-python">Consultando…</span></div><div class="security-runtime-row"><span><strong>Comandos</strong><small>Disponibles mediante shell_ejecutar, con límites MCP y raíz de Matick.</small></span><span class="setting-value" id="security-terminal">Consultando…</span></div><div class="security-runtime-row"><span><strong>Aislamiento del sistema</strong><small>El aislamiento de Windows no está configurado por Matick; UAC sigue aplicando.</small></span><span class="setting-value" id="security-sandbox-system">Consultando…</span></div><div class="security-runtime-row"><span><strong>Herramientas MCP</strong><small>Se inician bajo demanda desde la carpeta portable.</small></span><span class="setting-value" id="security-mcp">Consultando…</span></div>';
  body.append(status);
  const fill=async()=>{
    if(!state.token){$("security-save-status").textContent="Conecta la sesión local para leer o cambiar estos ajustes.";$("connect-button").focus();return;}
    const saved=await refreshSecuritySettings();
    for(const input of document.querySelectorAll('input[name="security-mode"]'))input.checked=input.value===saved.approval_mode;
    for(const input of document.querySelectorAll('input[name="security-sandbox"]'))input.checked=input.value===saved.sandbox_level;
    $("security-python").textContent=saved.python?.version||"Entorno de ejecución integrado";
    $("security-terminal").textContent=saved.terminal?.available?"Disponible":"No disponible";
    $("security-sandbox-system").textContent=saved.system_sandbox?.available?"Activo":"No configurado";
    $("security-mcp").textContent=saved.mcp_execution?.started?"En ejecución":saved.mcp_execution?.available?"Listo · inicio bajo demanda":"No disponible";
    $("security-save-status").textContent="Estado leído de la configuración local de Matick.";
  };
  $("security-refresh").onclick=()=>fill().catch(error=>$("security-save-status").textContent="No se pudo leer: "+error.message);
  $("security-save").onclick=async()=>{
    if(!state.token){$("security-save-status").textContent="Conecta la sesión local para guardar.";return;}
    const approval_mode=document.querySelector('input[name="security-mode"]:checked')?.value;
    const sandbox_level=document.querySelector('input[name="security-sandbox"]:checked')?.value;
    const button=$("security-save");button.disabled=true;$("security-save-status").textContent="Guardando en datos\\configuracion\\seguridad.json…";
    try{state.securitySettings=await api("/v1/security/settings",{approval_mode,sandbox_level});updateComposerModes();$("security-save-status").textContent="Seguridad guardada; la política MCP se sincroniza antes de la siguiente acción.";showMessage("Configuración de seguridad guardada.");}
    catch(error){$("security-save-status").textContent="No se guardó: "+error.message;}
    finally{button.disabled=false;}
  };
  fill().catch(error=>$("security-save-status").textContent="No se pudo leer: "+error.message);
}
/* Configuración → Modelos: Embedding Gemma 2 y Modelo de Decisión (resumen, estado y ajustes). */
async function renderModelosConfig(body){
  const cargando=document.createElement("p");cargando.className="hint";cargando.textContent="Consultando modelos…";body.append(cargando);
  let d;
  try{d=await api("/v1/modelos/config",{});}catch(error){cargando.textContent="No pude leer los modelos: "+error.message;return;}
  cargando.remove();
  const fmt=n=>Number(n||0).toLocaleString("es-MX");
  const tarjeta=(titulo,resumen)=>{const c=document.createElement("div");c.className="settings-card modelo-card";
    const t=document.createElement("div");t.className="settings-group-title";t.textContent=titulo;
    const r=document.createElement("p");r.className="hint modelo-resumen";r.textContent=resumen;c.append(t,r);body.append(c);return c;};
  const fila=(etiqueta,detalle,control)=>{const row=document.createElement("div");row.className="setting-row";
    const copia=document.createElement("div");const s=document.createElement("strong");s.textContent=etiqueta;copia.append(s);
    if(detalle){const sm=document.createElement("small");sm.textContent=detalle;copia.append(sm);}
    row.append(copia,control);return row;};
  const valor=t=>{const s=document.createElement("span");s.className="setting-value";s.textContent=t;return s;};
  // ---- FreeLLMAPI (solo chat de texto; los motores locales conservan las demás modalidades) ----
  const f=d.freellmapi||{};
  const cf=tarjeta("🌐 FreeLLMAPI · Catálogo externo", "Gateway OpenAI-compatible local para Chat. No cambia automáticamente modelos locales ni embeddings.");
  const estadoFree=valor(f.active?(f.ready?"Activo para Chat":"Activo, falta la clave"):"Desactivado");
  cf.append(fila("Conexión",f.key_configured
    ?("Clave disponible desde "+(f.key_source||"configuración local")+" · "+(f.base_url||""))
    :"Guarda FREELLMAPI_API_KEY en Continue o en el entorno local.",estadoFree));
  const selFree=document.createElement("select");
  selFree.className="cfg-select";
  selFree.setAttribute("aria-label","Modelo de chat FreeLLMAPI");
  const ponerModeloFree=(modelos,seleccion=f.model||"auto")=>{
    selFree.replaceChildren();
    const disponibles=Array.isArray(modelos)?modelos:[];
    if(!disponibles.some(item=>item.key===seleccion)){
      const actual=document.createElement("option");actual.value=seleccion;actual.textContent=seleccion+" (seleccionado)";selFree.append(actual);
    }
    for(const item of disponibles){const opt=document.createElement("option");opt.value=item.key;
      opt.textContent=item.name+(item.context_length?" · "+fmt(item.context_length)+" tokens":"");selFree.append(opt);}
    selFree.value=seleccion;
  };
  ponerModeloFree([]);
  const guardarFree=async cambios=>{
    try{
      const resp=await api("/v1/modelos/config",{freellmapi:cambios});
      const conf=resp.freellmapi||{};
      estadoFree.textContent=conf.active?(conf.ready?"Activo para Chat":"Activo, falta la clave"):"Desactivado";
      activarFree.checked=!!conf.active;
      if(conf.model)selFree.value=conf.model;
      if("model" in cambios)await refreshModels();
      else if("active" in cambios)await refreshModels();
      showMessage("Configuración de FreeLLMAPI guardada.");
    }catch(error){activarFree.checked=!!f.active;selFree.value=f.model||"auto";showMessage("No se guardó FreeLLMAPI: "+error.message);}
  };
  selFree.addEventListener("change",()=>guardarFree({model:selFree.value}));
  cf.append(fila("Modelo de Chat","auto usa el enrutador de FreeLLMAPI.",selFree));
  const controlesFree=document.createElement("div");controlesFree.className="modelo-usar";
  const activarFree=document.createElement("input");activarFree.type="checkbox";activarFree.checked=!!f.active;
  activarFree.disabled=!f.key_configured;
  activarFree.addEventListener("change",()=>guardarFree({active:activarFree.checked}));
  const etiquetaFree=document.createElement("label");etiquetaFree.append(activarFree,document.createTextNode("Usar FreeLLMAPI en Chat de texto"));
  const recargarFree=document.createElement("button");recargarFree.type="button";recargarFree.className="ghost";recargarFree.textContent="Actualizar catálogo";
  recargarFree.addEventListener("click",async()=>{
    recargarFree.disabled=true;
    try{const catalogo=await api("/v1/freellmapi/models?refresh=1");ponerModeloFree(catalogo.models||[],selFree.value||f.model||"auto");
      showMessage("Catálogo FreeLLMAPI actualizado: "+fmt(catalogo.count)+" modelos disponibles.");}
    catch(error){showMessage("No se pudo consultar FreeLLMAPI: "+error.message);}
    finally{recargarFree.disabled=false;}
  });
  controlesFree.append(etiquetaFree,recargarFree);
  cf.append(fila("Proveedor", "Solo se usa cuando está activado; Trabajo y sus herramientas siguen locales.", controlesFree));
  const notaFree=document.createElement("p");notaFree.className="hint";
  notaFree.textContent="Esta integración enruta solo Chat de texto. Imagen, video, audio y Search del gateway aún no se conectan a los flujos de Matick; Embeddings, Decisión, búsqueda local y GGUF se conservan. No se mezclan familias de embeddings ni se envían imágenes.";
  cf.append(notaFree);
  if(f.key_configured){
    api("/v1/freellmapi/models").then(catalogo=>ponerModeloFree(catalogo.models||[],f.model||"auto"))
      .catch(error=>{const aviso=document.createElement("small");aviso.textContent="Catálogo sin consultar: "+error.message;cf.append(aviso);});
  }
  // ---- Embeddings ----
  const e=d.embedding||{},ix=e.indice||{},vi=e.visual||{};
  const ce=tarjeta("🧬 Modelo de Embedding · "+(e.nombre||"Embedding Gemma 2"),e.resumen||"");
  ce.id="emb-config-card";
  ce.title=e.modo_fast?"Fast: selecciona NPU o GPU; no se permite inferencia en CPU.":"Clic secundario para elegir rápido entre CPU, NPU o GPU";
  const textoEstadoEmb=emb=>{
    if(!emb.disponible)return "No disponible";
    const dev=String(emb.backend||emb.dispositivo||"gpu").toLowerCase();
    const pref=String(emb.dispositivo_config||"auto").toLowerCase();
    if(emb.error)return "Error: "+emb.error;
    const nomDev=dev==="npu"?"NPU Intel AI Boost (0 MB VRAM)":dev==="cpu"?"CPU (0 MB VRAM)":dev==="gpu"?"GPU RTX 5060 (CUDA)":"acelerador no disponible";
    if(pref==="npu"&&dev==="cpu"){
      if(emb.cargando)return "Cargando vectores de imágenes en CPU; texto sigue en NPU…";
      if(emb.usando)return "Vectores de imágenes en CPU; texto sigue en NPU";
      if(emb.cargado)return "Ruta visual cargada en CPU; texto sigue en NPU";
    }
    if(emb.cargando)return "Cargando en "+nomDev+"…";
    if(emb.usando)return "Trabajando en "+nomDev;
    if(emb.cargado)return "Cargado en "+nomDev;
    return "En espera ("+nomDev+")";
  };
  const valEstadoEmb=valor(textoEstadoEmb(e));
  const valArchivoEmb=valor(e.archivo||"modelos\\embeddinggemma-2-Q8_0.gguf");
  const filaEstadoEmb=fila("Estado","Se carga solo con el motor elegido cuando hace falta.",valEstadoEmb);
  const filaArchivoEmb=fila("Motor y archivo",e.motor||"",valArchivoEmb);
  const detArchivoEmb=filaArchivoEmb.querySelector("small");
  ce.append(filaEstadoEmb,filaArchivoEmb);
  const dispEmb=e.dispositivos_disponibles||{};
  const selEmb=document.createElement("select");
  selEmb.id="emb-device-select";
  selEmb.className="cfg-select";
  for(const [valOpt,etqOpt,hab] of [
    ["auto",e.modo_fast?"Automático (NPU → GPU; sin CPU)":"Automático (GPU → NPU → CPU)",true],
    ["npu","NPU · Intel AI Boost (0 MB VRAM)",dispEmb.npu!==false],
    ["gpu","GPU · NVIDIA RTX 5060 (CUDA)",dispEmb.gpu!==false],
    ["cpu","CPU · Procesador (0 MB VRAM)",dispEmb.cpu!==false],
  ]){
    const opt=document.createElement("option");
    opt.value=valOpt;opt.textContent=hab?etqOpt:(etqOpt+" (no disponible)");opt.disabled=!hab;
    selEmb.append(opt);
  }
  selEmb.value=e.dispositivo_config||"auto";
  const guardarEmb=async dev=>{
    const nombres={auto:"Automático",npu:"NPU Intel AI Boost (0 MB VRAM)",gpu:"GPU RTX 5060 (CUDA)",cpu:"Procesador (CPU, 0 MB VRAM)"};
    try{
      const resp=await api("/v1/modelos/config",{embedding:{dispositivo:dev}});
      if(resp?.embedding)window.dispatchEvent(new CustomEvent("matick:embeddings",{detail:resp.embedding}));
      showMessage("Embedding Gemma 2 configurado en "+(nombres[dev]||dev)+".");
    }catch(error){showMessage("No se guardó: "+error.message);selEmb.value=e.dispositivo_config||"auto";}
  };
  selEmb.addEventListener("change",()=>guardarEmb(selEmb.value));
  ce.append(fila("Dispositivo",e.modo_fast?"Fast usa NPU o GPU para inferencia y no permite CPU.":"NPU y CPU dejan libres los 8 GB de VRAM; GPU ofrece la máxima velocidad.",selEmb));
  const syncEmbCfg=ev=>{
    if(!ce.isConnected){window.removeEventListener("matick:embeddings",syncEmbCfg);return;}
    const em=ev.detail||{};
    valEstadoEmb.textContent=textoEstadoEmb(em);
    if(em.archivo)valArchivoEmb.textContent=em.archivo;
    if(detArchivoEmb&&em.motor)detArchivoEmb.textContent=em.motor;
    if(em.dispositivo_config)selEmb.value=em.dispositivo_config;
  };
  window.addEventListener("matick:embeddings",syncEmbCfg);
  ce.append(fila("Dimensión","Tamaño de cada vector de significado.",valor(fmt(e.dimension||768))));
  ce.append(fila("Índice de archivos",ix.fase?("Fase: "+ix.fase):"",valor(fmt(ix.archivos_indexados)+" archivos · "+fmt(ix.vectorizados)+" por significado")));
  ce.append(fila("Índice visual","Fotos y videos vistos para buscarlos por lo que muestran.",valor(fmt(vi.imagenes_vistas)+" fotos · "+fmt(vi.videos_vistos)+" videos")));
  ce.append(fila("Uso en esta sesión",e.hace!=null?"Último uso hace "+(e.hace<60?e.hace+" s":Math.round(e.hace/60)+" min"):"",valor(fmt(e.textos)+" vectores")));
  const notaEmb=document.createElement("p");notaEmb.className="hint";
  notaEmb.textContent=e.dispositivo_config==="npu"
    ?"Texto y Decisión permanecen en NPU. El modelo OpenVINO no admite imágenes, así que los vectores visuales se calculan en CPU (0 MB VRAM)."
    :"También puedes elegir CPU, NPU o GPU con clic secundario donde aparece «Embedding Gemma 2» (en el panel derecho «En vivo» o aquí mismo).";
  ce.append(notaEmb);
  // ---- Decisión (NPU Intel AI Boost + GPU RTX 5060) ----
  const m=d.decision||{},c=m.config||{};
  const cd=tarjeta("🎯 Modelo de Decisión · "+(m.nombre||"Decisión (NPU / GPU)"),m.resumen||"");
  const lugarCargado=m.dispositivo==="npu"?"NPU Intel AI Boost (0 MB VRAM)":m.dispositivo==="cuda"?("GPU RTX 5060"+(m.vram_mb?" · "+fmt(m.vram_mb)+" MB":"")+(m.cuant_4bit?" · 4-bit":"")):"CPU";
  const estadoTxt=!m.instalado?"No instalado":m.cargando?"Cargando…":m.cargado?("Cargado en "+lugarCargado):m.error?"Error":"En espera";
  cd.append(fila("Estado",m.error&&!m.cargado?m.error:(m.carpeta||""),valor(estadoTxt)));
  if(m.llamadas)cd.append(fila("Rendimiento","Promedio de esta sesión.",valor(fmt(m.llamadas)+" decisiones · "+Math.round(m.ms_promedio||0)+" ms")));
  const guardar=async cambios=>{try{const resp=await api("/v1/modelos/config",{decision:cambios});
      if(resp?.decision)window.dispatchEvent(new CustomEvent("matick:decision",{detail:resp.decision}));
      showMessage("Ajuste del Modelo de Decisión guardado.");}
    catch(error){showMessage("No se guardó: "+error.message);}};
  const selModelo=document.createElement("select");
  const agregarGrupo=(etiqueta,lista)=>{if(!(lista||[]).length)return;const og=document.createElement("optgroup");og.label=etiqueta;
    for(const item of lista){const o=document.createElement("option");o.value=item.id;o.textContent=item.nombre+" ("+item.gb+" GB)";og.append(o);}
    selModelo.append(og);};
  agregarGrupo("⚡ NPU · Intel AI Boost (0 MB VRAM)",m.modelos_npu);
  agregarGrupo("🎮 GPU · NVIDIA RTX 5060 (CUDA)",m.modelos_gpu);
  if(m.modelo_id)selModelo.value=m.modelo_id;
  selModelo.addEventListener("change",()=>guardar({modelo_id:selModelo.value,activo:true}));
  cd.append(fila("Modelo activo","Separados por acelerador: NPU libera VRAM para el modelo de chat; GPU da precisión avanzada (Karpo).",selModelo));
  const casilla=(clave,texto)=>{const l=document.createElement("label");const i=document.createElement("input");i.type="checkbox";i.checked=!!c[clave];
    i.addEventListener("change",()=>guardar({[clave]:i.checked}));l.append(i,document.createTextNode(texto));return l;};
  const act=document.createElement("div");act.className="modelo-usar";act.append(casilla("activo","Activo"),casilla("precargar","Cargar al iniciar"));
  cd.append(fila("Encendido","Apagado, el Enrutador usa solo sus reglas.",act));
  const sel=(clave,opciones)=>{const s=document.createElement("select");for(const [v,t] of opciones){const o=document.createElement("option");o.value=v;o.textContent=t;s.append(o);}
    s.value=c[clave];s.addEventListener("change",()=>guardar({[clave]:s.value}));return s;};
  cd.append(fila("Modo","Asistir: decide solo cuando las reglas no reconocen la petición. Priorizar: manda él si está seguro.",
    sel("modo",[["asistir","Asistir (recomendado)"],["priorizar","Priorizar"],["apagado","Apagado"]])));
  cd.append(fila("Dispositivo","NPU usa 0 VRAM; GPU usa CUDA en la RTX 5060.",sel("dispositivo",[["npu","NPU (Intel AI Boost)"],["cuda","Tarjeta de video (GPU)"],["cpu","Procesador (CPU)"],["auto","Automático"]])));
  const um=document.createElement("div");um.className="modelo-umbral";const r=document.createElement("input");r.type="range";r.min="17";r.max="95";r.step="1";
  r.value=String(Math.round((c.umbral||0.3)*100));r.setAttribute("aria-label","Seguridad mínima");const o=document.createElement("output");o.textContent=r.value+" %";
  r.addEventListener("input",()=>{o.textContent=r.value+" %";});r.addEventListener("change",()=>guardar({umbral:Number(r.value)/100}));um.append(r,o);
  cd.append(fila("Seguridad mínima","Con 6 agentes, el azar da 17 %. Más alto = el modelo decide menos veces.",um));
  const usar=document.createElement("div");usar.className="modelo-usar";
  usar.append(casilla("en_chat","Chat"),casilla("en_trabajo","Trabajo"),casilla("en_api","API"),casilla("en_mascota","Mascota"));
  cd.append(fila("Usar en","Dónde estima la intención y la pasa al modelo en el mensaje de sistema.",usar));
  const nota=document.createElement("p");nota.className="hint";
  nota.textContent="Puedes cambiar de modelo NPU o GPU en cualquier momento dando clic secundario sobre la tarjeta «Decisión» del panel derecho. En Trabajo, el modelo de chat también puede llamarlo con la herramienta decidir_opciones.";
  cd.append(nota);
  const pr=document.createElement("div");pr.className="modelo-probar";const inp=document.createElement("input");inp.type="text";inp.placeholder="Escribe un mensaje para ver qué decidiría…";
  inp.setAttribute("aria-label","Mensaje de prueba");const btn=document.createElement("button");btn.type="button";btn.className="primary";btn.textContent="Probar";
  const res=document.createElement("div");res.className="modelo-resultado";pr.append(inp,btn);cd.append(pr,res);
  const NOM={conversacion:"Conversación",razonamiento:"Razonamiento",trabajo:"Trabajo",codigo:"Programación",multimedia:"Fotos y videos",web:"Web"};
  const probar=async()=>{const texto=inp.value.trim();if(!texto)return;btn.disabled=true;res.textContent="Decidiendo…";
    try{const x=await api("/v1/decision/probar",{texto});res.replaceChildren();const b=document.createElement("div");b.className="dec-barras";
      for(const [k,v] of Object.entries(x.decision.probabilidades)){const f=document.createElement("div");f.className="dec-barra"+(k===x.decision.tipo?" top":"");
        const n=document.createElement("span");n.className="dec-nom";n.textContent=NOM[k]||k;const p=document.createElement("span");p.className="dec-pista";
        const l=document.createElement("span");l.style.width=Math.max(3,Math.round(v*100))+"%";p.append(l);const q=document.createElement("span");q.className="dec-pct";q.textContent=Math.round(v*100)+" %";
        f.append(n,p,q);b.append(f);}
      const mo=document.createElement("p");mo.className="hint";mo.textContent="Atendería: "+x.final_nombre+" · "+Math.round(x.decision.ms)+" ms. "+(x.info?.motivo||"");
      res.append(b,mo);}
    catch(error){res.textContent=error.message;}finally{btn.disabled=false;}};
  btn.addEventListener("click",probar);inp.addEventListener("keydown",ev=>{if(ev.key==="Enter")probar();});
  // ---- Escritorio (UI-TARS) ----
  const u=d.uitars||{},uc=u.config||{};
  const cu=tarjeta("🖱 Modelo de Escritorio · "+(u.nombre||"UI-TARS 1.5 · 7B"),u.resumen||"");
  cu.append(fila("Estado",u.error||(u.carpeta||""),valor(!u.instalado?"No instalado":u.trabajando?("Trabajando · paso "+(u.paso||1)):u.servidor?"Cargado":"Se carga al usarlo")));
  cu.append(fila("Archivos","GGUF Q4_K_M + proyector de visión (mmproj).",valor((u.tamano_gb||0)+" GB")));
  if(u.tareas)cu.append(fila("Esta sesión","",valor(fmt(u.tareas)+" tareas")));
  const guardarU=async cambios=>{try{await api("/v1/modelos/config",{uitars:cambios});showMessage("Ajuste de UI-TARS guardado.");}
    catch(error){showMessage("No se guardó: "+error.message);}};
  const casillaU=(clave,texto)=>{const l=document.createElement("label");const i=document.createElement("input");i.type="checkbox";i.checked=!!uc[clave];
    i.addEventListener("change",()=>guardarU({[clave]:i.checked}));l.append(i,document.createTextNode(texto));return l;};
  const actU=document.createElement("div");actU.className="modelo-usar";actU.append(casillaU("activo","Activo"),casillaU("liberar_gpu","Liberar la GPU"));
  cu.append(fila("Encendido","Solo actúa con la palanca Escritorio Local encendida. «Liberar la GPU» saca un momento el modelo de chat (UI-TARS ocupa ~6 GB).",actU));
  const selU=(clave,opciones)=>{const s=document.createElement("select");for(const [v,t] of opciones){const o=document.createElement("option");o.value=String(v);o.textContent=t;s.append(o);}
    s.value=String(uc[clave]);s.addEventListener("change",()=>guardarU({[clave]:/^\d+$/.test(s.value)?Number(s.value):s.value}));return s;};
  cu.append(fila("Pasos máximos","Tope de acciones por tarea; la tecla Esc lo detiene antes.",selU("max_pasos",[[8,"8"],[15,"15"],[25,"25"],[40,"40"]])));
  cu.append(fila("Detalle de la captura","Más grande = clics más precisos, pero cada paso tarda más.",selU("max_lado",[[1036,"Ligero (1036 px)"],[1288,"Normal (1288 px)"],[1568,"Fino (1568 px)"]])));
  cu.append(fila("Coordenadas","Cómo lee UI-TARS los puntos de clic. Cambia a 0–1000 solo si sus clics caen corridos.",selU("coordenadas",[["auto","Automático (píxeles)"],["absolutas","Píxeles de la captura"],["mil","Escala 0–1000"]])));
  const notaU=document.createElement("p");notaU.className="hint";
  notaU.textContent="En Trabajo, cuando una tarea necesita tu escritorio, el modelo de chat puede darle la tarea completa a UI-TARS (herramienta escritorio_uitars). UI-TARS ve la pantalla, hace los clics y escribe con las mismas manos y frenos de Escritorio Local; no compra, paga, borra ni envía mensajes sin ti.";
  cu.append(notaU);
  // ---- Escritorio ligero (ShowUI-2B) ----
  const sh=d.showui||{},sc=sh.config||{};
  const cs=tarjeta("⚡ Modelo de Escritorio Ligero · "+(sh.nombre||"ShowUI-2B"),sh.resumen||"");
  cs.append(fila("Estado",sh.error||(sh.carpeta||""),valor(!sh.instalado?"No instalado":sh.trabajando?("Trabajando · paso "+(sh.paso||1)):sh.servidor?"Cargado":"Se carga al usarlo")));
  cs.append(fila("Archivos",(sh.archivo||"GGUF")+" + proyector de visión (mmproj).",valor((sh.tamano_gb||0)+" GB")));
  if(sh.ubicaciones||sh.tareas)cs.append(fila("Esta sesión","",valor(fmt(sh.ubicaciones)+" ubicaciones · "+fmt(sh.tareas)+" tareas"+(sh.ms_ultimo?(" · "+(sh.ms_ultimo/1000).toFixed(1)+" s"):""))));
  const guardarS=async cambios=>{try{await api("/v1/modelos/config",{showui:cambios});showMessage("Ajuste de ShowUI-2B guardado.");}
    catch(error){showMessage("No se guardó: "+error.message);}};
  const casillaS=(clave,texto)=>{const l=document.createElement("label");const i=document.createElement("input");i.type="checkbox";i.checked=!!sc[clave];
    i.addEventListener("change",()=>guardarS({[clave]:i.checked}));l.append(i,document.createTextNode(texto));return l;};
  const actS=document.createElement("div");actS.className="modelo-usar";
  actS.append(casillaS("activo","Activo"),casillaS("liberar_gpu","Liberar la GPU"),casillaS("afinar_omniparser","Afinar con OmniParser"));
  cs.append(fila("Encendido","2B (~3 GB VRAM): puede convivir mejor con tu modelo de chat; activa «Liberar la GPU» si usas modelos grandes.",actS));
  const selS=(clave,opciones)=>{const s=document.createElement("select");for(const [v,t] of opciones){const o=document.createElement("option");o.value=String(v);o.textContent=t;s.append(o);}
    s.value=String(sc[clave]);s.addEventListener("change",()=>guardarS({[clave]:Number(s.value)}));return s;};
  cs.append(fila("Pasos máximos","Tope de acciones por tarea; Esc lo detiene al instante.",selS("max_pasos",[[6,"6"],[12,"12"],[20,"20"],[30,"30"]])));
  cs.append(fila("Detalle de la captura","1344 px es el ajuste oficial recomendado por ShowUI-2B.",selS("max_lado",[[1008,"Ligero (1008 px)"],[1344,"Oficial (1344 px)"],[1568,"Fino (1568 px)"]])));
  const notaS=document.createElement("p");notaS.className="hint";
  notaS.textContent="En Trabajo expone dos herramientas rápidas: showui_ubicar (encuentra botones/campos por descripción natural y hace clic o escribe) y escritorio_showui (navegación ligera paso a paso).";
  cs.append(notaS);
  // ---- Pantalla (OmniParser V2) ----
  const om=d.omniparser||{},oc=om.config||{};
  const co=tarjeta("🔎 Modelo de Pantalla · "+(om.nombre||"OmniParser V2"),om.resumen||"");
  co.append(fila("Estado",om.error||(om.carpeta||""),valor(!om.instalado?"No instalado":om.cargando?"Cargando…":om.cargado?("Cargado en "+(om.dispositivo==="cuda"?"GPU":"CPU")):"Se carga al usarlo")));
  if(om.analisis)co.append(fila("Esta sesión","",valor(fmt(om.analisis)+" análisis · "+(om.ms_ultimo/1000).toFixed(1)+" s · "+fmt(om.ajustes_uitars)+" clics de UI-TARS afinados")));
  const guardarO=async cambios=>{try{await api("/v1/modelos/config",{omniparser:cambios});showMessage("Ajuste de OmniParser guardado.");}
    catch(error){showMessage("No se guardó: "+error.message);}};
  const casillaO=(clave,texto)=>{const l=document.createElement("label");const i=document.createElement("input");i.type="checkbox";i.checked=!!oc[clave];
    i.addEventListener("change",()=>guardarO({[clave]:i.checked}));l.append(i,document.createTextNode(texto));return l;};
  const actO=document.createElement("div");actO.className="modelo-usar";
  actO.append(casillaO("activo","Activo"),casillaO("afinar_uitars","Afinar clics de UI-TARS"),casillaO("describir_iconos","Describir iconos"));
  co.append(fila("Encendido","Describir iconos (Florence-2) nombra los botones sin texto; más útil, un poco más lento.",actO));
  const selO=document.createElement("select");for(const [v,t] of [["cuda","Tarjeta de video (GPU)"],["cpu","Procesador (CPU)"]]){const op=document.createElement("option");op.value=v;op.textContent=t;selO.append(op);}
  selO.value=oc.dispositivo||"cuda";selO.addEventListener("change",()=>guardarO({dispositivo:selO.value}));
  co.append(fila("Dispositivo","En GPU analiza una pantalla en ~3 s; la primera vez tarda ~30 s en cargar.",selO));
  const notaO=document.createElement("p");notaO.className="hint";
  notaO.textContent="Cómo trabajan juntos: OmniParser numera los botones (el modelo de chat hace clic «en el #12» con clic_elemento), UI-TARS decide qué hacer y OmniParser lleva su clic al centro del botón real; si hay varios cerca, gana el que se llama como lo que UI-TARS buscaba y el Modelo de Decisión desempata. El OCR solo trae el modelo en inglés: puede perder acentos.";
  co.append(notaO);
}
function cfgEl(tag,cls,txt){const n=document.createElement(tag);if(cls)n.className=cls;if(txt!==undefined)n.textContent=txt;return n;}
function cfgSwitch(checked,label,onChange){
  const b=cfgEl("button","cfg-switch");b.type="button";b.setAttribute("role","switch");
  b.setAttribute("aria-checked",String(!!checked));b.setAttribute("aria-label",label);
  b.append(cfgEl("span"));
  b.addEventListener("click",async()=>{
    if(b.disabled)return;
    const next=b.getAttribute("aria-checked")!=="true";
    b.setAttribute("aria-checked",String(next));b.disabled=true;
    try{const ok=await onChange(next);if(ok===false)b.setAttribute("aria-checked",String(!next));}
    catch(err){b.setAttribute("aria-checked",String(!next));showMessage("No se guardó: "+err.message);}
    finally{b.disabled=false;}
  });
  return b;
}
function cfgSelect(value,label,options,onChange){
  const s=cfgEl("select","cfg-select");s.setAttribute("aria-label",label);
  for(const [v,t] of options){const o=cfgEl("option","",t);o.value=String(v);s.append(o);}
  s.value=String(value);
  s.addEventListener("change",async()=>{
    const prev=s.dataset.prev??String(value);
    s.disabled=true;
    try{await onChange(s.value);s.dataset.prev=s.value;}
    catch(err){s.value=prev;showMessage("No se guardó: "+err.message);}
    finally{s.disabled=false;}
  });
  s.dataset.prev=String(value);
  return s;
}
function cfgRow({icon="",title="",desc="",control=null}={}){
  const row=cfgEl("div","cfg-row");
  const left=cfgEl("div","cfg-row-left");
  if(icon){const ic=cfgEl("span","cfg-row-ico");ic.setAttribute("aria-hidden","true");ic.innerHTML=icon;left.append(ic);}
  const copy=cfgEl("div","cfg-row-copy");
  copy.append(cfgEl("strong","",title));
  if(desc)copy.append(cfgEl("small","",desc));
  left.append(copy);
  row.append(left);
  if(control){const right=cfgEl("div","cfg-row-right");right.append(control);row.append(right);}
  return row;
}
function cfgListSection({title,desc,emptyText,buttonLabel,placeholder,items,onSave}){
  const sec=cfgEl("div","cfg-section");
  const head=cfgEl("div","cfg-sec-head");
  const copy=cfgEl("div","cfg-sec-copy");
  copy.append(cfgEl("h3","cfg-sec-title",title));
  if(desc)copy.append(cfgEl("p","cfg-sec-desc",desc));
  const addBtn=cfgEl("button","cfg-pill-btn",buttonLabel);addBtn.type="button";
  head.append(copy,addBtn);
  const form=cfgEl("form","cfg-inline-add");form.hidden=true;
  const inp=cfgEl("input","cfg-inline-input");inp.type="text";inp.maxLength=80;inp.placeholder=placeholder;inp.setAttribute("aria-label",buttonLabel);
  const okBtn=cfgEl("button","primary","Guardar");okBtn.type="submit";
  const cancelBtn=cfgEl("button","ghost","Cancelar");cancelBtn.type="button";
  form.append(inp,okBtn,cancelBtn);
  const box=cfgEl("div","cfg-list-box");
  let lista=[...(items||[])];
  const pintar=()=>{
    box.replaceChildren();
    if(!lista.length){box.append(cfgEl("span","cfg-list-empty",emptyText));return;}
    for(const item of lista){
      const chip=cfgEl("span","cfg-chip");
      chip.append(cfgEl("span","",item));
      const del=cfgEl("button","cfg-chip-del","×");del.type="button";del.title="Quitar "+item;del.setAttribute("aria-label","Quitar "+item);
      del.addEventListener("click",async()=>{
        const next=lista.filter(x=>x!==item);
        del.disabled=true;
        try{const saved=await onSave(next);lista=Array.isArray(saved)?saved:next;pintar();}
        catch(err){showMessage("No se pudo quitar: "+err.message);del.disabled=false;}
      });
      chip.append(del);box.append(chip);
    }
  };
  addBtn.addEventListener("click",()=>{form.hidden=!form.hidden;if(!form.hidden){inp.value="";inp.focus();}});
  cancelBtn.addEventListener("click",()=>{form.hidden=true;});
  form.addEventListener("submit",async ev=>{
    ev.preventDefault();
    const val=inp.value.trim();if(!val)return;
    okBtn.disabled=true;
    const next=[...lista,val];
    try{const saved=await onSave(next);lista=Array.isArray(saved)?saved:next;form.hidden=true;inp.value="";pintar();}
    catch(err){showMessage("No se guardó: "+err.message);}
    finally{okBtn.disabled=false;}
  });
  pintar();
  sec.append(head,form,box);
  return {sec,setItems(arr){lista=[...(arr||[])];pintar();}};
}
function cfgBuscarHerramienta(resp,nombre){
  if(!resp)return null;
  const direct=Array.isArray(resp.herramientas)?resp.herramientas:[];
  const grupos=Array.isArray(resp.grupos)?resp.grupos.flatMap(g=>Array.isArray(g?.herramientas)?g.herramientas:[]):[];
  return [...grupos,...direct].find(h=>h?.nombre===nombre)||null;
}
async function renderComputadoraSettings(body){
  const aviso=cfgEl("p","hint","Consultando Escritorio Local, modelos de control y navegador…");
  aviso.setAttribute("role","status");
  body.append(aviso);
  const [escRes,modRes,herrRes]=await Promise.allSettled([
    api("/v1/escritorio"),api("/v1/modelos/config",{}),api("/v1/herramientas")
  ]);
  if(escRes.status!=="fulfilled"){
    aviso.textContent=state.token?"No se pudo leer Uso de la computadora: "+escRes.reason.message:"Conecta la sesión local de Matick para administrar Uso de la computadora.";
    return;
  }
  aviso.remove();
  let esc=escRes.value||{};
  const mod=modRes.status==="fulfilled"?(modRes.value||{}):{};
  const uc=(mod.uitars||{}).config||{};
  const sc=(mod.showui||{}).config||{};
  const oc=(mod.omniparser||{}).config||{};
  const navTool=herrRes.status==="fulfilled"?cfgBuscarHerramienta(herrRes.value,"navegador"):null;
  const navActiva=navTool?navTool.activa!==false:true;

  const syncEsc=nuevo=>{
    esc=nuevo||esc;
    window.dispatchEvent(new CustomEvent("matick:escritorio-cambio",{detail:esc}));
  };

  // --- Grupo: Control ---
  const secCtrl=cfgEl("div","cfg-section");
  secCtrl.append(cfgEl("h3","cfg-sec-title","Control"));
  const swUso=cfgSwitch(!!esc.activo,"Uso de la computadora",async next=>{
    const r=await api("/v1/escritorio",{activo:next});syncEsc(r);
    showMessage(next?"Uso de la computadora activado.":"Uso de la computadora desactivado.");
  });
  secCtrl.append(cfgRow({
    icon:CFG_SVG.computadora,
    title:"Uso de la computadora",
    desc:"Permite que los modelos vean la pantalla y controlen el mouse y el teclado. Solo actúa cuando la tarea sale de Matick; se detiene al instante con Esc.",
    control:swUso
  }));
  const selApunta=cfgSelect(uc.coordenadas||"auto","Cómo apunta el modelo",[
    ["auto","Automático"],["absolutas","Píxeles de la captura"],["mil","Escala 0–1000"]
  ],async val=>{
    await api("/v1/modelos/config",{uitars:{coordenadas:val}});
    showMessage("Modo de apuntado actualizado.");
  });
  secCtrl.append(cfgRow({
    title:"Cómo apunta el modelo",
    desc:"Automático elige según la familia del modelo (UI-TARS). Cámbialo si los clics caen corridos.",
    control:selApunta
  }));
  const selPasos=cfgSelect(String(uc.max_pasos||15),"Pasos máximos por tarea",[
    ["8","8 pasos"],["15","15 pasos"],["25","25 pasos"],["40","40 pasos"]
  ],async val=>{
    await api("/v1/modelos/config",{uitars:{max_pasos:Number(val)}});
    showMessage("Pasos máximos actualizados a "+val+".");
  });
  secCtrl.append(cfgRow({
    title:"Límite de pasos (UI-TARS)",
    desc:"Tope de acciones seguidas por tarea. UI-TARS "+(mod.uitars?.instalado?"está instalado":"no está instalado")+", ShowUI-2B "+(mod.showui?.instalado?"está listo":"no está instalado")+" y OmniParser "+(mod.omniparser?.instalado?"afina los clics":"no está instalado")+".",
    control:selPasos
  }));
  const swShowUi=cfgSwitch(!!sc.activo,"ShowUI-2B (ubicación visual rápida)",async next=>{
    await api("/v1/modelos/config",{showui:{activo:next}});
    showMessage(next?"ShowUI-2B activado para ubicación visual y tareas rápidas.":"ShowUI-2B desactivado.");
  });
  secCtrl.append(cfgRow({
    title:"ShowUI-2B (modelo ligero de escritorio)",
    desc:"Ubica botones y campos por descripción natural y navega apps usando menos VRAM que UI-TARS 7B ("+(mod.showui?.instalado?((mod.showui.tamano_gb||0)+" GB · listo"):"no instalado")+").",
    control:swShowUi
  }));
  const swOmni=cfgSwitch(!!oc.afinar_uitars,"Afinar clics con OmniParser V2",async next=>{
    await api("/v1/modelos/config",{omniparser:{afinar_uitars:next}});
    showMessage(next?"OmniParser V2 afinará los clics de UI-TARS.":"Afinado de clics con OmniParser desactivado.");
  });
  secCtrl.append(cfgRow({
    title:"Afinar clics con OmniParser V2",
    desc:"Centra los clics detectando botones reales en pantalla antes de hacer clic.",
    control:swOmni
  }));
  secCtrl.append(cfgEl("p","cfg-note","Para recuperar el control en cualquier momento, presiona Esc en el teclado o apaga el interruptor desde aquí o el panel derecho."));
  body.append(secCtrl);

  // --- Apps permitidas siempre ---
  const permSec=cfgListSection({
    title:"Apps permitidas siempre",
    desc:"Apps de confianza registradas para Uso de la computadora. Con terminales, administradores de contraseñas y herramientas del sistema se aplican siempre tus límites de Seguridad.",
    emptyText:"Ninguna todavía",
    buttonLabel:"+ Permitir una app",
    placeholder:"Ej. Spotify, Blender, Notepad, Code…",
    items:esc.apps_permitidas||[],
    onSave:async next=>{
      const r=await api("/v1/escritorio",{apps_permitidas:next});syncEsc(r);
      showMessage("Apps permitidas actualizadas.");
      bloqSec.setItems(r.apps_bloqueadas||[]);
      return r.apps_permitidas||next;
    }
  });
  // --- Apps bloqueadas ---
  const bloqSec=cfgListSection({
    title:"Apps bloqueadas",
    desc:"Los modelos nunca abrirán ni harán clic o escribirán en estas apps, en ningún chat ni modo de permisos.",
    emptyText:"Ninguna todavía",
    buttonLabel:"+ Bloquear una app",
    placeholder:"Ej. Banco, KeePass, Bitwarden, PowerShell…",
    items:esc.apps_bloqueadas||[],
    onSave:async next=>{
      const r=await api("/v1/escritorio",{apps_bloqueadas:next});syncEsc(r);
      showMessage("Apps bloqueadas actualizadas y aplicadas al instante.");
      permSec.setItems(r.apps_permitidas||[]);
      return r.apps_bloqueadas||next;
    }
  });
  body.append(permSec.sec,bloqSec.sec);

  // --- Uso del navegador ---
  const secNav=cfgEl("div","cfg-section");
  secNav.append(cfgEl("h3","cfg-sec-title","Uso del navegador"));
  const swNav=cfgSwitch(navActiva,"Navegador",async next=>{
    await api("/v1/herramientas",{accion:"activar",nombre:"navegador",activa:next});
    showMessage(next?"Herramienta Navegador activada.":"Herramienta Navegador desactivada.");
  });
  secNav.append(cfgRow({
    icon:CFG_SVG.navegador,
    title:"Navegador",
    desc:"Permite que los modelos abran páginas en el panel del navegador interno de Matick, las lean y hagan clic o escriban por ti.",
    control:swNav
  }));
  body.append(secNav);
}
async function renderNavegadorSettings(body){
  const aviso=cfgEl("p","hint","Consultando navegador interno y sitios permitidos…");body.append(aviso);
  const [herrRes,mcRes]=await Promise.allSettled([api("/v1/herramientas"),api("/v1/matick-code")]);
  aviso.remove();
  const navTool=herrRes.status==="fulfilled"?cfgBuscarHerramienta(herrRes.value,"navegador"):null;
  const mc=mcRes.status==="fulfilled"?(mcRes.value?.ajustes||{}):{};
  const sec=cfgEl("div","cfg-section");
  sec.append(cfgEl("h3","cfg-sec-title","Navegador integrado"));
  sec.append(cfgRow({
    icon:CFG_SVG.navegador,
    title:"Permitir uso del navegador",
    desc:"Activa o desactiva la herramienta «navegador» en Trabajo para abrir, leer y operar páginas web.",
    control:cfgSwitch(navTool?navTool.activa!==false:true,"Permitir uso del navegador",async next=>{
      await api("/v1/herramientas",{accion:"activar",nombre:"navegador",activa:next});
      showMessage(next?"Navegador activado.":"Navegador desactivado.");
    })
  }));
  const btnAbrirNav=cfgEl("button","cfg-pill-btn","Abrir panel navegador ↗");btnAbrirNav.type="button";
  btnAbrirNav.addEventListener("click",()=>{
    window.matickMostrarPanel?.();window.dispatchEvent(new Event("matick:mostrar-panel"));
    document.querySelector('[data-rt="nav"]')?.click();
    showMessage("Panel del navegador abierto a la derecha.");
  });
  sec.append(cfgRow({
    title:"Panel del navegador en Matick",
    desc:"Abre el visor web integrado en el panel derecho para navegar junto con el asistente.",
    control:btnAbrirNav
  }));
  body.append(sec);
  const sitiosSec=cfgListSection({
    title:"Sitios permitidos sin preguntar",
    desc:"Matick puede abrir estos dominios en el navegador interno incluso en modo «Pedir aprobación».",
    emptyText:"Ninguno todavía (ej. github.com, youtube.com)",
    buttonLabel:"+ Agregar sitio",
    placeholder:"github.com",
    items:mc.sitios_permitidos||[],
    onSave:async next=>{
      const r=await api("/v1/matick-code",{sitios_permitidos:next.join("\n")});
      showMessage("Sitios permitidos guardados.");
      return r.ajustes?.sitios_permitidos||next;
    }
  });
  body.append(sitiosSec.sec);
}
async function renderAparienciaSettings(body){
  const secTema=cfgEl("div","cfg-section");
  secTema.append(cfgEl("h3","cfg-sec-title","Tema de la interfaz"));
  const temaActual=localStorage.getItem("matick-appearance")||"light";
  const selTema=cfgSelect(temaActual,"Tema de Matick",[["light","Claro (Claude)"],["dark","Oscuro"]],val=>{
    localStorage.setItem("matick-appearance",val);setAppearance(val);
    showMessage("Tema cambiado a "+(val==="dark"?"Oscuro":"Claro")+".");
  });
  selTema.id="appearance-select";
  secTema.append(cfgRow({
    icon:CFG_SVG.apariencia,
    title:"Tema visual",
    desc:"Se aplica al instante en toda la app y se guarda en este navegador.",
    control:selTema
  }));
  body.append(secTema);

  const mc=await mcLeer();
  if(!mc?.ajustes)return;
  const a=mc.ajustes;
  const secCod=cfgEl("div","cfg-section");
  secCod.append(cfgEl("h3","cfg-sec-title","Bloques de código y pasos de Trabajo"));
  secCod.append(cfgRow({
    title:"Tema del código",
    desc:"Paleta para bloques de código, diffs y salida de terminal.",
    control:cfgSelect(a.tema_codigo||"oscuro","Tema del código",[["oscuro","Matick oscuro"],["claro","Matick claro"]],async val=>{
      const r=await api("/v1/matick-code",{tema_codigo:val});mcAplicarAspecto(r.ajustes);showMessage("Tema de código actualizado.");
    })
  }));
  secCod.append(cfgRow({
    title:"Vista de pasos en Trabajo",
    desc:"Compacta pliega los pasos intermedios; Detallada los deja abiertos.",
    control:cfgSelect(a.vista_pasos||"detallada","Vista de pasos",[["detallada","Detallada"],["compacta","Compacta"]],async val=>{
      const r=await api("/v1/matick-code",{vista_pasos:val});mcAplicarAspecto(r.ajustes);showMessage("Vista de pasos: "+val+".");
    })
  }));
  const tamWrap=cfgEl("div","mc-rango");
  const rng=cfgEl("input");rng.type="range";rng.min="10";rng.max="22";rng.step="1";rng.value=String(a.tamano_codigo||13);rng.setAttribute("aria-label","Tamaño de fuente del código");
  const out=cfgEl("output","",rng.value+" px");
  rng.addEventListener("input",()=>{out.textContent=rng.value+" px";mcAplicarAspecto({...window.matickCode,tamano_codigo:Number(rng.value)});});
  rng.addEventListener("change",async()=>{try{const r=await api("/v1/matick-code",{tamano_codigo:Number(rng.value)});mcAplicarAspecto(r.ajustes);showMessage("Tamaño de código guardado.");}catch(e){showMessage(e.message);}});
  tamWrap.append(rng,out);
  secCod.append(cfgRow({title:"Tamaño de fuente del código",desc:"Aplica a bloques de código y consola integrada.",control:tamWrap}));
  body.append(secCod);
}
async function renderSistemaSettings(body){
  const [hRes,cRes,sRes,mcRes]=await Promise.allSettled([
    fetch("/health").then(r=>r.json()),api("/v1/capabilities"),api("/v1/security/settings"),api("/v1/matick-code")
  ]);
  const h=hRes.status==="fulfilled"?hRes.value:{};
  const cap=cRes.status==="fulfilled"?cRes.value:{};
  const sec=sRes.status==="fulfilled"?sRes.value:{};
  const mc=mcRes.status==="fulfilled"?mcRes.value:null;

  const sInfo=cfgEl("div","cfg-section");
  sInfo.append(cfgEl("h3","cfg-sec-title","Estado real del equipo y servidor"));
  const box=cfgEl("div","settings-card");
  box.append(
    settingsRow("Servidor Matick",h.status==="ok"?("En línea · v"+(h.version||"2.0")):"Sin conexión","127.0.0.1:8787 · copia portable Windows x64"),
    settingsRow("Python integrado",sec.python?.version||"Python portable","Runtime dentro de C:\\IA\\Matick Studio LM"),
    settingsRow("Chat local / API",cap.chat?.configured?"Listo":"Sin modelo cargado","Puedes elegir o cargar modelos desde Modelos IA."),
    settingsRow("Herramientas MCP",sec.mcp_execution?.started?"En ejecución":sec.mcp_execution?.available?"Listo bajo demanda":"No disponible","Con límites de seguridad en tu carpeta de Matick.")
  );
  sInfo.append(box);body.append(sInfo);

  if(mc?.ajustes){
    const a=mc.ajustes;
    const sEn=cfgEl("div","cfg-section");
    sEn.append(cfgEl("h3","cfg-sec-title","Energía y notificaciones"));
    sEn.append(cfgRow({
      title:"Mantener la PC activa mientras Matick trabaja",
      desc:"Evita que Windows entre en suspensión durante respuestas largas o trabajos en curso.",
      control:cfgSwitch(!!a.mantener_activa,"Mantener PC activa",async next=>{
        await api("/v1/matick-code",{mantener_activa:next});showMessage(next?"PC activa mientras Matick trabaja.":"Energía normal restaurada.");
      })
    }));
    sEn.append(cfgRow({
      title:"Mantener activa con batería",
      desc:"Si está apagado, con batería Windows puede suspender con normalidad.",
      control:cfgSwitch(!!a.activa_con_bateria,"Mantener activa con batería",async next=>{
        await api("/v1/matick-code",{activa_con_bateria:next});showMessage("Ajuste de batería guardado.");
      })
    }));
    sEn.append(cfgRow({
      title:"Llamar la atención al terminar",
      desc:"Hace parpadear la ventana en la barra de tareas cuando termina o pide permiso.",
      control:cfgSwitch(!!a.parpadear,"Llamar la atención al terminar",async next=>{
        await api("/v1/matick-code",{parpadear:next});showMessage("Aviso de barra de tareas actualizado.");
      })
    }));
    body.append(sEn);
  }
}
async function renderChatSettings(body){
  const mc=await mcLeer();
  const sec=cfgEl("div","cfg-section");
  sec.append(cfgEl("h3","cfg-sec-title","Comportamiento de respuestas"));
  if(mc?.ajustes){
    const a=mc.ajustes;
    sec.append(cfgRow({
      title:"Estilo de salida",
      desc:"Cómo estructura Matick sus respuestas en Chat y Trabajo.",
      control:cfgSelect(a.estilo_salida||"predeterminado","Estilo de salida",[
        ["predeterminado","Predeterminado"],["explicativo","Explicativo"],["breve","Breve"],["aprendizaje","Aprendizaje"]
      ],async val=>{await api("/v1/matick-code",{estilo_salida:val});showMessage("Estilo de salida guardado.");})
    }));
    sec.append(cfgRow({
      title:"Sugerencias de prompts",
      desc:"Al terminar cada respuesta, propone tu siguiente mensaje usando el modelo cargado.",
      control:cfgSwitch(!!a.sugerencias,"Sugerencias de prompts",async next=>{
        await api("/v1/matick-code",{sugerencias:next});showMessage(next?"Sugerencias activadas.":"Sugerencias desactivadas.");
      })
    }));
    sec.append(cfgRow({
      title:"Resumen y próximos pasos en Trabajo",
      desc:"Cierra las sesiones de Trabajo con un resumen concreto y acciones sugeridas.",
      control:cfgSwitch(!!a.resumen_pasos,"Resumen y próximos pasos",async next=>{
        await api("/v1/matick-code",{resumen_pasos:next});showMessage("Preferencia de resumen guardada.");
      })
    }));
  }else{
    sec.append(cfgEl("p","hint","Conecta la sesión local de Matick para editar los ajustes de Chat."));
  }
  const btnChat=cfgEl("button","cfg-pill-btn","Ir a Chat ↗");btnChat.type="button";
  btnChat.addEventListener("click",()=>view("chat"));
  sec.append(cfgRow({title:"Atajo para enviar",desc:"Usa Ctrl + Enter para enviar en Chat o Trabajo.",control:btnChat}));
  body.append(sec);
}
async function renderRendimientoSettings(body){
  const aviso=cfgEl("p","hint","Leyendo rendimiento y telemetría…");body.append(aviso);
  let st;
  try{st=await api("/v1/rendimiento");}
  catch(err){aviso.textContent="No pude leer el rendimiento: "+err.message;return;}
  aviso.remove();
  const total=st.nucleos_totales||1;
  const guardar=async(cambios)=>{const r=await api("/v1/rendimiento",cambios);st=r;return r;};

  const sec=cfgEl("div","cfg-section");
  sec.append(cfgEl("h3","cfg-sec-title","Procesador"));
  const opciones=[[0,"Todos ("+total+" núcleos) · recomendado"]];
  for(let n=total-1;n>=1;n--)opciones.push([n,n+(n===1?" núcleo":" núcleos")]);
  const actual=st.config?.nucleos||0;
  const estadoNucleos=cfgEl("small","","");
  const pintarNucleos=()=>{const usa=st.config?.nucleos||0;estadoNucleos.textContent=usa?("Matick y todos sus procesos usan "+usa+" de "+total+" núcleos."):("Matick y todos sus procesos usan los "+total+" núcleos.");};
  pintarNucleos();
  sec.append(cfgRow({title:"Núcleos de CPU para Matick",desc:"Aplica en vivo a todo el árbol: Matick Studio LM.exe, backend Python, llama-server, Manguito y demás subprocesos. Los hilos de un modelo ya cargado se reajustan al recargarlo.",
    control:cfgSelect(actual,"Núcleos de CPU",opciones,async v=>{await guardar({nucleos:Number(v)});pintarNucleos();showMessage(Number(v)?("Matick usará "+v+" núcleos."):"Matick usará todos los núcleos.");})}));
  sec.append(estadoNucleos);
  if(!st.arbol_procesos)sec.append(cfgEl("p","hint","El árbol de procesos se activa al abrir Matick Studio LM.exe con la versión nueva."));
  body.append(sec);

  const tel=cfgEl("div","cfg-section");
  tel.append(cfgEl("h3","cfg-sec-title","Telemetría local"));
  tel.append(cfgEl("p","hint","Solo se guarda en esta PC (datos\\telemetria, 14 días). El muestreo corre en modo eficiencia de Windows y los fallos se registran por eventos, sin sondeos."));
  tel.append(cfgRow({title:"Registrar uso de CPU y RAM",desc:"Los fallos se registran siempre; esto controla las muestras periódicas.",
    control:cfgSwitch(st.config?.telemetria!==false,"Telemetría",async v=>{await guardar({telemetria:v});})}));
  tel.append(cfgRow({title:"Intervalo de muestreo",desc:"Más largo = más ligero.",
    control:cfgSelect(st.config?.intervalo_s||60,"Intervalo",[[30,"30 s"],[60,"1 min"],[120,"2 min"],[300,"5 min"]],async v=>{await guardar({intervalo_s:Number(v)});})}));
  const bAbrir=cfgEl("button","cfg-pill-btn","Abrir carpeta");bAbrir.type="button";
  bAbrir.addEventListener("click",async()=>{try{await api("/v1/telemetria/abrir",{});}catch(err){showMessage("No pude abrir la carpeta: "+err.message);}});
  tel.append(cfgRow({title:"Archivos de telemetría",desc:"JSONL por día: matick-*.jsonl (app y procesos) y python-*.jsonl (backend).",control:bAbrir}));
  body.append(tel);

  const r=st.resumen||{};
  const res=cfgEl("div","cfg-section");
  res.append(cfgEl("h3","cfg-sec-title","Últimos "+(r.dias||7)+" días"));
  const fila=(t,v,d="")=>res.append(cfgRow({title:t,desc:d,control:cfgEl("span","setting-value",String(v))}));
  fila("Sesiones",r.sesiones||0,(r.cierres_inesperados||0)+" cierres inesperados");
  fila("CPU del árbol Matick",(r.cpu_promedio||0)+" % prom · "+(r.cpu_max||0)+" % máx","Porcentaje de toda la CPU.");
  fila("RAM del árbol Matick",Math.round(r.ram_promedio_mb||0)+" MB prom · "+(r.ram_max_mb||0)+" MB máx",(r.muestras||0)+" muestras");
  fila("Fallos registrados",r.fallos_total||0,Object.entries(r.fallos_por_tipo||{}).map(([k,v])=>k.replaceAll("_"," ")+": "+v).join(" · "));
  if(r.huerfanos_cerrados)fila("Procesos huérfanos cerrados",r.huerfanos_cerrados,"Restos de sesiones anteriores que seguían ocupando memoria.");
  for(const p of (r.ram_por_proceso||[]).slice(0,5))fila(p.proceso,p.promedio_mb+" MB prom · "+p.max_mb+" MB máx","RAM por proceso");
  body.append(res);

  const lista=r.fallos_recientes||[];
  if(lista.length){
    const fs=cfgEl("div","cfg-section");
    fs.append(cfgEl("h3","cfg-sec-title","Fallos recientes"));
    for(const f of lista.slice(0,15)){
      const cuando=f.t?new Date(f.t).toLocaleString("es-MX"):"";
      fs.append(cfgRow({title:(f.tipo||"").replaceAll("_"," ")+(f.proceso?" · "+f.proceso:""),desc:cuando+" — "+(f.detalle||"")}));
    }
    body.append(fs);
  }
}
async function renderConexionesSettings(body){
  const aviso=cfgEl("p","hint","Consultando suites y conectores locales…");body.append(aviso);
  const [offRes,d3Res,conRes]=await Promise.allSettled([api("/v1/office"),api("/v1/diseno-3d"),api("/v1/conectores")]);
  aviso.remove();
  const sec=cfgEl("div","cfg-section");
  sec.append(cfgEl("h3","cfg-sec-title","Suites integradas en esta PC"));
  const offItems=offRes.status==="fulfilled"?(offRes.value?.herramientas||[]):[];
  const offListos=offItems.filter(x=>x.ejecutable||x.cli_listo).map(x=>x.nombre).join(", ");
  const bOff=cfgEl("button","cfg-pill-btn","Abrir Office IA");bOff.type="button";bOff.addEventListener("click",()=>view("office"));
  sec.append(cfgRow({title:"Office IA (GenOffice · HermesOffice · OfficeCLI)",desc:offListos?("Listos: "+offListos):"Suite ofimática con IA y CLI local en tools\\office.",control:bOff}));
  const d3Items=d3Res.status==="fulfilled"?(d3Res.value?.herramientas||[]):[];
  const d3Txt=d3Items.filter(x=>x.instalado).map(x=>x.nombre+" "+x.version).join(" · ");
  const b3d=cfgEl("button","cfg-pill-btn","Abrir Diseño 3D");b3d.type="button";b3d.addEventListener("click",()=>view("diseno3d"));
  sec.append(cfgRow({title:"Diseño 3D (Blender · FreeCAD)",desc:d3Txt||"Programas 3D portátiles integrados.",control:b3d}));
  const bMan=cfgEl("button","cfg-pill-btn","🥭 Abrir Manguito");bMan.type="button";bMan.addEventListener("click",abrirManguito);
  sec.append(cfgRow({title:"Manguito Studio Rojo",desc:"Tu lanzador local de herramientas de IA en ventana independiente.",control:bMan}));
  const bMot=cfgEl("button","cfg-pill-btn","Ver Motores");bMot.type="button";bMot.addEventListener("click",()=>view("motors"));
  sec.append(cfgRow({title:"Motores Matick.cpp, Colibrì y CUDA",desc:"Administra Matick.cpp (NVMe-MoE 30B–744B + CUDA-Turbo) y aceleración RTX 5060 / NPU.",control:bMot}));
  body.append(sec);

  if(conRes.status==="fulfilled"&&conRes.value){
    const lista=conRes.value.conectores||conRes.value.items||[];
    if(Array.isArray(lista)&&lista.length){
      const s2=cfgEl("div","cfg-section");
      s2.append(cfgEl("h3","cfg-sec-title","Conectores externos"));
      const box=cfgEl("div","settings-card");
      for(const c of lista)box.append(settingsRow(c.nombre||c.id||"Conector",c.conectado?"Conectado":"Sin vincular",c.descripcion||c.estado||""));
      s2.append(box);body.append(s2);
    }
  }
}
async function renderAgentesSettings(body){
  const [mcRes,agRes,habRes]=await Promise.allSettled([api("/v1/matick-code"),api("/v1/agentes"),api("/v1/habilidades")]);
  const mc=mcRes.status==="fulfilled"?mcRes.value?.ajustes:null;
  const ag=agRes.status==="fulfilled"?agRes.value:null;
  const hab=habRes.status==="fulfilled"?habRes.value:null;
  const sec=cfgEl("div","cfg-section");
  sec.append(cfgEl("h3","cfg-sec-title","Orquestación y Sub-Agentes"));
  if(mc){
    sec.append(cfgRow({
      icon:CFG_SVG.agentes,
      title:"Flujos con varios agentes en paralelo",
      desc:"Permite delegar subtareas a Sub-Agentes especializados durante Trabajo.",
      control:cfgSwitch(!!mc.flujos_paralelos,"Flujos con varios agentes",async next=>{
        await api("/v1/matick-code",{flujos_paralelos:next});showMessage(next?"Flujos paralelos activados.":"Flujos paralelos desactivados.");
      })
    }));
  }
  const nAg=Array.isArray(ag?.agentes)?ag.agentes.length:null;
  const nHab=Array.isArray(hab?.habilidades)?hab.habilidades.filter(h=>h.activa!==false).length:null;
  const box=cfgEl("div","settings-card");
  box.append(
    settingsRow("Sub-Agentes configurados",nAg!==null?(nAg+" disponibles"):"Conecta sesión","Se coordinan automáticamente en modo Trabajo."),
    settingsRow("Habilidades activas",nHab!==null?(nHab+" habilidades"):"Conecta sesión","Se cargan bajo demanda desde Skills\\Activas.")
  );
  const acc=cfgEl("div","settings-actions");
  for(const [txt,dst] of [["Herramientas MCP","tools"],["Abrir Hermes","hermes"],["Abrir OpenJarvis","openjarvis"],["Abrir Gemini Studio","gemini"]]){
    const b=cfgEl("button","ghost",txt);b.type="button";b.addEventListener("click",()=>view(dst));acc.append(b);
  }
  box.append(acc);sec.append(box);body.append(sec);
}
async function renderDatosSettings(body){
  const [ragRes,modRes]=await Promise.allSettled([api("/v1/rags"),api("/v1/models")]);
  const rags=ragRes.status==="fulfilled"?(ragRes.value?.collections||ragRes.value?.colecciones||[]):[];
  const mods=modRes.status==="fulfilled"?(modRes.value?.models||modRes.value?.data||[]):[];
  const sec=cfgEl("div","cfg-section");
  sec.append(cfgEl("h3","cfg-sec-title","Perfil local y almacenamiento"));
  const box=cfgEl("div","settings-card");
  box.append(
    settingsRow("Perfil de instalación","MORLET-GAMING","Copia portable 100 % contenida en C:\\IA\\Matick Studio LM."),
    settingsRow("Colecciones RAG",rags.length?(rags.length+" colecciones"):"RAGs\\colecciones\\","Base de conocimiento indexada con Embedding Gemma 2."),
    settingsRow("Biblioteca de modelos",mods.length?(mods.length+" modelos detectados"):"modelos\\","Pesos GGUF y auxiliares locales."),
    settingsRow("Suite Office IA","tools\\office\\","GenOffice, HermesOffice CLI/MCP y OfficeCLI.")
  );
  const acc=cfgEl("div","settings-actions");
  for(const [txt,fn] of [
    ["Abrir Modelos IA",()=>view("models")],
    ["Abrir Conocimiento RAG",()=>view("rags")],
    ["Abrir Office IA",()=>view("office")],
    ["Abrir carpeta Office",()=>window.matickOffice?.abrir?.("officecli_carpeta")]
  ]){const b=cfgEl("button","ghost",txt);b.type="button";b.addEventListener("click",fn);acc.append(b);}
  box.append(acc);sec.append(box);body.append(sec);
}
async function renderRegistrosSettings(body){
  const sec=cfgEl("div","cfg-section");
  sec.append(cfgEl("h3","cfg-sec-title","Diagnóstico y actividad en vivo"));
  const btnMon=cfgEl("button","primary","Abrir monitor de API");btnMon.type="button";
  btnMon.addEventListener("click",()=>$("api-monitor-open")?.click());
  sec.append(cfgRow({
    icon:CFG_SVG.registros,
    title:"Monitor de actividad de la API",
    desc:"Inspecciona solicitudes, tokens, herramientas y errores en tiempo real en el puerto 8787.",
    control:btnMon
  }));
  const box=cfgEl("div","settings-card");
  box.append(settingsRow("Carpeta de registros","datos\\registros\\","Logs locales del servidor, motores y servicios de Matick."));
  const liveBox=cfgEl("div","cfg-log-preview","Consultando eventos recientes…");
  box.append(liveBox);sec.append(box);body.append(sec);
  try{
    const r=await api("/v1/en-vivo?desde=0");
    const evs=(r.eventos||[]).slice(-6).reverse();
    liveBox.replaceChildren();
    if(!evs.length){liveBox.textContent="Sin eventos recientes en esta sesión.";return;}
    for(const e of evs){
      const ln=cfgEl("div","cfg-log-line");
      ln.append(cfgEl("span","cfg-log-tag",String(e.tipo||"info")),cfgEl("span","",String(e.texto||"").slice(0,180)));
      liveBox.append(ln);
    }
  }catch(err){liveBox.textContent="Conecta Matick para leer la actividad reciente ("+err.message+").";}
}
function showSettingsSection(id){
  const resolved=settingAliases[id]||id;
  const section=settingSections.find(item=>item.id===resolved)||settingSections[0];
  state.settingsSection=section.id;
  $("settings-title").textContent=section.label;
  $("settings-description").textContent=section.desc;
  const titleBadge=$("settings-badge");
  if(titleBadge){
    const bTxt=section.titleBadge||"";
    titleBadge.textContent=bTxt;titleBadge.hidden=!bTxt;
  }
  for(const node of settingsLinks.children){
    if(node.dataset?.settingsSection)node.classList.toggle("active",node.dataset.settingsSection===section.id);
  }
  const body=$("settings-body");body.replaceChildren();
  const add=(node)=>body.append(node);
  const sid=section.id;
  if(sid==="revision"){renderRevision(body);}
  else if(sid==="matickcode"){renderMatickCode(body);}
  else if(sid==="modelos"){renderModelosConfig(body);}
  else if(sid==="computadora"){renderComputadoraSettings(body);}
  else if(sid==="navegador"){renderNavegadorSettings(body);}
  else if(sid==="apariencia"){renderAparienciaSettings(body);}
  else if(sid==="sistema"){renderSistemaSettings(body);}
  else if(sid==="chat"){renderChatSettings(body);}
  else if(sid==="conexiones"){renderConexionesSettings(body);}
  else if(sid==="rendimiento"){renderRendimientoSettings(body);}
  else if(sid==="agentes"){renderAgentesSettings(body);}
  else if(sid==="datos"){renderDatosSettings(body);}
  else if(sid==="registros"){renderRegistrosSettings(body);}
  else if(sid==="general"){
    const versionPanel=document.createElement("div");versionPanel.className="settings-card";
    versionPanel.innerHTML='<div class="settings-group-title">Actualizaciones de Morlet · Matick Studio LM v2.0</div><div class="setting-row"><div><strong>Versión instalada</strong><small>Esta copia portable x64 de Morlet</small></div><span class="setting-value" id="settings-version-value" data-matick-version title="Clic secundario para ver la fecha de la versión">2.0</span></div><div class="setting-row"><div><strong id="update-title">Estado de GitHub</strong><small id="update-summary" role="status" aria-live="polite">Consultando DannMorlet/IA-Local-Cursor…</small></div><span class="setting-value" id="update-badge">—</span></div><div class="settings-actions"><button class="ghost" id="check-update">Buscar actualizaciones</button><button class="primary" id="download-update" disabled>Descargar y verificar</button><button class="primary hidden" id="install-update">Reiniciar e instalar</button></div><a class="settings-release hidden" id="update-release" target="_blank" rel="noopener noreferrer">Ver release en GitHub</a><p class="hint">Solo instala una release estable más nueva, publicada en el repositorio, con paquete x64 y SHA-256 válido. El staging queda fuera de esta carpeta y no toca modelos ni integraciones.</p></div>';
    add(versionPanel);
    const preferences=document.createElement("div");preferences.className="settings-card";preferences.innerHTML='<div class="settings-group-title">Preferencias rápidas</div><label class="setting-row setting-select"><span><strong>Apariencia</strong><small>Se guarda en este navegador.</small></span><select id="appearance-select"><option value="light">Claro (Claude)</option><option value="dark">Oscuro</option></select></label>';
    add(preferences);
    const version=document.createElement("div");version.className="settings-card";version.append(settingsRow("Repositorio de actualizaciones","DannMorlet/IA-Local-Cursor","No consulta commits sin paquete listo."));add(version);
    bindUpdateControls();setAppearance(localStorage.getItem("matick-appearance")||"light");
    checkMatickUpdate(false);
  }else if(sid==="mascota"){
    const card=document.createElement("div");card.className="settings-card";
    const heading=document.createElement("div");heading.className="settings-group-title";heading.textContent="Personalizar a Mini-Clare";card.append(heading);
    const description=document.createElement("p");description.className="hint";description.textContent="Ajusta el tamaño de Clare Redfield. El cambio se ve al instante y se guarda en este navegador.";card.append(description);
    const row=document.createElement("div");row.className="clare-size-setting";
    const label=document.createElement("label");label.htmlFor="clare-size-setting";label.textContent="Tamaño de la mascota";
    const range=document.createElement("input");range.id="clare-size-setting";range.type="range";range.min="56";range.max="192";range.step="4";range.setAttribute("aria-label","Tamaño de Mini-Clare");
    const value=document.createElement("output");value.id="clare-size-value";value.htmlFor=range.id;
    const reset=document.createElement("button");reset.type="button";reset.className="ghost";reset.textContent="Restablecer";
    let saveTimer=0;
    const savedSize=Number(localStorage.getItem("matick-clare-size"));
    const savedSizeValid=Number.isInteger(savedSize)&&savedSize>=56&&savedSize<=192;
    let hasCustomSize=localStorage.getItem("matick-clare-size-custom")==="1"||(savedSizeValid&&savedSize!==168);
    const applySize=(size,save=true)=>{
      const normalized=Math.min(192,Math.max(56,Number(size)||112));range.value=String(normalized);value.value=normalized+" px";
      localStorage.setItem("matick-clare-size",String(normalized));
      if(save){localStorage.setItem("matick-clare-size-custom","1");hasCustomSize=true;}
      window.dispatchEvent(new CustomEvent("matick:clare-size",{detail:{size:normalized}}));
      if(save){clearTimeout(saveTimer);saveTimer=setTimeout(()=>api("/v1/mascota/escritorio",{size:normalized}).catch(()=>{}),140);}
    };
    range.addEventListener("input",()=>applySize(range.value));reset.addEventListener("click",()=>applySize(112));
    row.append(label,range,value,reset);card.append(row);
    const bubbleRow=document.createElement("div");bubbleRow.className="clare-size-setting";
    const bubbleLabel=document.createElement("label");bubbleLabel.htmlFor="clare-bubble-setting";bubbleLabel.textContent="Globos y barra para escribir";
    const bubbleRange=document.createElement("input");bubbleRange.id="clare-bubble-setting";bubbleRange.type="range";bubbleRange.min="60";bubbleRange.max="130";bubbleRange.step="5";bubbleRange.setAttribute("aria-label","Tamaño de los globos y la barra de Mini-Clare");
    const bubbleValue=document.createElement("output");bubbleValue.htmlFor=bubbleRange.id;
    const bubbleReset=document.createElement("button");bubbleReset.type="button";bubbleReset.className="ghost";bubbleReset.textContent="Restablecer";
    let bubbleTimer=0;
    const applyBubble=(pct,save=true)=>{
      const n=Math.min(130,Math.max(60,Math.round((Number(pct)||85)/5)*5));bubbleRange.value=String(n);bubbleValue.value=n+" %";
      if(save){clearTimeout(bubbleTimer);bubbleTimer=setTimeout(()=>api("/v1/mascota/escritorio",{escala:n/100}).catch(()=>{}),160);}
    };
    bubbleRange.addEventListener("input",()=>applyBubble(bubbleRange.value));bubbleReset.addEventListener("click",()=>applyBubble(85));
    bubbleRow.append(bubbleLabel,bubbleRange,bubbleValue,bubbleReset);card.append(bubbleRow);
    const barRow=document.createElement("div");barRow.className="clare-desktop-setting";
    const barCopy=document.createElement("div");const barTitle=document.createElement("strong");barTitle.textContent="Barra para escribir";const barHint=document.createElement("small");barHint.textContent="Compacta deja solo los botones de escribir y de voz; también se cambia con un clic en la barra.";barCopy.append(barTitle,barHint);
    const barButton=document.createElement("button");barButton.type="button";barButton.className="ghost";barButton.textContent="Hacerla compacta";
    let barCompact=false;
    const showBar=v=>{barCompact=v;barButton.textContent=v?"Mostrarla completa":"Hacerla compacta";};
    barButton.addEventListener("click",()=>{const next=!barCompact;showBar(next);api("/v1/mascota/escritorio",{barra_compacta:next}).catch(()=>showBar(!next));});
    barRow.append(barCopy,barButton);card.append(barRow);add(card);
    applySize(hasCustomSize?savedSize:112,false);
    applyBubble(85,false);
    api("/v1/mascota/escritorio").then(s=>{if(typeof s.escala==="number")applyBubble(s.escala*100,false);showBar(s.barra_compacta===true);if(!hasCustomSize&&Number.isInteger(s.size)&&s.size!==168){applySize(s.size,false);}}).catch(()=>{});
    const desktopRow=document.createElement("div");desktopRow.className="clare-desktop-setting";
    const desktopCopy=document.createElement("div");const desktopTitle=document.createElement("strong");desktopTitle.textContent="Mascota flotante";const desktopHint=document.createElement("small");desktopHint.textContent="Clare se mueve por el escritorio; el fondo es transparente.";desktopCopy.append(desktopTitle,desktopHint);
    const desktopStatus=document.createElement("span");desktopStatus.className="setting-value";desktopStatus.textContent="Consultando…";
    const desktopButton=document.createElement("button");desktopButton.type="button";desktopButton.className="primary";desktopButton.textContent="Mostrar en escritorio";desktopButton.disabled=true;
    let desktopVisible=false;
    const tellPetVisibility=visible=>window.dispatchEvent(new CustomEvent("matick:desktop-pet-visibility",{detail:{visible}}));
    const updateDesktop=async(visible)=>{
      desktopButton.disabled=true;desktopStatus.textContent="Aplicando…";
      try{const saved=await api("/v1/mascota/escritorio",{visible,size:Number(range.value)});desktopVisible=saved.visible;tellPetVisibility(desktopVisible);desktopButton.textContent=desktopVisible?"Ocultar del escritorio":"Mostrar en escritorio";desktopStatus.textContent=desktopVisible?"Visible y arrastrable":"Oculta";}
      catch(error){desktopStatus.textContent="No se pudo cambiar: "+error.message;}
      finally{desktopButton.disabled=false;}
    };
    desktopButton.addEventListener("click",()=>updateDesktop(!desktopVisible));
    desktopRow.append(desktopCopy,desktopStatus,desktopButton);card.append(desktopRow);add(card);
    api("/v1/mascota/escritorio").then(saved=>{desktopVisible=saved.visible;tellPetVisibility(desktopVisible);desktopButton.textContent=desktopVisible?"Ocultar del escritorio":"Mostrar en escritorio";desktopStatus.textContent=desktopVisible?"Visible y arrastrable":"Oculta";desktopButton.disabled=false;}).catch(error=>{desktopStatus.textContent="Conecta Matick para activarla.";desktopButton.title=error.message;});
    showVoiceSettings(add);
  }else if(sid==="voz"){
    showVoiceSettings(add);
  }else if(sid==="motores"){
    const card=document.createElement("div");card.className="settings-card";
    const lista=document.createElement("div");lista.textContent="Consultando paquetes instalados…";
    const abrir=document.createElement("button");abrir.type="button";abrir.className="primary settings-jump";abrir.textContent="Administrar motores y descargas";
    abrir.onclick=()=>view("motors");
    card.append(lista,abrir);add(card);
    fetch("/app/motores.json",{cache:"no-store"}).then(async r=>{
      if(!r.ok)throw Error();
      const datos=await r.json();
      lista.replaceChildren(
        settingsRow("Motor activo de Matick",datos.llama_activo_info?.titulo||datos.llama_activo||"Sin identificar","Matick.cpp"),
        settingsRow("Colibrì NVMe-MoE (30B–744B)",datos.colibri?.instalado?`${datos.colibri.version} · ${datos.colibri.total_motores||13} motores · ${datos.colibri.cuda?"CUDA":"CPU/Vulkan"}`:"No instalado",datos.matick_cpp_modo||"auto")
      );
      for(const p of datos.paquetes_lmstudio||[])lista.append(settingsRow(p.nombre,p.version,"Instalado en LM Studio"));
    }).catch(()=>lista.textContent="No se pudo consultar el inventario.");
  }else if(sid==="maticklink"){
    showRedSettings(add);showCelularSettings(add);
    const telefono=document.createElement("div");telefono.className="settings-card";
    telefono.innerHTML='<div class="settings-group-title">Teléfono en la PC</div><p class="hint">Puedes usar depuración inalámbrica por Wi-Fi o Tailscale; el USB es opcional. En Android activa Opciones de desarrollador → Depuración inalámbrica. Para emparejar, introduce la IP del teléfono, el puerto de conexión, el puerto temporal y el código de 6 dígitos que muestra Android. El código solo se usa una vez y no se guarda.</p><label class="setting-row setting-select"><span><strong>Conexión</strong><small>Wi-Fi prioriza ADB inalámbrico; Tailscale requiere ambos dispositivos en línea.</small></span><select id="link-telefono-conexion"><option value="wifi">Wi-Fi</option><option value="tailscale">Tailscale</option><option value="usb">Solo USB</option><option value="auto">Automática</option></select></label><label class="setting-row"><span><strong>IP del teléfono (opcional)</strong><small>Dirección privada Wi-Fi o IP 100.x de Tailscale; no se escanea la red.</small></span><input id="link-telefono-ip" type="text" inputmode="decimal" autocomplete="off" placeholder="192.168.1.20 o 100.x.x.x"></label><label class="setting-row"><span><strong>Puerto ADB</strong><small>Usa el puerto que muestra Depuración inalámbrica; 5555 solo aplica si lo configuraste así.</small></span><input id="link-telefono-puerto" type="number" min="1" max="65535" value="5555"></label><label class="setting-row"><span><strong>Puerto temporal de emparejamiento</strong><small>Déjalo vacío si el dispositivo ya está emparejado.</small></span><input id="link-telefono-puerto-emparejar" type="number" min="1" max="65535"></label><label class="setting-row"><span><strong>Código temporal de 6 dígitos</strong><small>No se almacena; se borra al intentar conectar.</small></span><input id="link-telefono-codigo" type="password" inputmode="numeric" autocomplete="one-time-code" maxlength="6"></label><label class="setting-row setting-select"><span><strong>Video del teléfono</strong><small>La compatibilidad depende del codificador de Android.</small></span><select id="link-telefono-codec"><option value="h264">H.264 compatible</option><option value="h265">HEVC</option><option value="av1">AV1</option></select></label><label class="setting-row setting-select"><span><strong>Teclado de la PC</strong><small>Compatible para escribir texto; físico virtual para juegos y teclas especiales.</small></span><select id="link-teclado"><option value="sdk">Compatible</option><option value="uhid">Físico virtual (UHID)</option></select></label><label class="setting-row setting-select"><span><strong>Copiar y pegar texto</strong><small>Sincroniza durante la sesión del visor; Ctrl+C y Ctrl+V dependen de la aplicación.</small></span><input type="checkbox" id="link-portapapeles"></label><div class="settings-actions"><button type="button" class="primary" id="link-abrir-telefono">Abrir teléfono en PC</button></div><p class="hint">El visor se abre en una ventana propia. El puerto temporal de emparejamiento puede cambiar; si Tailscale está fuera de línea, actívalo en el teléfono y vuelve a intentar.</p>';
    add(telefono);
    $("link-telefono-conexion").value=localStorage.getItem("matick-link-conexion")||"wifi";
    $("link-telefono-conexion").addEventListener("change",e=>localStorage.setItem("matick-link-conexion",e.target.value));
    $("link-telefono-ip").value=localStorage.getItem("matick-link-telefono-ip")||"";
    $("link-telefono-ip").addEventListener("change",e=>localStorage.setItem("matick-link-telefono-ip",e.target.value.trim()));
    $("link-telefono-puerto").value=localStorage.getItem("matick-link-telefono-puerto")||"5555";
    $("link-telefono-puerto").addEventListener("change",e=>localStorage.setItem("matick-link-telefono-puerto",e.target.value));
    $("link-telefono-codec").value=$("telefono-codec")?.value||"h264";
    $("link-telefono-codec").addEventListener("change",e=>{if($("telefono-codec"))$("telefono-codec").value=e.target.value;});
    $("link-teclado").value=localStorage.getItem("matick-link-teclado")==="uhid"?"uhid":"sdk";
    $("link-teclado").addEventListener("change",e=>localStorage.setItem("matick-link-teclado",e.target.value));
    $("link-portapapeles").checked=localStorage.getItem("matick-link-portapapeles")!=="false";
    $("link-portapapeles").addEventListener("change",e=>localStorage.setItem("matick-link-portapapeles",String(e.target.checked)));
    $("link-abrir-telefono").addEventListener("click",abrirTelefonoPc);
    const info=document.createElement("div");info.className="settings-card";
    info.append(settingsRow("PC → teléfono","JPEG + audio PCM","Resolución, cuadros por segundo y límite de vídeo se eligen en Morlet Reloj. El audio usa el loopback de Windows a 48 kHz estéreo; instala soundcard en el runtime de Matick y actívalo con el botón de altavoz."));
    info.append(settingsRow("Teléfono → PC","scrcpy","H.264, HEVC o AV1 se eligen en la barra lateral y dependen de la compatibilidad del teléfono y de depuración autorizada."));
    info.append(settingsRow("HEVC, AV1 y PyroWave para PC → teléfono","Pendientes","Estos códecs todavía no están integrados en esa dirección. La tasa y la latencia requieren pruebas reales."));
    add(info);
  }else if(sid==="camara"){
    if(window.matickCamaraAjustes)window.matickCamaraAjustes(add);else add(settingsRow("Cámara","Cargando…","Vuelve a abrir esta sección en un momento."));
  }else if(sid==="remoto"){
    showRedSettings(add);showCelularSettings(add);
  }else if(sid==="seguridad"){
    showSecuritySettings();
    mcLeer().then(mc=>{
      if(!mc?.ajustes||!body.isConnected||state.settingsSection!=="seguridad")return;
      const sExtra=cfgEl("div","cfg-section");
      sExtra.append(cfgEl("h3","cfg-sec-title","Límite adicional"));
      sExtra.append(cfgRow({
        title:"Permitir modo «Acceso completo»",
        desc:"Si lo apagas, Matick bloquea ese modo y baja automáticamente a «Ejecutar automáticamente».",
        control:cfgSwitch(!!mc.ajustes.permitir_acceso_completo,"Permitir acceso completo",async next=>{
          await api("/v1/matick-code",{permitir_acceso_completo:next});
          await refreshSecuritySettings().catch(()=>{});
          showMessage(next?"Modo Acceso completo permitido.":"Modo Acceso completo desactivado.");
        })
      }));
      add(sExtra);
    });
  }else if(sid==="api"){
    showApiSettings(add);
  }else if(sid==="atajos"){
    const card=cfgEl("div","settings-card");
    for(const [accion,desc,teclas] of [
      ["Abrir o cerrar Configuración","Alterna esta vista desde cualquier pantalla.","Ctrl + ,"],
      ["Ocultar o mostrar barra lateral","Expande el espacio principal de lectura.","Ctrl + B"],
      ["Enviar mensaje","Envía tu consulta en Chat o Trabajo.","Ctrl + Enter"],
      ["Detener Uso de la computadora","Corta al instante cualquier acción de mouse o teclado.","Esc"],
      ["Abrir paleta de comandos","Busca acciones, proyectos o conversaciones.","Ctrl + K"]
    ]){
      const k=cfgEl("kbd","cfg-kbd",teclas);
      card.append(cfgRow({title:accion,desc,control:k}));
    }
    add(card);
  }else if(sid==="acerca"){
    const card=cfgEl("div","settings-card");
    card.append(
      settingsRow("Producto","Morlet · Matick Studio LM v2.0","Ecosistema local de IA, herramientas MCP, agentes, Office IA y diseño 3D."),
      settingsRow("Repositorio","DannMorlet/IA-Local-Cursor","Actualizaciones únicamente mediante releases verificadas con SHA-256."),
      settingsRow("Equipo objetivo","Windows 11 x64 · RTX 5060 · NPU Intel AI Boost","Inferencia híbrida local con Matick.cpp (Colibrì NVMe + CUDA) y OpenVINO.")
    );
    const acc=cfgEl("div","settings-actions");
    const btnFicha=cfgEl("button","primary","Ver ficha completa de Matick v2.0");btnFicha.type="button";
    btnFicha.addEventListener("click",()=>{const d=$("morlet-acerca");if(d&&!d.open)d.showModal();});
    acc.append(btnFicha);card.append(acc);add(card);
  }
}
/* Estado y controles del enlace real de Morlet Reloj. */
function showVoiceSettings(add){
    const voiceCard=document.createElement("div");voiceCard.className="settings-card";
    const voiceHeading=document.createElement("div");voiceHeading.className="settings-group-title";voiceHeading.textContent="Voz y acciones rápidas";voiceCard.append(voiceHeading);
    const voiceSelectRow=document.createElement("label");voiceSelectRow.className="setting-row setting-select";
    const voiceSelectCopy=document.createElement("span");voiceSelectCopy.innerHTML='<strong>Voz instalada</strong><small>La voz elegida se usa en Mini-Clare, incluida la mascota flotante.</small>';
    const voiceSelect=document.createElement("select");voiceSelect.id="clare-voice-select";voiceSelect.setAttribute("aria-label","Voz instalada para Mini-Clare");
    const voiceStatus=document.createElement("small");voiceStatus.className="hint";voiceStatus.setAttribute("role","status");voiceStatus.setAttribute("aria-live","polite");voiceStatus.textContent="Buscando voces instaladas…";
    voiceSelectRow.append(voiceSelectCopy,voiceSelect);voiceCard.append(voiceSelectRow,voiceStatus);
    let savedVoice="";
    let availableVoices=[];
    const voiceKey=voice=>voice.voiceURI||voice.name;
    const applyVoice=voiceId=>{
      savedVoice=voiceId;
      try{localStorage.setItem("matick-clare-voice",voiceId);}catch{}
      window.dispatchEvent(new CustomEvent("matick:clare-voice",{detail:{voice:voiceId}}));
      api("/v1/mascota/escritorio",{voice:voiceId}).catch(()=>{});
      const chosen=availableVoices.find(item=>item.voiceURI===voiceId);
      const natural=VOCES_NATURALES.find(v=>"neural:"+v.id===voiceId);
      voiceStatus.textContent=natural?"Mini-Clare hablará con "+natural.nombre+(natural.en_linea?". Sin internet usa Claude (Piper) en tu PC.":"."):
        chosen?"Mini-Clare usará "+chosen.name+" ("+chosen.lang+"), voz de Windows.":"Mini-Clare usará Dalia, la voz natural mexicana.";
    };
    const refreshVoices=()=>{
      if(!voiceSelect.isConnected){if(window.speechSynthesis)speechSynthesis.removeEventListener("voiceschanged",refreshVoices);return;}
      availableVoices=window.speechSynthesis?speechSynthesis.getVoices():[];
      const prior=voiceSelect.value||savedVoice||localStorage.getItem("matick-clare-voice")||"";
      const firma=VOCES_NATURALES.length+"|"+availableVoices.length;
      if(voiceSelect.dataset.firma===firma&&voiceSelect.options.length)return;   // no reconstruir mientras eliges
      voiceSelect.dataset.firma=firma;
      voiceSelect.replaceChildren();
      const automatic=document.createElement("option");automatic.value="";automatic.textContent="Automática (Dalia, mexicana natural)";voiceSelect.append(automatic);
      if(VOCES_NATURALES.length){
        const g=document.createElement("optgroup");g.label="Voces naturales (como Alexa / Copilot)";
        for(const v of VOCES_NATURALES){const o=document.createElement("option");o.value="neural:"+v.id;o.textContent=v.nombre+(v.en_linea?" · en línea":" · sin internet")+(v.disponible?"":" (no instalada)");o.disabled=!v.disponible;g.append(o);}
        voiceSelect.append(g);
      }
      if(availableVoices.length){
        const g=document.createElement("optgroup");g.label="Voces de Windows (robóticas)";
        for(const voice of availableVoices){
          const option=document.createElement("option");option.value=voiceKey(voice);option.textContent=voice.name+" — "+voice.lang+(voice.default?" (predeterminada)":"");g.append(option);
        }
        voiceSelect.append(g);
      }
      const esNatural=prior.startsWith("neural:")&&VOCES_NATURALES.some(v=>"neural:"+v.id===prior);
      const match=availableVoices.find(item=>voiceKey(item)===prior||item.name===prior);
      voiceSelect.value=esNatural?prior:match?voiceKey(match):"";
      if(prior&&!esNatural&&!match&&(availableVoices.length||!prior.startsWith("neural:"))&&VOCES_NATURALES.length){voiceStatus.textContent="La voz guardada ya no está; Mini-Clare usará Dalia.";applyVoice("");}
      else {savedVoice=voiceSelect.value;const n=VOCES_NATURALES.find(v=>"neural:"+v.id===voiceSelect.value);
        voiceStatus.textContent=n?"Voz actual: "+n.nombre+".":(voiceSelect.value?"Voz de Windows seleccionada.":"Voz actual: Dalia, mexicana natural.");}
    };
    voiceSelect.addEventListener("change",()=>applyVoice(voiceSelect.value));
    api("/v1/voz").then(r=>{VOCES_NATURALES.splice(0,VOCES_NATURALES.length,...(r.voces||[]));voiceSelect.dataset.firma="";refreshVoices();
      const nota=document.createElement("small");nota.className="hint";nota.textContent=r.nota||"";voiceCard.insertBefore(nota,voiceStatus.nextSibling);}).catch(()=>{});
    const voiceRefreshTimer=setInterval(()=>{if(document.getElementById("clare-voice-select")!==voiceSelect){clearInterval(voiceRefreshTimer);return;}refreshVoices();},1200);
    if(window.speechSynthesis){speechSynthesis.addEventListener("voiceschanged",refreshVoices);setTimeout(refreshVoices,100);}
    api("/v1/mascota/escritorio").then(saved=>{savedVoice=typeof saved.voice==="string"?saved.voice:"";try{if(savedVoice)localStorage.setItem("matick-clare-voice",savedVoice);}catch{}window.dispatchEvent(new CustomEvent("matick:clare-voice",{detail:{voice:savedVoice}}));refreshVoices();}).catch(()=>refreshVoices());
    const voiceText=document.createElement("textarea");voiceText.id="clare-settings-text";voiceText.rows=3;voiceText.maxLength=500;voiceText.value="¡Hola, Mi Lord! Soy Mini-Clare. ¿Qué hacemos hoy? Ya quedó lista tu música, y si quieres te organizo las descargas. ¡Órale, vamos!";voiceText.setAttribute("aria-label","Texto para que Mini-Clare lo diga");
    const voiceActions=document.createElement("div");voiceActions.className="settings-actions";
    const speakButton=document.createElement("button");speakButton.type="button";speakButton.className="primary";speakButton.textContent="Escuchar muestra";speakButton.addEventListener("click",()=>window.dispatchEvent(new CustomEvent("matick:desktop-pet-command",{detail:{command:"hablar-texto",text:voiceText.value}})));
    const refreshVoiceButton=document.createElement("button");refreshVoiceButton.type="button";refreshVoiceButton.className="ghost";refreshVoiceButton.textContent="Actualizar voces";refreshVoiceButton.addEventListener("click",refreshVoices);
    const stopButton=document.createElement("button");stopButton.type="button";stopButton.className="ghost";stopButton.textContent="Detener voz";stopButton.addEventListener("click",()=>window.dispatchEvent(new CustomEvent("matick:desktop-pet-command",{detail:{command:"detener"}})));
    const readLabel=document.createElement("label");readLabel.className="clare-read-setting";const readToggle=document.createElement("input");readToggle.id="clare-read-setting";readToggle.type="checkbox";readToggle.checked=localStorage.getItem("matick-clare-autoread")!=="false";const readText=document.createElement("span");readText.textContent="Leer un resumen breve al terminar cada respuesta";readLabel.append(readToggle,readText);readToggle.addEventListener("change",()=>{const control=$("clare-autoread");if(control){control.checked=readToggle.checked;control.dispatchEvent(new Event("change"));}try{localStorage.setItem("matick-clare-autoread",String(readToggle.checked));}catch{}});
    const speed=document.createElement("label");
    speed.className="setting-row setting-select";
    speed.innerHTML='<span><strong>Velocidad de lectura</strong><small>Se aplica a la voz de Clare en esta ventana.</small></span><select aria-label="Velocidad de lectura"></select>';
    const rates=speed.querySelector("select");
    for(const rate of ["0.75","1","1.25","1.5","2"])rates.add(new Option(rate+"×",rate));
    rates.value=localStorage.getItem("matick-voz-ritmo")||"1";
    rates.onchange=()=>localStorage.setItem("matick-voz-ritmo",rates.value);
    voiceCard.append(speed);
    voiceActions.append(speakButton,refreshVoiceButton,stopButton);voiceCard.append(voiceText,voiceActions,readLabel);add(voiceCard);
}
/* Tu celular desde la PC: ficha real (adb), portapapeles compartido y mandar archivos a Morlet Reloj. */
function showCelularSettings(add){
  const panel=document.createElement("div");panel.className="settings-card";
  const titulo=document.createElement("div");titulo.className="settings-group-title";titulo.textContent="Tu celular";panel.append(titulo);
  const contenido=document.createElement("div");panel.append(contenido);
  const acciones=document.createElement("div");acciones.className="settings-actions";panel.append(acciones);
  const mensaje=document.createElement("p");mensaje.className="hint";mensaje.setAttribute("role","status");panel.append(mensaje);
  const nota=document.createElement("p");nota.className="hint";nota.textContent="Matick revisa y maneja el celular por depuración (cable o Wi-Fi). Manejarlo (abrir apps, tocar, escribir) solo funciona con Escritorio Local encendido. El portapapeles pasa texto, imágenes y videos en ambos sentidos; carpetas no.";panel.append(nota);
  add(panel);
  let datos=null,busy=false;
  const archivo=document.createElement("input");archivo.type="file";archivo.hidden=true;panel.append(archivo);
  const button=(label,fn,active)=>{const b=document.createElement("button");b.type="button";b.className=active?"primary":"ghost";b.textContent=label;b.disabled=busy;b.addEventListener("click",fn);return b;};
  async function accion(cuerpo,aviso){busy=true;pintar();try{const r=await api("/v1/celular",cuerpo);if(r.ficha)datos.ficha=r.ficha;if("portapapeles" in r)datos.portapapeles=r.portapapeles;mensaje.textContent=r.aviso||aviso||"";}catch(e){mensaje.textContent=e.message;}finally{busy=false;pintar();}}
  function pintar(){
    contenido.replaceChildren();acciones.replaceChildren();
    if(!datos){contenido.append(settingsRow("Celular","Sin datos","Conecta la sesión local."));return;}
    const p=datos.ficha;
    if(!p){contenido.append(settingsRow("Ficha del celular","Sin leer","Conecta el celular una vez por cable con depuración USB y pulsa Actualizar."));}
    else{
      const b=p.bateria||{};
      contenido.append(settingsRow(p.modelo||"Celular",p.sistema||"",p.chip||""));
      contenido.append(settingsRow("Memoria",(p.ram_gb||"?")+" GB RAM","+"+(p.ram_virtual_gb||0)+" GB virtual · "+(p.ram_libre_gb||"?")+" GB libres"));
      contenido.append(settingsRow("Almacenamiento",(p.almacenamiento_libre_gb||"?")+" GB libres","de "+(p.almacenamiento_total_gb||"?")+" GB · apps "+(p.apps_gb||0)+" GB · datos de apps "+(p.datos_de_apps_gb||0)+" GB · fotos "+(p.fotos_gb||0)+" GB · videos "+(p.videos_gb||0)+" GB"));
      contenido.append(settingsRow("Batería",(b.nivel??"?")+" %","Salud "+(b.salud_pct??"?")+" % ("+(b.capacidad_mah??"?")+" de "+(b.diseno_mah??"?")+" mAh) · "+(b.temperatura_c??"?")+" °C"));
      const apps=(p.apps_mas_pesadas||[]).slice(0,5).map(a=>a.paquete+" "+a.gb+" GB").join(" · ");
      if(apps)contenido.append(settingsRow("Lo que más ocupa","",apps));
      contenido.append(settingsRow("Última lectura",p.actualizado||"","Se renueva sola cada 10 minutos mientras el celular esté conectado."));
    }
    acciones.append(button("Actualizar ficha",()=>accion({accion:"actualizar"},"Ficha actualizada."),true));
    acciones.append(button("Portapapeles: "+(datos.portapapeles?"activado":"apagado"),()=>accion({accion:"portapapeles",activo:!datos.portapapeles}),!!datos.portapapeles));
    acciones.append(button("Mandar archivo al celular",()=>archivo.click()));
  }
  archivo.addEventListener("change",()=>{
    const f=archivo.files&&archivo.files[0];archivo.value="";if(!f)return;
    if(f.size>9*1024*1024){mensaje.textContent="Ese archivo pesa más de 9 MB: cópialo en el Explorador y llega por el portapapeles.";return;}
    const lector=new FileReader();
    lector.onload=()=>accion({accion:"enviar",nombre:f.name,datos:String(lector.result).split(",")[1]||""});
    lector.readAsDataURL(f);
  });
  pintar();
  api("/v1/celular").then(r=>{datos=r;pintar();}).catch(e=>{mensaje.textContent="No se pudo consultar el celular: "+e.message;});
}
function showRedSettings(add){
  const panel=document.createElement("div");panel.className="settings-card";
  const titulo=document.createElement("div");titulo.className="settings-group-title";titulo.textContent="Conexiones de Morlet Reloj";panel.append(titulo);
  const nota=document.createElement("p");nota.className="hint";nota.textContent="El teléfono se empareja con autorización en esta PC. LAN y Tailscale comparten el mismo interruptor del enlace; el servidor de administración permanece en esta computadora. Una dirección detectada no confirma que el teléfono pueda alcanzarla.";panel.append(nota);
  const contenido=document.createElement("div");panel.append(contenido);add(panel);
  const acciones=document.createElement("div");acciones.className="settings-actions";panel.append(acciones);
  const mensaje=document.createElement("p");mensaje.className="hint";mensaje.setAttribute("role","status");panel.append(mensaje);
  let busy=false, timer=0, ultimo=null, ajustes=null;
  const button=(label,fn,active)=>{const b=document.createElement("button");b.type="button";b.className=active?"primary":"ghost";b.textContent=label;b.disabled=busy;b.addEventListener("click",fn);return b;};
  async function enviar(path,datos){busy=true;pintar();try{await api(path,datos);await leer();window.dispatchEvent(new Event("matick:enlace-cambio"));}catch(e){mensaje.textContent="No se pudo cambiar: "+e.message;}finally{busy=false;pintar();}}
  function pintar(){
    contenido.replaceChildren();acciones.replaceChildren();
    if(!ultimo||!ajustes){contenido.append(settingsRow("Estado","Sin datos","Conecta la sesión local para consultar el enlace."));return;}
    const e=ultimo, r=e.remoto||{}, ips=e.ips||[];
    const ts=ips.filter(x=>{const p=x.split(".").map(Number);return p[0]===100&&p[1]>=64&&p[1]<=127;});
    const lan=ips.filter(x=>!ts.includes(x));
    contenido.append(settingsRow("Enlace del teléfono",e.escuchando?"Escuchando":"Apagado",e.error||"HTTP del enlace · puerto "+e.puerto+" · descubrimiento UDP 8789."));
    contenido.append(settingsRow("Red local (LAN)",e.escuchando&&lan.length?"Dirección detectada":"No detectada",lan.length?lan.map(x=>"http://"+x+":"+e.puerto).join(" · "):"Sin dirección de red local detectada."));
    contenido.append(settingsRow("Tailscale",e.escuchando&&ts.length?"Dirección detectada":"No detectada",ts.length?ts.map(x=>"http://"+x+":"+e.puerto).join(" · "):"Se necesita una conexión Tailscale activa en esta PC y el teléfono."));
    contenido.append(settingsRow("Túnel por internet",e.tunel?.url?"Dirección registrada":"Sin dirección",e.tunel?.url||e.tunel?.error||"El túnel depende de Cloudflare y del enlace del teléfono."));
    const ds=e.dispositivos||[];contenido.append(settingsRow("Morlet Reloj",ds.length?ds.length+" emparejado(s)":"Sin emparejar",ds.length?ds.map(d=>(d.nombre||"Teléfono")+" · última actividad: "+(d.ultimo?new Date(d.ultimo).toLocaleString():"sin actividad registrada")).join("; "):"Abre Morlet Reloj y autoriza la solicitud en Matick."));
    const vs=r.viendo||[];contenido.append(settingsRow("Pantalla de la PC",vs.length?"Transmitiendo":"Sin transmisión",vs.length?vs.map(v=>v.nombre+" · "+v.fps+" FPS").join(", "):"Ver y controlar esta PC desde el teléfono son permisos independientes."));
    if(e.pendiente){contenido.append(settingsRow("Solicitud de conexión",e.pendiente.nombre,e.pendiente.ip));acciones.append(button("Permitir",()=>enviar("/v1/enlace-movil",{accion:"aprobar",id:e.pendiente.id}),true),button("Rechazar",()=>enviar("/v1/enlace-movil",{accion:"rechazar",id:e.pendiente.id})));}
    acciones.append(button(ajustes.reloj_conectar?"Apagar enlace":"Encender enlace",()=>enviar("/v1/matick-code",{reloj_conectar:!ajustes.reloj_conectar}),!!ajustes.reloj_conectar));
    acciones.append(button("Ver pantalla: "+(r.ver?"activado":"apagado"),()=>enviar("/v1/enlace-movil",{accion:"remoto",ver:!r.ver}),!!r.ver));
    acciones.append(button("Control de PC: "+(r.controlar?"activado":"apagado"),()=>enviar("/v1/enlace-movil",{accion:"remoto",controlar:!r.controlar}),!!r.controlar));
    if(vs.length)acciones.append(button("Cortar transmisión",()=>enviar("/v1/enlace-movil",{accion:"cortar"})));
    acciones.append(button("Abrir teléfono en PC",abrirTelefonoPc));
    const notaAndroid=document.createElement("p");notaAndroid.className="hint";notaAndroid.textContent="Puedes usar ADB por Wi-Fi o Tailscale después de activar y emparejar Depuración inalámbrica en Android; el enlace de Morlet Reloj por sí solo no ejecuta comandos en Android.";contenido.append(notaAndroid);
  }
  async function leer(){if(!panel.isConnected){clearInterval(timer);return;}try{const [e,a]=await Promise.all([api("/v1/enlace-movil"),api("/v1/matick-code")]);ultimo=e;ajustes=a.ajustes;pintar();}catch(e){mensaje.textContent="No se pudo consultar el estado: "+e.message;}}
  pintar();leer();timer=setInterval(()=>{if(!document.hidden&&!busy)leer();},4000);
}

/* ===== API local: clave, rutas y prueba con tokens en tiempo real ===== */
function apiNodo(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;}
async function leerSSE(response,onEvent){
  const reader=response.body.getReader(),dec=new TextDecoder();let buf="";
  for(;;){
    const {value,done}=await reader.read();if(done)break;
    buf+=dec.decode(value,{stream:true});
    let i;
    while((i=buf.indexOf("\n\n"))>=0){
      const bloque=buf.slice(0,i);buf=buf.slice(i+2);
      let evento="message",datos="";
      for(const linea of bloque.split("\n")){
        if(linea.startsWith("event:"))evento=linea.slice(6).trim();
        else if(linea.startsWith("data:"))datos+=linea.slice(5).trim();
      }
      if(!datos)continue;
      try{onEvent(evento,JSON.parse(datos));}catch{}
    }
  }
}
function showApiSettings(add){
  const card=apiNodo("div","settings-card");
  card.append(apiNodo("div","settings-group-title","API local de Matick"));
  const fUrl=settingsRow("Dirección","Consultando…","Solo escucha en esta PC (127.0.0.1); no se abre a la red.");
  const fEstado=settingsRow("Estado","Consultando…","Se inicia junto con Matick Studio LM.");
  card.append(fUrl,fEstado);
  const claveFila=apiNodo("div","setting-row api-key-row");
  const claveTxt=apiNodo("div");claveTxt.append(apiNodo("strong",null,"Clave para apps externas"),apiNodo("small",null,"Encabezado: Authorization: Bearer <clave>. Sobrevive a los reinicios."));
  const claveVal=apiNodo("code","api-key","••••••••");
  claveFila.append(claveTxt,claveVal);card.append(claveFila);
  const acciones=apiNodo("div","settings-actions");
  const bVer=apiNodo("button","ghost","Mostrar"),bCopiar=apiNodo("button","ghost","Copiar clave"),bEjemplo=apiNodo("button","ghost","Copiar ejemplo curl"),bNueva=apiNodo("button","ghost","Generar clave nueva");
  for(const b of [bVer,bCopiar,bEjemplo,bNueva])b.type="button";
  acciones.append(bVer,bCopiar,bEjemplo,bNueva);card.append(acciones);
  const aviso=apiNodo("p","hint","");aviso.setAttribute("role","status");card.append(aviso);
  add(card);

  const museCard=apiNodo("div","settings-card muse-card");
  museCard.append(apiNodo("div","settings-group-title","Muse de Meta · conector personal"));
  museCard.append(apiNodo("p","hint","Controla qué permisos tiene Muse desde WhatsApp, revisa su bitácora con hora y confirma acciones delicadas."));
  const museOpenApiRow=settingsRow("OpenAPI para Muse","Consultando…","Pega esta URL HTTPS en Muse al crear un conector personalizado.");
  const museOpenApiValue=museOpenApiRow.querySelector(".setting-value");
  museCard.append(museOpenApiRow);
  const museKeyRow=apiNodo("div","setting-row api-key-row");
  const museKeyText=apiNodo("div");
  museKeyText.append(apiNodo("strong",null,"Clave exclusiva de Muse"),apiNodo("small",null,"Authorization: Bearer <clave Muse>. No reemplaza la clave general de Matick."));
  const museKeyValue=apiNodo("code","api-muse-key","(no disponible)");
  museKeyRow.append(museKeyText,museKeyValue);museCard.append(museKeyRow);
  const museActions=apiNodo("div","settings-actions");
  const bMuseUrl=apiNodo("button","ghost","Copiar URL OpenAPI"),bMuseShow=apiNodo("button","ghost","Mostrar clave Muse");
  const bMuseCopy=apiNodo("button","ghost","Copiar clave Muse"),bMuseNew=apiNodo("button","ghost","Regenerar clave");
  for(const b of [bMuseUrl,bMuseShow,bMuseCopy,bMuseNew])b.type="button";
  museActions.append(bMuseUrl,bMuseShow,bMuseCopy,bMuseNew);museCard.append(museActions);

  const museCandadosBox=apiNodo("div","muse-candados");
  const museChecks={};
  const candadosDef=[
    ["trabajo_completo","Permiso total (Trabajo, monitor, jugador, archivos, HF, interruptores)","Si se apaga, Muse solo puede chatear en texto sin herramientas ni rutas de control."],
    ["permitir_escritorio","Escritorio Local y capturas rápidas (baja latencia)","Permite a Muse ver tu pantalla con DXGI y actuar con el cursor propio de Matick mientras la app esté abierta."],
    ["permitir_objetivos","Objetivos a distancia (botón de Objetivos)","Permite a Muse crear, reanudar o inyectar indicaciones en tareas largas (también cuenta si activas «Cualquier API» en 🎯 Objetivos)."],
    ["permitir_energia","Solicitudes de apagar/reiniciar/suspender (con confirmación)","Nunca se ejecuta sola ni a media tarea: Mini-Clare siempre te pregunta en pantalla."],
    ["permitir_webcam","Permitir webcam a Muse (candado aparte)","Apagado por defecto. Solo enciéndelo si quieres que Muse pueda ver la Cámara Web Principal."],
  ];
  for(const [clavePerm,tituloPerm,descPerm] of candadosDef){
    const lbl=apiNodo("label","muse-candado-row"+(clavePerm==="permitir_webcam"?" muse-candado-alerta":""));
    const chk=document.createElement("input");chk.type="checkbox";chk.dataset.musePerm=clavePerm;
    const txt=apiNodo("span","muse-candado-txt");
    txt.append(apiNodo("strong",null,tituloPerm),apiNodo("small",null,descPerm));
    lbl.append(chk,txt);museCandadosBox.append(lbl);museChecks[clavePerm]=chk;
  }
  museCard.append(museCandadosBox);

  const museVivoBanner=apiNodo("div","muse-vivo-banner");museVivoBanner.hidden=true;
  museCard.append(museVivoBanner);
  const museAviso=apiNodo("p","hint","");museAviso.setAttribute("role","status");museCard.append(museAviso);
  add(museCard);

  const museLogCard=apiNodo("div","settings-card muse-log-card");
  museLogCard.id="muse-bitacora-card";
  museLogCard.append(apiNodo("div","settings-group-title","Bitácora y avisos de Muse"));
  museLogCard.append(apiNodo("p","hint","Registro con hora de todo lo que Muse consultó o cambió en Matick, más avisos pendientes para WhatsApp."));
  const museLogBar=apiNodo("div","muse-log-bar");
  const museLogFiltro=apiNodo("select","muse-log-select");museLogFiltro.setAttribute("aria-label","Filtrar bitácora de Muse");
  for(const [v,t] of [["","Todas las acciones"],["cambios","Solo cambios"],["escritorio","Escritorio Local"],["chat","Chat"],["juego","Jugador"],["objetivos","Objetivos"],["archivo","Archivos"],["mascota","Mini-Clare"],["hf","Hugging Face"],["interruptor","Interruptores"],["energia","Energía"],["webcam","Webcam"],["seguridad","Bloqueados"]]){
    const o=apiNodo("option",null,t);o.value=v;museLogFiltro.append(o);
  }
  const bMuseLogRef=apiNodo("button","ghost","Actualizar"),bMuseLogClear=apiNodo("button","ghost","Limpiar bitácora");
  bMuseLogRef.type=bMuseLogClear.type="button";
  museLogBar.append(museLogFiltro,bMuseLogRef,bMuseLogClear);
  const museLogLista=apiNodo("div","muse-log-lista","Sin actividad registrada de Muse todavía.");
  const museAvisosDet=apiNodo("details","muse-detalles");
  const museAvisosSum=apiNodo("summary",null,"Avisos pendientes para Muse (0)");
  const museAvisosLista=apiNodo("div","muse-sublista","No hay avisos pendientes.");
  museAvisosDet.append(museAvisosSum,museAvisosLista);
  const museRecDet=apiNodo("details","muse-detalles");
  const museRecSum=apiNodo("summary",null,"Archivos enviados desde WhatsApp (0)");
  const museRecLista=apiNodo("div","muse-sublista","Todavía no llegan archivos de Muse.");
  museRecDet.append(museRecSum,museRecLista);
  museLogCard.append(museLogBar,museLogLista,museAvisosDet,museRecDet);
  add(museLogCard);

  // Matick → Muse (2026-11-24): Muse no recibe «push»; lo que mandes aquí queda en su buzón y le llega pegado
  // a su siguiente respuesta (o cuando consulte GET /muse/v1/buzon).
  const museEnvCard=apiNodo("div","settings-card muse-enviar-card");
  museEnvCard.id="muse-enviar-card";
  museEnvCard.append(apiNodo("div","settings-group-title","Mandar a Muse"));
  museEnvCard.append(apiNodo("p","hint","Escribe un mensaje y, si quieres, adjunta archivos (hasta 50 MB cada uno). Le llega a Muse en su siguiente respuesta. WhatsApp a veces no acepta archivos pesados: Muse recibe el tamaño y puede mandar el enlace en su lugar."));
  const museEnvTexto=apiNodo("textarea","muse-enviar-texto");
  museEnvTexto.rows=3;museEnvTexto.maxLength=4000;museEnvTexto.placeholder="Mensaje para Muse…";
  museEnvTexto.setAttribute("aria-label","Mensaje para Muse");
  const museEnvArch=apiNodo("input","muse-enviar-archivos");
  museEnvArch.type="file";museEnvArch.multiple=true;museEnvArch.setAttribute("aria-label","Archivos para Muse");
  const museEnvBar=apiNodo("div","settings-actions muse-enviar-bar");
  const bMuseEnv=apiNodo("button","primary","Mandar a Muse");bMuseEnv.type="button";
  const bMuseBuzon=apiNodo("button","ghost","Ver buzón");bMuseBuzon.type="button";
  museEnvBar.append(bMuseEnv,bMuseBuzon);
  const museEnvEstado=apiNodo("p","hint","");museEnvEstado.setAttribute("role","status");
  const museBuzonLista=apiNodo("div","muse-sublista muse-buzon-lista");museBuzonLista.hidden=true;
  museEnvCard.append(museEnvTexto,museEnvArch,museEnvBar,museEnvEstado,museBuzonLista);
  add(museEnvCard);
  const pintarBuzon=async()=>{
    try{
      const r=await api("/v1/muse/buzon");
      const items=(r.items||[]).slice().reverse();
      museBuzonLista.replaceChildren();
      if(!items.length){museBuzonLista.append(apiNodo("div",null,"El buzón está vacío."));return;}
      for(const it of items.slice(0,15)){
        const fila=apiNodo("div","muse-buzon-item");
        fila.append(apiNodo("strong",null,(it.entregado?"✓ Entregado · ":"⏳ Pendiente · ")+(it.hora||"")));
        fila.append(apiNodo("div",null,it.texto||"(solo archivos)"));
        for(const d of it.archivos||[])fila.append(apiNodo("div","hint","📎 "+d.nombre+" · "+Number(d.tamano_mb||0).toFixed(1)+" MB"));
        museBuzonLista.append(fila);
      }
    }catch(error){museBuzonLista.replaceChildren(apiNodo("div",null,"No pude leer el buzón: "+error.message));}
  };
  bMuseBuzon.addEventListener("click",()=>{museBuzonLista.hidden=!museBuzonLista.hidden;bMuseBuzon.textContent=museBuzonLista.hidden?"Ver buzón":"Ocultar buzón";if(!museBuzonLista.hidden)pintarBuzon();});
  bMuseEnv.addEventListener("click",async()=>{
    const texto=museEnvTexto.value.trim(),files=[...(museEnvArch.files||[])];
    if(!texto&&!files.length){museEnvEstado.textContent="Escribe un mensaje o elige un archivo.";return;}
    if(files.some(f=>f.size>50*1024*1024)){museEnvEstado.textContent="Cada archivo puede pesar hasta 50 MB.";return;}
    bMuseEnv.disabled=true;museEnvEstado.textContent="Mandando…";
    try{
      const ids=[];
      for(const f of files){
        const resp=await fetch("/v1/adjuntos",{method:"POST",headers:{Authorization:"Bearer "+state.token,"Content-Type":"application/octet-stream","X-Nombre":encodeURIComponent(f.name||"archivo")},body:f});
        const j=await resp.json().catch(()=>({}));
        if(!resp.ok)throw new Error(j.error||("no se pudo subir "+f.name));
        ids.push(j.id);
      }
      const r=await api("/v1/muse/enviar",{texto,adjuntos:ids});
      museEnvTexto.value="";museEnvArch.value="";
      museEnvEstado.textContent="Listo: quedó en el buzón de Muse"+((r.item?.archivos||[]).length?" con "+r.item.archivos.length+" archivo(s)":"")+". Le llega en su siguiente respuesta."+(r.aviso_whatsapp?" Hay archivos de más de 16 MB: Muse puede mandar el enlace si WhatsApp no los acepta.":"")+((r.rechazados||[]).length?" No se mandaron: "+r.rechazados.join(", ")+".":"");
      if(!museBuzonLista.hidden)pintarBuzon();
    }catch(error){museEnvEstado.textContent="No pude mandarlo a Muse: "+error.message;}
    finally{bMuseEnv.disabled=false;}
  });

  // Bot de Discord «Matick Studio LM»: un solo botón para apagar o volver a prender todo envío por Discord.
  const dcCard=apiNodo("div","settings-card");
  dcCard.append(apiNodo("div","settings-group-title","Discord · bot Matick Studio LM"));
  dcCard.append(apiNodo("p","hint","Apagado: el bot se desconecta en segundos y no contesta ni envía nada por Discord. Encendido: vuelve a conectarse solo."));
  const dcEstadoRow=settingsRow("Estado","Consultando…","Canales, mensajes directos y menciones según datos\\configuracion\\discord-bot.json.");
  const dcEstadoVal=dcEstadoRow.querySelector(".setting-value");
  dcCard.append(dcEstadoRow);
  const dcActions=apiNodo("div","settings-actions");
  const bDiscord=apiNodo("button","primary","…");bDiscord.type="button";bDiscord.disabled=true;
  dcActions.append(bDiscord);dcCard.append(dcActions);
  const dcAviso=apiNodo("p","hint","");dcAviso.setAttribute("role","status");dcCard.append(dcAviso);
  add(dcCard);
  let dcInfo=null;
  const pintarDiscord=d=>{
    dcInfo=d;
    const txtEstado=!d.tiene_token?"Sin token del bot":d.activo?("Encendido · "+(d.estado||"conectando")+(d.servidores?.length?" · "+d.servidores.join(", "):"")):"Apagado · no envía nada";
    if(dcEstadoVal)dcEstadoVal.textContent=txtEstado;
    bDiscord.textContent=d.activo?"⏸ Desactivar envíos por Discord":"▶ Activar envíos por Discord";
    bDiscord.className=d.activo?"ghost":"primary";
    bDiscord.setAttribute("aria-pressed",String(!!d.activo));
    bDiscord.disabled=false;
  };
  const cargarDiscord=async()=>{try{pintarDiscord(await api("/v1/discord"));}catch(e){if(dcEstadoVal)dcEstadoVal.textContent="No disponible";dcAviso.textContent="No se pudo leer el bot: "+e.message;}};
  bDiscord.addEventListener("click",async()=>{
    const activar=!dcInfo?.activo;bDiscord.disabled=true;
    try{pintarDiscord(await api("/v1/discord",{activo:activar}));dcAviso.textContent=activar?"Envíos activados: el bot se conecta en unos segundos.":"Envíos desactivados: el bot se desconecta y no manda nada.";setTimeout(cargarDiscord,7000);}
    catch(e){dcAviso.textContent="No se pudo cambiar: "+e.message;bDiscord.disabled=false;}
  });
  cargarDiscord();

  const rutas=apiNodo("div","settings-card");rutas.append(apiNodo("div","settings-group-title","Qué pueden pedir otras apps"));
  const lista=apiNodo("div","api-routes");rutas.append(lista);
  rutas.append(apiNodo("p","hint","Con \"stream\": true la respuesta llega token por token (Server-Sent Events). /v1/chat/completions funciona con clientes estilo OpenAI (Continue, Open WebUI, scripts) usando la clave de arriba."));
  add(rutas);

  const prueba=apiNodo("div","settings-card api-live");
  prueba.append(apiNodo("div","settings-group-title","Prueba en vivo por la API (tokens en tiempo real)"));
  const entrada=apiNodo("textarea","api-live-input");entrada.rows=2;entrada.maxLength=4000;entrada.value="Preséntate en dos frases y dime tres cosas que sabes hacer en mi PC.";
  entrada.setAttribute("aria-label","Mensaje para enviar por la API");
  const fila=apiNodo("div","settings-actions");
  const modo=apiNodo("select","api-live-mode");
  for(const [v,t] of [["chat","Chat"],["trabajo","Trabajo (herramientas)"],["mascota","Mini Clare (hace y habla)"],["objetivo","🎯 Objetivo autónomo (por horas)"]]){const o=apiNodo("option",null,t);o.value=v;modo.append(o);}
  modo.setAttribute("aria-label","Modo");
  const bEnviar=apiNodo("button","primary","Enviar por la API"),bParar=apiNodo("button","ghost","Detener");bEnviar.type=bParar.type="button";bParar.disabled=true;
  fila.append(modo,bEnviar,bParar);
  const medidor=apiNodo("div","api-live-meter");
  const mTok=apiNodo("span","api-meter-item","0 tokens"),mTps=apiNodo("span","api-meter-item","0.0 tok/s"),mSeg=apiNodo("span","api-meter-item","0.0 s"),mEst=apiNodo("span","api-meter-item api-meter-state","Listo");
  medidor.append(mEst,mTok,mTps,mSeg);
  const barra=apiNodo("div","api-live-bar");const relleno=apiNodo("div","api-live-bar-fill");barra.append(relleno);
  const razon=apiNodo("details","api-live-reason");const rSum=apiNodo("summary",null,"Razonamiento");const rTxt=apiNodo("pre","api-live-reason-text","");razon.append(rSum,rTxt);razon.hidden=true;
  const salida=apiNodo("div","api-live-output","La respuesta aparecerá aquí mientras el modelo la escribe.");
  const actividad=apiNodo("ol","api-live-activity");
  prueba.append(entrada,fila,medidor,barra,razon,salida,actividad);
  add(prueba);

  let info=null,mostrar=false,control=null,museMostrar=false;
  const pintarMuseClave=()=>{const k=info?.muse?.token||"";museKeyValue.textContent=k?(museMostrar?k:k.slice(0,12)+"••••••••••••"+k.slice(-4)):"(no disponible)";bMuseShow.textContent=museMostrar?"Ocultar clave Muse":"Mostrar clave Muse";};
  const pintarClave=()=>{claveVal.textContent=info?.token?(mostrar?info.token:info.token.slice(0,10)+"••••••••••••"+info.token.slice(-4)):"(no disponible)";bVer.textContent=mostrar?"Ocultar":"Mostrar";};
  const valor=(fila,t)=>{const v=fila.querySelector(".setting-value");if(v)v.textContent=t;};
  const pintarMusePermisos=p=>{
    if(!p)return;
    for(const [k,chk] of Object.entries(museChecks)){if(document.activeElement!==chk)chk.checked=Boolean(p[k]);}
  };
  const cargarMuseBitacora=async()=>{
    try{
      const f=museLogFiltro.value;
      const q=f==="cambios"?"?limite=80&solo_cambios=1":(f?("?limite=80&categoria="+encodeURIComponent(f)):"?limite=80");
      const r=await api("/v1/muse/bitacora"+q);
      museLogLista.replaceChildren();
      const items=r.items||[];
      if(!items.length){museLogLista.append(apiNodo("p","hint","Sin entradas en la bitácora con este filtro."));return;}
      for(const it of items){
        const fila=apiNodo("div","muse-log-item"+(it.estado>=400?" muse-log-err":it.es_cambio?" muse-log-cambio":""));
        const cab=apiNodo("div","muse-log-cab");
        cab.append(
          apiNodo("span","muse-log-hora",it.hora||""),
          apiNodo("span","muse-log-cat",it.categoria||"general"),
          apiNodo("span","muse-log-code",(it.metodo||"")+" · "+String(it.estado||200))
        );
        fila.append(cab,apiNodo("div","muse-log-resumen",it.resumen||it.ruta||""));
        museLogLista.append(fila);
      }
    }catch(e){museLogLista.textContent="No se pudo leer la bitácora: "+e.message;}
  };
  const cargarMuseEstado=async()=>{
    try{
      const st=await api("/v1/muse/estado");
      pintarMusePermisos(st.permisos);
      museVivoBanner.replaceChildren();
      const bloques=[];
      if(st.mascota?.asistente_activo){
        const b=apiNodo("div","muse-estado-alerta");
        b.append(apiNodo("strong",null,"✨ Muse conectado como Asistente en tiempo real en Mini-Clare flotante"),
                 apiNodo("small",null,"Lo que hables o escribas en Mini-Clare va directo a Muse."));
        const bOff=apiNodo("button","ghost","Desconectar Muse");bOff.type="button";
        bOff.addEventListener("click",async()=>{try{await api("/v1/muse/mascota",{accion:"desconectar"});cargarMuseEstado();}catch(e){museAviso.textContent=e.message;}});
        b.append(bOff);bloques.push(b);
      }
      if(st.energia?.pendiente){
        const pen=st.energia.pendiente;
        const b=apiNodo("div","muse-estado-alerta muse-estado-energia");
        b.append(apiNodo("strong",null,"⚠️ Muse solicitó "+pen.etiqueta+(pen.motivo?" ("+pen.motivo+")":"")),
                 apiNodo("small",null,"Confirmación obligatoria antes de ejecutar. Nunca corre a media tarea."));
        const acc=apiNodo("div","settings-actions");
        const bSi=apiNodo("button","primary","Confirmar "+pen.accion),bNo=apiNodo("button","ghost","Cancelar");
        bSi.type=bNo.type="button";
        bSi.addEventListener("click",async()=>{try{await api("/v1/muse/energia/resolver",{confirmar:true,id:pen.id});cargarMuseEstado();}catch(e){museAviso.textContent=e.message;}});
        bNo.addEventListener("click",async()=>{try{await api("/v1/muse/energia/resolver",{confirmar:false,id:pen.id});cargarMuseEstado();}catch(e){museAviso.textContent=e.message;}});
        acc.append(bSi,bNo);b.append(acc);bloques.push(b);
      }
      museVivoBanner.hidden=!bloques.length;
      if(bloques.length)museVivoBanner.append(...bloques);
      const avs=st.avisos?.avisos||[];
      const pendCount=Number(st.avisos?.pendientes||0);
      museAvisosSum.textContent="Avisos pendientes para Muse ("+pendCount+" sin leer · "+avs.length+" recientes)";
      museAvisosLista.replaceChildren();
      if(!avs.length)museAvisosLista.append(apiNodo("p","hint","No hay avisos guardados todavía."));
      else for(const a of avs.slice(0,15)){
        const row=apiNodo("div","muse-subitem"+(a.leido?" leido":""));
        row.append(apiNodo("strong",null,(a.leido?"✓ ":"● ")+(a.titulo||a.tipo)+" · "+(a.hora||"")),apiNodo("small",null,a.mensaje||""));
        museAvisosLista.append(row);
      }
      const recs=st.recibidos||[];
      museRecSum.textContent="Archivos enviados desde WhatsApp ("+recs.length+")";
      museRecLista.replaceChildren();
      if(!recs.length)museRecLista.append(apiNodo("p","hint","Todavía no llegan archivos de Muse."));
      else for(const f of recs.slice(0,15)){
        const row=apiNodo("div","muse-subitem");
        row.append(apiNodo("strong",null,(f.nombre||"archivo")+" ("+(f.tipo||"")+") · "+(f.hora||"")),apiNodo("small",null,f.ruta_relativa||f.ruta||""));
        museRecLista.append(row);
      }
    }catch{}
  };
  for(const [clavePerm,chk] of Object.entries(museChecks)){
    chk.addEventListener("change",async()=>{
      const val=Boolean(chk.checked);
      if(clavePerm==="permitir_webcam"&&val){
        const ok=await pedirAprobacion("¿Permitir que Muse pueda ver la Cámara Web Principal? Puedes apagar este candado en cualquier momento.");
        if(!ok){chk.checked=false;return;}
      }
      try{
        const r=await api("/v1/muse/permisos",{[clavePerm]:val});
        pintarMusePermisos(r.permisos);
        museAviso.textContent="Candado actualizado: "+clavePerm+" = "+(val?"encendido":"apagado")+".";
      }catch(e){chk.checked=!val;museAviso.textContent="No se pudo guardar el permiso: "+e.message;}
    });
  }
  museLogFiltro.addEventListener("change",cargarMuseBitacora);
  bMuseLogRef.addEventListener("click",()=>{cargarMuseBitacora();cargarMuseEstado();});
  bMuseLogClear.addEventListener("click",async()=>{
    if(!(await pedirAprobacion("¿Vaciar el historial de la bitácora de Muse?")))return;
    try{await api("/v1/muse/bitacora",{accion:"limpiar"});cargarMuseBitacora();museAviso.textContent="Bitácora de Muse limpiada.";}
    catch(e){museAviso.textContent="No se pudo limpiar: "+e.message;}
  });
  async function cargar(){
    try{
      info=await api("/v1/api/info");valor(fUrl,info.url);pintarClave();const mi=info.muse||{};museOpenApiValue.textContent=mi.public_openapi_url||"Tailscale Funnel aún no está configurado";pintarMuseClave();pintarMusePermisos(mi.permisos);
      lista.replaceChildren();
      for(const r of info.rutas||[]){const f=apiNodo("div","api-route");f.append(apiNodo("span","api-method api-"+r.metodo.toLowerCase(),r.metodo),apiNodo("code",null,r.ruta),apiNodo("small",null,r.uso));lista.append(f);}
    }catch(e){valor(fUrl,"No disponible");aviso.textContent="No se pudo leer la API: "+e.message;}
    try{const h=await fetch("/health").then(r=>r.json());valor(fEstado,h.status==="ok"?"Conectada · v"+h.version:"Sin respuesta");}catch{valor(fEstado,"Sin respuesta");}
    cargarMuseBitacora();
    cargarMuseEstado();
  }
  const copiarMuse=async t=>{try{await navigator.clipboard.writeText(t);museAviso.textContent="Copiado al portapapeles.";}catch{museAviso.textContent="No se pudo copiar; selecciona el texto y usa Ctrl+C."}};
  const copiar=async t=>{try{await navigator.clipboard.writeText(t);aviso.textContent="Copiado al portapapeles.";}catch{aviso.textContent="No se pudo copiar; selecciona el texto y usa Ctrl+C.";}};
  bVer.addEventListener("click",()=>{mostrar=!mostrar;pintarClave();});
  bCopiar.addEventListener("click",()=>info?.token&&copiar(info.token));
  bEjemplo.addEventListener("click",()=>info?.ejemplo&&copiar(info.ejemplo));
  bNueva.addEventListener("click",async()=>{
    if(!(await pedirAprobacion("¿Generar una clave nueva? Las apps que usen la clave actual dejarán de conectarse.")))return;
    try{info=await api("/v1/api/clave",{regenerar:true});mostrar=true;pintarClave();aviso.textContent="Clave nueva lista. Actualízala en tus apps.";}catch(e){aviso.textContent="No se pudo: "+e.message;}
  });
  bMuseUrl.addEventListener("click",()=>{const u=info?.muse?.public_openapi_url;if(u)copiarMuse(u);else museAviso.textContent="Primero habilita el acceso HTTPS acotado en Tailscale."});
  bMuseShow.addEventListener("click",()=>{museMostrar=!museMostrar;pintarMuseClave()});
  bMuseCopy.addEventListener("click",()=>info?.muse?.token&&copiarMuse(info.muse.token));
  bMuseNew.addEventListener("click",async()=>{if(!(await pedirAprobacion("¿Regenerar la clave de Muse? La clave anterior dejará de funcionar.")))return;try{info=await api("/v1/muse/clave",{regenerar:true});museMostrar=true;pintarMuseClave();museAviso.textContent="Clave nueva lista; actualízala en Muse."}catch(e){museAviso.textContent="No se pudo regenerar: "+e.message}});
  bParar.addEventListener("click",()=>control?.abort());
  bEnviar.addEventListener("click",async()=>{
    const texto=entrada.value.trim();if(!texto||!info?.token)return;
    const m=modo.value;
    if(m==="objetivo"){
      bEnviar.disabled=true;salida.textContent="";actividad.replaceChildren();mEst.textContent="Creando objetivo por API…";
      try{
        const rObj=await fetch("/v1/objetivo",{method:"POST",headers:{Authorization:"Bearer "+info.token,"Content-Type":"application/json"},body:JSON.stringify({accion:"crear",objetivo:texto,tipo:"trabajo",canal:"api",continuo:true})});
        const jObj=await rObj.json();if(!rObj.ok)throw new Error(jObj.error||("HTTP "+rObj.status));
        salida.textContent="🎯 Objetivo iniciado vía API ("+(jObj.estado||"trabajando")+"): "+(jObj.objetivo||texto)+(jObj.nota?"\n"+jObj.nota:"");
        mEst.textContent="Objetivo en marcha";window.matickLeerObjetivo?.();
      }catch(e){mEst.textContent="Error";salida.textContent="No se pudo crear el objetivo por API: "+e.message;}
      finally{bEnviar.disabled=false;}
      return;
    }
    const ruta=m==="mascota"?"/v1/mascota/pedir":"/v1/chat";
    const cuerpo=m==="mascota"?{texto,stream:true,auto_agent:true}:{messages:[{role:"user",content:texto}],work_mode:m==="trabajo",auto_agent:m==="chat",stream:true};
    control=new AbortController();bEnviar.disabled=true;bParar.disabled=false;
    salida.textContent="";rTxt.textContent="";razon.hidden=true;actividad.replaceChildren();relleno.classList.add("activa");
    let tokens=0,t0=performance.now(),primero=0;mEst.textContent="Conectando…";
    const reloj=setInterval(()=>{mSeg.textContent=((performance.now()-t0)/1000).toFixed(1)+" s";},100);
    const anotar=t=>{const li=apiNodo("li",null,t);actividad.append(li);while(actividad.children.length>12)actividad.firstElementChild.remove();};
    try{
      const r=await fetch(ruta,{method:"POST",signal:control.signal,headers:{Authorization:"Bearer "+info.token,"Content-Type":"application/json",Accept:"text/event-stream"},body:JSON.stringify(cuerpo)});
      if(!r.ok){let e="HTTP "+r.status;try{e=(await r.json()).error||e;}catch{}throw new Error(e);}
      mEst.textContent="Esperando al modelo…";
      await leerSSE(r,(ev,d)=>{
        if(ev==="token"){
          if(!primero)primero=performance.now();
          if(d.canal==="respuesta"){salida.textContent+=d.texto;tokens=d.tokens;mEst.textContent="Escribiendo…";}
          else{razon.hidden=false;rTxt.textContent+=d.texto;mEst.textContent="Razonando…";}
          mTok.textContent=Number(tokens).toLocaleString("es-MX")+" tokens";
          const seg=(performance.now()-(primero||t0))/1000;
          if(d.canal==="respuesta"&&seg>0.2)mTps.textContent=(tokens/seg).toFixed(1)+" tok/s";
        }else if(ev==="progreso"){
          if(Number.isFinite(d.tps)&&d.tps>0)mTps.textContent=Number(d.tps).toFixed(1)+" tok/s (motor)";
        }else if(ev==="actividad"){
          if(d.tipo&&d.tipo!=="respuesta")anotar((d.tipo.charAt(0).toUpperCase()+d.tipo.slice(1))+": "+String(d.texto||"").slice(0,180));
        }else if(ev==="fin"){
          if(!salida.textContent.trim())salida.textContent=d.content||"";
          const st=d.stats||{};
          if(st.total_output_tokens)mTok.textContent=Number(st.total_output_tokens).toLocaleString("es-MX")+" tokens";
          if(st.tokens_per_second)mTps.textContent="promedio "+Number(st.tokens_per_second).toFixed(1)+" tok/s";
          mEst.textContent=m==="mascota"?"Listo · Mini Clare lo dijo":"Listo";
        }else if(ev==="error"){throw new Error(d.error||"Error");}
      });
    }catch(e){mEst.textContent=e.name==="AbortError"?"Detenido":"Error";if(e.name!=="AbortError")anotar("Error: "+e.message);}
    finally{clearInterval(reloj);relleno.classList.remove("activa");bEnviar.disabled=false;bParar.disabled=true;control=null;}
  });
  cargar();
}
function setAppearance(theme){
  const selected=theme==="dark"?"dark":"light";document.body.dataset.theme=selected;
  try{window.CefSharp?.PostMessage(JSON.stringify({tipo:"tema",oscuro:selected==="dark"}));}catch{}
  const picker=$("appearance-select");if(picker){picker.value=selected;picker.onchange=()=>{localStorage.setItem("matick-appearance",picker.value);setAppearance(picker.value);};}
}
$("settings-search").addEventListener("input",()=>{
  const query=$("settings-search").value.trim().toLocaleLowerCase("es-MX");
  const visiblesPorGrupo=new Set();
  for(const node of settingsLinks.children){
    if(node.dataset?.settingsSection){
      const hay=!query||(node.dataset.searchText||node.textContent.toLocaleLowerCase("es-MX")).includes(query);
      node.hidden=!hay;
      if(hay&&node.dataset.group)visiblesPorGrupo.add(node.dataset.group);
    }
  }
  for(const node of settingsLinks.children){
    if(node.classList.contains("settings-nav-group")){
      node.hidden=Boolean(query)&&!visiblesPorGrupo.has(node.dataset.group);
    }
  }
});
function bindUpdateControls(){
  const check=$("check-update"),download=$("download-update"),install=$("install-update");
  check.onclick=()=>checkMatickUpdate(true);
  download.onclick=async()=>{
    if(!state.token){$("login-dialog").classList.remove("hidden");showMessage("Conecta la sesión local para descargar la actualización.");return;}
    download.disabled=true;$("update-summary").textContent="Descargando y verificando el paquete publicado…";
    try{const result=await secureAction("/app/update/download",{tag:state.update?.tag},"app.update.download","descargar una actualización de Matick");state.updateReady=result.version;$("update-summary").textContent=result.message;$("update-badge").textContent="Verificada";install.classList.remove("hidden");}
    catch(error){$("update-summary").textContent="No se instaló: "+error.message;download.disabled=false;}
  };
  install.onclick=async()=>{
    if(!state.updateReady)return;
    install.disabled=true;
    try{const result=await secureAction("/app/update/install",{version:state.updateReady},"app.update.install","instalar una actualización y reiniciar Matick");$("update-summary").textContent=result.message;$("update-badge").textContent="Lista";}
    catch(error){$("update-summary").textContent=error.message;install.disabled=false;}
  };
}
async function checkMatickUpdate(manual){
  const button=$("check-update"),summary=$("update-summary"),badge=$("update-badge"),download=$("download-update");
  if(!summary)return;
  if(button)button.disabled=true;summary.textContent=manual?"Buscando release estable en GitHub…":"Consultando GitHub…";
  try{
    const response=await fetch("/app/update.json?check=1",{cache:"no-store",headers:{Accept:"application/json"}});if(!response.ok)throw new Error("HTTP "+response.status);
    const result=await response.json();state.update=result;summary.textContent=result.message||"Estado de actualización recibido.";badge.textContent=({available:"Disponible",current:"Actualizada",no_release:"Sin release",package_missing:"Paquete pendiente",offline:"Sin conexión",unsupported:"No compatible",error:"Error"})[result.status]||"Revisar";
    $("settings-version-value").textContent=result.current_version||"—";$("settings-version").textContent="v"+(result.current_version||"—");
    download.disabled=result.status!=="available";
    const link=$("update-release");if(result.release_url){link.href=result.release_url;link.classList.remove("hidden");}else link.classList.add("hidden");
  }catch(error){summary.textContent="No se pudo consultar GitHub: "+error.message;badge.textContent="Sin conexión";download.disabled=true;}
  finally{if(button)button.disabled=false;}
}
for(const sec of settingSections){void sec.id;void sec.label;}
setAppearance(localStorage.getItem("matick-appearance")||"light");
window.addEventListener("matick:pet-read-mode",event=>{
  const toggle=$("clare-read-setting");if(toggle)toggle.checked=event.detail?.enabled===true;
});
async function refreshMotors(check=false){
  const status=$("motor-status");
  if(status)status.textContent=check?"Consultando catálogos oficiales de motores y NVIDIA…":"Leyendo motores incluidos…";
  for(const id of ["refresh-motors","refresh-motors-secondary"]){const el=$(id);if(el)el.disabled=true;}
  try{
    const response=await fetch("/app/motors.json"+(check?"?check=1":""),{cache:"no-store",headers:{Accept:"application/json"}});
    if(!response.ok)throw new Error("No se pudo leer el inventario local");
    const data=await response.json();
    state.cudaUpdate=null;
    for(const row of data.motors||[]){
      if(row.id==="audio.cpp-asr-model"){
        const version=$("motor-audio-asr-model-version"),detail=$("motor-audio-asr-model");
        const button=document.querySelector('[data-gestionar="audio.cpp-asr-model"]');
        if(version)version.textContent=row.installed?"0.6B · Q8_0":"No instalado";
        if(detail)detail.textContent=row.detail||"Modelo local de reconocimiento de voz.";
        if(button){
          button.disabled=Boolean(row.installed)||!row.installable;
          button.textContent=row.installed?"Instalado":(row.installable?"Descargar e instalar · 1.15 GB":"Instala audio.cpp primero");
        }
        continue;
      }
      const key={"llama.cpp":"llama","whisper.cpp":"whisper","audio.cpp":"audio","cuda":"cuda"}[row.id];
      if(!key)continue;
      const installed=$("motor-"+key+"-version");
      const detail=$("motor-"+key);
      if(!installed||!detail)continue;
      if(row.id==="cuda"){
        installed.textContent=row.installed?"Runtime "+row.installed:"No detectado";
        detail.textContent=row.detail||"Runtime portable de NVIDIA.";
        if(row.available)detail.textContent+=" · Toolkit oficial "+row.available_toolkit+" · Runtime "+row.available;
        if(row.check_error)detail.textContent+=" · "+row.check_error;
        if(row.installable)state.cudaUpdate={toolkit_release:row.available_toolkit,sha256:row.update_sha256};
        continue;
      }
      installed.textContent=row.installed||"No instalado";
      if(row.installed){detail.textContent=row.detail||("Instalado en Motores de Inferencia\\"+row.id);}
      else{detail.textContent="Sin instalación local todavía";}
      if(row.available){detail.textContent+=(row.installed&&row.available===row.installed?" · Actualizado":" · Disponible: "+row.available);}
      if(row.check_error)detail.textContent+=" · "+row.check_error;
    }
    const install=$("install-motors");
    if(install){
      install.disabled=!state.cudaUpdate;
      install.title=state.cudaUpdate?"Instala CUDA Runtime portable verificado de NVIDIA dentro de esta carpeta":"CUDA Runtime ya está actualizado o todavía no has buscado en línea";
    }
    if(status)status.textContent=check?(state.cudaUpdate?"Hay una actualización CUDA disponible; el paquete se verificará antes de instalarlo.":"Consulta terminada. CUDA Runtime está actualizado."):"Inventario local actualizado.";
  }catch(error){state.cudaUpdate=null;if($("install-motors"))$("install-motors").disabled=true;if(status)status.textContent="No se pudo revisar: "+error.message;}
  finally{for(const id of ["refresh-motors","refresh-motors-secondary"]){const el=$(id);if(el)el.disabled=false;}}
}
$("refresh-motors")?.addEventListener("click",()=>{refreshMotors(true);refreshMotoresReales(true);});
$("refresh-motors-secondary")?.addEventListener("click",()=>{refreshMotors(true);refreshMotoresReales(true);});
// Estado real de cada motor (lee Matick, Motores de Inferencia, LM Studio y GitHub).
const filtrosMotores=document.querySelector(".motors-filters");
function filtrarMotores(categoria){
  if(!filtrosMotores)return;
  for(const boton of filtrosMotores.children)boton.setAttribute("aria-pressed",String(boton.dataset.mfilter===categoria));
  for(const grupo of document.querySelectorAll("#motor-list [data-mcategory]"))grupo.hidden=grupo.dataset.mcategory!==categoria;
  if(categoria==="juegos")window.matickJuegosIA?.refrescar?.();
}
filtrosMotores?.addEventListener("click",e=>{
  const boton=e.target.closest("[data-mfilter]");
  if(boton)filtrarMotores(boton.dataset.mfilter);
});
filtrarMotores("inferencia");
let ultimoEstadoMotores=null;
const NIVELES_REGISTRO=["Silencio (0)","Error (1)","Advertencia (2)","Info (3)","Seguimiento (4)","Depuración (5)"];
function etiquetaRegistro(nivel){
  const n=Math.max(0,Math.min(5,Number.isFinite(Number(nivel))?Number(nivel):3));
  return NIVELES_REGISTRO[n]||"Info (3)";
}
function actualizarEstadoSelectorLlama(){
  const sel=$("llama-engine-select"),botonUsar=$("use-llama"),nota=$("motor-llama-sel-nota");
  if(!sel||!botonUsar||!ultimoEstadoMotores)return;
  const elegidoActual=ultimoEstadoMotores.elegido?.id||ultimoEstadoMotores.elegido?.tag||"";
  const activoActual=ultimoEstadoMotores.llama_activo_id||ultimoEstadoMotores.llama_activo||"";
  const val=sel.value||"";
  const item=(ultimoEstadoMotores.catalogo_llama||[]).find(x=>x.id===val);
  if(nota&&item)nota.textContent=item.detalle+" · Formato "+(item.formato||"GGUF");
  if(!val){
    botonUsar.hidden=true;
    pintarInsignia("badge-llama-desc","Sin motor","off");
    return;
  }
  const enUsoAhora=val===activoActual&&(elegidoActual===""||val===elegidoActual);
  if(enUsoAhora){
    botonUsar.hidden=true;
    pintarInsignia("badge-llama-desc","En uso ahora","ok");
  }else if(val===activoActual){
    botonUsar.hidden=false;
    botonUsar.dataset.tag=val;
    botonUsar.textContent="Fijar al iniciar";
    pintarInsignia("badge-llama-desc","Activo en sesión","ok");
  }else if(val===elegidoActual){
    botonUsar.hidden=false;
    botonUsar.dataset.tag=val;
    botonUsar.textContent="Aplicar ahora";
    pintarInsignia("badge-llama-desc","Elegido · pendiente","wait");
  }else{
    botonUsar.hidden=false;
    botonUsar.dataset.tag=val;
    botonUsar.textContent="Aplicar en vivo";
    pintarInsignia("badge-llama-desc","Disponible","off");
  }
}
function renderLmStudioUI(lms){
  if(!lms)return;
  const resumen=$("lms-resumen");
  if(resumen){
    const actTxt=lms.actualizacion?.actualizado?"Actualizado":"Actualizaciones disponibles";
    resumen.textContent=(lms.resumen_texto||"0 motores, 0 frameworks")+" · "+actTxt+(lms.canal?" · canal "+lms.canal:"");
  }
  const canalSel=$("lms-channel");
  if(canalSel&&lms.canal)canalSel.value=lms.canal;
  const autoUp=$("lms-auto-update");
  if(autoUp)autoUp.checked=Boolean(lms.auto_update);
  const autoDel=$("lms-auto-delete");
  if(autoDel)autoDel.checked=Boolean(lms.auto_delete);
  const mirror=$("lms-log-mirror");
  if(mirror&&lms.log_verbosity!==undefined)mirror.textContent=etiquetaRegistro(lms.log_verbosity);
  const resultado=$("lms-resultado");
  if(resultado){
    const msg=lms.actualizacion?.consultado?lms.actualizacion.mensaje:"";
    resultado.hidden=!msg;
    resultado.textContent=msg;
  }
  const sels=$("lms-selecciones");
  if(sels){
    const listaSels=lms.selecciones||[];
    if(!listaSels.length){
      const empty=document.createElement("div");empty.className="motor-row";
      const d=document.createElement("div");d.append(Object.assign(document.createElement("strong"),{textContent:"Sin extensiones ejecutables en LM Studio"}));
      empty.append(d);sels.replaceChildren(empty);
    }else{
      const filasSel=listaSels.map(grp=>{
        const row=document.createElement("div");row.className="motor-row";
        const info=document.createElement("div");
        const tit=document.createElement("strong");tit.textContent=grp.formato;
        const sub=document.createElement("small");sub.textContent=grp.actual_nombre||"—";
        info.append(tit,sub);
        const ctrl=document.createElement("div");ctrl.className="motor-controls";
        const select=document.createElement("select");
        select.className="motor-select";
        select.setAttribute("aria-label","Motor para "+grp.formato);
        for(const op of (grp.opciones||[])){
          const o=document.createElement("option");
          o.value=op.alias;
          o.textContent=op.etiqueta;
          if(op.alias===grp.actual_alias)o.selected=true;
          select.append(o);
        }
        select.addEventListener("change",async()=>{
          if(!state.token){showMessage("Conecta Matick Studio LM para cambiar el motor de LM Studio.");select.value=grp.actual_alias;return;}
          select.disabled=true;
          try{
            const res=await secureAction("/app/motores/gestionar",{nombre:"lm-seleccionar",alias:select.value,formato:grp.formato},"motores.gestionar","Seleccionar motor "+select.value+" para "+grp.formato,{alwaysAsk:false});
            showMessage(res.mensaje||("Seleccionado "+select.value));
            await refreshMotoresReales(false);
          }catch(e){showMessage("No se cambió el motor: "+e.message);select.value=grp.actual_alias;}
          finally{select.disabled=false;}
        });
        ctrl.append(select);
        row.append(info,ctrl);
        return row;
      });
      sels.replaceChildren(...filasSel);
    }
  }
  const lista=$("paquetes-lmstudio");
  if(lista){
    const filas=(lms.paquetes||[]).map(paquete=>{
      const fila=document.createElement("div");
      fila.className="motor-row lms-pkg-row";
      const izq=document.createElement("div");
      const nombre=document.createElement("strong");
      nombre.textContent=paquete.nombre;
      const sub=document.createElement("small");
      sub.textContent=paquete.tipo_es+(paquete.formatos?.length?" · "+paquete.formatos.join(", "):"")+(paquete.build_llama?" · "+paquete.build_llama:"")+" · "+paquete.alias;
      izq.append(nombre,sub);
      const der=document.createElement("div");
      der.className="lms-pkg-meta";
      if(paquete.seleccionado){
        const bSel=document.createElement("span");bSel.className="motor-badge ok";bSel.textContent="En uso";der.append(bSel);
      }
      const ver=document.createElement("code");ver.textContent=paquete.version;der.append(ver);
      if(paquete.tipo==="backends"&&!paquete.seleccionado){
        const quitar=document.createElement("button");
        quitar.type="button";quitar.className="ghost";quitar.textContent="Quitar";
        quitar.addEventListener("click",async()=>{
          if(!state.token){showMessage("Conecta Matick para administrar paquetes.");return;}
          quitar.disabled=true;
          try{
            const r=await secureAction("/app/motores/gestionar",{nombre:"lm-quitar",alias:paquete.alias},"motores.gestionar","quitar el paquete "+paquete.alias+" de LM Studio",{alwaysAsk:true});
            showMessage(r.mensaje||("Retirado "+paquete.alias));
            await refreshMotoresReales(false);
          }catch(e){showMessage(e.message);}
          finally{quitar.disabled=false;}
        });
        der.append(quitar);
      }
      fila.append(izq,der);
      return fila;
    });
    if(filas.length)lista.replaceChildren(...filas);
    else lista.textContent="Sin paquetes de LM Studio instalados en esta PC.";
  }
}
async function guardarConfigMotores(cambios){
  if(!state.token){showMessage("Conecta Matick Studio LM para guardar esta configuración.");await refreshMotoresReales(false);return;}
  try{
    const r=await secureAction("/app/motores/gestionar",{nombre:"lm-config",...cambios},"motores.gestionar","actualizar preferencias de motores",{alwaysAsk:false});
    showMessage(r.mensaje||"Preferencias guardadas.");
    await refreshMotoresReales(false);
  }catch(e){
    showMessage("No se guardó la preferencia: "+e.message);
    await refreshMotoresReales(false);
  }
}
$("lms-toggle-admin")?.addEventListener("click",()=>{
  const panel=$("lms-admin-panel"),btn=$("lms-toggle-admin");
  if(!panel||!btn)return;
  const abrir=panel.hidden;
  panel.hidden=!abrir;
  btn.setAttribute("aria-expanded",String(abrir));
  btn.textContent=abrir?"Ocultar paquetes instalados":"Administrar paquetes instalados";
});
$("motor-log-level")?.addEventListener("change",e=>guardarConfigMotores({log_verbosity:parseInt(e.target.value,10)}));
$("motor-auto-update")?.addEventListener("change",e=>guardarConfigMotores({auto_actualizar:e.target.checked}));
$("lms-channel")?.addEventListener("change",e=>guardarConfigMotores({canal_lmstudio:e.target.value}));
$("lms-auto-update")?.addEventListener("change",e=>guardarConfigMotores({auto_update_lmstudio:e.target.checked}));
$("lms-auto-delete")?.addEventListener("change",e=>guardarConfigMotores({auto_delete_lmstudio:e.target.checked}));
$("llama-engine-select")?.addEventListener("change",actualizarEstadoSelectorLlama);
$("motor-auto-run")?.addEventListener("click",async()=>{
  if(!state.token){showMessage("Conecta Matick para sincronizar motores.");return;}
  const btn=$("motor-auto-run"),est=$("motor-auto-estado");
  btn.disabled=true;btn.setAttribute("aria-busy","true");
  const prevTxt=btn.textContent;btn.textContent="Sincronizando…";
  try{
    const r=await secureAction("/app/motores/gestionar",{nombre:"auto-sync",instalar:true},"motores.gestionar","comprobar y actualizar motores en segundo plano",{alwaysAsk:false});
    if(est&&r.auto?.mensaje)est.textContent=r.auto.mensaje;
    showMessage(r.auto?.mensaje||"Revisión automática terminada.");
    await refreshMotors(false);
    await refreshMotoresReales(false);
  }catch(e){showMessage("No se pudo sincronizar: "+e.message);}
  finally{btn.disabled=false;btn.removeAttribute("aria-busy");btn.textContent=prevTxt;}
});
for(const b of document.querySelectorAll("[data-gestionar]")){
  b.addEventListener("click",async()=>{
    if(!state.token){showMessage("Conecta Matick para gestionar motores.");return;}
    const nombre=b.dataset.gestionar;
    const etiqueta=b.textContent;
    const ask=nombre!=="lm-comprobar";
    b.disabled=true;b.setAttribute("aria-busy","true");
    try{
      b.textContent="Procesando…";
      const payload={nombre};
      if(nombre==="lm-actualizar"&&$("lms-channel"))payload.canal=$("lms-channel").value;
      const r=await secureAction("/app/motores/gestionar",payload,"motores.gestionar",etiqueta,{alwaysAsk:ask});
      const out=$("lms-resultado");
      if(out&&(nombre==="lm-comprobar"||nombre==="lm-actualizar")){out.hidden=false;out.textContent=r.mensaje||"Listo.";}
      showMessage(r.mensaje||("Instalado: "+(r.version||"listo")));
      await refreshMotors(false);
      await refreshMotoresReales(nombre!=="lm-comprobar"&&nombre!=="lm-actualizar");
    }catch(e){showMessage(e.message);}
    finally{b.disabled=false;b.removeAttribute("aria-busy");b.textContent=etiqueta;}
  });
}
function pintarInsignia(id,texto,clase){const el=$(id);if(!el)return;el.textContent=texto;el.className="motor-badge "+clase;}
async function refreshMotoresReales(check=false){
  if(!$("motor-list"))return;
  const estado=$("motor-status");
  try{
    const r=await fetch("/app/motores.json"+(check?"?check=1":""),{cache:"no-store",headers:{Accept:"application/json"}});
    const d=await r.json();
    if(!r.ok)throw new Error(d.error||"sin respuesta");
    ultimoEstadoMotores=d;
    const actInfo=d.llama_activo_info||{};
    $("motor-llama-version").textContent=actInfo.version||d.llama_activo||"—";
    if($("motor-llama")) $("motor-llama").textContent=actInfo.detalle||"Sin núcleo Matick.cpp detectado";
    const col=d.colibri||{};
    if($("badge-colibri"))pintarInsignia("badge-colibri",col.instalado?(col.cuda?"Colibrì CUDA listo":"Colibrì CPU listo"):"Falta instalar",col.instalado?"ok":"off");
    if($("motor-colibri-detalle")){
      $("motor-colibri-detalle").textContent=col.instalado
        ? `Colibrì ${col.version} (${col.total_motores||13} motores C · ${col.cuda?"CUDA activo":"CPU/Vulkan"}) · RTX 5060 → RAM 32 GB → NVMe PCIe 5.0`
        : "Instala Colibrì en Motores de Inferencia\\Matick.cpp para modelos MoE 30B–744B.";
    }
    if($("matick-cpp-modo")&&d.matick_cpp_modo)$("matick-cpp-modo").value=d.matick_cpp_modo;
    const bAct=$("badge-llama-activo");
    if(bAct){bAct.hidden=!(actInfo.version||d.llama_activo);bAct.textContent="Activo";}
    const sel=$("llama-engine-select");
    if(sel){
      const catalogo=d.catalogo_llama||[];
      const anterior=sel.value;
      sel.replaceChildren();
      for(const item of catalogo){
        const op=document.createElement("option");
        op.value=item.id;
        op.textContent=item.titulo+(item.origen==="lmstudio"?" (LM Studio)":" (Matick)");
        sel.append(op);
      }
      if(!catalogo.length)sel.append(new Option("Sin motores instalados",""));
      const objetivo=(anterior&&catalogo.some(c=>c.id===anterior))?anterior:(d.llama_activo_id||d.elegido?.id||d.elegido?.tag||catalogo[0]?.id||"");
      if(objetivo)sel.value=objetivo;
    }
    actualizarEstadoSelectorLlama();
    const logSel=$("motor-log-level");
    if(logSel&&d.config?.log_verbosity!==undefined)logSel.value=String(d.config.log_verbosity);
    const autoCheck=$("motor-auto-update");
    if(autoCheck&&d.config)autoCheck.checked=d.config.auto_actualizar!==false;
    const autoEst=$("motor-auto-estado");
    if(autoEst&&d.auto?.mensaje&&d.auto?.estado!=="pendiente")autoEst.textContent=d.auto.mensaje;
    renderLmStudioUI(d.lmstudio);
    const desc=d.llama_descargado;
    const u=d.ultima;
    const botonLlama=$("install-llama");
    if(u&&u.tag){
      const nueva=!desc||parseInt(u.tag.slice(1),10)>parseInt(desc.slice(1),10);
      $("motor-llama-ultima").textContent=u.tag+" · publicado "+(u.publicado||"").slice(0,10)+(u.disponible_cuda?"":" · sin build CUDA "+u.cuda);
      pintarInsignia("badge-llama-ultima",nueva?"Nueva versión":"Al día",nueva?"wait":"ok");
      botonLlama.hidden=!(nueva&&u.disponible_cuda);
      botonLlama.dataset.tag=u.tag;
    }else if(botonLlama){botonLlama.hidden=true;}
    for(const acceso of document.querySelectorAll('.icon-rail [data-view="motors"], .side-tools-nav [data-view="motors"]')){
      const hayAct=Boolean(botonLlama&&!botonLlama.hidden);
      acceso.classList.toggle("motor-disponible",hayAct);
      const nombre=hayAct&&u?.tag?"Motores · llama.cpp "+u.tag+" disponible":"Motores";
      acceso.title=nombre;
      acceso.setAttribute("aria-label",nombre);
    }
    pintarInsignia("badge-exllamav3",d.exllamav3?"Funciona":(d.exllamav3_carpeta?"Sin compilar":"No instalado"),d.exllamav3?"ok":"off");
    const w=d.wsl||{instalado:false,distros:[]};
    const txt=!w.instalado?"Requiere WSL":(w.distros.length?"Falta instalar":"WSL sin distro");
    for(const id of ["badge-vllm","badge-sglang","badge-trt"])pintarInsignia(id,txt,"wait");
    pintarInsignia("badge-omni",d.omniparser?"Instalado":"No instalado",d.omniparser?"ok":"off");
    pintarInsignia("badge-uitars",d.ui_tars?"Instalado":"No instalado",d.ui_tars?"ok":"off");
    pintarInsignia("badge-showui",d.showui?"Instalado":"No instalado",d.showui?"ok":"off");
    if(estado)estado.textContent="Revisado "+new Date().toLocaleTimeString()+(check?" · consulta a GitHub hecha":"");
  }catch(error){if(estado)estado.textContent="No se pudo revisar: "+error.message;}
}
$("use-llama")?.addEventListener("click",async()=>{
  const b=$("use-llama"),id=$("llama-engine-select")?.value||b.dataset.tag;
  if(!id)return;
  if(!state.token){showMessage("Conecta Matick Studio LM para cambiar el motor.");return;}
  b.disabled=true;b.setAttribute("aria-busy","true");
  try{
    const r=await secureAction("/app/motores/llama/cambiar",{id,tag:id},"motores.llama.cambiar","usar "+(id)+" ahora en Matick",{alwaysAsk:false});
    $("motor-status").textContent="Listo: "+(r.titulo||r.tag)+" quedó activo en Matick.";
    showMessage("Motor aplicado en vivo: "+(r.titulo||r.tag)+". Se usa al cargar el siguiente modelo.");
    await refreshMotoresReales(false);
    await refreshMotors(false);
    await window.matickMotor?.refrescar?.();
  }catch(error){$("motor-status").textContent="No se cambió el motor: "+error.message;showMessage("No se cambió el motor: "+error.message);}
  finally{b.disabled=false;b.removeAttribute("aria-busy");}
});
$("matick-cpp-modo")?.addEventListener("change",async e=>{
  if(!state.token){showMessage("Conecta Matick Studio LM para cambiar el modo de Matick.cpp.");return;}
  const modo=e.target.value||"auto";
  try{
    const r=await api("/v1/matick-cpp/config",{matick_cpp_modo:modo});
    showMessage("Modo de Matick.cpp guardado: "+(r.matick_cpp_modo||modo)+". Se aplicará al cargar modelos.");
    await window.matickMotor?.refrescar?.();
  }catch(err){showMessage("No se guardó el modo de Matick.cpp: "+err.message);}
});
$("bench-nvme-btn")?.addEventListener("click",async()=>{
  if(!state.token){showMessage("Conecta Matick Studio LM para medir tu NVMe.");return;}
  const b=$("bench-nvme-btn");
  b.disabled=true;b.textContent="Midiendo…";
  try{
    const r=await api("/v1/matick-cpp/bench-nvme",{tamano_mb:256,hilos:8});
    if($("nvme-bench-row"))$("nvme-bench-row").hidden=false;
    if($("nvme-bench-speed"))$("nvme-bench-speed").textContent=`NVMe Directo ${r.nvme_directo_mb_s} MB/s · Esc ${r.escritura_mb_s} MB/s · DRAM ${r.dram_cache_mb_s} MB/s`;
    if($("nvme-bench-msg"))$("nvme-bench-msg").textContent=`Unidad ${r.unidad||"local"} · ${r.tamano_mb} MB en ${r.hilos} colas paralelas (${r.dio_s} s Direct I/O).`;
  }catch(err){showMessage("Error midiendo NVMe: "+err.message);}
  finally{b.disabled=false;b.textContent="⚡ Medir NVMe";}
});
$("install-llama")?.addEventListener("click",async()=>{
  const b=$("install-llama"),tag=b.dataset.tag;
  if(!tag)return;
  if(!state.token){showMessage("Conecta Matick Studio LM para descargar motores.");return;}
  b.disabled=true;
  b.setAttribute("aria-busy","true");
  b.textContent="Preparando…";
  let terminado=false, timer;
  async function mostrarAvance(){
    try{
      const respuesta=await fetch("/app/motores/progreso.json",{cache:"no-store"});
      if(respuesta.ok){
        const p=await respuesta.json();
        if(!terminado && p.tag===tag && p.fase){
          const porcentaje=p.total>0?Math.min(100,Math.floor(100*p.bytes/p.total)):null;
          b.textContent=p.fase+(porcentaje===null?"…":" "+porcentaje+" %");
          $("motor-status").textContent=b.textContent+" · llama.cpp "+tag;
        }
      }
    }catch{/* El resultado definitivo llega por la solicitud de instalación. */}
    if(!terminado)timer=setTimeout(mostrarAvance,800);
  }
  timer=setTimeout(mostrarAvance,500);
  $("motor-status").textContent="Preparando "+tag+" dentro de Motores de Inferencia… (se verifica con SHA-256 de GitHub)";
  try{
    const r=await secureAction("/app/motores/llama/install",{tag,cuda:"13.5"},"motores.llama.install","descargar llama.cpp "+tag+" dentro de Motores de Inferencia",{alwaysAsk:true});
    $("motor-status").textContent=r.status==="ya_instalado"?"Ya estaba instalado ("+r.version+").":"Instalado "+r.version+" dentro de Motores de Inferencia. No cambia el motor activo.";
    await refreshMotoresReales(true);
  }catch(error){$("motor-status").textContent="No se instaló: "+error.message;showMessage("No se instaló llama.cpp: "+error.message);}
  finally{terminado=true;clearTimeout(timer);b.disabled=false;b.removeAttribute("aria-busy");b.textContent="Descargar";}
});
$("install-motors").addEventListener("click",async()=>{
  if(!state.cudaUpdate)return;
  if(!state.token){showMessage("Conecta Matick Studio LM para instalar la actualización CUDA en esta carpeta.");return;}
  const update={...state.cudaUpdate};
  if(!(await pedirAprobacion("Se descargará el CUDA Runtime oficial y se instalará solo dentro de la carpeta CUDA de esta copia de Matick. Se conservará respaldo de los archivos reemplazados. ¿Continuar?")))return;
  const button=$("install-motors");
  button.disabled=true;button.setAttribute("aria-busy","true");button.textContent="Actualizando…";
  $("motor-status").textContent="Descargando y verificando el paquete oficial de NVIDIA…";
  try{
    const result=await secureAction("/app/cuda/update",update,"cuda.update","actualizar CUDA Runtime dentro de Matick");
    $("motor-status").textContent=result.message||"CUDA Runtime actualizado.";
    await refreshMotors(false);
  }catch(error){$("motor-status").textContent="No se instaló CUDA: "+error.message;}
  finally{button.removeAttribute("aria-busy");button.textContent="Actualizar CUDA";button.disabled=!state.cudaUpdate;}
});
(()=>{
  const card=$("juegos-ia-card");
  if(!card)return;
  const ETQ_MOTOR={lenguaje:"Matick IA",clasico:"Matick Clásico",nitrogen:"NitroGen",sb3:"Stable-Baselines3",rllib:"Ray RLlib"};
  let ultimoIA=null,timerIA=0,ocupadoIA=false;
  function leerOpciones(){
    const elegido=ultimoIA?.motor_elegido||"clasico";
    const numVal=Math.max(1,Number($("jia-steps")?.value)||4000);
    return {
      motor:elegido,
      algoritmo:$("jia-algo")?.value||"PPO",
      entorno:$("jia-env")?.value||"CartPole-v1",
      juego:($("jia-juego")?.value||"").trim(),
      ventana:($("jia-juego")?.value||"").trim(),
      timesteps:elegido==="rllib"?4000:numVal,
      iteraciones:elegido==="rllib"?Math.max(1,Math.min(2000,numVal)):3,
      checkpoint:$("jia-ckpt")?.value||"",
      inputs_habilitados:Boolean($("jia-inputs")?.checked),
    };
  }
  function ajustarCamposMotor(elegido,ia){
    const esRL=elegido==="sb3"||elegido==="rllib";
    const wrapAlgo=$("jia-wrap-algo"),wrapEnv=$("jia-wrap-env"),wrapSteps=$("jia-wrap-steps"),wrapCkpt=$("jia-wrap-ckpt");
    if(wrapAlgo)wrapAlgo.hidden=!esRL;
    if(wrapEnv)wrapEnv.hidden=!esRL;
    if(wrapCkpt)wrapCkpt.hidden=!esRL;
    if(wrapSteps){
      wrapSteps.hidden=!esRL;
      const lbl=wrapSteps.querySelector("label"),inp=$("jia-steps");
      if(lbl)lbl.textContent=elegido==="rllib"?"Iteraciones Ray RLlib":"Pasos de entrenamiento SB3";
      if(inp&&document.activeElement!==inp&&ia?.config){
        inp.value=elegido==="rllib"?(ia.config.iteraciones||3):(ia.config.timesteps||4000);
      }
    }
    const bTrain=$("jia-train"),bPlay=$("jia-play"),bStop=$("jia-stop");
    if(bTrain)bTrain.hidden=!esRL;
    if(bPlay)bPlay.textContent=elegido==="clasico"?"Jugar (300 Hz)":elegido==="lenguaje"?"Dejar solo Matick IA":"Jugar sesión";
    if(bStop)bStop.disabled=ocupadoIA||!(ia?.activo);
  }
  function pintarTelemetria(ia){
    const badge=$("jia-badge-activo"),telBox=$("jia-telemetria"),msgBox=$("jia-msg");
    const t=ia?.telemetry||{};
    if(badge){
      const estTxt=ia?.activo?("Activa · "+(ETQ_MOTOR[ia.motor_activo]||ia.motor_activo)):(ia?.estado==="error"?"Error":"Solo 1 a la vez");
      badge.textContent=estTxt;
      badge.className="motor-badge "+(ia?.activo?"ok":(ia?.estado==="error"?"err":"off"));
    }
    if(telBox){
      const items=[];
      items.push(["Sesión elegida",ETQ_MOTOR[ia?.motor_elegido]||ia?.motor_elegido||"clasico"]);
      items.push(["Estado",ia?.activo?(t.estado||"activo"):(t.estado||"en espera")]);
      if(t.dispositivo)items.push(["GPU / Equipo",t.dispositivo]);
      if(Number(t.pasos)>0)items.push(["Pasos",String(t.pasos)]);
      if(Number(t.fps_reales)>0)items.push(["Velocidad",t.fps_reales+" Hz"]);
      if(Number(t.latencia_ms)>0)items.push(["Latencia",t.latencia_ms+" ms"]);
      if(t.recompensa_media!==null&&t.recompensa_media!==undefined)items.push(["Recompensa media",String(t.recompensa_media)]);
      if(Number(t.vram_mib)>0)items.push(["VRAM usada",t.vram_mib+" MiB"]);
      if(ia?.disponibilidad?.nitrogen_mb)items.push(["Peso NitroGen",ia.disponibilidad.nitrogen_mb+" MB"]);
      const spans=items.map(([k,v])=>{
        const sp=document.createElement("span");
        sp.append(k+": ",Object.assign(document.createElement("strong"),{textContent:v}));
        return sp;
      });
      telBox.replaceChildren(...spans);
    }
    if(msgBox){
      if(t.error)msgBox.textContent="Error: "+t.error;
      else if(t.ultimo_mensaje)msgBox.textContent=t.ultimo_mensaje;
      else msgBox.textContent="Seguridad activa: bloquea juegos en línea / anti-cheat, solo controla si la ventana objetivo está al frente y se detiene al instante con Bloq Despl.";
    }
  }
  function renderJuegosIA(ia){
    if(!ia||typeof ia!=="object")return;
    ultimoIA=ia;
    const elegido=ia.motor_elegido||"clasico";
    for(const el of card.querySelectorAll("[data-jia-card]")){
      const id=el.dataset.jiaCard,esEl=id===elegido;
      el.classList.toggle("elegido",esEl);
    }
    for(const btn of card.querySelectorAll("[data-jia-elegir]")){
      const id=btn.dataset.jiaElegir,esEl=id===elegido;
      btn.setAttribute("aria-pressed",String(esEl));
      btn.className=esEl?"primary":"ghost";
      btn.textContent=esEl?"Elegida para esta sesión":"Elegir "+(ETQ_MOTOR[id]||id);
      btn.disabled=ocupadoIA;
    }
    for(const meta of (ia.motores||[])){
      const b=card.querySelector('[data-jia-badge="'+meta.id+'"]');
      if(!b)continue;
      if(meta.activo){b.textContent="En ejecución";b.className="motor-badge ok";}
      else if(!meta.instalado){b.textContent="Sin instalar";b.className="motor-badge err";}
      else if(meta.elegido){b.textContent="Elegida";b.className="motor-badge ok";}
      else{b.textContent="Listo";b.className="motor-badge wait";}
    }
    if(ia.config){
      const jInp=$("jia-juego"),aSel=$("jia-algo"),eSel=$("jia-env"),iChk=$("jia-inputs");
      if(jInp&&document.activeElement!==jInp&&ia.config.juego!==undefined)jInp.value=ia.config.juego||"";
      if(aSel&&ia.config.algoritmo)aSel.value=ia.config.algoritmo;
      if(eSel&&ia.config.entorno)eSel.value=ia.config.entorno;
      if(iChk)iChk.checked=Boolean(ia.config.inputs_habilitados);
    }
    const vSel=$("jia-ventanas");
    if(vSel&&Array.isArray(ia.ventanas)){
      const prev=vSel.value;
      const ops=[Object.assign(document.createElement("option"),{value:"",textContent:"— Escribir o elegir ventana abierta —"})];
      for(const v of ia.ventanas){
        const op=document.createElement("option");
        op.value=v.titulo||v.exe||"";
        op.textContent=(v.titulo||v.exe)+(v.exe?" ("+v.exe+")":"");
        if(op.value===prev)op.selected=true;
        ops.push(op);
      }
      vSel.replaceChildren(...ops);
    }
    const cSel=$("jia-ckpt");
    if(cSel&&Array.isArray(ia.checkpoints)){
      const prev=cSel.value||ia.config?.checkpoint||"";
      const filtrados=ia.checkpoints.filter(c=>elegido==="clasico"||elegido==="nitrogen"||c.motor===elegido);
      const ops=[Object.assign(document.createElement("option"),{value:"",textContent:filtrados.length?"Último checkpoint ("+filtrados.length+" guardados)":"Sin checkpoints aún · entrena primero"})];
      for(const c of filtrados){
        const op=document.createElement("option");
        op.value=c.checkpoint||"";
        op.textContent=`${c.algoritmo||""} · ${c.entorno||""} · r=${c.recompensa_media??"—"} (${c.fecha||""})`;
        if(op.value&&op.value===prev)op.selected=true;
        ops.push(op);
      }
      cSel.replaceChildren(...ops);
    }
    ajustarCamposMotor(elegido,ia);
    pintarTelemetria(ia);
    clearTimeout(timerIA);
    if(!card.hidden&&(ia.activo||ia.estado==="iniciando")){
      timerIA=setTimeout(()=>refrescarJuegosIA(),1800);
    }
  }
  async function refrescarJuegosIA(){
    if(!state.token){
      if($("jia-msg"))$("jia-msg").textContent="Conecta Matick Studio LM para elegir o lanzar tu IA de videojuegos.";
      return;
    }
    try{
      const ia=await api("/v1/game/ia");
      renderJuegosIA(ia);
    }catch(error){
      if($("jia-msg"))$("jia-msg").textContent="No se pudo consultar Videojuegos IA: "+error.message;
    }
  }
  async function cambiarMotorIA(motor){
    if(!state.token){showMessage("Conecta Matick Studio LM para elegir la IA de sesión.");return;}
    ocupadoIA=true;
    try{
      const opts=leerOpciones();
      opts.motor=motor;
      const res=await api("/v1/game/ia/elegir",opts);
      if(res?.estado)renderJuegosIA(res.estado);
      const prevTxt=res?.detenido_previo?" (se detuvo «"+(ETQ_MOTOR[res.detenido_previo]||res.detenido_previo)+"» para mantener 1 a la vez)":"";
      showMessage("Sesión fijada en "+(ETQ_MOTOR[motor]||motor)+prevTxt+".");
    }catch(error){
      if($("jia-msg"))$("jia-msg").textContent="Error al elegir: "+error.message;
      showMessage("No se pudo cambiar la IA de sesión: "+error.message);
    }finally{ocupadoIA=false;if(ultimoIA)renderJuegosIA(ultimoIA);}
  }
  async function ejecutarModoIA(modo){
    if(!state.token){showMessage("Conecta Matick Studio LM para iniciar una sesión.");return;}
    ocupadoIA=true;
    try{
      const opts=leerOpciones();
      opts.modo=modo;
      if(modo==="probar")opts.inputs_habilitados=false;
      if(modo==="entrenar"&&opts.motor!=="sb3"&&opts.motor!=="rllib"){
        showMessage("Para entrenar elige Stable-Baselines3 o Ray RLlib.");
        return;
      }
      const res=await api("/v1/game/ia/iniciar",opts);
      if(res?.estado)renderJuegosIA(res.estado);
      showMessage(res?.mensaje||("Iniciada sesión exclusiva: "+(ETQ_MOTOR[opts.motor]||opts.motor)+" ("+modo+"). Solo su modelo queda cargado."));
      setTimeout(()=>refrescarJuegosIA(),1000);
    }catch(error){
      if($("jia-msg"))$("jia-msg").textContent="Error: "+error.message;
      showMessage(error.message);
    }finally{ocupadoIA=false;if(ultimoIA)renderJuegosIA(ultimoIA);}
  }
  async function detenerIA(){
    if(!state.token)return;
    ocupadoIA=true;
    try{
      const res=await api("/v1/game/ia/detener",{});
      if(res?.estado)renderJuegosIA(res.estado);
      showMessage("Sesión de videojuegos detenida.");
    }catch(error){
      if($("jia-msg"))$("jia-msg").textContent="Error al detener: "+error.message;
    }finally{ocupadoIA=false;if(ultimoIA)renderJuegosIA(ultimoIA);}
  }
  card.addEventListener("click",e=>{
    const btnElegir=e.target.closest("[data-jia-elegir]");
    if(btnElegir)cambiarMotorIA(btnElegir.dataset.jiaElegir);
  });
  $("jia-ventanas")?.addEventListener("change",e=>{
    if(e.target.value&&$("jia-juego"))$("jia-juego").value=e.target.value;
  });
  $("jia-refresh")?.addEventListener("click",()=>refrescarJuegosIA());
  $("jia-test")?.addEventListener("click",()=>ejecutarModoIA("probar"));
  $("jia-train")?.addEventListener("click",()=>ejecutarModoIA("entrenar"));
  $("jia-play")?.addEventListener("click",()=>ejecutarModoIA("jugar"));
  $("jia-stop")?.addEventListener("click",()=>detenerIA());
  window.matickJuegosIA={refrescar:refrescarJuegosIA,elegir:cambiarMotorIA};
})();
async function refreshLearningRuntime(check=false){
  const status=$("learning-runtime-status"),checkButton=$("learning-runtime-check"),updateButton=$("learning-runtime-update");
  if(!status||!checkButton||!updateButton)return;
  checkButton.disabled=true;
  if(check)updateButton.disabled=true;
  status.textContent=check?"Buscando versiones compatibles en fuentes oficiales…":"Comprobando Python, PyTorch y CUDA locales…";
  try{
    const response=await fetch("/app/learning-runtime.json"+(check?"?check=1":""),{cache:"no-store",headers:{Accept:"application/json"}});
    const result=await response.json();
    if(!response.ok)throw new Error(result.error||"No se pudo revisar el entorno.");
    const packages=result.paquetes||{};
    const gpu=result.gpu_disponible?`GPU ${result.gpu||"NVIDIA"} · CUDA ${result.cuda_build||"detectada"}`:"GPU CUDA no disponible";
    const installed=result.status==="ready"?`Python ${result.version_python} · PyTorch ${packages.torch||"no instalado"} · ${gpu}`:(result.message||result.error||"Entorno incompleto");
    status.textContent=check&&result.update_check?`${installed} · ${result.update_check}`:installed;
    if(check){
      updateButton.disabled=result.updates_available!==true;
      updateButton.title=result.updates_available?"Hay bibliotecas compatibles para actualizar":"Primero busca cambios compatibles; si no hay cambios, queda deshabilitado";
    }
  }catch(error){status.textContent="No se pudo revisar: "+error.message;if(check)updateButton.disabled=true;}
  finally{checkButton.disabled=false;}
}
$("learning-runtime-check")?.addEventListener("click",()=>refreshLearningRuntime(true));
$("learning-runtime-update")?.addEventListener("click",async()=>{
  if(!state.token){showMessage("Conecta Matick Studio LM antes de actualizar sus bibliotecas locales.");return;}
  const button=$("learning-runtime-update"),status=$("learning-runtime-status");
  button.disabled=true;status.textContent="Creando respaldo y actualizando las bibliotecas dentro de Matick…";
  try{
    const result=await secureAction("/app/learning-runtime/update",{},"learning-runtime.update","actualizar las bibliotecas locales de aprendizaje",{alwaysAsk:true});
    status.textContent=result.output||"Actualización completada; revisando CUDA…";
    await refreshLearningRuntime(false);
  }catch(error){status.textContent="No se actualizó: "+error.message;}
  finally{button.disabled=false;}
});
document.querySelectorAll("[data-go]").forEach(button=>button.addEventListener("click",()=>{
  view(button.dataset.go);
  if(button.dataset.focus==="task-board")
    $("task-board").scrollIntoView({behavior:"smooth",block:"center"});
}));
$("connect-button").addEventListener("click",()=>{
  $("login-dialog").classList.remove("hidden");
  $("token-input").focus();
});
function closeLogin() {
  // Cancelar invalida respuestas de autenticación pendientes.
  state.loginRequestId++;
  $("login-submit").disabled=false;
  $("login-dialog").classList.add("hidden");
  $("token-input").value="";
  $("login-error").textContent="";
}
$("cancel-login").addEventListener("click", closeLogin);
$("token-input").addEventListener("input",()=>{
  // Editar el token también invalida la solicitud anterior.
  state.loginRequestId++;
  $("login-submit").disabled=false;
  $("login-error").textContent="";
});
document.addEventListener("keydown",e=>{
  if(e.key==="Escape" && !$("login-dialog").classList.contains("hidden"))
    closeLogin();
});
$("login-form").addEventListener("submit", async e=>{
  e.preventDefault();
  const token=$("token-input").value.trim();
  if(token.length<16){$("login-error").textContent="Token demasiado corto";return;}
  const requestId=++state.loginRequestId;
  $("login-submit").disabled=true;
  $("login-error").textContent="Verificando acceso…";
  try {
    // No sustituir la sesión vigente hasta comprobar las credenciales nuevas.
    const capabilities=await api("/v1/capabilities",undefined,token);
    if(!loginAttemptIsCurrent(requestId,state.loginRequestId,token,$("token-input").value.trim()))return;
    // A token distinto no puede heredar historial, modelos o respuestas de la sesión previa.
    resetForAuthenticatedSession(state);
    resetChatControls();
    state.lastModel="";
    updateLoadLastModelButton();
    state.token=token;
    closeLogin();
    $("conversation").replaceChildren();
    $("chat-stats").textContent="Sesión nueva sin historial";
    $("model-chip").textContent="Modelo sin seleccionar";
    $("home-model-chip").textContent="Comprobando modelos de la nueva sesión…";
    $("model-id").value="";
    $("model-current").textContent="Sin modelo";
    $("state-model").textContent="Ninguno";
    empty($("task-board"),"Cargando trabajos de la nueva sesión…");
    empty($("sidebar-tasks"),"Cargando trabajos…");
    $("status").textContent=capabilities.local_inference?.selected && capabilities.local_inference?.configured
      ? "Matick local · sin créditos" : "API autenticada";
    $("connected-dot").classList.add("connected");
    $("state-api").textContent="Conectado";
    $("state-engine").textContent=capabilities.local_inference?.selected ?
      (capabilities.local_inference?.configured ? "Matick.cpp local" : "Motor local pendiente") :
      (capabilities.chat?.configured?"Proveedor API configurado":"Sin motor configurado");
    await Promise.all([refreshModels(),refreshTasks(),refreshSecuritySettings().catch(()=>null)]);
    setTimeout(()=>{if(!state.ragsLoaded){state.ragsLoaded=true;refreshRags().catch(()=>null);}},1200);
    if(new URLSearchParams(location.search).get("tal")==="entrenar")abrirTalPanel();
  } catch(err) {
    if(loginAttemptIsCurrent(requestId,state.loginRequestId,token,$("token-input").value.trim()))
      $("login-error").textContent=err.message;
  } finally {
    if(loginAttemptIsCurrent(requestId,state.loginRequestId,token,$("token-input").value.trim()))
      $("login-submit").disabled=false;
  }
});
function empty(element,message) {element.replaceChildren();const p=document.createElement("div");p.className="empty";p.textContent=message;element.append(p);}
async function refreshModels(){
  const requestId=++state.inventoryRequestId;
  const requestToken=state.token;
  state.inventoryFresh=false;
  updateLoadLastModelButton();
  $("home-model-chip").textContent="Comprobando estado del modelo…";
  try {
    const [inventory,settings]=await Promise.all([api("/v1/models"),api("/v1/models/settings")]);
    if(!inventoryRequestIsCurrent(requestId,state.inventoryRequestId,requestToken,state.token)) return false;
    state.models=Array.isArray(inventory.models)?inventory.models:[];
    state.parciales=Number(inventory.parciales)||0;
    cargarHardwareHub();
    state.provider=inventory.provider||"";
    state.inventoryFresh=true;
    state.lastModel=typeof settings.model==="string"&&state.models.some(item=>item.key===settings.model&&item.chat_supported!==false)?settings.model:"";
    updateLoadLastModelButton();
    const local=state.provider==="llama.cpp-local";
    $("stateful-chat").checked=false;
    $("stateful-chat").disabled=true;
    $("model-id").readOnly=local;
    refreshHfDownloads();
    const presentation=modelInventoryPresentation(inventory,settings);
    $("state-engine").textContent=presentation.engineStatus;
    $("model-count").textContent=state.models.length+" modelos";
    const current=state.models.find(m=>m.key===state.selected);
    const preferred=local?state.models.find(isPreferredLocalModel):null;
    if(current && current.chat_supported!==false) selectModel(current.key,true);
    else if(preferred) selectModel(preferred.key,true);
    else if(presentation.selectedModel && state.models.some(m=>m.key===presentation.selectedModel))
      selectModel(presentation.selectedModel,true);
    else clearModelSelection();
    if(settings.model===state.selected){setSavedSettings(settings);state.profileReady=true;}
    else if(state.selected)loadModelProfile(state.selected);
    renderModels();
    if(!state.models.length && inventory.reason){
      empty($("model-list"), inventory.reason);
      if(/motor de IA/i.test(inventory.reason)){ // instalación nueva: el botón lleva directo a donde se descarga
        const ir=document.createElement("button");ir.type="button";ir.className="primary instalar-motor";ir.textContent="⬇ Instalar el motor de IA";
        ir.addEventListener("click",()=>document.querySelector('[data-view="motors"]')?.click());
        $("model-list").append(ir);
      }
    }
    return true;
  }catch(err){
    if(!inventoryRequestIsCurrent(requestId,state.inventoryRequestId,requestToken,state.token)) return false;
    state.inventoryFresh=false;
    state.lastModel="";
    updateLoadLastModelButton();
    $("state-engine").textContent="No se pudo verificar el motor";
    $("home-model-chip").textContent="Estado del modelo sin verificar";
    empty($("model-list"),"No se pudo consultar modelos: "+err.message);
    return false;
  }
}
function clearModelSelection(){
  if(state.selected) {
    state.chatEpoch++;
    resetChatControls(); // El chat anterior ya no debe bloquear otro modelo.
    state.chat=[];state.previousResponseId=null;state.conversationModel=null;
    $("conversation").replaceChildren();
  }
  state.selected="";
  state.profileReady=false;
  state.loadedInstances=[];
  $("model-id").value="";
  $("model-current").textContent="Sin modelo";
  $("state-model").textContent="Ninguno";
  $("model-chip").textContent="Modelo sin seleccionar";
  $("home-model-chip").textContent="Sin modelo seleccionado";
  renderModelInfo(null);
}
function selectedModelReadiness() {
  return modelReadiness(state);
}
function esPedidoCrearJuegoDirecto(texto) {
  const raw=String(texto||"").trim();
  if(/^\/(?:crear-juego|juego-studio|gamestudio|nuevo-juego)\b/i.test(raw))return true;
  const n=raw.normalize("NFD").replace(/[\u0300-\u036f]/g,"").toLowerCase();
  if(/^\s*(?:juega|jugar|juguemos|ponte a jugar|empieza a jugar|abre y juega|para el juego|deja de jugar)\b/.test(n))return false;
  if(/\b(server\.py|juegos_ia\.py|arregla el codigo|que juegos tengo)\b/.test(n))return false;
  const crear=/\b(crea|creame|crear|crearme|haz|hazme|has|hacer|hacerme|construye|construyeme|construir|desarrolla|desarrollame|disena|disename|arma|armame|genera|generame|inventa|programa|recrea)\b/.test(n);
  const juego=/\b(videojuego\w*|videjuego\w*|juego\s*3d|un juego|el juego|mi juego|juego de \w+|juego como|juego estilo|juego tipo|survival horror|rpg\s*3d)\b/.test(n);
  return crear&&juego;
}
function esPedidoMusicalDirecto(texto, adjuntos=[]) {
  if(esPedidoCrearJuegoDirecto(texto))return false;
  const n=String(texto||"").normalize("NFD").replace(/[\u0300-\u036f]/g,"").toLowerCase();
  if(/^[¿¡\s]*(?:que es|como (?:funciona|puedo|se|crear|hacer|generar)|quien (?:canta|hizo)|de quien es)\b|\b(?:no (?:quiero (?:que (?:me )?)?(?:crear?|hacer|generar?|componer|hagas|crees|generes)|crees|hagas|generes|compongas)|(?:programa|script|tutorial|codigo|instrucciones) para)\b/.test(n))return false;
  const crear=/\b(crea|creame|crear|crearme|genera|generame|generar|generarme|haz|hazme|hacer|hacerme|hacerle|haces|compone|compon|componme|componer|componerme|produce|produceme|producir|inventa|sorprendeme|dame|sacame|arma|armame)\b/.test(n);
  const musica=/\b(cancion\w*|cansion\w*|rola\w*|rolita\w*|pista musical|balada|reggaeton|regueton|cumbia|corrido|himno|beat|rap|trap|musica)\b/.test(n);
  const audioAdjunto=(Array.isArray(adjuntos)?adjuntos:[]).some(a=>a?.tipo==="audio"||/^audio\//i.test(a?.type||"")||/\.(wav|mp3|flac|ogg|oga|m4a|m4b|aac|opus|webm|wma|aif|aiff|aifc|amr|caf|ape|wv|au|snd|ac3|dts|mid|midi)$/i.test(a?.name||""));
  const baseAudio=/\b(audio|pista|archivo|base|referencia|adjunto|adjunte|subi|mande|envie|pase)\b/.test(n);
  const otraVersion=/\b(otra|nuevo|nueva|version|basada|basado|usando|utilizando|toma|tomando)\b/.test(n);
  const guardar=audioAdjunto&&/\b(?:recuerda|guarda|conserva)(?:me|lo|la)?\b/.test(n)&&/\b(base|referencia|audio|pista)\b/.test(n);
  const usarBase=/\b(?:usa|utiliza|toma)\b.{0,55}\b(?:audio|archivo|pista|base|referencia)\b.{0,65}\b(?:otra|una nueva) (?:cancion|cansion|rola|version)\b/.test(n);
  return guardar || crear&&musica || usarBase || /^\s*otra (?:cancion|cansion|rola|rolita)\b/.test(n) || crear&&baseAudio&&/\b(?:otra|una nueva) version\b/.test(n) || audioAdjunto&&musica&&baseAudio&&otraVersion;
}
function selectModel(id, fromSettings=false, keepChat=false) {
  if(state.selected!==id&&keepChat){state.previousResponseId=null;state.conversationModel=null;state.profileReady=false;}
  else if(state.selected!==id){
    state.profileReady=false;
    state.chatEpoch++;
    resetChatControls();
    state.chat=[];state.previousResponseId=null;state.conversationModel=null;
    $("conversation").replaceChildren();
  }
  state.selected=id;
  const row=state.models.find(m=>m.key===id);
  const displayName=isPreferredLocalModel(row)?preferredLocalModelName:(row?.name||id);
  $("model-id").value=id;
  $("model-current").textContent=displayName;
  $("state-model").textContent=displayName;
  state.loadedInstances=(row && Array.isArray(row.loaded_instances))?row.loaded_instances:[];
  setHomeModelChip(displayName,
    state.provider==="llama.cpp-local" ? (state.loadedInstances.length?"Cargado":"Falta cargar") : "Por verificar",
    state.provider==="llama.cpp-local" ? (state.loadedInstances.length?"ok":"warn") : "warn");
  renderModelInfo(row);
  if(!fromSettings) loadModelProfile(id);
  if(!fromSettings) renderModels();
  // Elegido por Morlet (clic): ese modelo gana al Esfuerzo y se carga al enviar. Los cambios automáticos (keepChat) no cuentan.
  if(!fromSettings&&!keepChat&&row&&row.chat_supported!==false&&!row.borrador&&row.type!=="embedding"&&state.token){
    api("/v1/esfuerzo",{accion:"manual",modelo:id}).then(()=>{window.matickEsfuerzo?.leer();
      if(!(row.loaded_instances||[]).length)showMessage("Elegiste "+displayName+": se carga al enviar tu mensaje (o pulsa Cargar). El Esfuerzo ya no lo cambia.");}).catch(()=>{});
  }
}
function renderModelInfo(model){
  pintarCabeceraModelo(model);
  const box=$("model-info-fields");if(!box)return;
  box.replaceChildren();
  if(!model){const row=document.createElement("div"),dt=document.createElement("dt"),dd=document.createElement("dd");dt.textContent="Estado";dd.textContent="Selecciona un modelo del catálogo";row.append(dt,dd);box.append(row);return;}
  const meta=model.metadata||{};
  const status=Array.isArray(model.loaded_instances)&&model.loaded_instances.length?"Cargado en el motor local":"No cargado";
  const metadataName=meta.display_name&&!(["model","unknown"].includes(String(meta.display_name).toLowerCase()))?meta.display_name:null;
  const entries=[["Nombre",metadataName||model.name||model.key],["Estado",status],["ID local",model.key],
    ["Archivo",model.relative_path||"—"],["Formato",model.format||"GGUF"],["Arquitectura",model.architecture||"No detectada"],
    ["Cuantización",model.quantization||meta.quantization||"No detectada"],
    ["Tamaño",Number.isFinite(model.size_bytes)?(model.size_bytes/1073741824).toFixed(2)+" GiB":"—"],
    ["Parámetros",meta.parameter_count?Number(meta.parameter_count).toLocaleString("es-MX"):"No indicado en metadata"],
    ["Tipo",model.domain||(model.type==="embedding"?"Embeddings":"LLM")],
    ["Contexto de entrenamiento",model.context_length?Number(model.context_length).toLocaleString("es-MX")+" tokens":"No indicado en metadata"],
    ["Dimensión de embeddings",model.embedding_length||"—"],["Capas",model.block_count||"—"],
    ["Cabezas de atención",model.attention_heads||"—"],["Cabezas KV",model.kv_heads||"—"],
    ["Visión",model.vision_projector?"Proyector compatible detectado":"No detectada"],
    ["Plantilla de chat",model.chat_template_available?"Incluida en GGUF":"No indicada"],
    ["Motor",model.source==="llama.cpp-local"?(model.colibri_compatible?"Matick.cpp (Colibrì NVMe + CUDA-Turbo)":"Matick.cpp (CUDA/NVMe-Turbo)"):"Proveedor compatible"],["Publicador",model.publicador||"—"],["Modificado",fechaCorta(model.modificado)||"—"],["Borrador especulativo",model.borrador?"Sí, se usa como borrador (MTP/DFlash)":"No"]];
  for(const [label,value] of entries){const row=document.createElement("div"),dt=document.createElement("dt"),dd=document.createElement("dd");dt.textContent=label;dd.textContent=String(value);row.append(dt,dd);box.append(row);}
  const activeConfig=model.loaded_instances?.[0]?.config;
  $("model-info-note").textContent=activeConfig?"Configuración activa leída del proceso Matick.cpp. Cambiar carga requiere reiniciar esta instancia.":"La ficha se extrajo de la cabecera del modelo; los datos no incluidos se muestran como no indicados.";
}
async function loadModelProfile(id){
  if(!state.token||!id)return;
  state.profileReady=false;
  const requestId=++state.profileRequestId;
  try{const saved=await api("/v1/models/settings?model="+encodeURIComponent(id));
    if(requestId!==state.profileRequestId||state.selected!==id)return;
    const active=await api("/v1/models/settings",{model:id});
    if(requestId===state.profileRequestId&&state.selected===id){setSavedSettings({...saved,...active,model:id});state.profileReady=true;}
  }catch(error){if(requestId===state.profileRequestId){state.profileReady=false;$("model-action-status").textContent="No pude leer el perfil local: "+error.message;}}
}
for(const tab of document.querySelectorAll(".model-tab"))tab.addEventListener("click",()=>{
  const target=tab.dataset.modelPanel;
  for(const item of document.querySelectorAll(".model-tab")){const active=item===tab;item.classList.toggle("active",active);item.setAttribute("aria-selected",String(active));}
  for(const pane of document.querySelectorAll(".model-pane"))pane.classList.toggle("hidden",pane.id!=="model-pane-"+target);
});
function setSavedSettings(value){
  for(const input of document.querySelectorAll("#model-pane-load input, #model-pane-load select, #model-pane-load textarea, #model-pane-inference input, #model-pane-inference select, #model-pane-inference textarea")){
    if(input.type==="checkbox")input.checked=input.defaultChecked;
    else if(input.tagName==="SELECT")input.selectedIndex=0;
    else input.value=input.defaultValue;
  }
  const all={...value.generation,...value.load};
  for(const [key,val] of Object.entries(all)){
    const input=$(key);if(!input)continue;
    if(input.type==="checkbox")input.checked=Boolean(val);
    else input.value=String(val);
  }
}
/* ---- Centro de modelos: tarjetas, filtros, orden y ficha (2026-11-12) ---- */
const ETIQUETA_TIPO={chat:"Chat",vision:"Visión",embedding:"Embeddings",borrador:"Borrador"};
const TAREAS_ES={"text-generation":"Texto a texto","text2text-generation":"Texto a texto","image-text-to-text":"Imagen y texto a texto","image-to-text":"Imagen a texto","feature-extraction":"Embeddings"};
const tareaEs=t=>TAREAS_ES[t]||t||"";
function tipoDeModelo(model){
  if(model.type==="embedding"||model.chat_supported===false)return "embedding";
  if(model.borrador)return "borrador";
  if(model.vision||model.vision_projector)return "vision";
  return "chat";
}
function fechaCorta(iso){
  if(!iso)return "";
  const fecha=new Date(iso);
  return Number.isNaN(fecha.getTime())?"":fecha.toLocaleDateString("es-MX",{day:"numeric",month:"short",year:"numeric"});
}
const gbTexto=bytes=>Number.isFinite(bytes)?(bytes/1073741824).toFixed(bytes>=1073741824?2:3)+" GB":"tamaño desconocido";
/* La cuantización que cuenta es la del nombre del archivo (p. ej. UD-Q4_K_XL); si no aparece, la de la metadata GGUF. */
function cuantizacionDe(model){
  const nombre=String(model.relative_path||model.name||"").split("/").pop();
  const hallazgo=nombre.match(/(UD-)?(IQ\d_[A-Z0-9_]+|Q\d_K_[A-Z0-9_]+|Q\d_\d|BF16|F16|F32)/i);
  if(hallazgo)return (hallazgo[1]?"UD-":"")+hallazgo[2].toUpperCase();
  return model.quantization||null;
}
function nombreMostrado(model){
  if(model.type==="embedding")return (model.name||"Embeddings")+" · para embeddings (no es de chat)";
  if(isPreferredLocalModel(model))return preferredLocalModelName+" · predeterminado";
  return model.name||model.key;
}
function coincideTipo(model,tipo){
  if(tipo==="todos")return true;
  if(tipo==="chat")return tipoDeModelo(model)==="chat";
  return tipoDeModelo(model)===tipo;
}
function ordenarModelos(lista){
  const orden=$("hub-orden")?.value||"recientes";
  const copia=[...lista];
  if(orden==="nombre")copia.sort((a,b)=>String(a.name||a.key).localeCompare(String(b.name||b.key),"es"));
  else if(orden==="tamano")copia.sort((a,b)=>(b.size_bytes||0)-(a.size_bytes||0));
  else copia.sort((a,b)=>String(b.modificado||"").localeCompare(String(a.modificado||""))||String(a.name||"").localeCompare(String(b.name||""),"es"));
  return copia;
}
function renderModels(){
  const container=$("model-list");container.replaceChildren();
  const query=$("model-search").value.trim().toLowerCase();
  const tipo=$("hub-tipo")?.value||"todos";
  const filtrados=ordenarModelos(state.models.filter(m=>{
    const texto=[m.key,m.name,m.publicador,m.repositorio,m.relative_path].filter(Boolean).join(" ").toLowerCase();
    return (!query||texto.includes(query))&&coincideTipo(m,tipo);
  }));
  $("model-count").textContent=state.models.length+" en la carpeta · "+filtrados.length+" mostrados";
  if(!filtrados.length){
    empty(container,state.models.length?"Ningún modelo coincide con la búsqueda o el filtro.":"Aún no hay modelos GGUF en la carpeta modelos. Descárgalos en «Descubrir» o copia tus archivos GGUF allí.");
    renderModelCompanion();pintarChipsHub();return;
  }
  for(const model of filtrados){
    const tipoModelo=tipoDeModelo(model);
    const cargado=Array.isArray(model.loaded_instances)&&model.loaded_instances.length>0;
    const familia=inferirFamiliaTexto([model.name,model.relative_path,model.architecture,model.repositorio].filter(Boolean).join(" "));
    const btn=document.createElement("button");
    btn.type="button";
    btn.className="model-row hub-card local-card"+(state.selected===model.key?" selected":"");
    btn.dataset.tipo=tipoModelo;
    btn.dataset.modelKey=model.key;
    btn.dataset.letra=String(model.publicador||model.name||model.key||"?").charAt(0).toUpperCase();
    const logo=crearLogoFamilia(familia,model.publicador||model.name||"M",false);
    const body=document.createElement("div");body.className="local-card-body";
    const title=document.createElement("strong");title.textContent=nombreMostrado(model);
    const detail=document.createElement("small");
    detail.textContent=[model.publicador||"Local",cuantizacionDe(model),gbTexto(model.size_bytes),fechaCorta(model.modificado)||null].filter(Boolean).join(" · ");
    const etiquetas=document.createElement("span");etiquetas.className="hub-card-tags";
    for(const texto of [ETIQUETA_TIPO[tipoModelo],model.colibri_compatible?"🐦 Colibrì NVMe":null,cargado?"Cargado":null].filter(Boolean)){
      const s=document.createElement("span");
      if(texto==="Cargado")s.className="tag-ok";
      s.textContent=texto;
      etiquetas.append(s);
    }
    body.append(title,detail,etiquetas);
    btn.append(logo,body);
    btn.addEventListener("click",()=>{
      // Embeddings y borradores solo muestran su ficha: no se eligen como modelo de chat.
      if(model.chat_supported===false||model.borrador){renderModelInfo(model);return;}
      selectModel(model.key);
    });
    container.append(btn);
  }
  renderModelCompanion();
  pintarChipsHub();
}
function renderModelCompanion(){
  const panel=$("model-companion");if(!panel)return;
  if($("hub-tab-descubrir")?.classList.contains("activa")){panel.hidden=true;return;}
  const main=state.models.find(isPreferredLocalModel);const companion=main?.companion;
  if(!main){panel.hidden=true;panel.replaceChildren();return;}
  panel.hidden=false;panel.replaceChildren();
  const heading=document.createElement("h2");heading.textContent="Pareja local del modelo principal";
  const primary=document.createElement("p");primary.className="hint";
  primary.textContent=preferredLocalModelName+" · modelo de chat"+(main.vision_projector?" · proyector de visión enlazado":" · proyector de visión no encontrado");
  const embedding=document.createElement("p");embedding.className="hint";
  if(companion?.available){
    embedding.textContent="Embedding Gemma 2 está localizado en modelos\\"+companion.model_path+
      (companion.projector_available?"; proyector: modelos\\"+companion.projector_path:"; proyector no encontrado");
  }else{
    embedding.textContent="No se encontró el GGUF de Embedding Gemma 2 en modelos\\"+(companion?.model_path||"Modelos IA\\Embedding Gemma 2");
  }
  const status=document.createElement("p");status.className="hint";
  status.textContent="Perfil local: 768 dimensiones, ejecución elegible entre GPU (RTX 5060 CUDA), NPU (Intel AI Boost, 0 MB VRAM) o CPU. Embedding Gemma se inicia solo al recuperar conocimiento; da clic secundario aquí o en «En vivo» para cambiar de acelerador.";
  panel.title="Clic secundario para elegir CPU, NPU o GPU para Embedding Gemma 2";
  panel.append(heading,primary,embedding,status);
}
/* Chips de recursos reales: VRAM y RAM (nvidia-smi y memoria del sistema vía /v1/agentes), CPU del equipo, modelos y caché. */
function pintarChipsHub(){
  const hw=state.hardwareHub||{};
  const poner=(id,texto)=>{const n=$(id);if(n)n.textContent=texto;};
  poner("hub-cache",String(state.parciales||0));
  poner("hub-locales",String((state.models||[]).length));
  poner("hub-vram",Number.isFinite(hw.vram_gb)?Math.round(hw.vram_gb)+" GiB":"—");
  poner("hub-ram",Number.isFinite(hw.ram_gb)?Math.round(hw.ram_gb)+" GiB":"—");
  poner("hub-cpu",navigator.hardwareConcurrency?navigator.hardwareConcurrency+" núcleos":"—");
}
async function cargarHardwareHub(){
  if(state.hardwareHub||!state.token)return;
  try{
    const cat=await api("/v1/agentes");
    state.hardwareHub=cat.hardware||{};
    pintarChipsHub();
    if($("hub-tab-descubrir")?.classList.contains("activa"))window.matickExplorar?.entrar?.();
  }catch{}
}
function agregarEtiquetaHub(contenedor,texto,clase){
  const s=document.createElement("span");s.className="hub-etiqueta"+(clase?" "+clase:"");s.textContent=texto;contenedor.append(s);
}
/* Cabecera de la ficha: nombre, publicador, etiquetas, archivos y los botones de cargar y descargar de verdad. */
function pintarCabeceraModelo(model){
  const titulo=$("hub-titulo");if(!titulo)return;
  const avatar=$("hub-avatar"),pub=$("hub-publicador"),etq=$("hub-etiquetas"),cargar=$("hub-cargar"),descargar=$("hub-descargar"),archivos=$("hub-archivos");
  etq.replaceChildren();archivos.replaceChildren();
  if(!model){
    titulo.textContent="Elige un modelo de la lista";
    pub.textContent="Aquí verás su ficha, sus archivos y sus ajustes.";
    avatar.textContent="?";avatar.dataset.tipo="";
    cargar.disabled=true;descargar.disabled=true;
    cargar.title="Elige primero un modelo de chat de la lista.";
    descargar.title="Solo se puede descargar un modelo que esté cargado.";
    archivos.hidden=true;
    return;
  }
  const tipo=tipoDeModelo(model);
  const cargado=Array.isArray(model.loaded_instances)&&model.loaded_instances.length>0;
  const esChat=model.chat_supported!==false&&!model.borrador;
  const seleccionado=state.selected===model.key;
  const familia=inferirFamiliaTexto([model.name,model.relative_path,model.architecture,model.repositorio].filter(Boolean).join(" "));
  avatar.replaceChildren(crearLogoFamilia(familia,model.publicador||model.name||model.key||"M",true));
  avatar.dataset.tipo=tipo;
  titulo.textContent=model.name||model.key;
  pub.textContent=[model.publicador||"Local",model.repositorio||null,cuantizacionDe(model)].filter(Boolean).join(" · ");
  agregarEtiquetaHub(etq,ETIQUETA_TIPO[tipo],tipo);
  agregarEtiquetaHub(etq,cargado?"Cargado en memoria":"En este equipo",cargado?"ok":"");
  if(model.vision_projector)agregarEtiquetaHub(etq,"Proyector de visión incluido","vision");
  if(model.modificado)agregarEtiquetaHub(etq,"Modificado "+fechaCorta(model.modificado),"");
  cargar.disabled=!esChat||cargado||!seleccionado;
  cargar.title=!esChat?(model.borrador?"Es un borrador especulativo (MTP/DFlash): no se carga como chat.":"Sirve para embeddings: no se carga como chat."):cargado?"Ya está cargado en memoria.":!seleccionado?"Selecciona el modelo en la lista para cargarlo.":"Carga este modelo con sus ajustes guardados.";
  descargar.disabled=!cargado||!seleccionado;
  descargar.title=cargado?"Libera este modelo de RAM y VRAM.":"Solo se puede descargar un modelo que esté cargado.";
  archivos.hidden=false;
  const fila=(ruta,tamano)=>{
    const f=document.createElement("div");f.className="hub-archivo";
    const r=document.createElement("span");r.className="hub-archivo-ruta";r.textContent=ruta;
    const t=document.createElement("span");t.className="hub-archivo-tam";t.textContent=tamano;
    f.append(r,t);return f;
  };
  archivos.append(fila(model.relative_path||model.key,gbTexto(model.size_bytes)));
  if(model.vision_projector)archivos.append(fila(model.vision_projector,gbTexto(model.proyector_bytes)));
}
/* «Explorar» (Hugging Face) y «En este equipo» (lo que hay en modelos\) no se muestran a la vez. */
function cambiarOrigenHub(origen){
  const descubrir=origen==="descubrir";
  $("hub-panel-descubrir").classList.toggle("hidden",!descubrir);
  $("hub-panel-equipo").classList.toggle("hidden",descubrir);
  $("hf-detail-panel")?.classList.toggle("hidden",!descubrir);
  $("hub-detalle-local")?.classList.toggle("hidden",descubrir);
  if(descubrir){const cmp=$("model-companion");if(cmp)cmp.hidden=true;}
  else renderModelCompanion();
  for(const id of ["model-search","hub-tipo","hub-orden"])$(id).classList.toggle("hidden",descubrir);
  for(const [id,activa] of [["hub-tab-descubrir",descubrir],["hub-tab-equipo",!descubrir]]){
    const boton=$(id);boton.classList.toggle("activa",activa);boton.setAttribute("aria-selected",String(activa));
  }
  if(descubrir)window.matickExplorar?.entrar?.();
}
for(const boton of document.querySelectorAll(".hub-pestana"))boton.addEventListener("click",()=>cambiarOrigenHub(boton.dataset.hub));
$("hub-tipo").addEventListener("change",renderModels);
$("hub-orden").addEventListener("change",renderModels);
$("hub-cargar").addEventListener("click",()=>runModel("load"));
$("hub-descargar").addEventListener("click",()=>runModel("unload"));
cambiarOrigenHub("equipo");
pintarChipsHub();
$("refresh-models").addEventListener("click",refreshModels);
$("refresh-model-info").addEventListener("click",async()=>{if(await refreshModels())showMessage("Ficha del modelo local actualizada.");});
$("model-search").addEventListener("input",renderModels);
function formValues(){
  if(!state.profileReady)throw new Error("Espera a que termine de cargar el perfil del modelo seleccionado");
  const id=$("model-id").value.trim();
  const number=k=>Number($(k).value);
  const optionalNumber=k=>$(k).value.trim()===""?undefined:number(k);
  let gpuLayers=$("gpu_layers").value.trim().toLowerCase();
  if(gpuLayers!=="auto"&&gpuLayers!=="all"){
    if(!/^\d{1,3}$/.test(gpuLayers))throw new Error("Capas en GPU debe ser auto, all o un número de 0 a 999");
    gpuLayers=Number(gpuLayers);
  }
  let draftGpuLayers=($("draft_gpu_layers")?.value||"").trim().toLowerCase();
  if(draftGpuLayers&&draftGpuLayers!=="auto"&&draftGpuLayers!=="all"){
    if(!/^\d{1,3}$/.test(draftGpuLayers))throw new Error("Capas en GPU del borrador debe ser auto, all o un número de 0 a 999");
    draftGpuLayers=Number(draftGpuLayers);
  }
  const cpuMask=($("cpu_mask")?.value||"").trim();
  if(cpuMask&&!/^(0x)?[0-9a-fA-F]{1,16}$/.test(cpuMask))throw new Error("La máscara CPU debe ser hexadecimal (ej. 0x3c3)");
  const generation={temperature:number("temperature"),top_p:number("top_p"),top_k:number("top_k"),
    min_p:number("min_p"),repeat_penalty:number("repeat_penalty"),presence_penalty:number("presence_penalty"),
    frequency_penalty:number("frequency_penalty"),repeat_last_n:number("repeat_last_n"),typical_p:number("typical_p"),
    mirostat:number("mirostat"),mirostat_eta:number("mirostat_eta"),mirostat_tau:number("mirostat_tau"),
    dynatemp_range:number("dynatemp_range"),dry_multiplier:number("dry_multiplier"),dry_base:number("dry_base"),
    dry_allowed_length:number("dry_allowed_length"),dry_penalty_last_n:number("dry_penalty_last_n"),
    xtc_probability:number("xtc_probability"),xtc_threshold:number("xtc_threshold"),top_n_sigma:number("top_n_sigma"),seed:number("seed"),
    reasoning:$("reasoning").value,reasoning_format:$("reasoning_format").value,
    structured_format:$("structured_format").value,json_schema:$("json_schema").value,
    grammar:$("grammar").value,system_prompt:$("system_prompt").value,
    chat_template_kwargs:$("chat_template_kwargs").value,stop_sequences:$("stop_sequences").value,
    max_output_tokens:number("max_output_tokens")};
  const load={context_length:number("context_length"),eval_batch_size:number("eval_batch_size"),
    physical_batch_size:number("physical_batch_size"),threads:number("threads"),threads_batch:number("threads_batch"),
    cpu_mask:cpuMask,process_priority:$("process_priority")?.value||"auto",
    background_safe:Boolean($("background_safe")?.checked),
    gpu_layers:gpuLayers,fit_target_mib:optionalNumber("fit_target_mib"),
    parallel:number("parallel"),kv_unified_per_slot:number("kv_unified_per_slot"),
    ctx_checkpoints:number("ctx_checkpoints"),reasoning_budget:number("reasoning_budget"),
    reasoning_budget_message:$("reasoning_budget_message").value,rope_freq_base:optionalNumber("rope_freq_base"),
    rope_freq_scale:optionalNumber("rope_freq_scale"),rope_scaling:$("rope_scaling").value,
    cache_type_k:$("cache_type_k").value,cache_type_v:$("cache_type_v").value,load_mode:$("load_mode").value,
    lazy_mode:$("lazy_mode").value,split_mode:$("split_mode").value,tensor_split:$("tensor_split").value,
    main_gpu:number("main_gpu"),speculative_type:$("speculative_type").value,
    matick_backend:$("matick_backend")?.value||"auto",
    nvme_layout_mode:$("nvme_layout_mode")?.value||"link",
    speculative_model:$("speculative_model").value.trim(),speculative_tokens:number("speculative_tokens"),
    draft_gpu_layers:draftGpuLayers||undefined,
    draft_cache_type_k:$("draft_cache_type_k")?.value||"",
    draft_cache_type_v:$("draft_cache_type_v")?.value||"",
    chat_template:$("chat_template").value,llama_args_override:$("llama_args_override").value,flash_attention:$("flash_attention").checked,
    offload_kv_cache_to_gpu:$("offload_kv_cache_to_gpu").checked,mmproj_offload:$("mmproj_offload").checked,
    context_shift:$("context_shift").checked,prompt_cache:$("prompt_cache").checked,
    keep_model_in_memory:$("keep_model_in_memory").checked,mmap:$("mmap").checked,fit_gpu_memory:$("fit_gpu_memory").checked};
  for(const obj of [generation,load])for(const key of Object.keys(obj))if(obj[key]===undefined)delete obj[key];
  for(const key of ["rope_scaling","cache_type_k","cache_type_v","draft_cache_type_k","draft_cache_type_v","load_mode","tensor_split","speculative_model","reasoning_budget_message","cpu_mask"])
    if(load[key]==="")delete load[key];
  if(generation.structured_format==="json_schema"){
    let schema;try{schema=JSON.parse(generation.json_schema);}catch{throw new Error("El esquema JSON debe ser válido");}
    if(!schema||typeof schema!=="object"||Array.isArray(schema))throw new Error("El esquema JSON debe ser un objeto");
  }
  if(generation.structured_format==="grammar"&&!generation.grammar.trim())throw new Error("Escribe una gramática GBNF");
  if(generation.chat_template_kwargs.trim()){
    let kwargs;try{kwargs=JSON.parse(generation.chat_template_kwargs);}catch{throw new Error("Las variables de plantilla deben ser JSON válido");}
    if(!kwargs||typeof kwargs!=="object"||Array.isArray(kwargs))throw new Error("Las variables de plantilla deben formar un objeto JSON");
  }
  if(load.llama_args_override.trim()){
    let args;try{args=JSON.parse(load.llama_args_override);}catch{throw new Error("Los argumentos extra deben ser una lista JSON de cadenas");}
    if(!Array.isArray(args)||args.length>32||args.some(value=>typeof value!=="string"))throw new Error("Los argumentos extra deben ser una lista JSON de hasta 32 cadenas");
  }
  if(load.tensor_split&&!load.tensor_split.split(",").every(part=>Number.isFinite(Number(part))&&Number(part)>=0))throw new Error("Proporción por GPU no válida");
  const ranges=[["temperature",0,2],["top_p",0,1],["top_k",0,1000],["min_p",0,1],
    ["repeat_penalty",.5,2],["presence_penalty",-2,2],["frequency_penalty",-2,2],["repeat_last_n",0,2048],
    ["typical_p",0,1],["top_n_sigma",-1,10],["mirostat",0,2],["mirostat_eta",.01,1],["mirostat_tau",0,20],
    ["dynatemp_range",0,2],["dry_multiplier",0,10],["dry_base",1,4],["xtc_probability",0,1],
    ["xtc_threshold",0,1],["dry_allowed_length",0,256],["dry_penalty_last_n",0,2048],["seed",-1,2147483647],
    ["max_output_tokens",-1,131072],["context_length",512,131072],["eval_batch_size",16,8192],
    ["physical_batch_size",16,4096],["threads",0,256],["threads_batch",0,256],["parallel",1,32],
    ["kv_unified_per_slot",0,131072],["ctx_checkpoints",0,128],["reasoning_budget",-1,32768],
    ["main_gpu",0,31],["speculative_tokens",1,256]];
  for(const [key,min,max] of ranges){const n=number(key);if(!Number.isFinite(n)||n<min||n>max)throw new Error("Parámetro "+key+" fuera de rango");}
  for(const key of ["top_k","repeat_last_n","mirostat","dry_allowed_length","dry_penalty_last_n","seed","max_output_tokens","context_length","eval_batch_size","physical_batch_size","threads","threads_batch","parallel","kv_unified_per_slot","ctx_checkpoints","reasoning_budget","main_gpu","speculative_tokens"])
    if(!Number.isInteger(number(key)))throw new Error(key+" requiere un entero");
  if(load.fit_target_mib!==undefined&&(!Number.isInteger(load.fit_target_mib)||load.fit_target_mib<64||load.fit_target_mib>16384))
    throw new Error("El margen libre de VRAM (MiB) debe ser un entero entre 64 y 16384");
  if(!id)throw new Error("Selecciona un modelo primero");
  return {model:id,generation,load};
}
const modelActionIds=["save-model-load","save-model-inference","load-model","unload-model","apply-fluid-preset","load-last-model","hub-cargar","hub-descargar"];
const exclusiveModelAction=createExclusiveAction(busy=>{
  for(const id of modelActionIds) $(id).disabled=busy;
  $("model-action-status").setAttribute("aria-busy",String(busy));
  updateLoadLastModelButton(busy);
});
async function loadLastModel(){
  return exclusiveModelAction(async()=>{
    $("model-action-status").textContent="Cargando modelos predeterminados (Principal + Visión, Embeddings y Decisión)…";
    try{
      if(!state.inventoryFresh&&!await refreshModels())throw new Error("No se pudo verificar el catálogo local");
      const row=resolveDefaultModel();
      const modelId=row?.key;
      if(!modelId||!row)throw new Error("No se encontró el modelo predeterminado dentro de esta instalación");
      if(state.provider!=="llama.cpp-local")throw new Error("El botón de carga requiere el motor local llama.cpp de Matick");
      selectModel(modelId);
      await loadModelProfile(modelId);
      const saved=await api("/v1/models/settings?model="+encodeURIComponent(modelId)).catch(()=>({}));
      const params=saved.load&&typeof saved.load==="object"?saved.load:{};
      await secureAction("/v1/models/load",{model:modelId,params,cargar_auxiliares:true},"model.load","cargar los modelos predeterminados de Matick");
      await api("/v1/decision/probar",{texto:"Hola"}).catch(()=>null);
      await refreshModels();
      const feedback=`Listo: ${(row.name||modelId)} (+ Visión), Embedding Gemma 2 y Modelo de Decisión cargados.`;
      $("model-action-status").textContent=feedback;showMessage(feedback);
    }catch(err){
      $("model-action-status").textContent="No se pudieron cargar los modelos predeterminados: "+err.message;
      showMessage(err.message);
    }
  });
}
$("load-last-model").addEventListener("click",loadLastModel);
async function runModel(action){
  return exclusiveModelAction(async()=>{
    $("model-action-status").textContent={
      save:"Guardando parámetros…", load:"Solicitando carga y verificando el inventario…",
      unload:"Comprobando instancia para descargar…"
    }[action]||"Procesando…";
    try{
      const config=formValues();
      if(action==="save"){
        await secureAction("/v1/models/settings",config,"model.settings","guardar parámetros del modelo");
        selectModel(config.model);
        $("model-action-status").textContent="Parámetros guardados.";
        showMessage("Parámetros del modelo guardados.");
      }else if(action==="load"){
        await secureAction("/v1/models/settings",config,"model.settings","guardar parámetros del modelo");
        await secureAction("/v1/models/load",{model:config.model,params:config.load},"model.load","cargar el modelo y reservar memoria");
        await refreshModels();window.matickEsfuerzo?.leer();
        const feedback=modelLoadFeedback(state,config.model);
        $("model-action-status").textContent=feedback;
        showMessage(feedback);
      }else if(action==="unload"){
        const instance=state.loadedInstances[0]?.id;
        if(!instance)throw new Error("Selecciona una instancia que esté cargada");
        $("model-action-status").textContent="Solicitando descarga y verificando inventario…";
        await secureAction("/v1/models/unload",{instance_id:instance,model:config.model},"model.unload","liberar el modelo de la memoria");
        await refreshModels();
        const feedback=modelUnloadFeedback(state,config.model,instance);
        $("model-action-status").textContent=feedback;
        showMessage(feedback);
      }
    }catch(err){
      $("model-action-status").textContent="Error: "+err.message+" Puedes reintentar.";
      showMessage(err.message);
    }
  });
}
function applyFluidPreset(){
  const id=$("model-id").value.trim();
  const row=state.models.find(m=>m.key===id);
  if(!id||!row){showMessage("Selecciona primero un modelo.");return;}
  const isMuse=/muse-glimmer-30b/i.test(String(row.relative_path||row.name||id));
  const dflash=state.models.find(m=>/dflash.*muse-glimmer/i.test(String(m.relative_path||m.name||"")));
  const patchLoad={
    background_safe:true,process_priority:"below_normal",cpu_mask:"0x3c3",
    threads:6,threads_batch:6,flash_attention:true,offload_kv_cache_to_gpu:true,
    cache_type_k:"q8_0",cache_type_v:"q8_0",mmap:true,keep_model_in_memory:false,
    load_mode:"mmap",parallel:1,fit_target_mib:1650
  };
  const patchGen={};
  if(isMuse){
    Object.assign(patchLoad,{
      context_length:8192,eval_batch_size:1024,physical_batch_size:512,
      gpu_layers:"all",n_cpu_ffn:50,fit_gpu_memory:false,mmproj_offload:false,
      mmap:true,load_mode:"mmap",repack:true,llama_args_override:"[]"
    });
    if(dflash){
      Object.assign(patchLoad,{
        speculative_type:"draft-dflash",speculative_model:dflash.key,speculative_tokens:16,
        draft_gpu_layers:"all",draft_cache_type_k:"q8_0",draft_cache_type_v:"q8_0"
      });
    }
    Object.assign(patchGen,{
      temperature:1.0,top_p:0.95,top_k:64,min_p:0.0,repeat_penalty:1.0,
      reasoning:"medium",chat_template_kwargs:'{"reasoning_strength": "medium"}',
      system_prompt:"Reasoning strength: medium"
    });
  }else{
    const cur=formValues();
    Object.assign(patchLoad,{
      context_length:Math.min(Number(cur.load.context_length||8192),16384),
      gpu_layers:cur.load.gpu_layers||"auto",fit_gpu_memory:true
    });
  }
  const cur=formValues();
  setSavedSettings({model:id,load:{...cur.load,...patchLoad},generation:{...cur.generation,...patchGen}});
  $("model-action-status").textContent="Perfil Modo Fluido aplicado al formulario. Pulsa Guardar carga o Cargar / aplicar.";
  showMessage("Perfil Modo Fluido listo para guardar o cargar.");
}
$("save-model-load").addEventListener("click",()=>runModel("save"));
$("save-model-inference").addEventListener("click",()=>runModel("save"));
$("load-model").addEventListener("click",()=>runModel("load"));
$("unload-model").addEventListener("click",()=>runModel("unload"));
$("apply-fluid-preset").addEventListener("click",applyFluidPreset);
/* Cargar o descargar un modelo desde el clic secundario de la barra: misma aprobación y mensajes que el botón de Modelos. */
async function cargarModeloDesdeMenu(key){
  return exclusiveModelAction(async()=>{
    const nombre=state.models.find(m=>m.key===key)?.name||key;
    $("model-action-status").textContent="Cargando "+nombre+"…";
    try{
      const saved=await api("/v1/models/settings?model="+encodeURIComponent(key));
      const params=saved.load&&typeof saved.load==="object"?saved.load:{};
      await secureAction("/v1/models/load",{model:key,params},"model.load","cargar el modelo y reservar memoria");
      await refreshModels();window.matickEsfuerzo?.leer();
      const feedback=modelLoadFeedback(state,key);
      $("model-action-status").textContent=feedback;showMessage(feedback);
    }catch(err){$("model-action-status").textContent="No se cargó el modelo: "+err.message;showMessage("No se cargó el modelo: "+err.message);}
  });
}
async function descargarModeloDesdeMenu(key,instancia){
  return exclusiveModelAction(async()=>{
    try{
      await secureAction("/v1/models/unload",{instance_id:instancia,model:key},"model.unload","liberar el modelo de la memoria");
      await refreshModels();
      const feedback=modelUnloadFeedback(state,key,instancia);
      $("model-action-status").textContent=feedback;showMessage(feedback);
    }catch(err){$("model-action-status").textContent="No se descargó el modelo: "+err.message;showMessage("No se descargó el modelo: "+err.message);}
  });
}
// ---- Explorador moderno de Hugging Face ----
const exploradorHF = inicializarExploradorHF({
  api,
  secureAction,
  state,
  refreshModels,
  cambiarOrigenHub,
  selectModel,
  showMessage,
});
function refreshHfDownloads(){
  return exploradorHF.refrescarDescargas(false);
}
// opciones=null: se leen del propio texto (historial); una lista: ya vienen separadas del texto.
/* «Cómo trabajó Matick» (Programación): pasos en español, con el razonamiento ya traducido. Se guarda con la respuesta. */
const ICONO_PASO_CODEX={razonamiento:"💭",herramienta:"🔧",prueba:"🧪",reintento:"🔁",leccion:"📚",aviso:"ℹ️",plan:"🧭"};
function pintarProcesoCodex(proceso,abierto=false){
  const det=document.createElement("details");det.className="codex-proceso";det.open=Boolean(abierto);
  const resumen=document.createElement("summary");
  const herr=proceso.filter(p=>p.tipo==="herramienta"||p.tipo==="prueba"||p.tipo==="reintento").length;
  resumen.textContent=herr
    ?"💭 Pensó y trabajó · "+proceso.length+(proceso.length===1?" paso":" pasos")
    :"💭 Pensó · "+proceso.length+(proceso.length===1?" paso":" pasos");
  det.append(resumen);
  const lista=document.createElement("ol");lista.className="codex-pasos";
  for(const paso of proceso){
    const li=document.createElement("li");li.className="codex-paso codex-"+(paso.tipo||"aviso");
    const ico=document.createElement("span");ico.className="codex-ico";
    ico.textContent=paso.tipo==="prueba"?(paso.ok?"✅":"❌"):(ICONO_PASO_CODEX[paso.tipo]||"•");
    const txt=document.createElement("span");txt.className="codex-texto";txt.textContent=paso.texto||"";
    li.append(ico,txt);lista.append(li);
  }
  det.append(lista);
  return det;
}
function sincronizarRazonamientoTraza(traza,proceso){
  if(!traza||!Array.isArray(proceso)||!proceso.length)return;
  const razones=proceso.filter(item=>item.tipo==="razonamiento"&&item.texto);
  const nodos=[...traza.querySelectorAll(".wt-step.t-razonamiento")];
  razones.forEach((rz,idx)=>{
    const texto=String(rz.texto||"").trim();
    const resumen=(texto.split(/\r?\n/)[0]||"").trim();
    const corto="Pensó · "+(resumen.length>107?resumen.slice(0,104)+"…":resumen);
    const nodo=nodos[idx];
    if(nodo){
      const det=nodo.querySelector(".wt-detail"), nom=nodo.querySelector(".wt-name");
      if(det)det.textContent=texto;
      if(nom)nom.textContent=corto;
    }else{
      const lista=traza.querySelector(".wt-steps");
      if(lista){
        const li=document.createElement("li");li.className="wt-step t-razonamiento";
        const d=document.createElement("details");d.open=true;
        const s=document.createElement("summary");
        s.innerHTML='<span class="wt-ico">💭</span><span class="wt-name"></span><span class="wt-meta"></span>';
        s.querySelector(".wt-name").textContent=corto;
        const pre=document.createElement("pre");pre.className="wt-detail";pre.textContent=texto;
        d.append(s,pre);li.append(d);lista.prepend(li);
      }
    }
  });
}
function vistaAdjunto(file){
  const tipo=String(file?.tipo||file?.type||"").toLowerCase(),nombre=String(file?.name||"archivo"),src=file?.previewUrl||file?.dataUrl||"";
  const esPdf=tipo.includes("pdf")||/\.pdf$/i.test(nombre),esAudio=tipo==="audio"||tipo.startsWith("audio/")||/\.(wav|mp3|ogg|m4a|flac|opus|aac)$/i.test(nombre),esVideo=!esAudio&&(tipo.startsWith("video/")||/\.(mp4|webm|mov|m4v|avi)$/i.test(nombre)),esImagen=tipo.startsWith("image/")||/\.(png|jpe?g|gif|webp|bmp|avif)$/i.test(nombre);
  const card=document.createElement("div");card.className="attachment-preview"+(esAudio?" attachment-audio":"");
  if(src&&esImagen){const img=document.createElement("img");img.src=src;img.alt=nombre;img.loading="lazy";card.append(img);}
  else if(src&&esAudio){const audio=document.createElement("audio");audio.src=src;audio.controls=true;audio.preload="metadata";audio.className="attachment-audio-player";card.append(audio);}
  else if(src&&esVideo){const video=document.createElement("video");video.src=src;video.controls=true;video.preload="metadata";video.playsInline=true;card.append(video);}
  else if(src&&esPdf){const frame=document.createElement("iframe");frame.src=src+"#page=1&toolbar=0&navpanes=0";frame.title="Vista previa de "+nombre;card.append(frame);}
  else{const marca=document.createElement("span");marca.className="attachment-file-icon";marca.textContent=esAudio?"🎙️":esPdf?"PDF":esVideo?"▶":"📄";card.append(marca);}
  const label=document.createElement("span");label.className="attachment-preview-name";label.textContent=nombre;card.append(label);return card;
}
function chatBubble(role,text,sources=[],opciones=null,proceso=null,abierto=false,meta=null,adjuntos=[]){
  const container=$("conversation");
  const welcome=container.querySelector(".welcome");if(welcome)welcome.remove();
  container.querySelectorAll(":scope > .live-streaming").forEach(n=>n.remove());
  // Solo el último mensaje conserva botones: al llegar otro, los anteriores ya no aplican.
  container.querySelectorAll(".chat-options").forEach(n=>n.remove());
  if(role==="assistant"&&opciones===null){const r=opcionesDeRespuesta(text);text=r.texto;opciones=r.options;}
  const p=document.createElement("div");p.className="message "+role;
  const title=document.createElement("span");title.className="byline";title.textContent=role==="user"?"TÚ":"MATICK";
  const body=document.createElement(role==="assistant"?"div":"span");
  if(role==="assistant"){body.className="md chat-answer-body";body.innerHTML=markdownAHtml(text);mejorarTarjetas3D(body);}else body.textContent=text;   // Markdown seguro en las respuestas
  p.append(title);
  if(role==="assistant"){
    const trazas=[...container.querySelectorAll(":scope > .work-trace")];
    const trazaViva=trazas.pop()||null;
    for(const vieja of trazas)vieja.remove();
    if(trazaViva){
      sincronizarRazonamientoTraza(trazaViva,proceso);
      const tienePasos=Boolean(trazaViva.querySelector(".wt-step, .wt-plan"));
      if(tienePasos){
        trazaViva.open=false;
        p.append(trazaViva);
      }else{
        trazaViva.remove();
        if(Array.isArray(proceso)&&proceso.length)p.append(pintarProcesoCodex(proceso,Boolean(abierto)));
      }
    }else if(Array.isArray(proceso)&&proceso.length){
      p.append(pintarProcesoCodex(proceso,Boolean(abierto)));
    }
  }
  p.append(body);
  if(role==="user"&&Array.isArray(adjuntos)&&adjuntos.length){const previews=document.createElement("div");previews.className="message-attachments";for(const file of adjuntos)previews.append(vistaAdjunto(file));p.append(previews);}
  if(role==="assistant"&&opciones&&opciones.length)chatOptionButtons(p,opciones);
  if(role==="assistant"&&meta&&Number.isFinite(meta.completado_en)){
    const footer=document.createElement("div");footer.className="message-meta";
    const hora=document.createElement("time");hora.dateTime=new Date(meta.completado_en).toISOString();
    hora.textContent=new Intl.DateTimeFormat("es-MX",{hour:"numeric",minute:"2-digit"}).format(new Date(meta.completado_en));footer.append(hora);
    const entrada=meta.input_tokens,salida=meta.total_output_tokens;
    if(Number.isSafeInteger(entrada)||Number.isSafeInteger(salida)){
      const tokens=document.createElement("span");tokens.className="message-meta-tokens";
      const partes=[];if(Number.isSafeInteger(entrada))partes.push(entrada.toLocaleString("es-MX")+" entrada");
      if(Number.isSafeInteger(salida))partes.push(salida.toLocaleString("es-MX")+" salida");
      tokens.textContent=partes.join(" · ")+" tokens"+(Number.isFinite(meta.tokens_por_segundo)&&meta.tokens_por_segundo>0?" · "+meta.tokens_por_segundo.toLocaleString("es-MX",{maximumFractionDigits:1})+" tok/s":"");
      tokens.title="Tokens reportados por el motor para la última generación"+(Number.isFinite(meta.tokens_por_segundo)?" · velocidad de salida en tokens por segundo":"");footer.append(tokens);
    }
    p.append(footer);
  }
  container.append(p);
  if(role==="assistant"&&sources.length){  // 2026-11-24: solo «Fuentes locales» y un botón Detalles que despliega las rutas
    const refs=document.createElement("details");refs.className="rag-citations";
    const sum=document.createElement("summary");const et=document.createElement("span");et.className="rag-cit-etq";et.textContent="📚 Fuentes locales ("+Math.min(5,sources.length)+")";
    const det=document.createElement("span");det.className="rag-cit-det";det.textContent="Detalles";sum.append(et,det);refs.append(sum);
    const ul=document.createElement("ul");
    for(const item of sources.slice(0,5)){const li=document.createElement("li");const n=document.createElement("strong");n.textContent=(item.title||String(item.source||"").split(/[\/]/).pop()||"Fuente");
      const r=document.createElement("small");r.textContent=(item.collection_name?item.collection_name+" · ":"")+(item.source||"");li.append(n,r);ul.append(li);}
    refs.append(ul);refs.addEventListener("toggle",()=>{det.textContent=refs.open?"Ocultar":"Detalles";});container.append(refs);}
  pegarAbajo(container);
  bajarSiSigue(container,role==="user");
}
function renderRagCollections(data){
  const box=$("rag-collections");box.replaceChildren();
  for(const item of data.collections||[]){const card=document.createElement("div");card.className="rag-collection";const title=document.createElement("strong");title.textContent=item.name;const count=document.createElement("small");count.textContent=`${item.documents||0} documentos · ${item.chunks||0} fragmentos`;card.append(title,count);box.append(card);}
  $("rag-status").textContent=`${data.document_count||0} documentos · ${data.chunk_count||0} fragmentos · ${data.semantic_search||"búsqueda léxica"}`;
  const mode=$("rag-search-mode");if(mode)mode.textContent=`Búsqueda automática: ${data.semantic_search||"léxica"}. Modelo: ${data.embedding_model||"no disponible"}. Vectores nuevos en esta sesión: ${data.semantic_vectors_created||0}. Las memorias de juegos se leen solo desde Datasets\\juegos-jugados dentro de Matick.`;
  if(typeof data.system_prompt==="string"&&!$("rag-system-prompt").matches(":focus"))$("rag-system-prompt").value=data.system_prompt;
}
async function refreshRags(force=false){
  if(!state.token)return;
  const data=force?await api("/v1/rags/refresh",{}):await api("/v1/rags");renderRagCollections(data);
}
$("refresh-rags")?.addEventListener("click",async()=>{try{await refreshRags(true);showMessage("Índice RAG actualizado dentro de Matick.");}catch(err){showMessage(err.message);}});
$("rag-search-form")?.addEventListener("submit",async event=>{event.preventDefault();try{const query=$("rag-query").value.trim();const collection=$("rag-collection").value;const result=await api("/v1/rags/search",{query,...(collection?{collection}:{})});const box=$("rag-results");box.replaceChildren();if(!result.results?.length){empty(box,"No encontré fragmentos que coincidan con esa búsqueda.");return;}for(const item of result.results){const card=document.createElement("article");card.className="rag-result";const title=document.createElement("strong");title.textContent=item.title;const source=document.createElement("small");source.textContent=`${item.collection_name} · ${item.source}`;const text=document.createElement("p");text.textContent=item.snippet;card.append(title,source,text);box.append(card);}}catch(err){showMessage(err.message);}});
$("save-rag-prompt")?.addEventListener("click",async()=>{try{const saved=await secureAction("/v1/rags/system-prompt",{system_prompt:$("rag-system-prompt").value},"rag.prompt.update","guardar el mensaje de sistema de Matick");showMessage(`Mensaje de sistema guardado (${saved.characters} caracteres).`);}catch(err){showMessage(err.message);}});
// La portada envía al mismo chat real, sin crear una ruta de inferencia paralela.
const MAX_WORK_IMAGE_BYTES=10*1024*1024;
const MAX_WORK_IMAGES=4;
const livePetStatuses=new Set(["Pensando…","Preparando herramientas…","Observando","Analizando imagen…","Leyendo archivo…","Buscando…","Abriendo programa…","Ejecutando acción…","Jugando","Respuesta lista","Sin conexión","Sin respuesta"]);
let petProgressTimer=0;
let petProgressSequence=0;
let lastPetProgress="";
function updateWorkToggle(id,active){
  const button=$(id);button.setAttribute("aria-pressed",String(active));
}
function renderWorkAttachments(){
  const render=(box)=>{
    if(!box)return;box.replaceChildren();box.classList.toggle("hidden",state.workAttachments.length===0);
    for(const [index,file] of state.workAttachments.entries()){
      const card=document.createElement("div");card.className="attachment-composer-card";
      card.append(vistaAdjunto(file));
      if(file.subiendo){const pending=document.createElement("span");pending.className="attachment-uploading";pending.textContent="Subiendo…";card.append(pending);}
      const remove=document.createElement("button");remove.type="button";remove.className="attachment-remove";remove.textContent="×";remove.setAttribute("aria-label","Quitar "+(file.name||"archivo"));
      remove.addEventListener("click",()=>{if(file.previewUrl?.startsWith("blob:"))URL.revokeObjectURL(file.previewUrl);state.workAttachments.splice(index,1);renderWorkAttachments();});
      card.append(remove);box.append(card);
    }
  };
  let extra=$("chat-attachments");
  if(!extra&&$("prompt")){extra=document.createElement("div");extra.id="chat-attachments";extra.className="home-attachments chat-attachments";$("prompt").before(extra);}
  render(extra);render($("home-attachments"));
}
function imageToDataUrl(file){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();reader.onload=()=>typeof reader.result==="string"?resolve(reader.result):reject(new Error("No se pudo leer la imagen"));
    reader.onerror=()=>reject(new Error("No se pudo leer "+file.name));reader.readAsDataURL(file);
  });
}
/* Adjuntos: cualquier tipo de archivo, hasta 60 MB cada uno; Matick los guarda y los interpreta. */
const MAX_ADJUNTO_BYTES=60*1024*1024, MAX_ADJUNTOS=10;
async function subirAdjunto(file){
  let response;
  try{response=await fetch("/v1/adjuntos",{method:"POST",headers:{Authorization:"Bearer "+state.token,"Content-Type":"application/octet-stream","X-Nombre":encodeURIComponent(file.name||"archivo")},body:file});}
  catch(error){
    const detail=error instanceof Error&&error.message?": "+error.message:"";
    throw new Error("No se pudo conectar con Matick al subir "+(file.name||"el adjunto")+detail+". Verifica que el servidor local siga abierto.");
  }
  let result={};try{result=await response.json();}catch{}
  if(!response.ok)throw new Error(result.error||"Error HTTP "+response.status);
  return result;
}
async function addWorkImages(files){
  const lista=[...files].filter(file=>file&&file.size>0);
  if(!lista.length)return;
  if(!state.token){showMessage("Conecta Matick para adjuntar archivos.");return;}
  const grandes=lista.filter(file=>file.size>MAX_ADJUNTO_BYTES);
  if(grandes.length)showMessage("Cada archivo puede pesar hasta 60 MB: "+grandes.map(f=>f.name).join(", ")+" no se adjuntó.");
  const espacio=MAX_ADJUNTOS-state.workAttachments.length;
  const aceptados=lista.filter(file=>file.size<=MAX_ADJUNTO_BYTES).slice(0,Math.max(0,espacio));
  if(lista.filter(file=>file.size<=MAX_ADJUNTO_BYTES).length>aceptados.length)showMessage("Adjunta hasta "+MAX_ADJUNTOS+" archivos por mensaje.");
  await Promise.all(aceptados.map(async file=>{
    const item={name:file.name||"archivo",size:file.size,type:file.type,subiendo:true,previewUrl:URL.createObjectURL(file)};
    if(/^image\//.test(file.type)&&file.size<8*1024*1024){try{item.dataUrl=await imageToDataUrl(file);}catch{}}
    state.workAttachments.push(item);renderWorkAttachments();
    try{const r=await subirAdjunto(file);item.id=r.id;item.tipo=r.tipo;item.name=r.nombre||item.name;}
    catch(err){if(item.previewUrl?.startsWith("blob:"))URL.revokeObjectURL(item.previewUrl);state.workAttachments.splice(state.workAttachments.indexOf(item),1);showMessage("No se pudo adjuntar "+file.name+": "+err.message);}
    finally{item.subiendo=false;renderWorkAttachments();}
  }));
}
function beginPetProgress(){
  window.clearInterval(petProgressTimer);lastPetProgress="";
  const sequence=++petProgressSequence;
  const requestStartedAt=Math.floor(Date.now()/1000);
  const publish=status=>{
    if(sequence!==petProgressSequence||!livePetStatuses.has(status)||status===lastPetProgress)return;
    lastPetProgress=status;
    window.dispatchEvent(new CustomEvent("matick:assistant-progress",{detail:{status}}));
  };
  publish("Pensando…");
  let polling=false;
  petProgressTimer=window.setInterval(async()=>{
    if(polling||!state.token)return;
    polling=true;
    try{const settings=await api("/v1/mascota/escritorio");if(sequence===petProgressSequence&&Number(settings.summary_at)>=requestStartedAt)publish(settings.summary||"");}
    catch{}
    finally{polling=false;}
  },350);
  return sequence;
}
function endPetProgress(sequence){if(sequence!==petProgressSequence)return;window.clearInterval(petProgressTimer);petProgressTimer=0;}
/* Pensar y Visión: siempre activos (el servidor también los fuerza en Trabajo) */
$("work-think").addEventListener("click",()=>{state.workThink=true;updateWorkToggle("work-think",true);});
$("work-vision").addEventListener("click",()=>{state.workVision=true;updateWorkToggle("work-vision",true);});
updateWorkToggle("work-think",true);updateWorkToggle("work-vision",true);
$("home-attach-image").addEventListener("click",()=>$("home-image-input").click());
$("home-image-input").addEventListener("change",async event=>{const input=event.currentTarget;await addWorkImages(input.files||[]);input.value="";});
$("home-prompt").addEventListener("paste",event=>{
  const files=[...(event.clipboardData?.items||[])].filter(item=>item.kind==="file").map(item=>item.getAsFile()).filter(Boolean);
  if(files.length){event.preventDefault();addWorkImages(files);}
});
$("home-form").addEventListener("dragover",event=>{if([...event.dataTransfer?.items||[]].some(item=>item.kind==="file")){event.preventDefault();$("home-form").classList.add("is-dragging");}});
$("home-form").addEventListener("dragleave",event=>{if(!event.currentTarget.contains(event.relatedTarget))event.currentTarget.classList.remove("is-dragging");});
$("home-form").addEventListener("drop",event=>{event.currentTarget.classList.remove("is-dragging");const files=[...event.dataTransfer?.files||[]];if(files.length){event.preventDefault();addWorkImages(files);}});
$("home-form").addEventListener("submit", e=>{
  e.preventDefault();
  const promptRaw=$("home-prompt").value.trim();
  const prompt=promptRaw||(state.workAttachments.some(a=>a.tipo==="audio"||/^audio\//i.test(a.type||""))?"Escucha y responde a este audio.":state.workAttachments.length?"Analiza los archivos adjuntos.":"");
  if(!prompt)return;
  if(state.workAttachments.some(a=>a.subiendo)){showMessage("Espera a que termine de subir el archivo de audio antes de enviarlo.");return;}
  if(esPedidoMusicalDirecto(prompt,state.workAttachments)&&!state.token){showMessage("Conecta Matick para usar Música Studio IA.");$("connect-button").click();return;}
  if(chatEnCurso){
    if(state.workAttachments.length){showMessage("Espera a que termine para enviar mensajes con adjuntos.");return;}
    if(mensajesEnCola.length>=10){showMessage("La cola admite hasta 10 mensajes.");return;}
    mensajesEnCola.push({texto:prompt,epoca:state.chatEpoch,trabajo:true,razonamiento:state.reasoningMode,modelo:state.selected});
    $("home-prompt").value="";pintarColaChat();showMessage("Mensaje de Trabajo en cola para esta conversación.");return;
  }
  if(/^\/gemini\s*$/i.test(prompt)){$("home-prompt").value="";view("gemini");return;}
  const nubeDirectoHome=/^\s*@(fable|claude|astra|gpt|gemini(?:-(?:hydrogen|argon|carbon|pro))?)\b/i.test(prompt);
  const geminiDirectoHome=Boolean(state.token&&state.geminiMode);
  const conAgente=Boolean(state.token&&window.matickAgentes?.activo());
  const readiness=selectedModelReadiness();
  const objetivoDirectoHome=Boolean(state.token&&(state.objetivoMode||/^\s*\/objetivo\b/i.test(prompt)));
  const musicaDirectaHome=esPedidoMusicalDirecto(prompt,state.workAttachments);
  const crearJuegoDirectoHome=esPedidoCrearJuegoDirecto(prompt);
  // Con la NPU encendida a mano, ✦ Gemini, @gemini/@fable/@astra, Música IA, Creador de Juegos o Modo Objetivo no hace falta bloquear si el GGUF aún no carga.
  if(!readiness.ok&&!conAgente&&!(state.token&&window.matickNpu?.manual())&&!(state.token&&nubeDirectoHome)&&!objetivoDirectoHome&&!geminiDirectoHome&&!musicaDirectaHome&&!crearJuegoDirectoHome) {
    showMessage(readiness.reason);
    if(!state.token) $("connect-button").click();
    else view("models");
    return;
  }
  if(state.workVision||state.workAttachments.length){
    const model=state.models.find(item=>item.key===state.selected);
    if(!model?.vision&&state.workAttachments.some(a=>a.tipo==="imagen"||a.tipo==="video")&&!conAgente&&!geminiDirectoHome&&!musicaDirectaHome){showMessage("El modelo seleccionado no tiene visión compatible. Elige un modelo visual en Modelos IA.");view("models");return;}
  }
  $("prompt").value=prompt;
  $("home-prompt").value="";
  view("chat",true);
  $("chat-form").requestSubmit();
});
$("home-prompt").addEventListener("keydown",e=>{
  if(e.key==="Enter" && !e.shiftKey && !e.isComposing){ // Enter envía; Shift+Enter hace salto de línea
    e.preventDefault();
    $("home-form").requestSubmit();
  }
});
$("home-new-task").addEventListener("click",createTask);
window.addEventListener("matick:reversa-lanzar",e=>{
  const prompt=String(e.detail?.prompt||"").trim();
  if(!prompt)return;
  view("chat",true);
  $("prompt").value=prompt;
  if(!chatEnCurso&&state.token){
    $("chat-form").requestSubmit();
  }else{
    showMessage("Especificación cargada en Trabajo. Conecta o pulsa Enviar para iniciar la reconstrucción.");
  }
});

$("chat-web-toggle")?.addEventListener("click",()=>{
  if(state.workMode||state.reasoningMode)return;
  state.chatWebSearch=!state.chatWebSearch;
  updateComposerModes();
});
$("reasoning-toggle").addEventListener("click",()=>{
  if(state.workMode)return;
  state.reasoningMode=!state.reasoningMode;
  updateComposerModes();
});
$("approval-mode").addEventListener("change",async event=>{
  const select=event.currentTarget;
  const next=select.value;
  if(!state.token){select.value=state.securitySettings?.approval_mode||"automatic";showMessage("Conecta Matick para guardar el modo de aprobación.");return;}
  const previous={...state.securitySettings};
  select.disabled=true;
  try{
    state.securitySettings=await api("/v1/security/settings",{
      approval_mode:next,sandbox_level:previous.sandbox_level||"low"
    });
    updateComposerModes();
    showMessage("Modo de aprobación aplicado: "+(approvalModeLabels[next]||next)+".");
  }catch(error){
    state.securitySettings=previous;updateComposerModes();showMessage("No se cambió el modo: "+error.message);
  }finally{select.disabled=false;}
});

let chatEnCurso=false, solicitudChatActiva="", chatPausaSolicitada=false;
const mensajesEnCola=[];
const iconoEnviar=$("send-chat").innerHTML, iconoEnviarInicio=$("home-send").innerHTML;
function pintarBotonesChat(){
  for(const [id,icono] of [["send-chat",iconoEnviar],["home-send",iconoEnviarInicio]]){
    const b=$(id);if(chatEnCurso){b.innerHTML='<svg class="send-stop" viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>';b.setAttribute("aria-label",chatPausaSolicitada?"Deteniendo Matick":"Detener Matick");b.title=chatPausaSolicitada?"Deteniendo en el siguiente límite seguro…":"Detener la tarea actual";}
    else{b.innerHTML=icono;b.setAttribute("aria-label",id==="send-chat"?"Enviar":"Enviar a Matick");b.title=id==="send-chat"?"Enviar (Enter)":"Enviar a Matick (Enter)";}
  }
}
async function detenerChatDesdeBoton(){
  if(!chatEnCurso||chatPausaSolicitada||!solicitudChatActiva)return;
  try{
    const r=await api("/v1/chat/stop",{solicitud_id:solicitudChatActiva});
    if(r.detenida){chatPausaSolicitada=true;pintarBotonesChat();$("chat-stats").textContent="Pausa solicitada; Matick cerrará el paso actual y conservará el contexto.";showMessage("Pausa solicitada. Matick se detendrá en el siguiente límite seguro.");}
    else showMessage("La respuesta ya había terminado.");
  }catch(error){showMessage("No se pudo detener Matick: "+error.message);}
}
for(const id of ["send-chat","home-send"])$(id).addEventListener("click",event=>{if(chatEnCurso){event.preventDefault();event.stopImmediatePropagation();detenerChatDesdeBoton();}},true);

function pintarColaChat(){
  let panel=$("chat-cola");
  if(!panel){
    panel=document.createElement("div");panel.id="chat-cola";panel.setAttribute("role","status");
    $("chat-form").before(panel);
  }
  panel.replaceChildren();
  if(!mensajesEnCola.length){panel.hidden=true;return;}
  panel.hidden=false;
  const encabezado=document.createElement("strong");encabezado.textContent="En cola: "+mensajesEnCola.length;panel.append(encabezado);
  mensajesEnCola.forEach((item,index)=>{
    const fila=document.createElement("div"), texto=document.createElement("span"), quitar=document.createElement("button");
    texto.textContent=(item.trabajo?"Trabajo: ":"Chat: ")+item.texto.slice(0,110);
    quitar.type="button";quitar.textContent="Quitar";quitar.addEventListener("click",()=>{mensajesEnCola.splice(index,1);pintarColaChat();});
    fila.append(texto,quitar);panel.append(fila);
  });
}
function continuarColaChat(){
  if(chatEnCurso||!mensajesEnCola.length||$("prompt").value.trim())return;
  const siguiente=mensajesEnCola[0];
  if(siguiente.epoca!==state.chatEpoch){showMessage("Hay mensajes en cola de otra conversación; revísalos antes de continuar.");return;}
  if(siguiente.modelo!==state.selected){showMessage("El modelo cambió; revisa la cola antes de enviarla.");return;}
  if(state.workAttachments.length){showMessage("Envía o quita los adjuntos actuales antes de continuar la cola.");return;}
  mensajesEnCola.shift();pintarColaChat();
  state.workMode=siguiente.trabajo;state.reasoningMode=siguiente.razonamiento;updateComposerModes();
  $("prompt").value=siguiente.texto;$("chat-form").requestSubmit();
}
$("prompt").addEventListener("input",()=>{if(!$("prompt").value.trim())continuarColaChat();});
$("chat-form").addEventListener("submit",async e=>{
  e.preventDefault();
  const promptRaw=$("prompt").value.trim();
  const prompt=promptRaw||(state.workAttachments.some(a=>a.tipo==="audio"||/^audio\//i.test(a.type||""))?"Escucha y responde a este audio.":state.workAttachments.length?"Analiza los archivos adjuntos.":"");
  if(!prompt)return;
  const musicaDirecta=esPedidoMusicalDirecto(prompt,state.workAttachments);
  const crearJuegoDirecto=esPedidoCrearJuegoDirecto(prompt);
  if((musicaDirecta||crearJuegoDirecto)&&!state.token){showMessage(crearJuegoDirecto?"Conecta Matick para usar el Creador de Videojuegos 3D.":"Conecta Matick para usar Música Studio IA.");$("connect-button").click();return;}
  if(chatEnCurso){
    if(state.workAttachments.length){showMessage("Espera a que termine para enviar mensajes con adjuntos.");return;}
    if(mensajesEnCola.length>=10){showMessage("La cola admite hasta 10 mensajes.");return;}
    mensajesEnCola.push({texto:prompt,epoca:state.chatEpoch,trabajo:state.workMode,razonamiento:state.reasoningMode,modelo:state.selected});
    $("prompt").value="";pintarColaChat();showMessage("Mensaje en cola para esta conversación.");return;
  }
  const comando=prompt.match(/^\/(compact|compactar)(?:\s+([\s\S]*))?$/i);
  if(comando){$("prompt").value="";compactarChat((comando[2]||"").trim(),false);return;}   // /compact [indicaciones]
  const autocomando=prompt.match(/^\/autocompact(?:\s+(on|off|activar|desactivar|estado|status|toggle))?\s*$/i);
  if(autocomando){
    const accion=(autocomando[1]||"on").toLowerCase();
    const actual=autocompactActivo();
    const activar=["on","activar"].includes(accion)?true:["off","desactivar"].includes(accion)?false:
      accion==="toggle"?!actual:actual;
    guardarAutocompact(activar);
    $("prompt").value="";
    showMessage(accion==="estado"||accion==="status"
      ?"Autocompact está "+(activar?"activado":"desactivado")+"; umbral: "+AUTOCOMPACT_UMBRAL.toLocaleString("es-MX")+" tokens."
      :"Autocompact "+(activar?"activado":"desactivado")+". "+(activar?"Compactará el historial local al superar "+AUTOCOMPACT_UMBRAL.toLocaleString("es-MX")+" tokens. Usa /autocompact off para pausarlo.":""));
    return;
  }
  if(/^\/gemini\s*$/i.test(prompt)){$("prompt").value="";view("gemini");return;}
  let agenteEnvio=null, hermesPerfilSinGguf=false;
  const nubeDirecto=Boolean(state.token&&/^\s*@(fable|claude|astra|gpt|gemini(?:-(?:hydrogen|argon|carbon|pro))?)\b/i.test(prompt));
  const geminiDirecto=Boolean(state.token&&state.geminiMode&&!nubeDirecto);
  const charlaBreve=/^(?:hola+(?:\s+(?:matick|clare|morlet|como\s+estas|que\s+tal))?|buenos\s+dias|buen\s+dia|buenas\s+tardes|buenas\s+noches|hey+|que\s+onda|que\s+tal|como\s+estas|gracias|muchas\s+gracias|ok+|okay|claro|listo|perfecto|entendido|adios|hasta\s+luego)[\s.!¡¿?]*$/i.test(prompt.trim());
  const modeloYaListo=selectedModelReadiness().ok;
  // NPU encendida con su botón: este mensaje va a Qwen (NPU) tal cual, sin cargar ni exigir otro modelo.
  const npuManual=Boolean(state.token&&!geminiDirecto&&window.matickNpu?.manual());
  if(!musicaDirecta&&!crearJuegoDirecto&&!npuManual&&!nubeDirecto&&!geminiDirecto&&!(charlaBreve&&modeloYaListo)&&state.workMode&&state.token&&window.matickAgentes?.activo()){
    if($("send-chat").disabled) return;
    $("send-chat").disabled=true;
    try{
      const ctxAg=state.chat.slice(-3).map(m=>String(m.role||"")+": "+String(m.content||"").slice(0,450)).join("\n");
      const ruta=await window.matickAgentes.preparar(prompt,state.workAttachments.some(a=>a.tipo==="imagen"||a.tipo==="video"),{contexto:ctxAg,egm:state.egm?"elefante":null});
      agenteEnvio=ruta.agente?.id||null;
      hermesPerfilSinGguf=Boolean(agenteEnvio==="hermes"&&ruta.razon_modelo==="perfil propio de Hermes");
      if(ruta.modelo&&ruta.modelo!==state.selected){selectModel(ruta.modelo,false,true);}
      if(ruta.cargar||ruta.cambiado){
        await refreshModels();
        if(ruta.modelo&&state.selected!==ruta.modelo)selectModel(ruta.modelo,false,true);
      }
    }catch(err){showMessage("El agente no pudo preparar el modelo: "+err.message);$("send-chat").disabled=false;return;}
    $("send-chat").disabled=false;
  }
  // Esfuerzo: si el enrutador no lo preparó ya (Trabajo con agente), se carga aquí el modelo del esfuerzo elegido.
  if(!musicaDirecta&&!crearJuegoDirecto&&!npuManual&&!nubeDirecto&&!geminiDirecto&&!(charlaBreve&&modeloYaListo)&&!agenteEnvio&&state.token&&window.matickEsfuerzo?.activo()){
    if($("send-chat").disabled) return;
    $("send-chat").disabled=true;
    try{
      const r=await window.matickEsfuerzo.preparar();
      if(r?.modelo&&(r.cargado||state.selected!==r.modelo)){await refreshModels();if(state.selected!==r.modelo)selectModel(r.modelo,false,true);}
    }catch(err){showMessage("No se pudo cargar el modelo del esfuerzo: "+err.message);$("send-chat").disabled=false;return;}
    $("send-chat").disabled=false;
  }
  const objetivoTrivial=charlaBreve||/^(?:s+[ií]+|n+o+|dale|va(?:le)?|sale|hazlo|adelante|empieza|sim[oó]n|arre|nop|sip|aj[aá]|porfa|gracias)[\s.!¡¿?]*$/i.test(prompt.trim());
  const hayPedidoPrevioUsuario=state.chat.some(m=>m&&m.role==="user"&&String(m.content||"").trim().length>=10&&!/^(?:hola+|buenos\s+d[ií]as|buenas\s+tardes|buenas\s+noches|hey+|qu[eé]\s+(?:tal|onda)|c[oó]mo\s+est[aá]s)[\s.!¡¿?]*$/i.test(String(m.content||"").trim()));
  const objetivoPorToggle=Boolean(state.objetivoMode&&!/^\s*\/objetivo\s+(?:detener|parar|cancelar|estado|status|nota|agrega)/i.test(prompt)&&(!objetivoTrivial||hayPedidoPrevioUsuario));
  const objetivoEnvio=Boolean(state.token&&(objetivoPorToggle||/^\s*\/objetivo\b/i.test(prompt)));
  const readiness=selectedModelReadiness();
  if(!readiness.ok&&!npuManual&&!hermesPerfilSinGguf&&!nubeDirecto&&!objetivoEnvio&&!geminiDirecto&&!musicaDirecta&&!crearJuegoDirecto) {showMessage(readiness.reason);return;}
  if($("send-chat").disabled) return;
  const charsHist=state.chat.reduce((acc,m)=>acc+String(m?.content||"").length,0);
  if(!musicaDirecta&&!crearJuegoDirecto&&autocompactActivo()&&!geminiDirecto&&state.token&&state.chat.length>=2&&charsHist>AUTOCOMPACT_UMBRAL*2.2){
    $("send-chat").disabled=true;
    try{
      const medicion=await api("/v1/compact",{accion:"medir",model:state.selected,
        messages:state.chat.filter(m=>m.role==="user"||m.role==="assistant").map(m=>({role:m.role,content:m.content}))});
      if(Number(medicion.tokens)>AUTOCOMPACT_UMBRAL){
        const ok=await compactarChat("",true);
        if(!ok){
          $("prompt").value=prompt;
          showMessage("No envié el mensaje: no pude compactar el historial. Revisa el error y vuelve a intentar.");
          return;
        }
      }
    }catch(error){
      $("prompt").value=prompt;
      showMessage("No pude medir o compactar el historial automáticamente: "+error.message);
      return;
    }finally{resetChatControls();}
  }
  // Validar el tamaño real de UTF-8/JSON antes de borrar el borrador o mutar el historial.
  const useTools=objetivoPorToggle||(!npuManual&&(state.workMode||state.reasoningMode));
  const workRequest=objetivoPorToggle||(!npuManual&&state.workMode);
  const visionRequest=workRequest&&state.workVision;
  const textoColaboracion=String(prompt||"").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g,"");
  const accionColaborativa=/\b(?:habl|plati|convers|dialog|discut|comuniqu|colabor|trabaj|razon|coordin)\w*\b/.test(textoColaboracion);
  const intencionColaborativa=/\b(?:entre\s+si|entre\s+ellos|juntos|en\s+conjunto|largamente|largo|de\s+la\s+mano|para\s+(?:resolver|encontrar|buscar)|como\s+(?:dos\s+)?(?:agentes?|personas?))\b/.test(textoColaboracion);
  const mencionaDosAgentes=/\b(?:dos|ambos|los dos)\s+agentes?\b|\b(?:matick(?:\s+studio(?:\s+lm)?)?\s+y\s+morlet|morlet\s+y\s+matick)\b/.test(textoColaboracion);
  const niegaColaboracion=/\b(?:no|nunca|sin)\b[^.!?]{0,60}\b(?:habl|plati|convers|dialog|discut|comuniqu|colabor|trabaj|razon|coordin)\w*/.test(textoColaboracion);
  const pideColaboracionMatick=accionColaborativa&&(intencionColaborativa||mencionaDosAgentes)&&!niegaColaboracion;
  if(state.workAttachments.some(a=>a.subiendo)){showMessage("Espera a que terminen de subir los archivos adjuntos.");return;}
  const attachedImages=state.workAttachments.filter(a=>a.id);
  const stateful=!useTools&&!geminiDirecto&&$("stateful-chat").checked;
  const ultimoAsistente=[...state.chat].reverse().find(m=>m.role==="assistant");
  const ultimaTarea=[...state.chat].reverse().find(m=>m.role==="user");
  const reanudarInterrupcion=/\b(reanuda|reanudar|contin[uú]a|sigue|retoma|rean[úu]dalo)\b/i.test(prompt)&&ultimoAsistente?.meta?.interrumpida===true;
  const promptModelo=reanudarInterrupcion
    ? "CONTINUACIÓN DE TAREA PAUSADA POR EL USUARIO. Conserva el contexto completo anterior, reconoce que Morlet la detuvo y ahora pidió continuar. Retoma desde el avance descrito por tu respuesta anterior, evita repetir los pasos ya completados y sigue la petición original.\nPetición original: "+String(ultimaTarea?.content||"").slice(0,12000)+"\nTu último avance antes de la pausa: "+String(ultimoAsistente?.content||"").slice(0,12000)+"\nInstrucción actual: "+prompt
    : prompt;
  let request;
  try {
    request=buildChatPayload([...state.chat,{role:"user",content:promptModelo}],{
      model:geminiDirecto?(state.geminiModel||"gemini-4-hydrogen"):state.selected, stateful,
      previousResponseId:geminiDirecto?null:state.previousResponseId,
      conversationModel:state.conversationModel,
      workMode:useTools
    });
    // Chat normal se queda en Chat rápido (sin auto-escalar a Trabajo); si el usuario activó «Buscar web», lo envía.
    if(!useTools&&!npuManual&&state.chatWebSearch)request.web_search=true;
    const conversacion=window.matickConvActual?.();   // proyecto activo + memoria de todos los chats
    if(conversacion){request.conversacion_id=conversacion.id;if(conversacion.proyecto_id!=null)request.proyecto_id=conversacion.proyecto_id;}
    request.solicitud_id=crypto.randomUUID().replaceAll("-","").toLowerCase();
    if(npuManual&&!objetivoPorToggle)request.npu=true;
    if(workRequest&&pideColaboracionMatick&&!geminiDirecto&&!nubeDirecto)request.matick_colaboracion=true;
    if(geminiDirecto){
      request.gemini=true;
      request.gemini_model=state.geminiModel||"gemini-4-hydrogen";
      request.gemini_thinking=state.geminiThinking||"low";
      request.gemini_search=Boolean(state.geminiSearch);
    }
    if(state.egm)request.egm="elefante";
    if(objetivoPorToggle){
      request.objetivo=true;
      request.objetivo_continuo=true;
      request.objetivo_perfil="completo";
    }
    if(workRequest&&state.workThink)request.think_mode=true;
    if(workRequest&&agenteEnvio)request.agente_id=agenteEnvio;
    if(workRequest&&window.matickAgentes?.adaptable)request.adaptable=window.matickAgentes.adaptable();
    if(workRequest&&state.workVision&&(geminiDirecto||state.models.find(item=>item.key===state.selected)?.vision))request.vision_mode=true;
    if(attachedImages.length)request.adjuntos=attachedImages.map(file=>file.id);
  }catch(err){
    showMessage("No se pudo enviar: "+err.message);
    $("prompt").focus(); // Conservar el texto para corregirlo y reintentar.
    return;
  }
  if(state.objetivoMode){
    state.objetivoMode=false;
    try{localStorage.setItem("matick-objetivo-modo","0");}catch{}
    window.matickPintarObjetivoToggles?.();
    updateComposerModes();
  }
  $("prompt").value="";state.chat.push({role:"user",content:prompt});chatBubble("user",prompt+(attachedImages.length?"\n\n📎 "+attachedImages.map(f=>f.name).join(" · "):""),[],null,null,false,null,attachedImages);
  window.dispatchEvent(new CustomEvent("matick:work-start",{detail:{work:workRequest,solicitud_id:request.solicitud_id}}));
  let workOk=false;
  if(attachedImages.length){state.workAttachments=[];renderWorkAttachments();}
  chatEnCurso=true;solicitudChatActiva=request.solicitud_id;chatPausaSolicitada=false;pintarBotonesChat();
  $("chat-stats").textContent=musicaDirecta?"Preparando la solicitud musical…":"Generando respuesta del modelo…";
  window.dispatchEvent(new CustomEvent("matick:assistant-thinking"));
  const petProgressId=workRequest?beginPetProgress():0;
  const requestEpoch=state.chatEpoch;
  try {
    let response;
    try{response=await api("/v1/chat",request);workOk=!response.musica_error;}finally{
      try{const final=await api("/v1/en-vivo?desde=0");window.dispatchEvent(new CustomEvent("matick:live-events",{detail:(final.eventos||[]).filter(e=>e.meta?.solicitud_id===request.solicitud_id)}));}catch{}
      restorePetPermission();window.dispatchEvent(new CustomEvent("matick:work-end",{detail:{ok:workOk,texto:response?.content||""}}));}
    // Un cambio de modelo o un chat limpiado invalidan respuestas pendientes.
    applyChatResultIfCurrent(requestEpoch,state.chatEpoch,()=>{
      if(chatPausaSolicitada)response.content=String(response.content||"")+"\n\n⏸️ **Pausado por ti.** Cuando digas «continúa», retomaré esta tarea con el contexto y el avance anterior.";
      const petOptions=splitPetOptions(response); // quita la línea «Opciones: …» del texto visible
      const responseMeta={completado_en:response.completado_en||Date.now(),...(chatPausaSolicitada?{interrumpida:true}:{})};
      for(const k of ["input_tokens","total_output_tokens"])if(Number.isSafeInteger(response.stats?.[k])&&response.stats[k]>=0)responseMeta[k]=response.stats[k];
      if(Number.isFinite(response.stats?.tokens_per_second)&&response.stats.tokens_per_second>0)responseMeta.tokens_por_segundo=Math.round(response.stats.tokens_per_second*10)/10;
      chatBubble("assistant",response.content,response.rag_sources||[],petOptions.options_kind==="permiso"?[]:petOptions.options,response.proceso||null,false,responseMeta);
      if(response.permiso)mostrarPermiso(response);
      // Entregar a Clare sólo respuestas reales y vigentes del chat.
      window.dispatchEvent(new CustomEvent("matick:assistant-message",
        {detail:{text:response.content,summary:petSpeechSummary(response)}}));
      api("/v1/mascota/escritorio",{summary:petOptions.options.length?petQuestion(response):petSpeechSummary(response),...petOptions}).catch(()=>{});
      state.chat.push({role:"assistant",content:response.content,meta:responseMeta,...(response.proceso?{proceso:response.proceso}:{})});
      window.dispatchEvent(new CustomEvent("matick:chat-updated"));
      if(response.objetivo)window.matickLeerObjetivo?.();
      state.previousResponseId=stateful?(response.response_id||null):null;
      state.conversationModel=state.selected;
      const stats=response.stats||{};
      window.dispatchEvent(new CustomEvent("matick:velocidad-medida",{detail:{stats,modelo:state.selected}}));
      const details=[];
      if(Number.isFinite(stats.tokens_per_second))
        details.push(Number(stats.tokens_per_second).toFixed(1)+" tokens/s");
      if(Number.isFinite(stats.primer_texto_ms) && stats.primer_texto_ms >= 0)
        details.push("primer texto "+Number(stats.primer_texto_ms).toFixed(0)+" ms");
      if(Number.isFinite(stats.http_roundtrip_ms) && stats.http_roundtrip_ms >= 0)
        details.push(Number(stats.http_roundtrip_ms).toFixed(1)+" ms HTTP (incluye red)");
      if(Number.isFinite(stats.input_tokens)) details.push(stats.input_tokens+" tokens entrada");
      if(Number.isFinite(stats.total_output_tokens)) details.push(stats.total_output_tokens+" tokens salida");
      if(Array.isArray(response.parameters_not_forwarded) && response.parameters_not_forwarded.length)
        details.push("No enviados al motor: "+response.parameters_not_forwarded.join(", "));
      $("chat-stats").textContent=details.join(" · ")||"Respuesta recibida";
    });
  }catch(err){
    const rawMsg=String(err?.message||"");
    const msgEs=/Failed to fetch|NetworkError|Load failed|El servidor Matick no está disponible/i.test(rawMsg)
      ?"Se perdió la conexión momentánea con Matick Studio LM. Revisa si el servidor local sigue abierto e intenta de nuevo."
      :/AbortError/i.test(rawMsg)
        ?"La operación se canceló antes de terminar."
        :rawMsg;
    applyChatResultIfCurrent(requestEpoch,state.chatEpoch,()=>{
      chatBubble("assistant","No pude completar la respuesta: "+msgEs);
    });
    if(workRequest)window.dispatchEvent(new CustomEvent("matick:assistant-progress",{detail:{status:"Sin respuesta"}}));
  }
  finally{
    if(workRequest)endPetProgress(petProgressId);
    chatEnCurso=false;solicitudChatActiva="";pintarBotonesChat();
    // Una respuesta antigua no debe desbloquear botones de una petición nueva.
    applyChatResultIfCurrent(requestEpoch,state.chatEpoch,resetChatControls);
    setTimeout(continuarColaChat,0);
  }
});
// Opciones que el modelo ofrece («Opciones: A | B | C») o permiso pedido por una herramienta denegada.
// Entiende «Opciones: Uno | Dos», «Opciones: A | B | C» seguido de «A. Uno / B. Dos» (los modelos pequeños lo
// escriben así) y una lista con letras al final de una pregunta. Devuelve el texto ya sin esas líneas.
function opcionesDeRespuesta(texto){
  const original=String(texto||""),lines=original.split(/\r?\n/);
  const limpia=o=>String(o||"").replace(/[*_`]/g,"").replace(/\s+/g," ").trim().slice(0,60);
  const vacia=o=>!o||/^(n\/?a|ninguna?s?|no aplica|sin opciones|-+|%)$/i.test(o);
  const marcador=/^\(?(?:opci[oó]n\s+)?(?:[A-Da-d]|[1-4])\)?\.?$/i;             // «A», «(b)», «Opción C», «2»
  const detalle=/^\s*(?:[-*•]\s*)?\**\(?([A-Da-d]|[1-4])[.):\-]\**\s+(.+)$/;     // «A. Buscar archivos»
  const vineta=/^\s*(?:[-*•]|\d+[.)])\s+(.+)$/;
  const quitar=new Set();
  let options=[],vistas=0;
  for(let i=lines.length-1;i>=0&&vistas<8;i--){
    if(!lines[i].trim())continue;
    vistas++;
    const m=lines[i].match(/^[\s>#*_-]*opciones\**\s*:\s*\**\s*(.*)$/i);
    if(!m)continue;
    const items=m[1].split("|").map(limpia).filter(o=>!vacia(o));
    const detalles=[],lista=[];
    for(let j=i+1;j<lines.length;j++){
      if(!lines[j].trim())continue;
      const d=lines[j].match(detalle),v=lines[j].match(vineta);
      if(d)detalles.push([j,limpia(d[2])]);
      if(d||v)lista.push([j,limpia(d?d[2]:v[1])]);else break;
    }
    const soloLetras=items.length>0&&items.every(o=>marcador.test(o));
    let usadas=[];
    if(soloLetras){if(detalles.length>=2)usadas=detalles;}
    else if(items.length)options=items;
    else if(lista.length>=2)usadas=lista;
    if(usadas.length){options=usadas.map(x=>x[1]);usadas.forEach(x=>quitar.add(x[0]));}
    quitar.add(i);
    break;
  }
  const pregunta=/¿[^?]+\?/.test(original);
  if(!options.length&&!quitar.size&&pregunta){
    // Lista con letras al final («A) … B) …») sin la línea «Opciones:».
    const bloque=[];
    for(let i=lines.length-1;i>=0;i--){
      if(!lines[i].trim())continue;
      const d=lines[i].match(detalle);
      if(d&&/[A-Da-d]/.test(d[1]))bloque.unshift([i,limpia(d[2])]);else break;
    }
    if(bloque.length>=2){options=bloque.map(x=>x[1]);bloque.forEach(x=>quitar.add(x[0]));}
  }
  options=options.filter(o=>!vacia(o)).slice(0,4);
  const visible=lines.filter((_,i)=>!quitar.has(i)).join("\n").trim();
  const esMetaSelf=/^(?:esperar\s+(?:la|tu)\s+siguiente|mantener\s+la\s+actitud|seguir\s+atent[oa]|preparar\s+respuesta|atender\s+(?:al|a\s+mi)\s+lord)\b/i;
  options=options.filter(o=>!esMetaSelf.test(o));
  if(!options.length&&pregunta){
    // Solo extrae viñetas del bloque FINAL si aparecen justo después de una pregunta real (no bajo "Resumen" ni "Próximos pasos").
    const tail=[];
    let headAntes="";
    for(let i=lines.length-1;i>=0;i--){
      const ln=lines[i].trim();
      if(!ln)continue;
      const bm=ln.match(/^(?:[-*•]|\d+[.)])\s+(.{1,60})$/);
      if(bm){
        const cand=bm[1].replace(/\*\*/g,"").trim();
        if(cand&&!esMetaSelf.test(cand))tail.unshift(cand);
      }else{
        headAntes=ln.replace(/[*#_:`]/g,"").trim();
        break;
      }
    }
    const encabezadoResumen=/^(?:resumen|pr[oó]ximos pasos|pasos siguientes|notas?|acciones?|siguiente)\s*:?$/i.test(headAntes);
    if(tail.length>=2&&!encabezadoResumen&&/[?¿]$/.test(headAntes))options=tail.slice(0,4);
    if(!options.length && /¿(?:quieres|deseas|confirmas|prefieres que|te gustaría)\b/i.test(original))options=["Sí","No"];
  }
  return {texto:visible||(options.length?"Elige una opción:":original.trim()),options};
}
// Lo que se envía al elegir: la opción sin la marca «(recomendada)».
function textoDeOpcion(o){return String(o||"").replace(/\s*\(\s*recomendad[ao]\s*\)\s*/ig," ").trim().slice(0,60);}
// Botones dentro del chat: un clic envía la opción como si la hubieras escrito.
function chatOptionButtons(message,options){
  const row=document.createElement("div");row.className="chat-options";row.setAttribute("role","group");row.setAttribute("aria-label","Opciones para responder");
  options.forEach((o,i)=>{
    const b=document.createElement("button");b.type="button";
    const recomendada=/\(\s*recomendad[ao]\s*\)/i.test(o);
    b.className="chat-option"+(recomendada?" recomendada":"");
    const key=document.createElement("span");key.className="chat-option-key";key.textContent=String.fromCharCode(65+i);key.setAttribute("aria-hidden","true");
    const label=document.createElement("span");label.className="chat-option-text";label.textContent=textoDeOpcion(o);
    b.append(key,label);
    if(recomendada){const tag=document.createElement("span");tag.className="chat-option-tag";tag.textContent="Recomendada";b.append(tag);}
    b.addEventListener("click",()=>{
      if($("send-chat").disabled)return;   // ya hay una respuesta en curso
      const botones=[...row.querySelectorAll("button")];
      botones.forEach(x=>{x.disabled=true;});b.classList.add("elegida");
      // Si el envío no llega a salir, los botones vuelven a estar disponibles.
      setTimeout(()=>{if(row.isConnected){botones.forEach(x=>{x.disabled=false;});b.classList.remove("elegida");}},2500);
      api("/v1/mascota/escritorio",{summary:("Elegiste: "+textoDeOpcion(o)).slice(0,240),options:[]}).catch(()=>{});
      $("prompt").value=textoDeOpcion(o);
      $("chat-form").requestSubmit();
    });
    row.append(b);
  });
  message.append(row);
}
function splitPetOptions(response){
  const r=opcionesDeRespuesta(response?.content);
  if(response&&typeof response.content==="string")response.content=r.texto;
  if(response?.permiso)return {options:["Permitir esta vez","No permitir"],options_kind:"permiso"};
  return r.options.length?{options:r.options,options_kind:"opciones"}:{options:[]};
}
function petQuestion(response){
  const text=String(response?.content||"").replace(/[\r\n]+/g," ").replace(/\s+/g," ").trim();
  const asks=text.match(/[^.!?¿¡]*[¿]?[^.!?]*\?/g);
  return ((asks&&asks[asks.length-1])||petSpeechSummary(response)).trim().slice(0,150);
}
// Permiso de un solo turno dado desde el globo de Mini-Clare: se devuelve el modo anterior al terminar.
function restorePetPermission(){
  const prev=state.petPermisoRestore;if(!prev)return;
  state.petPermisoRestore=null;
  api("/v1/security/settings",{...prev,security_approval:true}).then(saved=>{state.securitySettings=saved;updateComposerModes();}).catch(()=>{});
}
window.addEventListener("matick:pet-option",async event=>{
  const text=String(event.detail?.text||"").slice(0,60),kind=event.detail?.kind;
  if(!text)return;
  if(kind==="juego"){   // duda del jugador de videojuegos: la respuesta va directo al juego (sin cargar el modelo de lenguaje)
    try{await api("/v1/juego/orden",{texto:text,origen:"Mini-Clare (botón)"});
      api("/v1/mascota/escritorio",{summary:("Va: «"+text+"»").slice(0,240),options:[]}).catch(()=>{});}
    catch(error){showMessage("No pude pasarle tu respuesta al juego: "+error.message);}
    return;
  }
  if(kind==="muse"){   // botón de Muse en el globo flotante de Mini-Clare (respuesta o cierre de sesión)
    const cerrar=/^cerrar\s+sesi[oó]n\s+muse/i.test(text);
    try{
      if(cerrar){
        await api("/v1/muse/mascota",{accion:"desconectar"});
        showMessage("Sesión en tiempo real de Muse cerrada; Mini-Clare volvió con Matick local.");
      }else{
        await api("/v1/muse/mascota",{accion:"responder",texto:text,medio:"boton"});
      }
    }catch(error){showMessage("No pude pasarle tu respuesta a Muse: "+error.message);}
    return;
  }
  if(kind==="muse_energia"){   // confirmación en pantalla de apagar/reiniciar/suspender solicitada por Muse
    const confirmar=/^confirmar\b/i.test(text);
    try{
      const r=await api("/v1/muse/energia/resolver",{confirmar});
      showMessage(confirmar?"Confirmado: ejecutando acción de energía.":"Cancelado: no se apagará ni reiniciará la PC.");
    }catch(error){showMessage("Energía (Muse): "+error.message);}
    return;
  }
  if(kind==="enlace"){   // Morlet Reloj pidió conectarse: se responde al enlace, no se manda al chat
    const permitir=/^permitir/i.test(text);
    try{await api("/v1/enlace-movil",{accion:permitir?"aprobar":"rechazar"});
      showMessage(permitir?"Listo: Morlet Reloj ya puede usar Matick desde tu teléfono.":"Rechacé la conexión de Morlet Reloj.");}
    catch(error){showMessage("No pude responder a Morlet Reloj: "+error.message);}
    window.dispatchEvent(new CustomEvent("matick:enlace-cambio"));
    return;
  }
  let prompt=textoDeOpcion(text)||text;
  if(kind==="permiso"){
    if(!/^permitir/i.test(text))prompt="No te doy permiso; no lo hagas.";
    else{
      try{await api("/v1/permiso",{solicitud_id:state.ultimoPermisoId||"",permitir:true});}
      catch(error){showMessage("No pude dar el permiso: "+error.message);return;}
      prompt="Sí, te doy permiso solo para esto. Hazlo ahora.";
    }
  }
  $("prompt").value=prompt;
  $("chat-form").requestSubmit();
});
// Indicador del modelo junto a Enviar: punto de estado, nombre completo (con «tooltip») y estado.
function setHomeModelChip(name,status,kind){
  // El chip muestra el modelo activo: si ✦ Gemini está encendido, muestra el modelo de Gemini API.
  let sinCargar=false;
  if(state.geminiMode){
    name="✦ "+(typeof geminiNombreCorto==="function"?geminiNombreCorto(state.geminiModel):"Gemini");
    status="Gemini API";
    kind="ok";
  }else if(state.provider==="llama.cpp-local"&&state.inventoryFresh){
    const cargado=(state.models||[]).find(m=>Array.isArray(m.loaded_instances)&&m.loaded_instances.length&&m.chat_supported!==false);
    if(cargado){name=isPreferredLocalModel(cargado)?preferredLocalModelName:(cargado.name||cargado.key);status="Cargado";kind="ok";}
    else{name="Modelo sin cargar";status="";kind="off";sinCargar=true;}
  }
  for(const id of ["home-model-chip","model-chip"]){
  const chip=$(id);if(!chip)continue;
  chip.classList.add("model-indicator");
  chip.classList.toggle("sin-cargar",sinCargar);
  chip.replaceChildren();
  const dot=document.createElement("span");dot.className="model-dot "+(kind||"warn");
  const label=document.createElement("span");label.className="model-name";label.textContent=String(name||"Sin modelo");
  const st=document.createElement("span");st.className="model-status";st.textContent=status||"";
  chip.append(dot,label,st);
  const completo=String(name||"Sin modelo")+(status?" · "+status:"");chip.title=completo;chip.dataset.completo=completo;chip.setAttribute("aria-label","Modelo: "+completo);if(!chip.dataset.chipListo){chip.dataset.chipListo="1";chip.tabIndex=0;chip.addEventListener("click",e=>{e.stopPropagation();chip.classList.toggle("chip-abierto");});chip.addEventListener("keydown",e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();chip.classList.toggle("chip-abierto");}});document.addEventListener("click",()=>chip.classList.remove("chip-abierto"));}
  }
}
// Avioncito de papel: animación corta (0.5 s) al enviar desde el botón o con Enter.
function flySendPlane(){
  const b=$(this&&this.id==="chat-form"?"send-chat":"home-send");if(!b)return;
  b.classList.remove("fly");void b.offsetWidth;b.classList.add("fly");
  clearTimeout(b._fly);b._fly=setTimeout(()=>b.classList.remove("fly"),520);
}
$("home-form")?.addEventListener("submit",flySendPlane,true);
$("chat-form")?.addEventListener("submit",flySendPlane,true);
function petSpeechSummary(response){
  if(response?.blender_artifact){
    const title=String(response.blender_artifact.title||"el modelo").replace(/[\r\n]/g," ").slice(0,80);
    return "Listo. Creé "+title+" en Blender y guardé el proyecto dentro de Matick.";
  }
  const text=markdownATexto(response?.content||"").replace(/^\s*[-=_*~+#/:|.─━═┄┅┈┉·•\s]{3,}\s*$/gm," ").replace(/[─━│┃┌┐└┘├┤┬┴┼═║╔╗╚╝╠╣╦╩╬▀▄█▌▐░▒▓]+/g," ").replace(/([=_~*+|/\\^<>#@\-])\1+/g," ").replace(/\[([^\]]+)\]\([^)]*\)/g,"$1").replace(/https?:\/\/\S+/gi,"enlace").replace(/[\r\n]+/g," ").replace(/\s+/g," ").trim();
  // Resumen de lo que se hizo: hasta 3 frases útiles (sin saludos ni «claro que sí»), máximo ~320 caracteres.
  const sentences=(text.match(/[^.!?]+[.!?]+|[^.!?]+$/g)||[text]).map(s=>s.trim()).filter(Boolean);
  const relleno=/^(¡?hola\b|¡?claro\b|por supuesto|con gusto|¡?listo\b[,!.]?$|¡?perfecto\b|aqu[ií] tienes|¡?entendido\b|espero que|si necesitas|¿?hay algo m[aá]s)/i;
  const utiles=sentences.filter(s=>!relleno.test(s)&&s.split(/\s+/).length>=3);
  let out="";
  for(const s of (utiles.length?utiles:sentences)){ if((out+" "+s).trim().length>320)break; out=(out+" "+s).trim(); if(out.split(/[.!?]/).filter(x=>x.trim()).length>=3)break; }
  return (out||sentences[0]||text).slice(0,320);
}
// ---------- /compact: deja el contexto en ≤1000 tokens y guarda la conversación completa en el RAG ----------
async function compactarChat(instrucciones,auto){
  if(state.compactando)return false;
  if(state.chat.length<2){showMessage("Todavía no hay suficiente conversación para compactar.");return false;}
  state.compactando=true;
  let compactado=false;
  const epoca=state.chatEpoch;
  const espera=document.createElement("div");espera.className="compact-card cargando";espera.setAttribute("role","status");
  espera.innerHTML='<div class="cc-head"><span class="cc-ico" aria-hidden="true">⇣</span><strong></strong></div><p class="cc-sub"></p>';
  espera.querySelector("strong").textContent=auto?"El historial superó 3,500 tokens: compactando automáticamente…":"Compactando la conversación…";
  espera.querySelector(".cc-sub").textContent="El modelo local resume el historial en máximo 1,000 tokens y guarda la conversación completa en el RAG.";
  $("conversation").append(espera);bajarSiSigue($("conversation"),true);
  $("send-chat").disabled=true;$("home-send").disabled=true;
  $("chat-stats").textContent="Compactando contexto…";
  try{
    const titulo=String((state.chat.find(m=>m.role==="user")||{}).content||"Conversación").replace(/\s+/g," ").slice(0,80);
    const r=await api("/v1/compact",{model:state.selected,messages:state.chat.map(m=>({role:m.role,content:m.content})),instrucciones,titulo});
    if(epoca!==state.chatEpoch)return;   // el usuario abrió otra conversación mientras tanto
    state.chatEpoch++;
    state.chat=[{role:"user",content:"Resumen de nuestra conversación anterior (se compactó con /compact; el detalle completo está guardado en el RAG «Conversaciones compactadas»):\n\n"+r.resumen},
                {role:"assistant",content:"Entendido. Continúo a partir de este resumen."}];
    state.previousResponseId=null;
    $("conversation").replaceChildren(tarjetaCompactado(r,auto));bajarSiSigue($("conversation"),true);
    window.dispatchEvent(new CustomEvent("matick:chat-updated"));
    $("chat-stats").textContent="Contexto compactado: "+r.tokens_antes.toLocaleString("es-MX")+" → "+r.tokens_despues.toLocaleString("es-MX")+" tokens";
    compactado=true;
  }catch(err){
    espera.remove();
    chatBubble("assistant","No se pudo compactar: "+err.message);
  }finally{
    state.compactando=false;espera.remove();resetChatControls();
  }
  return compactado;
}
function tarjetaCompactado(r,auto){
  const n=x=>Number(x||0).toLocaleString("es-MX");
  const c=document.createElement("div");c.className="compact-card";
  const head=document.createElement("div");head.className="cc-head";
  head.innerHTML='<span class="cc-ico" aria-hidden="true">✓</span>';
  const t=document.createElement("strong");t.textContent="Contexto compactado: "+n(r.tokens_antes)+" → "+n(r.tokens_despues)+" tokens"+(r.exacto?"":" (estimado)");
  head.append(t);
  const sub=document.createElement("p");sub.className="cc-sub";
  sub.textContent=(auto?"Compactado automáticamente al superar 3,500 tokens de historial. ":"")+r.modelo+" · contexto de "+n(r.contexto)+" tokens · "+
    (r.partes>1?"resumido en "+r.partes+" partes":"resumido en una pasada")+(r.recortado?" · se recortó para no pasar de 1,000 tokens":"")+
    " · "+r.mensajes+" mensajes guardados en el RAG ("+r.archivo+").";
  const det=document.createElement("details");det.open=true;
  const sum=document.createElement("summary");sum.textContent="Resumen que ahora usa Matick";
  const body=document.createElement("div");body.className="md";body.innerHTML=markdownAHtml(r.resumen);
  det.append(sum,body);c.append(head,sub,det);
  return c;
}
$("prompt").addEventListener("keydown",e=>{if(e.key==="Enter" && !e.shiftKey && !e.isComposing){e.preventDefault();$("chat-form").requestSubmit();}});
$("clear-chat").addEventListener("click",()=>{
  state.chatEpoch++;
  resetChatControls(); // Nueva conversación usable aunque la petición anterior siga pendiente.
  state.chat=[];state.previousResponseId=null;state.conversationModel=null;
  $("chat-stats").textContent="Nueva conversación sin historial";
  const conv=$("conversation");conv.replaceChildren();bajarSiSigue(conv,true);
});
async function refreshTasks(){
  const requestId=++state.taskRequestId;
  const requestToken=state.token;
  try {
    const data=await api("/v1/tasks");
    // Una respuesta de tareas de otro token o refresco no debe mostrarse.
    if(!inventoryRequestIsCurrent(requestId,state.taskRequestId,requestToken,state.token))return;
    state.tasks=data.tasks||[];
    let conversaciones=[];
    let conversacionesDisponibles=true;
    try{conversaciones=(await api("/v1/conversaciones")).conversaciones||[];}
    catch{conversacionesDisponibles=false;}
    if(!inventoryRequestIsCurrent(requestId,state.taskRequestId,requestToken,state.token))return;
    window.dispatchEvent(new CustomEvent("matick:tasks"));
    const board=$("task-board"),side=$("sidebar-tasks");board.replaceChildren();side.replaceChildren();
    const consulta=($("tasks-search")?.value||"").trim().toLocaleLowerCase();
    const filtro=$("tasks-filter")?.value||"todos";
    const visibles=state.tasks.filter(task=>(filtro==="todos"||task.status===filtro)&&
      (task.title+" "+(task.detail||"")).toLocaleLowerCase().includes(consulta));
    $("tasks-count").textContent=visibles.length+" de "+state.tasks.length+" trabajos";
    const badge=$("tasks-badge");
    if(badge)badge.textContent=state.tasks.length+" trabajo"+(state.tasks.length===1?"":"s");
    if(!visibles.length)empty(board,state.tasks.length?"No hay trabajos que coincidan.":"No hay trabajos todavía. Crea uno para empezar.");
    for(const task of visibles){
      const card=document.createElement("div");card.className="task-card";
      card.id="task-card-"+task.id;
      card.tabIndex=-1;
      const title=document.createElement("strong");title.textContent=task.title;
      const detail=document.createElement("small");detail.textContent=task.detail||"Sin descripción";
      const select=document.createElement("select");
      for(const [value,label] of [["todo","Por hacer"],["doing","En curso"],["done","Terminado"]]){
        const option=document.createElement("option");option.value=value;option.textContent=label;select.append(option);
      }
      select.value=task.status;
      select.addEventListener("change",async()=>{
        try{await secureAction("/v1/tasks/status",{id:task.id,status:select.value},"task.update","cambiar el estado de un trabajo");showMessage("Estado actualizado.");}
        catch(err){showMessage(err.message);await refreshTasks();}
      });
      const etiqueta=document.createElement("label");etiqueta.textContent="Estado";
      etiqueta.append(select);
      const relacionados=conversaciones.filter(c=>c.proyecto_id===task.id);
      const resumen=document.createElement("small");
      resumen.textContent=conversacionesDisponibles
        ? relacionados.length+" conversaciones"
        : "No se pudieron cargar las conversaciones";
      const acciones=document.createElement("div");acciones.className="task-card-actions";
      const empezar=document.createElement("button");empezar.type="button";empezar.className="primary";empezar.textContent="Iniciar trabajo";
      empezar.addEventListener("click",()=>{ $("tasks-dialog").close();window.matickConversaciones.nuevoTrabajo(task.id); });
      acciones.append(empezar);
      if(relacionados.length){
        const reciente=document.createElement("button");reciente.type="button";reciente.className="ghost";
        reciente.textContent="Continuar conversación";
        reciente.title=relacionados[0].titulo;
        reciente.addEventListener("click",()=>{ $("tasks-dialog").close();window.matickConversaciones.abrir(relacionados[0]); });
        acciones.append(reciente);
      }
      card.append(title,detail,etiqueta,resumen,acciones);board.append(card);
      const link=document.createElement("button");
      link.textContent=task.title;
      link.addEventListener("click",()=>{
        view("workspace");
        card.scrollIntoView({behavior:"smooth",block:"center"});
        card.focus({preventScroll:true});
      });
      side.append(link);
    }
  }catch(err){
    if(inventoryRequestIsCurrent(requestId,state.taskRequestId,requestToken,state.token))
      showMessage("Tareas: "+err.message);
  }
}
async function createTask(){
  if(!state.token){$("login-dialog").classList.remove("hidden");return;}
  const title=window.prompt("Nombre del nuevo trabajo:");if(!title)return;
  const detail=window.prompt("Descripción breve (opcional):")||"";
  try{await secureAction("/v1/tasks",{title,detail},"task.create","crear un trabajo");await refreshTasks();view("workspace");}
  catch(err){showMessage(err.message);}
}
$("new-task").addEventListener("click",createTask);
$("refresh-tasks").addEventListener("click",refreshTasks);
view("workspace");
// La app nativa genera un token aleatorio y lo entrega a su backend aislado.
// Recuperarlo por el mismo origen evita pedirle al usuario copiarlo a mano.
fetch("/app/session.json",{cache:"no-store",headers:{Accept:"application/json"}})
  .then(response=>response.ok?response.json():null)
  .then(session=>{
    if(session?.token && !state.token){
      $("token-input").value=session.token;
      $("login-form").requestSubmit();
    }
  })
  .catch(()=>{});

// Botón del panel de Mini Clare para mostrar u ocultar a la Mini-Clare del ESCRITORIO (la flotante).
// Antes solo existía en Configuración; el panel "Mini Clare" abre la Clare interna, que es otra cosa.
(()=>{
  const btn=document.getElementById("clare-desktop");
  if(!btn) return;
  let desktopVisible=false, ready=false;
  const tell=visible=>window.dispatchEvent(new CustomEvent("matick:desktop-pet-visibility",{detail:{visible}}));
  const paint=()=>{
    btn.textContent=desktopVisible?"🖥 Ocultar del escritorio":"🖥 Mostrar en escritorio";
    btn.setAttribute("aria-pressed",String(desktopVisible));
    btn.disabled=!ready;
  };
  const apply=saved=>{
    const visible=saved?.visible===true;
    const changed=visible!==desktopVisible||!ready;
    ready=true;desktopVisible=visible;paint();
    if(changed) tell(visible);
  };
  const sync=()=>{if(!state.token) return;api("/v1/mascota/escritorio").then(apply).catch(()=>{});};
  const set=async visible=>{
    btn.disabled=true;
    try{apply(await api("/v1/mascota/escritorio",{visible}));}
    catch(error){const status=document.getElementById("clare-status");if(status) status.textContent="No se pudo cambiar Mini-Clare: "+error.message;}
    finally{paint();}
  };
  btn.addEventListener("click",()=>set(!desktopVisible));
  // Con la Mini-Clare del escritorio visible, el botón 🐾 de la barra la oculta (antes solo movía la Clare interna).
  for(const id of ["clare-sidebar","clare-toggle"]){
    const control=document.getElementById(id);
    control?.addEventListener("click",event=>{
      if(desktopVisible){event.stopImmediatePropagation();set(false);}
    },true);
    control?.addEventListener("contextmenu",event=>{
      event.preventDefault();
      event.stopPropagation();
      state.settingsSection="mascota";
      view("settings");
    });
  }
  paint();
  setTimeout(sync,800);
  setInterval(sync,2500);
})();


/* ===== Seguir lo último (como Claude Code): una caja que se llena se queda hasta abajo, salvo que la persona
   suba para leer; al volver hasta abajo, sigue otra vez. Lo usan En vivo, el monitor API y la traza del chat. ===== */
function pegarAbajo(el){
  if(!el||el._pegado)return el;
  const p=el._pegado={sigue:true,quieto:false,ultimoTop:el.scrollTop||0,raf:0};
  const boton=$(el.id==="live-feed"?"live-latest":el.id==="api-monitor-list"?"api-monitor-latest":"");
  const alFondo=()=>el.scrollHeight-el.scrollTop-el.clientHeight<=36;
  const actualizarBoton=()=>{if(boton)boton.hidden=p.sigue;};
  el.addEventListener("wheel",e=>{
    if(e.deltaY<0&&el.scrollHeight>el.clientHeight){p.sigue=false;actualizarBoton();}
  },{passive:true});
  el.addEventListener("touchmove",()=>{
    if(!alFondo()){p.sigue=false;actualizarBoton();}
  },{passive:true});
  el.addEventListener("keydown",e=>{
    if(["PageUp","ArrowUp","Home"].includes(e.key)&&el.scrollHeight>el.clientHeight){p.sigue=false;actualizarBoton();}
  });
  el.addEventListener("scroll",()=>{
    const top=el.scrollTop;
    if(p.quieto){p.ultimoTop=top;return;}
    if(alFondo())p.sigue=true;
    else if(top<p.ultimoTop-2)p.sigue=false;
    p.ultimoTop=top;
    actualizarBoton();
  },{passive:true});
  boton?.addEventListener("click",()=>{p.sigue=true;bajarSiSigue(el);actualizarBoton();});
  new MutationObserver(()=>bajarSiSigue(el)).observe(el,{childList:true,subtree:true,characterData:true});
  if(typeof ResizeObserver==="function")new ResizeObserver(()=>bajarSiSigue(el)).observe(el);
  el.addEventListener("load",()=>bajarSiSigue(el),true);
  requestAnimationFrame(()=>bajarSiSigue(el));
  return el;
}
function bajarSiSigue(el,forzar=false){
  if(!el)return;
  const p=el._pegado;
  if(forzar&&p)p.sigue=true;
  if(p&&!p.sigue)return;
  const aplicar=()=>{
    if(!p||p.sigue){
      if(p)p.quieto=true;
      el.scrollTop=el.scrollHeight;
      if(p){p.ultimoTop=el.scrollTop;p.quieto=false;}
    }
  };
  aplicar();
  if(p){
    if(p.raf)cancelAnimationFrame(p.raf);
    p.raf=requestAnimationFrame(()=>{p.raf=0;aplicar();});
  }
}
window.matickPegarAbajo=pegarAbajo;window.matickBajarSiSigue=bajarSiSigue;
pegarAbajo($("conversation"));

/* ===== EN VIVO: lo que Matick hace, en español y sin resumir, + estado del modelo ===== */
(function(){
  const ETIQUETA={peticion:"Petición",modelo:"Modelo",razonamiento:"Razonamiento",herramienta:"Herramienta",resultado:"Resultado",respuesta:"Respuesta",aviso:"Aviso",error:"Error",voz:"Mini Clare dice",proactivo:"Mini Clare"};
  let ultimo=0,ocupado=false,reinicioToken="",ultimoOculto=0;
  const LIVE_MD=new Set(["respuesta","resultado","razonamiento","peticion","aviso","voz"]);
  const inicioPagina=Date.now()/1000;
  const vozDicha=new Set(),proactivoVisto=new Set();
  // Mini Clare habla lo que le piden por la API (/v1/mascota/decir o /v1/mascota/pedir)
  // y las preguntas espontáneas de inteligencia emocional/gestos se muestran en el chat.
  window.addEventListener("matick:live-events",ev=>{
    for(const e of ev.detail||[]){
      if(e.tipo==="voz"&&!vozDicha.has(e.id)&&e.t>=inicioPagina-3){
        vozDicha.add(e.id);
        const md=e.meta||{};   // dúo Mini Clare + Matick: cada turno trae quién habla y con qué voz
        window.dispatchEvent(new CustomEvent("matick:desktop-pet-command",{detail:{command:"hablar-texto",text:e.texto,duo:md.duo===true,quien:md.quien||"",voz:md.voz||"",gesto:md.gesto||""}}));
      }else if(e.tipo==="proactivo"&&!proactivoVisto.has(e.id)&&e.t>=inicioPagina-3){
        proactivoVisto.add(e.id);
        const ops=Array.isArray(e.meta?.opciones)?e.meta.opciones:null;
        chatBubble("assistant",e.texto,[],ops,null,false,{completado_en:Math.round(e.t*1000)});
        state.chat.push({role:"assistant",content:e.texto});
        const mcMsg=$("clare-message");if(mcMsg)mcMsg.textContent=e.texto.slice(0,175)+(e.texto.length>175?"…":"");
      }
    }
  });
  const fmt=n=>Number(n).toLocaleString("es-MX");
  const dec=n=>Number(n).toLocaleString("es-MX",{minimumFractionDigits:1,maximumFractionDigits:1});
  function hora(t){return new Date(t*1000).toLocaleTimeString("es-MX",{hour12:false});}
  function pintarModelo(m){
    const caja=$("model-live");if(!caja)return;
    const on=!!(m&&m.cargado);
    caja.classList.toggle("on",on);
    $("model-live-name").textContent=on?(m.nombre+" · cargado"):"Modelo sin cargar";
    $("model-live-ctx").textContent=on
      ?(m.contextos===1?"1 contexto habilitado · ":m.contextos+" contextos habilitados · ")+fmt(m.contexto_total)+" tokens"+(m.contextos>1?" ("+fmt(m.por_contexto)+" cada uno)":"")+(m.vision?" · con visión":"")
      :"Cárgalo desde Modelos IA";
  }
  function textoMeta(meta){
    if(!meta)return "";
    if(!Number.isFinite(meta.tokens))return "";   // eventos sin tokens (terminal, herramientas): sin «NaN»
    if(meta.fin) return meta.prom>0?("promedio "+dec(meta.prom)+" tok/s · "+fmt(meta.tokens)+" tokens · "+dec(meta.seg)+" s"):(fmt(meta.tokens)+" tokens");
    if(meta.vivo) return "✍ escribiendo · "+dec(meta.tps)+" tok/s · "+fmt(meta.tokens)+" tokens";
    return meta.tokens>0?(dec(meta.tps)+" tok/s · "+fmt(meta.tokens)+" tokens"):"";
  }
  function pintarEventos(lista){
    const feed=$("live-feed");if(!feed||!lista.length)return;
    pegarAbajo(feed);
    const vacio=feed.querySelector(".live-empty");if(vacio)vacio.remove();
    for(const e of lista){
      if(e.tipo==="proactivo")continue;
      let fila=feed.querySelector('[data-id="'+e.id+'"]');
      if(!fila){
        fila=document.createElement("div");fila.className="live-item t-"+e.tipo;fila.dataset.id=e.id;
        const meta=document.createElement("div");meta.className="live-meta";
        const tag=document.createElement("span");tag.className="live-tag";tag.textContent=e.tipo==="voz"&&e.meta?.quien?e.meta.quien+" dice":ETIQUETA[e.tipo]||"Actividad";
        const h=document.createElement("time");h.textContent=hora(e.t);
        const tk=document.createElement("span");tk.className="live-tps";
        meta.append(tag,h);
        if(e.meta&&e.meta.origen){const o=document.createElement("span");o.className="live-origen"+(/API externa/.test(e.meta.origen)?" externa":"");o.textContent=e.meta.origen;meta.append(o);}
        meta.append(tk);
        const cuerpo=document.createElement("div");cuerpo.className="live-body";
        fila.append(meta,cuerpo);feed.append(fila);pegarAbajo(cuerpo);
      }
      const cuerpo=fila.querySelector(".live-body");
      if(fila._src!==e.texto){   // Markdown real (negritas, listas, código) en lo que escribe el modelo; terminal y herramientas, texto plano
        fila._src=e.texto;
        if(LIVE_MD.has(e.tipo)){cuerpo.classList.add("md","live-md");cuerpo.innerHTML=markdownAHtml(String(e.texto||""));}
        else cuerpo.textContent=e.texto;
        bajarSiSigue(cuerpo);
      }
      const tk=fila.querySelector(".live-tps");tk.textContent=textoMeta(e.meta);
      tk.classList.toggle("fin",!!(e.meta&&e.meta.fin));
      fila.classList.toggle("en-curso",!!(e.meta&&!e.meta.fin));
    }
    while(feed.children.length>200)feed.firstElementChild.remove();
    bajarSiSigue(feed);
  }
  async function tick(){
    if(ocupado||!state.token)return;
    if(document.hidden){const ahora=Date.now();if(ahora-ultimoOculto<2000)return;ultimoOculto=ahora;}  // minimizado: más lento, pero Mini Clare sigue hablando
    if(reinicioToken!==state.token){reinicioToken=state.token;ultimo=0;const f=$("live-feed");if(f)f.querySelectorAll(".live-item").forEach(x=>x.remove());}
    ocupado=true;
    try{
      const r=await api("/v1/en-vivo?desde="+ultimo);
      if(r.ultimo<ultimo){ultimo=0;const f=$("live-feed");if(f)f.querySelectorAll(".live-item").forEach(x=>x.remove());}  // el servidor se reinició
      pintarEventos(r.eventos||[]);
      if(r.eventos&&r.eventos.length)window.dispatchEvent(new CustomEvent("matick:live-events",{detail:r.eventos}));
      if(r.ultimo>ultimo)ultimo=r.ultimo;
      pintarModelo(r.modelo);state.modeloVivo=r.modelo||null;
      if(r.embeddings)window.dispatchEvent(new CustomEvent("matick:embeddings",{detail:r.embeddings}));
      if(r.decision)window.dispatchEvent(new CustomEvent("matick:decision",{detail:r.decision}));
      if(Array.isArray(r.pensamientos))window.dispatchEvent(new CustomEvent("matick:pensamientos",{detail:r.pensamientos}));
      const d=$("live-dot");if(d){d.classList.add("on");}
    }catch{const d=$("live-dot");if(d)d.classList.remove("on");}
    finally{ocupado=false;}
  }
  setInterval(tick,400);
  document.addEventListener("visibilitychange",()=>{if(!document.hidden)tick();});
})();


/* ===== Menú lateral ocultable + tarjeta de Mini Clare ===== */
(function(){
  const shell=document.querySelector(".shell"),side=document.querySelector(".sidebar"),KEY="matick-sidebar-collapsed";
  const botones=["sidebar-toggle","sidebar-collapse"].map(id=>document.getElementById(id)).filter(Boolean);
  function aplicar(oculto,guardar){
    shell.classList.toggle("side-collapsed",oculto);
    side.inert=oculto;
    for(const b of botones){
      b.setAttribute("aria-label",oculto?"Mostrar el menú":"Ocultar el menú");
      if(b.id==="sidebar-toggle")b.setAttribute("aria-expanded",String(!oculto));
    }
    if(guardar){try{localStorage.setItem(KEY,oculto?"1":"0");}catch{}}
  }
  let inicial=false;try{inicial=localStorage.getItem(KEY)==="1";}catch{}
  aplicar(inicial,false);
  window.matickMostrarPanel=()=>{if(shell.classList.contains("right-collapsed"))aplicar(false,false);};
  const alternar=()=>aplicar(!shell.classList.contains("side-collapsed"),true);
  for(const b of botones)b.addEventListener("click",alternar);
  document.addEventListener("keydown",e=>{
    if((e.ctrlKey||e.metaKey)&&!e.shiftKey&&!e.altKey&&e.key.toLowerCase()==="b"){e.preventDefault();alternar();}
  });

  // Tarjeta de Mini Clare: refleja estado real (escritorio flotante, panel abierto o ambos ocultos).
  const tarjeta=document.getElementById("clare-card"),estado=document.getElementById("clare-card-status");
  if(tarjeta){
    const fuente=()=>document.getElementById("clare-desktop");
    const widget=()=>document.getElementById("clare-widget");
    function pintar(){
      const f=fuente(), w=widget();
      const lista=!!f&&!f.disabled;
      const onDesktop=lista&&f.getAttribute("aria-pressed")==="true";
      const onPanel=!!w&&!w.hidden;
      const activa=onDesktop||onPanel;
      tarjeta.setAttribute("aria-pressed",String(activa));
      const rail=document.getElementById("clare-toggle");
      if(rail)rail.dataset.on=String(activa);
      tarjeta.disabled=!lista;
      estado.textContent=!lista?"Conecta Matick para llamarla":onDesktop?"En tu escritorio · toca para ocultar":onPanel?"Panel abierto · toca p/ escritorio":"Oculta · toca para llamarla";
    }
    tarjeta.addEventListener("click",()=>{const f=fuente();if(f&&!f.disabled)f.click();setTimeout(pintar,350);});
    window.addEventListener("matick:clare-widget-visibility",()=>setTimeout(pintar,20));
    window.addEventListener("matick:desktop-pet-visibility",()=>setTimeout(pintar,20));
    setInterval(pintar,900);pintar();
  }
})();


/* ===== Panel derecho ocultable ===== */
(function(){
  const shell=document.querySelector(".shell"),panel=document.querySelector(".rightbar"),KEY="matick-right-collapsed";
  const botones=["right-toggle","right-collapse"].map(id=>document.getElementById(id)).filter(Boolean);
  function aplicar(oculto,guardar){
    shell.classList.toggle("right-collapsed",oculto);
    panel.inert=oculto;
    for(const b of botones){
      b.setAttribute("aria-label",oculto?"Mostrar el panel derecho":"Ocultar el panel derecho");
      if(b.id==="right-toggle")b.setAttribute("aria-expanded",String(!oculto));
    }
    if(guardar){try{localStorage.setItem(KEY,oculto?"1":"0");}catch{}}
  }
  let inicial=false;try{inicial=localStorage.getItem(KEY)==="1";}catch{}
  aplicar(inicial,false);
  window.matickMostrarPanel=()=>{if(shell.classList.contains("right-collapsed"))aplicar(false,false);};
  const alternar=()=>aplicar(!shell.classList.contains("right-collapsed"),true);
  for(const b of botones)b.addEventListener("click",alternar);
  document.addEventListener("keydown",e=>{
    if((e.ctrlKey||e.metaKey)&&e.shiftKey&&!e.altKey&&e.key.toLowerCase()==="b"){e.preventDefault();alternar();}
  });
})();


/* ===== HERRAMIENTAS_UI: lista real, interruptores, clic derecho y ubicación ===== */
(function(){
  const vista=document.getElementById("view-tools");if(!vista)return;
  const el=id=>document.getElementById(id);
  let data=null,hfState=null,filtro="todas",consulta="",ultima=0,cargando=false,menuTool=null,detalleTool=null,toastTimer=0;
  const ICONOS=[[/pantalla|screen|ver_pantalla/,"🖥"],[/mouse|clic|click|raton/,"🖱"],[/teclado|escribir|tecla|key|type/,"⌨"],[/youtube|video/,"▶"],[/spotify|musica|cancion/,"🎵"],[/multimedia|volumen/,"🎚"],
    [/imagen|foto|captura|ver_imagen/,"🖼"],[/buscar|search|encontr/,"🔎"],[/archivo|carpeta|leer|listar|tamano|file|dir/,"📁"],[/abrir|open|app|programa/,"🚀"],[/ejecut|comando|terminal|shell|run/,"⚡"],
    [/voz|hablar|speak|audio/,"🔊"],[/agente|agent/,"🧩"],[/juego|game|pad/,"🎮"]];
  const icono=n=>{for(const [r,i] of ICONOS)if(r.test(n))return i;return "⚙";};
  const todas=()=>data?data.grupos.flatMap(g=>g.herramientas):[];
  const buscar=n=>todas().find(h=>h.nombre===n);
  function aviso(texto){const t=el("tools-toast");t.textContent=texto;t.hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>{t.hidden=true;},3200);}
  async function cargar(forzar){
    if(cargando||!state.token)return;
    if(!forzar&&Date.now()-ultima<4000)return;
    cargando=true;
    try{
      [data,hfState]=await Promise.all([api("/v1/herramientas"),api("/v1/higgsfield")]);
      ultima=Date.now();pintar();pintarHiggsfield();
    }
    catch(e){el("tools-summary").textContent="No se pudieron leer las herramientas: "+e.message;}
    finally{cargando=false;}
  }
  function pintarHiggsfield(){
    const box=el("higgsfield-settings");box.replaceChildren();
    const title=document.createElement("div");title.className="settings-group-title";title.textContent="Higgsfield · credenciales API";
    const detail=document.createElement("p");detail.className="hint";
    detail.textContent="El modelo local de Matick decide cuándo usar estas herramientas; la generación ocurre en los servidores de Higgsfield y puede consumir créditos. Cada generación facturable requiere tu confirmación, incluso en modo automático. Este MCP no genera efectos de sonido independientes.";
    const status=document.createElement("p");status.className="hint";status.setAttribute("role","status");status.setAttribute("aria-live","polite");
    status.textContent=hfState?.configurada?"Credenciales cifradas en esta PC · cuenta "+(hfState.cuenta||"configurada"):"Sin credenciales guardadas.";
    if(hfState?.error)status.textContent=hfState.error;
    const form=document.createElement("form");form.className="model-actions";
    const key=document.createElement("input");key.type="password";key.name="api_key";key.autocomplete="new-password";key.placeholder="HF_API_KEY";key.setAttribute("aria-label","Higgsfield API key");
    const secret=document.createElement("input");secret.type="password";secret.name="secret";secret.autocomplete="new-password";secret.placeholder="HF_SECRET";secret.setAttribute("aria-label","Higgsfield secret");
    const save=document.createElement("button");save.type="submit";save.className="primary";save.textContent=hfState?.configurada?"Actualizar credenciales":"Guardar credenciales";
    form.append(key,secret,save);
    const actions=document.createElement("div");actions.className="settings-actions";
    const verify=document.createElement("button");verify.type="button";verify.className="ghost";verify.textContent="Verificar conexión";verify.disabled=!hfState?.configurada;
    verify.addEventListener("click",async()=>{verify.disabled=true;status.textContent="Consultando saldo; no se generará contenido…";try{const r=await api("/v1/higgsfield",{accion:"verificar"});status.textContent=r.mensaje||"Credenciales verificadas; no se generó contenido.";}catch(err){status.textContent="No se verificó: "+err.message;}finally{verify.disabled=!hfState?.configurada;}});
    const remove=document.createElement("button");remove.type="button";remove.className="ghost";remove.textContent="Eliminar credenciales";remove.disabled=!hfState?.configurada;
    remove.addEventListener("click",async()=>{if(!confirm("¿Eliminar las credenciales de Higgsfield guardadas en esta PC?"))return;remove.disabled=true;try{await api("/v1/higgsfield",{accion:"eliminar"});hfState={configurada:false,cuenta:""};pintarHiggsfield();await cargar(true);}catch(err){status.textContent="No se eliminaron: "+err.message;remove.disabled=false;}});
    actions.append(verify,remove);
    form.addEventListener("submit",async event=>{event.preventDefault();if(!key.value.trim()||!secret.value.trim()){status.textContent="Escribe HF_API_KEY y HF_SECRET. No se muestran los valores guardados.";return;}save.disabled=true;status.textContent="Guardando cifrado con Windows DPAPI…";try{const result=await api("/v1/higgsfield",{accion:"guardar",api_key:key.value,secret:secret.value});key.value="";secret.value="";hfState=result;pintarHiggsfield();status.textContent="Credenciales guardadas cifradas; los secretos no se vuelven a mostrar.";await cargar(true);}catch(err){status.textContent="No se guardaron: "+err.message;save.disabled=false;}});
    box.append(title,detail,status,form,actions);
  }
  function coincide(h){
    if(filtro==="activas"&&!h.activa)return false;
    if(filtro==="apagadas"&&h.activa)return false;
    if(!consulta)return true;
    return (h.nombre+" "+h.descripcion).toLowerCase().includes(consulta);
  }
  function interruptor(h,etiqueta){
    const b=document.createElement("button");b.type="button";b.className="tool-switch";b.setAttribute("role","switch");
    b.setAttribute("aria-checked",String(h.activa));b.setAttribute("aria-label",etiqueta||((h.activa?"Desactivar ":"Activar ")+h.nombre));
    b.disabled=Boolean(h.bloqueada);if(h.bloqueada)b.title="Guarda primero las credenciales de Higgsfield.";
    b.append(document.createElement("span"));return b;
  }
  function tarjeta(h){
    const c=document.createElement("div");c.className="tool-card"+(h.activa?"":" off");c.dataset.n=h.nombre;c.tabIndex=0;c.setAttribute("role","button");
    c.setAttribute("aria-label",h.nombre+(h.activa?"":" (apagada)")+". Enter para ver detalles");
    const top=document.createElement("div");top.className="tool-top";
    const ic=document.createElement("span");ic.className="tool-icon";ic.textContent=icono(h.nombre);ic.setAttribute("aria-hidden","true");
    const nm=document.createElement("strong");nm.className="tool-name";nm.textContent=h.nombre;
    top.append(ic,nm,interruptor(h));
    const d=document.createElement("p");d.className="tool-desc";d.textContent=h.descripcion||"Sin descripción.";
    const meta=document.createElement("div");meta.className="tool-meta";
    const np=h.parametros.length;
    const t1=document.createElement("span");t1.className="tool-tag";t1.textContent=np+(np===1?" parámetro":" parámetros");
    meta.append(t1);
    if(!h.activa){const t2=document.createElement("span");t2.className="tool-tag apagada";t2.textContent="Apagada";meta.append(t2);}
    c.append(top,d,meta);return c;
  }
  function pintar(){
    if(!data)return;
    el("tools-summary").textContent=data.activas+" de "+data.total+" herramientas activas · las apagadas no se ofrecen al modelo.";
    const f=el("tools-filters");f.replaceChildren();
    for(const [id,txt] of [["todas","Todas"],["activas","Activas"],["apagadas","Apagadas"]]){
      const b=document.createElement("button");b.type="button";b.textContent=txt;b.dataset.f=id;b.setAttribute("aria-pressed",String(filtro===id));f.append(b);
    }
    const cont=el("tools-groups");cont.replaceChildren();
    let visibles=0;
    for(const g of data.grupos){
      const sec=document.createElement("section");sec.className="tools-group";
      const head=document.createElement("div");head.className="tools-group-head";
      const h2=document.createElement("h2");h2.textContent=g.nombre;
      const cnt=document.createElement("span");cnt.className="muted";cnt.textContent=g.herramientas.filter(x=>x.activa).length+" de "+g.herramientas.length+" activas";
      head.append(h2,cnt);
      const desc=document.createElement("p");desc.className="tools-group-desc muted";desc.textContent=g.descripcion;
      sec.append(head,desc);
      if(g.aviso){const notice=document.createElement("p");notice.className="hint";notice.textContent=g.aviso;sec.append(notice);}
      if(g.error){const e=document.createElement("div");e.className="empty";e.textContent="No se pudo leer este conjunto: "+g.error;sec.append(e);}
      const grid=document.createElement("div");grid.className="tools-grid";
      for(const h of g.herramientas.filter(coincide)){grid.append(tarjeta(h));visibles++;}
      if(grid.children.length)sec.append(grid);else if(!g.error){const e=document.createElement("div");e.className="empty";e.textContent="Ninguna herramienta coincide con el filtro.";sec.append(e);}
      cont.append(sec);
    }
    if(data.servidores&&data.servidores.length){
      const sec=document.createElement("section");sec.className="tools-group";
      const h2=document.createElement("h2");h2.textContent="Servidores MCP registrados";
      const p=document.createElement("p");p.className="tools-group-desc muted";
      p.textContent=data.servidores.map(s=>s.nombre+(s.conectado?" (conectado)":s.habilitado?" (habilitado; API bajo demanda)":" (registrado, aún sin conectar)")).join(" · ");
      sec.append(h2,p);cont.append(sec);
    }
    if(detalleTool&&el("tool-detail").open)pintarDetalle(detalleTool);
  }
  async function alternar(nombre,activa){
    const h=buscar(nombre);if(!h)return;
    if(h.bloqueada){aviso("Guarda primero las credenciales de Higgsfield.");return;}
    const antes=h.activa;h.activa=activa;
    data.activas=todas().filter(x=>x.activa).length;pintar();
    try{await api("/v1/herramientas",{accion:"activar",nombre,activa});aviso("«"+nombre+"» "+(activa?"activada":"desactivada"));}
    catch(e){h.activa=antes;data.activas=todas().filter(x=>x.activa).length;pintar();aviso("No se pudo cambiar: "+e.message);}
  }
  async function abrirUbicacion(nombre){
    try{await api("/v1/herramientas",{accion:"abrir_ubicacion",nombre});aviso("Abrí el Explorador con el archivo de «"+nombre+"».");}
    catch(e){aviso("No se pudo abrir la ubicación: "+e.message);}
  }
  // ---- detalles
  function pintarDetalle(nombre){
    const h=buscar(nombre);if(!h)return;detalleTool=nombre;
    el("tool-detail-name").textContent=h.nombre;
    const o=el("tool-detail-origin");o.textContent=h.origen==="mcp"?"MCP · Cursor":"Equipo de Matick";
    el("tool-detail-desc").textContent=h.descripcion||"Sin descripción.";
    const ps=el("tool-detail-params");ps.replaceChildren();
    if(!h.parametros.length){const e=document.createElement("div");e.className="muted";e.textContent="No necesita parámetros.";ps.append(e);}
    for(const p of h.parametros){
      const r=document.createElement("div");r.className="td-param";
      const c=document.createElement("code");c.textContent=p.nombre;if(p.requerido){const q=document.createElement("span");q.className="req";q.textContent="*";q.title="Obligatorio";c.append(q);}
      const d=document.createElement("div");d.textContent=(p.tipo?p.tipo:"")+(p.descripcion?" — "+p.descripcion:"");
      r.append(c,d);ps.append(r);
    }
    el("tool-detail-file").textContent=h.archivo+(h.linea?":"+h.linea:"");
    const sw=el("tool-detail-switch");sw.setAttribute("aria-checked",String(h.activa));sw.disabled=Boolean(h.bloqueada);
    el("tool-detail-state").textContent=h.bloqueada?"Bloqueada: guarda primero las credenciales de Higgsfield.":h.activa?"Activa: el modelo puede usarla":"Apagada: el modelo no puede usarla";
  }
  function abrirDetalle(nombre){pintarDetalle(nombre);const d=el("tool-detail");if(!d.open)d.showModal();}
  el("tool-detail-close").addEventListener("click",()=>el("tool-detail").close());
  el("tool-detail").addEventListener("click",e=>{if(e.target===el("tool-detail"))el("tool-detail").close();});
  el("tool-detail-switch").addEventListener("click",()=>{const h=buscar(detalleTool);if(h)alternar(h.nombre,!h.activa);});
  el("tool-detail-open").addEventListener("click",()=>{if(detalleTool)abrirUbicacion(detalleTool);});
  // ---- menú contextual
  function cerrarMenu(){el("tools-menu").hidden=true;menuTool=null;}
  function abrirMenu(nombre,x,y){
    const h=buscar(nombre);if(!h)return;menuTool=nombre;
    const m=el("tools-menu");m.replaceChildren();
    const t=document.createElement("div");t.className="ctx-title";t.textContent=h.nombre;m.append(t);
    const it=(txt,fn)=>{const b=document.createElement("button");b.type="button";b.setAttribute("role","menuitem");b.textContent=txt;b.addEventListener("click",()=>{cerrarMenu();fn();});m.append(b);return b;};
    it("ℹ  Ver detalles",()=>abrirDetalle(nombre));
    const toggle=it(h.activa?"⏻  Desactivar":"⏻  Activar",()=>alternar(nombre,!h.activa));toggle.disabled=Boolean(h.bloqueada);
    m.append(document.createElement("hr"));
    it("📂  Mostrar ubicación en el Explorador",()=>abrirUbicacion(nombre));
    it("⧉  Copiar nombre",()=>{(navigator.clipboard?navigator.clipboard.writeText(nombre):Promise.reject()).then(()=>aviso("Nombre copiado.")).catch(()=>aviso("No se pudo copiar."));});
    m.hidden=false;
    const w=m.offsetWidth,hh=m.offsetHeight;
    m.style.left=Math.max(8,Math.min(x,innerWidth-w-8))+"px";m.style.top=Math.max(8,Math.min(y,innerHeight-hh-8))+"px";
    m.querySelector("button").focus({preventScroll:true});
  }
  document.addEventListener("click",e=>{if(!e.target.closest("#tools-menu"))cerrarMenu();});
  document.addEventListener("keydown",e=>{if(e.key==="Escape")cerrarMenu();});
  window.addEventListener("blur",cerrarMenu);
  vista.addEventListener("scroll",cerrarMenu,true);
  // ---- eventos de la lista
  const lista=el("tools-groups");
  lista.addEventListener("click",e=>{
    const c=e.target.closest(".tool-card");if(!c)return;
    const n=c.dataset.n;
    if(e.target.closest(".tool-switch")){const h=buscar(n);if(h)alternar(n,!h.activa);return;}
    abrirDetalle(n);
  });
  lista.addEventListener("contextmenu",e=>{const c=e.target.closest(".tool-card");if(!c)return;e.preventDefault();abrirMenu(c.dataset.n,e.clientX,e.clientY);});
  lista.addEventListener("keydown",e=>{
    const c=e.target.closest(".tool-card");if(!c)return;
    if(e.key==="Enter"&&e.target===c){e.preventDefault();abrirDetalle(c.dataset.n);}
    if(e.key===" "&&e.target===c){e.preventDefault();const h=buscar(c.dataset.n);if(h)alternar(h.nombre,!h.activa);}
    if(e.key==="ContextMenu"||(e.shiftKey&&e.key==="F10")){e.preventDefault();const r=c.getBoundingClientRect();abrirMenu(c.dataset.n,r.left+20,r.top+30);}
  });
  el("tools-filters").addEventListener("click",e=>{const b=e.target.closest("button[data-f]");if(!b)return;filtro=b.dataset.f;pintar();});
  el("tools-search").addEventListener("input",e=>{consulta=e.target.value.trim().toLowerCase();pintar();});
  el("tools-refresh").addEventListener("click",()=>cargar(true));
  new MutationObserver(()=>{if(!vista.classList.contains("hidden"))cargar(false);}).observe(vista,{attributes:true,attributeFilter:["class"]});
  if(!vista.classList.contains("hidden"))setTimeout(()=>cargar(false),600);
})();


function cerrarOtrosMenusCompositor(excepto) {
  for (const [boton, panel] of [["home-tools-btn","home-tools-menu"],["home-mcp-btn","home-mcp-menu"],["home-skills-btn","home-skills-menu"]]) {
    if (panel===excepto) continue;
    const menu=$(panel), btn=$(boton); if(menu) menu.hidden=true; if(btn) btn.setAttribute("aria-expanded","false");
  }
}

/* ===== Menú desplegable de herramientas (botón «Herramientas» de Trabajo) ===== */
(function(){
 for(const [boton, panel, esMcp] of [["home-tools-btn","home-tools-menu",false],["home-mcp-btn","home-mcp-menu",true]]) {
  const btn=$(boton),menu=$(panel);if(!btn||!menu)continue;
  let datos=null;
  function colocar(){
    const r=btn.getBoundingClientRect();
    menu.style.left=Math.max(8,Math.min(r.left,innerWidth-menu.offsetWidth-8))+"px";
    const abajo=innerHeight-r.bottom-12;
    if(abajo>=260||abajo>=r.top){menu.style.top=(r.bottom+6)+"px";menu.style.bottom="";menu.style.maxHeight=Math.max(180,abajo)+"px";}
    else{menu.style.top="";menu.style.bottom=(innerHeight-r.top+6)+"px";menu.style.maxHeight=Math.max(180,r.top-12)+"px";}
  }
  function mensaje(texto){menu.replaceChildren();const d=document.createElement("div");d.className="htm-loading";d.textContent=texto;menu.append(d);}
  function contar(){
    const todas=(datos?.grupos||[]).flatMap(g=>g.herramientas).filter(h=>(h.origen==="mcp")===esMcp);
    const c=menu.querySelector(".htm-count");if(c)c.textContent=todas.filter(h=>h.activa).length+" de "+todas.length+" activas";
  }
  function fila(h){
    const row=document.createElement("div");row.className="htm-row";row.title=h.descripcion||"Sin descripción";row.setAttribute("role","menuitemcheckbox");
    const name=document.createElement("span");name.className="htm-name";name.textContent=h.nombre;
    const sw=document.createElement("span");sw.className="htm-check";sw.setAttribute("aria-hidden","true");sw.textContent="✓";
    row.tabIndex=0;
    row.addEventListener("keydown",e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();row.click();}});
    const aplicar=v=>{row.setAttribute("aria-checked",String(v));row.classList.toggle("off",!v);row.classList.toggle("on",!!v);};
    aplicar(!!h.activa);
    row.append(name,sw);
    row.addEventListener("click",async e=>{
      e.stopPropagation();
      const activa=!h.activa;h.activa=activa;aplicar(activa);contar();
      try{await api("/v1/herramientas",{accion:"activar",nombre:h.nombre,activa});}
      catch(err){h.activa=!activa;aplicar(!activa);contar();showMessage("No se pudo cambiar «"+h.nombre+"»: "+err.message);}
    });
    return row;
  }
  function pintar(){
    menu.replaceChildren();
    const head=document.createElement("div");head.className="htm-head";
    const titulo=document.createElement("strong");titulo.textContent=esMcp?"Herramientas MCP":"Herramientas de Matick";
    const cuenta=document.createElement("span");cuenta.className="htm-count";
    head.append(titulo,cuenta);
    const buscar=document.createElement("input");buscar.type="search";buscar.className="htm-search";buscar.placeholder="Buscar herramienta…";
    const cuerpo=document.createElement("div");cuerpo.className="htm-body";
    for(const g of datos.grupos||[]){
      const herramientas=(g.herramientas||[]).filter(h=>(h.origen==="mcp")===esMcp);
      if(!herramientas.length && !(esMcp && g.id==="mcp" && g.error))continue;
      const t=document.createElement("div");t.className="htm-group";t.textContent=g.nombre;t.title=g.descripcion||"";cuerpo.append(t);
      if(g.error){const e=document.createElement("div");e.className="htm-error";e.textContent="No disponible: "+g.error;cuerpo.append(e);}
      for(const h of herramientas)cuerpo.append(fila(h));
    }
    if(!cuerpo.children.length){const vacio=document.createElement("div");vacio.className="htm-loading";vacio.textContent=esMcp?"No hay herramientas MCP disponibles.":"No hay herramientas disponibles.";cuerpo.append(vacio);}
    buscar.addEventListener("input",()=>{const q=buscar.value.trim().toLowerCase();
      cuerpo.querySelectorAll(".htm-row").forEach(r=>{r.hidden=!!q&&!(r.textContent+" "+r.title).toLowerCase().includes(q);});});
    const pie=document.createElement("button");pie.type="button";pie.className="htm-all";pie.textContent="Ver todas en Herramientas →";
    pie.addEventListener("click",()=>{cerrar();view("tools");});
    menu.append(head,buscar,cuerpo,pie);contar();
  }
  async function abrir(){
    menu.hidden=false;btn.setAttribute("aria-expanded","true");
    mensaje("Cargando herramientas…");colocar();
    if(!state.token){mensaje("Conecta Matick para ver las herramientas.");return;}
    try{datos=await api("/v1/herramientas");pintar();colocar();menu.querySelector(".htm-search")?.focus();}
    catch(err){mensaje("No se pudieron cargar: "+err.message);}
  }
  function cerrar(){menu.hidden=true;btn.setAttribute("aria-expanded","false");}
  btn.addEventListener("click",e=>{e.stopPropagation();cerrarOtrosMenusCompositor(menu.id);menu.hidden?abrir():cerrar();});
  menu.addEventListener("click",e=>e.stopPropagation());
  document.addEventListener("click",()=>{if(!menu.hidden)cerrar();});
  document.addEventListener("keydown",e=>{if(e.key==="Escape"&&!menu.hidden){cerrar();btn.focus();}});
  addEventListener("resize",()=>{if(!menu.hidden)colocar();});
 }
})();


/* ===== Habilidades: menú desplegable (Trabajo) + ventana «Administrar habilidades» ===== */
(function(){
  const btn=$("home-skills-btn"),menu=$("home-skills-menu"),dlg=$("skills-dialog");if(!btn||!menu||!dlg)return;
  let datos=null;
  const el=(tag,cls,txt)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(txt!=null)e.textContent=txt;return e;};
  async function cargar(){datos=await api("/v1/habilidades");return datos;}
  async function alternar(h,activa,pintarFn){
    const antes=h.activa;h.activa=activa;pintarFn();
    try{await api("/v1/habilidades",{accion:"activar",nombre:h.nombre,activa});}
    catch(err){h.activa=antes;pintarFn();showMessage("No se pudo cambiar «"+h.nombre+"»: "+err.message);}
  }
  /* ---------- menú desplegable ---------- */
  function colocar(){
    const r=btn.getBoundingClientRect();
    menu.style.left=Math.max(8,Math.min(r.left,innerWidth-menu.offsetWidth-8))+"px";
    const abajo=innerHeight-r.bottom-12;
    if(abajo>=260||abajo>=r.top){menu.style.top=(r.bottom+6)+"px";menu.style.bottom="";menu.style.maxHeight=Math.max(180,abajo)+"px";}
    else{menu.style.top="";menu.style.bottom=(innerHeight-r.top+6)+"px";menu.style.maxHeight=Math.max(180,r.top-12)+"px";}
  }
  function pintarMenu(){
    menu.replaceChildren();
    const head=el("div","htm-head");head.append(el("strong",null,"Habilidades"),el("span","htm-count",datos.activas+" de "+datos.total+" activas"));
    const cuerpo=el("div","htm-body");
    for(const h of datos.habilidades){
      const row=el("div","htm-row");row.tabIndex=0;row.setAttribute("role","menuitemcheckbox");
      row.title=h.valida?(h.descripcion||"Sin descripción"):("No válida: "+h.error);
      const name=el("span","htm-name",h.nombre);const chk=el("span","htm-check","✓");chk.setAttribute("aria-hidden","true");
      row.append(name,chk);
      const pintarFila=()=>{row.classList.toggle("on",!!h.activa);row.classList.toggle("off",!h.activa);row.classList.toggle("invalida",!h.valida);row.setAttribute("aria-checked",String(!!h.activa));
        datos.activas=datos.habilidades.filter(x=>x.activa).length;const c=menu.querySelector(".htm-count");if(c)c.textContent=datos.activas+" de "+datos.total+" activas";};
      pintarFila();
      row.addEventListener("click",e=>{e.stopPropagation();if(!h.valida){abrirAdmin(h.nombre);return;}alternar(h,!h.activa,pintarFila);});
      row.addEventListener("keydown",e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();row.click();}});
      cuerpo.append(row);
    }
    if(!datos.habilidades.length)cuerpo.append(el("div","htm-loading","Aún no hay habilidades. Crea una en Administrar habilidades."));
    const pie=el("button","htm-all","Administrar habilidades");pie.type="button";
    pie.addEventListener("click",()=>{cerrarMenu();abrirAdmin();});
    menu.append(head,cuerpo,pie);
  }
  function mensaje(t){menu.replaceChildren(el("div","htm-loading",t));}
  async function abrirMenu(){
    menu.hidden=false;btn.setAttribute("aria-expanded","true");mensaje("Cargando habilidades…");colocar();
    if(!state.token){mensaje("Conecta Matick para ver las habilidades.");return;}
    try{await cargar();pintarMenu();colocar();}catch(err){mensaje("No se pudieron cargar: "+err.message);}
  }
  function cerrarMenu(){menu.hidden=true;btn.setAttribute("aria-expanded","false");}
  btn.addEventListener("click",e=>{e.stopPropagation();cerrarOtrosMenusCompositor(menu.id);menu.hidden?abrirMenu():cerrarMenu();});
  menu.addEventListener("click",e=>e.stopPropagation());
  document.addEventListener("click",()=>{if(!menu.hidden)cerrarMenu();});
  document.addEventListener("keydown",e=>{if(e.key==="Escape"&&!menu.hidden){cerrarMenu();btn.focus();}});
  addEventListener("resize",()=>{if(!menu.hidden)colocar();});

  /* ---------- ventana «Administrar habilidades» ---------- */
  const lista=$("sk-list"),buscar=$("sk-search"),nueva=$("sk-new-form");
  function pintarAdmin(){
    lista.replaceChildren();
    const q=buscar.value.trim().toLowerCase();
    const filas=datos.habilidades.filter(h=>!q||(h.nombre+" "+h.descripcion).toLowerCase().includes(q));
    $("sk-count").textContent=datos.activas+" de "+datos.total+" activas · guardadas en "+datos.carpeta+" y Habilidades";
    for(const h of filas){
      const card=el("div","sk-card"+(h.valida?"":" invalida"));
      const top=el("div","sk-top");
      const nombre=el("button","sk-name",h.nombre+" ›");nombre.type="button";nombre.title="Ver y editar su SKILL.md";
      top.append(nombre);
      if(!h.valida)top.append(el("span","sk-badge","No válida"));
      top.append(el("span","sk-origin",h.origen));
      const sw=el("button","tool-switch");sw.type="button";sw.setAttribute("role","switch");sw.append(el("span"));
      sw.setAttribute("aria-label","Activar o desactivar "+h.nombre);sw.disabled=!h.valida;
      const pintarSw=()=>{sw.setAttribute("aria-checked",String(!!h.activa));datos.activas=datos.habilidades.filter(x=>x.activa).length;
        $("sk-count").textContent=datos.activas+" de "+datos.total+" activas · guardadas en "+datos.carpeta+" y Habilidades";};
      pintarSw();
      sw.addEventListener("click",()=>alternar(h,!h.activa,pintarSw));
      top.append(sw);
      const desc=el("p","sk-desc",h.valida?h.descripcion:h.error);
      card.append(top,desc);
      nombre.addEventListener("click",()=>editor(card,h));
      lista.append(card);
    }
    if(!filas.length)lista.append(el("p","sk-empty",q?"Ninguna habilidad coincide con «"+buscar.value+"».":"Aún no hay habilidades."));
  }
  async function editor(card,h){
    const abierto=card.querySelector(".sk-editor");if(abierto){abierto.remove();return;}
    const box=el("div","sk-editor");const ta=el("textarea");ta.spellcheck=false;ta.value="Cargando…";ta.disabled=true;
    const acciones=el("div","sk-editor-actions");
    const guardar=el("button","primary","Guardar");guardar.type="button";
    const carpeta=el("button","ghost","Mostrar en el Explorador");carpeta.type="button";
    const estado=el("span","sk-editor-status");
    acciones.append(estado,carpeta,guardar);box.append(ta,acciones);card.append(box);
    try{ta.value=(await api("/v1/habilidades",{accion:"leer",nombre:h.nombre})).contenido;ta.disabled=false;ta.focus();}
    catch(err){ta.value="No se pudo leer: "+err.message;}
    guardar.addEventListener("click",async()=>{
      guardar.disabled=true;estado.textContent="Guardando…";
      try{await api("/v1/habilidades",{accion:"guardar",nombre:h.nombre,contenido:ta.value});estado.textContent="Guardado ✓";
        await cargar();const sigue=card.querySelector(".sk-editor");pintarAdmin();}
      catch(err){estado.textContent="Error: "+err.message;}finally{guardar.disabled=false;}
    });
    carpeta.addEventListener("click",()=>api("/v1/habilidades",{accion:"abrir_ubicacion",nombre:h.nombre}).catch(err=>showMessage(err.message)));
  }
  async function abrirAdmin(foco){
    if(!state.token){showMessage("Conecta Matick para administrar las habilidades.");return;}
    if(!dlg.open)dlg.showModal();
    lista.replaceChildren(el("p","sk-empty","Cargando habilidades…"));
    try{await cargar();pintarAdmin();
      if(foco){const c=[...lista.querySelectorAll(".sk-name")].find(b=>b.textContent.startsWith(foco+" "));c?.scrollIntoView({block:"center"});c?.click();}
      else buscar.focus();}
    catch(err){lista.replaceChildren(el("p","sk-empty","No se pudieron cargar: "+err.message));}
  }
  buscar.addEventListener("input",()=>{if(datos)pintarAdmin();});
  $("sk-refresh").addEventListener("click",()=>abrirAdmin());
  $("sk-folder").addEventListener("click",()=>api("/v1/habilidades",{accion:"abrir_ubicacion"}).catch(err=>showMessage(err.message)));
  $("sk-close").addEventListener("click",()=>dlg.close());
  dlg.addEventListener("click",e=>{if(e.target===dlg)dlg.close();});
  $("sk-new").addEventListener("click",()=>{nueva.hidden=!nueva.hidden;if(!nueva.hidden)$("sk-new-name").focus();});
  $("sk-new-cancel").addEventListener("click",()=>{nueva.hidden=true;});
  nueva.addEventListener("submit",async e=>{
    e.preventDefault();const st=$("sk-new-status");st.textContent="Creando…";
    try{const r=await api("/v1/habilidades",{accion:"crear",nombre:$("sk-new-name").value,descripcion:$("sk-new-desc").value});
      st.textContent="";nueva.reset();nueva.hidden=true;showMessage("Habilidad creada en "+r.archivo);
      const nombre=r.archivo.split(/[\\/]/).slice(-2)[0];await abrirAdmin(nombre);}
    catch(err){st.textContent=err.message;}
  });
  window.matickAdministrarHabilidades=abrirAdmin;
})();


/* ===== Menú lateral: Fijados, Proyectos (carpetas con sus chats) y Conversaciones =====
   Los chats viven en el servidor (datos/conversaciones.sqlite3): Matick los recuerda todos.
   Un proyecto guarda chats e instrucciones; dentro de él, el modelo recibe primero la información del proyecto. */
(function(){
  const cont=$("side-lists"),buscar=$("side-search");if(!cont)return;
  const K={convsViejas:"matick-conversaciones",pinsViejos:"matick-fijados",actual:"matick-conv-actual",plegado:"matick-side-plegado",abiertos:"matick-proy-abiertos",migrado:"matick-convs-migradas-v1"};
  const leer=(k,d)=>{try{return JSON.parse(localStorage.getItem(k))??d;}catch{return d;}};
  const guardarLS=(k,v)=>{try{localStorage.setItem(k,JSON.stringify(v));}catch{}};
  let datos={conversaciones:[],proyectos:[]},plegado=leer(K.plegado,{}),abiertos=new Set(leer(K.abiertos,[])),actual=leer(K.actual,null);
  let pendienteProyecto=null,cargando=null,arrastrando=null;
  const el=(tag,cls,txt)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(txt!=null)e.textContent=txt;return e;};
  const nuevoId=()=>"c"+Date.now().toString(36)+Math.random().toString(36).slice(2,7);
  const proyectoDe=pid=>datos.proyectos.find(p=>p.id===pid)||null;
  const convDe=id=>datos.conversaciones.find(c=>c.id===id)||null;
  const proyectoActual=()=>{const c=convDe(actual);return c?c.proyecto_id:pendienteProyecto;};
  const conv=(cuerpo)=>api("/v1/conversaciones",cuerpo);

  async function cargar(){
    if(!state.token)return;
    if(cargando)return cargando;
    cargando=(async()=>{
      try{
        if(!leer(K.migrado,false)){  // los chats que vivían solo en el navegador pasan al servidor una sola vez
          const viejas=leer(K.convsViejas,[]);
          if(viejas.length){await conv({accion:"importar",conversaciones:viejas});}
          const pins=leer(K.pinsViejos,[]);
          for(const k of pins){
            if(/^p\d+$/.test(k))await conv({accion:"proyecto_fijar",proyecto_id:Number(k.slice(1)),fijado:true}).catch(()=>{});
            else await conv({accion:"fijar",id:k,fijada:true}).catch(()=>{});
          }
          guardarLS(K.migrado,true);
        }
        datos=await api("/v1/conversaciones");
      }catch(err){/* sin conexión: se pinta lo último conocido */}
      finally{cargando=null;}
      pintar();pintarChip();
    })();
    return cargando;
  }
  window.matickConversaciones={recargar:cargar,abrirPorId:id=>{if(id)return abrirConv({id});}};

  // ---- el envío del chat pregunta qué conversación y proyecto están activos ----
  window.matickConvActual=()=>{
    if(!actual){actual=nuevoId();guardarLS(K.actual,actual);}
    const pid=proyectoActual();
    return {id:actual,proyecto_id:pid??null};
  };
  window.matickConvSeleccionada=()=>actual?{id:actual,proyecto_id:proyectoActual()??null}:null;

  // ---- guardar la conversación en el servidor después de cada respuesta ----
  let guardando=Promise.resolve();
  window.addEventListener("matick:chat-updated",()=>{
    if(!state.chat.length||!state.token)return;
    if(!actual){actual=nuevoId();guardarLS(K.actual,actual);}
    const existe=convDe(actual);
    const cuerpo={accion:"guardar",id:actual,titulo:existe?existe.titulo:String(state.chat[0].content||"Conversación").replace(/\s+/g," ").slice(0,60),
      mensajes:state.chat.map(m=>({role:m.role,content:typeof m.content==="string"?m.content:String(m.content),...(m.meta?{meta:m.meta}:{}),...(m.proceso?{proceso:m.proceso}:{})})),
      modo:state.workMode?"trabajo":"chat"};
    if(!existe)cuerpo.proyecto_id=pendienteProyecto??null;
    guardando=guardando.then(()=>conv(cuerpo)).then(()=>{if(!existe)pendienteProyecto=null;return cargar();}).catch(err=>showMessage("No se pudo guardar el chat: "+err.message));
  });
  $("clear-chat")?.addEventListener("click",()=>{  // «Nueva conversación» sigue dentro del mismo proyecto
    const pid=proyectoActual();actual=null;guardarLS(K.actual,null);pendienteProyecto=pid??null;pintar();pintarChip();
  });
  $("new-task")?.addEventListener("click",()=>{actual=null;pendienteProyecto=null;guardarLS(K.actual,null);pintarChip();});

  async function abrirConv(c){
    let completa;
    try{completa=await api("/v1/conversaciones?id="+encodeURIComponent(c.id));}
    catch(err){showMessage("No se pudo abrir el chat: "+err.message);return;}
    $("clear-chat")?.click();                       // limpia chat y controles con el flujo normal
    actual=c.id;pendienteProyecto=null;guardarLS(K.actual,actual);
    view("chat",(completa.modo||c.modo)==="trabajo");   // vuelve en el modo en que se usó: Chat o Trabajo
    for(const m of completa.mensajes||[]){state.chat.push({role:m.role,content:m.content,...(m.meta?{meta:m.meta}:{}),...(m.proceso?{proceso:m.proceso}:{})});chatBubble(m.role,m.content,[],null,m.proceso||null,false,m.meta||null);}
    bajarSiSigue($("conversation"),true);
    $("chat-stats").textContent=(completa.mensajes||[]).length+" mensajes recuperados"+(completa.proyecto_id!=null&&proyectoDe(completa.proyecto_id)?" · proyecto «"+proyectoDe(completa.proyecto_id).titulo+"»":"");
    pintar();pintarChip();
  }
  function nuevoChatEn(pid,modo){
    modo=modo||(state.workMode?"trabajo":"chat");
    $("clear-chat")?.click();
    actual=null;guardarLS(K.actual,null);pendienteProyecto=pid;
    if(pid!=null){abiertos.add(pid);guardarLS(K.abiertos,[...abiertos]);}
    if(modo==="trabajo"){view("workspace");$("home-prompt")?.focus();}   // Trabajo: herramientas, visión y archivos
    else{view("chat",false);$("prompt")?.focus();}
    pintar();pintarChip();
    $("chat-stats").textContent=(pid!=null?(modo==="trabajo"?"Nuevo trabajo":"Nuevo chat")+" en el proyecto «"+(proyectoDe(pid)?.titulo||"")+"»":"Nueva conversación");
  }

  // ---- etiqueta del proyecto sobre el chat ----
  function pintarChip(){
    const p=proyectoDe(proyectoActual());
    for(const [vistaId,chipId] of [["view-chat","proyecto-chip"],["view-workspace","proyecto-chip-trabajo"]]){
      const vista=$(vistaId);if(!vista)continue;
      let chip=$(chipId);
      if(!chip){
        chip=el("div","proyecto-chip");chip.id=chipId;
        if(vistaId==="view-chat"){const ancla=vista.querySelector(".section-heading");ancla?ancla.after(chip):vista.prepend(chip);}
        else{const centro=vista.querySelector(".home-center")||vista;const form=centro.querySelector("#home-form");form?form.before(chip):centro.prepend(chip);}
      }
      chip.replaceChildren();chip.hidden=!p;if(!p)continue;
      const c=convDe(actual);
      chip.append(el("span","proyecto-chip-ico","📁"),el("span",null,"Proyecto: "),el("strong",null,p.titulo));
      chip.append(el("small",null,(c?" · «"+c.titulo.slice(0,40)+"»":" · chat nuevo")+(p.instrucciones?" · con instrucciones":"")));
      const modos=el("div","proyecto-modos");modos.setAttribute("role","group");modos.setAttribute("aria-label","Modo de este chat");
      for(const [m,txt] of [["chat","💬 Chat"],["trabajo","⚙ Trabajo"]]){
        const b=el("button","proyecto-modo"+((m==="trabajo")===!!state.workMode?" activo":""),txt);b.type="button";
        b.setAttribute("aria-pressed",String((m==="trabajo")===!!state.workMode));
        b.addEventListener("click",()=>{  // mismo chat y mismo proyecto, otro modo
          if(m==="trabajo"){if(state.chat.length)view("chat",true);else view("workspace");}else view("chat",false);
          pintarChip();
        });
        modos.append(b);
      }
      const b1=el("button","ghost","Instrucciones");b1.type="button";b1.addEventListener("click",()=>editarInstrucciones(p));
      const b2=el("button","ghost","Sacar de este proyecto");b2.type="button";
      b2.addEventListener("click",async()=>{
        if(convDe(actual)){await mover(actual,null);}else{pendienteProyecto=null;pintarChip();}
      });
      chip.append(modos,b1,b2);
    }
    const c=convDe(actual);
    window.dispatchEvent(new CustomEvent("matick:conv-info",{detail:{titulo:c?.titulo||"",proyecto:p?.titulo||"",modo:state.workMode?"trabajo":"chat"}}));
  }
  document.querySelectorAll(".mode-tab").forEach(b=>b.addEventListener("click",()=>setTimeout(pintarChip,0)));

  // ---- acciones ----
  async function mover(id,pid){
    try{await conv({accion:"mover",id,proyecto_id:pid});
      if(pid!=null){abiertos.add(pid);guardarLS(K.abiertos,[...abiertos]);}
      showMessage(pid==null?"Chat sacado del proyecto.":"Chat movido a «"+(proyectoDe(pid)?.titulo||"")+"».");await cargar();}
    catch(err){showMessage("No se pudo mover: "+err.message);}
  }
  async function crearProyecto(){
    const nombre=await pedirTexto("Nuevo proyecto","Nombre del proyecto","",120);if(!nombre)return;
    try{const r=await conv({accion:"proyecto_crear",titulo:nombre});abiertos.add(r.id);guardarLS(K.abiertos,[...abiertos]);
      await cargar();refreshTasks?.();showMessage("Proyecto «"+nombre+"» creado. Agrégale instrucciones o un chat nuevo.");
      editarInstrucciones(proyectoDe(r.id));}
    catch(err){showMessage("No se pudo crear: "+err.message);}
  }
  function pedirTexto(titulo,etiqueta,valor,max,multilinea=false,ayuda=""){
    return new Promise(resolve=>{
      const d=el("dialog","proy-dialog");d.setAttribute("aria-label",titulo);
      const f=el("form");f.method="dialog";
      f.append(el("h3",null,titulo));
      if(ayuda)f.append(el("p","hint",ayuda));
      const lab=el("label","proy-label",etiqueta);
      const inp=multilinea?el("textarea","proy-input"):el("input","proy-input");
      if(multilinea)inp.rows=9;inp.maxLength=max;inp.value=valor||"";lab.append(inp);f.append(lab);
      const fila=el("div","settings-actions");const ok=el("button","primary","Guardar");ok.value="ok";const no=el("button","ghost","Cancelar");no.value="no";no.type="button";
      no.addEventListener("click",()=>d.close("no"));fila.append(no,ok);f.append(fila);d.append(f);document.body.append(d);
      d.addEventListener("close",()=>{const v=d.returnValue==="ok"?inp.value.trim():null;d.remove();resolve(v);});
      d.showModal();inp.focus();
    });
  }
  async function editarInstrucciones(p){
    if(!p)return;
    const v=await pedirTexto("Instrucciones de «"+p.titulo+"»","Qué debe saber Matick en todos los chats de este proyecto",p.instrucciones||"",6000,true,
      "Ejemplo: objetivo, datos fijos, tono, archivos o carpetas importantes. Se comparten con todos los chats del proyecto junto con lo que se haya hablado en ellos.");
    if(v===null)return;
    try{await conv({accion:"proyecto_instrucciones",proyecto_id:p.id,instrucciones:v});showMessage("Instrucciones guardadas.");await cargar();}
    catch(err){showMessage("No se pudo guardar: "+err.message);}
  }

  // ---- menú «⋯» (y clic derecho) ----
  let pop=null;
  function cerrarPop(){pop?.remove();pop=null;}
  document.addEventListener("click",cerrarPop);
  document.addEventListener("keydown",e=>{if(e.key==="Escape")cerrarPop();});
  function opciones(x,y,item){
    cerrarPop();pop=el("div","side-pop");pop.setAttribute("role","menu");
    const add=(txt,fn,clase)=>{const b=el("button",clase||"",txt);b.type="button";b.setAttribute("role","menuitem");b.addEventListener("click",e=>{e.stopPropagation();cerrarPop();fn();});pop.append(b);};
    if(item.tipo==="conv"){
      const c=item.c;
      add(c.fijada?"📌  Desfijar":"📌  Fijar",async()=>{await conv({accion:"fijar",id:c.id,fijada:!c.fijada}).catch(e=>showMessage(e.message));cargar();});
      add("✎  Renombrar",()=>renombrar(item));
      const otros=datos.proyectos.filter(p=>p.id!==c.proyecto_id);
      if(otros.length){pop.append(el("div","side-pop-label","Mover a proyecto"));for(const p of otros.slice(0,12))add("📁  "+p.titulo,()=>mover(c.id,p.id),"sub");}
      if(c.proyecto_id!=null)add("↩  Sacar del proyecto",()=>mover(c.id,null));
      add("＋  Nuevo proyecto con este chat",async()=>{const n=await pedirTexto("Nuevo proyecto","Nombre del proyecto","",120);if(!n)return;
        try{const r=await conv({accion:"proyecto_crear",titulo:n});await mover(c.id,r.id);refreshTasks?.();}catch(e){showMessage(e.message);}});
      add("🗑  Eliminar",async()=>{if(!confirm("¿Eliminar el chat «"+c.titulo+"»? No se puede deshacer."))return;
        await conv({accion:"eliminar",id:c.id}).catch(e=>showMessage(e.message));if(actual===c.id){actual=null;guardarLS(K.actual,null);}cargar();},"peligro");
    }else{
      const p=item.p;
      add("💬  Nuevo chat aquí",()=>nuevoChatEn(p.id,"chat"));
      add("⚙  Nuevo trabajo aquí",()=>nuevoChatEn(p.id,"trabajo"));
      add("📝  Instrucciones del proyecto",()=>editarInstrucciones(p));
      add(p.fijado?"📌  Desfijar":"📌  Fijar",async()=>{await conv({accion:"proyecto_fijar",proyecto_id:p.id,fijado:!p.fijado}).catch(e=>showMessage(e.message));cargar();});
      add("✎  Renombrar",()=>renombrar(item));
      add("▣  Ver en Mis trabajos",()=>window.matickAbrirTrabajos?.(p.id));
      add("🗑  Eliminar proyecto",async()=>{if(!confirm("¿Eliminar el proyecto «"+p.titulo+"»? Sus "+p.chats+" chats NO se borran: pasan a Conversaciones."))return;
        try{await conv({accion:"proyecto_eliminar",proyecto_id:p.id});refreshTasks?.();await cargar();}catch(e){showMessage(e.message);}},"peligro");
    }
    document.body.append(pop);
    pop.style.left=Math.max(8,Math.min(x,innerWidth-pop.offsetWidth-8))+"px";pop.style.top=Math.max(8,Math.min(y,innerHeight-pop.offsetHeight-8))+"px";
    pop.addEventListener("click",e=>e.stopPropagation());
    pop.querySelector("button")?.focus();
  }
  function renombrar(item){
    const row=cont.querySelector('[data-key="'+item.key+'"]');if(!row)return;
    const inp=el("input","side-rename");inp.value=item.titulo;inp.maxLength=120;
    const nombre=row.querySelector(".side-name");nombre.replaceWith(inp);inp.focus();inp.select();
    let hecho=false;
    const fin=async ok=>{
      if(hecho)return;hecho=true;const nuevo=inp.value.trim();
      if(!ok||!nuevo||nuevo===item.titulo){pintar();return;}
      try{
        if(item.tipo==="conv")await conv({accion:"renombrar",id:item.c.id,titulo:nuevo});
        else{await conv({accion:"proyecto_renombrar",proyecto_id:item.p.id,titulo:nuevo});refreshTasks?.();}
      }catch(err){showMessage("No se pudo renombrar: "+err.message);}
      cargar();
    };
    inp.addEventListener("keydown",e=>{if(e.key==="Enter"){e.preventDefault();fin(true);}if(e.key==="Escape"){e.preventDefault();fin(false);}});
    inp.addEventListener("blur",()=>fin(true));
    inp.addEventListener("click",e=>e.stopPropagation());
  }

  // ---- arrastrar chats a un proyecto o fuera de él ----
  function zonaSoltar(nodo,pid){
    nodo.addEventListener("dragover",e=>{if(!arrastrando)return;e.preventDefault();e.dataTransfer.dropEffect="move";nodo.classList.add("soltar");});
    nodo.addEventListener("dragleave",()=>nodo.classList.remove("soltar"));
    nodo.addEventListener("drop",e=>{e.preventDefault();nodo.classList.remove("soltar");const id=arrastrando;arrastrando=null;
      const c=convDe(id);if(c&&c.proyecto_id!==pid)mover(id,pid);});
  }

  // ---- pintar ----
  function filaConv(c,anidada){
    const item={tipo:"conv",key:c.id,titulo:c.titulo||"Conversación",c};
    const row=el("div","side-item"+(anidada?" anidado":"")+(c.id===actual?" activo":""));row.dataset.key=item.key;row.tabIndex=0;row.title=c.titulo;
    row.draggable=true;
    row.addEventListener("dragstart",e=>{arrastrando=c.id;e.dataTransfer.effectAllowed="move";e.dataTransfer.setData("text/plain",c.id);row.classList.add("arrastrando");});
    row.addEventListener("dragend",()=>{arrastrando=null;row.classList.remove("arrastrando");cont.querySelectorAll(".soltar").forEach(n=>n.classList.remove("soltar"));});
    const ico=el("span","side-ico",c.fijada?"📌":(c.modo==="trabajo"?"⚙":"💬"));ico.title=c.modo==="trabajo"?"Trabajo":"Chat";
    const name=el("span","side-name",item.titulo);
    const mas=el("button","side-more","⋯");mas.type="button";mas.setAttribute("aria-label","Opciones de «"+item.titulo+"»");
    mas.addEventListener("click",e=>{e.stopPropagation();const r=mas.getBoundingClientRect();opciones(r.left,r.bottom+4,item);});
    row.addEventListener("contextmenu",e=>{e.preventDefault();opciones(e.clientX,e.clientY,item);});
    row.addEventListener("click",()=>abrirConv(c));
    row.addEventListener("keydown",e=>{if(e.key==="Enter")abrirConv(c);if(e.key==="F2")renombrar(item);});
    row.append(ico,name,mas);return row;
  }
  function bloqueProyecto(p,q){
    const caja=el("div","side-proyecto");
    const item={tipo:"proy",key:"p"+p.id,titulo:p.titulo,p};
    const chats=datos.conversaciones.filter(c=>c.proyecto_id===p.id&&(!q||c.titulo.toLowerCase().includes(q)));
    const abierto=abiertos.has(p.id)||(q&&chats.length>0)||(proyectoActual()===p.id);
    const row=el("div","side-item proyecto"+(proyectoActual()===p.id?" en-proyecto":""));row.dataset.key=item.key;row.tabIndex=0;row.title=p.titulo+(p.instrucciones?"\n\nInstrucciones: "+p.instrucciones.slice(0,200):"");
    row.setAttribute("aria-expanded",String(!!abierto));
    const flecha=el("span","side-flecha",abierto?"▾":"▸");
    const ico=el("span","side-ico",p.fijado?"📌":"📁");
    const name=el("span","side-name",p.titulo);
    const n=el("span","side-count",String(p.chats||0));
    const nuevo=el("button","side-more side-add","＋");nuevo.type="button";nuevo.title="Nuevo chat en este proyecto";nuevo.setAttribute("aria-label","Nuevo chat en «"+p.titulo+"»");
    nuevo.addEventListener("click",e=>{e.stopPropagation();nuevoChatEn(p.id);});
    const mas=el("button","side-more","⋯");mas.type="button";mas.setAttribute("aria-label","Opciones del proyecto «"+p.titulo+"»");
    mas.addEventListener("click",e=>{e.stopPropagation();const r=mas.getBoundingClientRect();opciones(r.left,r.bottom+4,item);});
    const alternar=()=>{abiertos.has(p.id)?abiertos.delete(p.id):abiertos.add(p.id);guardarLS(K.abiertos,[...abiertos]);pintar();};
    row.addEventListener("click",alternar);
    row.addEventListener("keydown",e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();alternar();}if(e.key==="F2")renombrar(item);});
    row.addEventListener("contextmenu",e=>{e.preventDefault();opciones(e.clientX,e.clientY,item);});
    row.append(flecha,ico,name,n,nuevo,mas);caja.append(row);
    zonaSoltar(row,p.id);
    if(abierto){
      const hijos=el("div","side-hijos");
      if(pendienteProyecto===p.id&&!actual){const r=el("div","side-item anidado activo nuevo");r.append(el("span","side-ico","✨"),el("span","side-name",(state.workMode?"Trabajo":"Chat")+" nuevo (escribe para guardarlo)"));hijos.append(r);}
      for(const c of chats.filter(c=>!c.fijada||q))hijos.append(filaConv(c,true));
      const fijadosAqui=chats.filter(c=>c.fijada&&!q).length;
      if(!chats.length&&pendienteProyecto!==p.id)hijos.append(el("p","side-vacio anidado","Sin chats. Arrastra uno aquí o crea uno nuevo."));
      else if(fijadosAqui)hijos.append(el("p","side-vacio anidado",fijadosAqui+" fijado(s) arriba en Fijados."));
      const botones=el("div","side-nuevos");
      const addC=el("button","side-nuevo-chat","＋ Chat");addC.type="button";addC.title="Nuevo chat en este proyecto";addC.addEventListener("click",()=>nuevoChatEn(p.id,"chat"));
      const addT=el("button","side-nuevo-chat","＋ Trabajo");addT.type="button";addT.title="Nuevo trabajo (con herramientas) en este proyecto";addT.addEventListener("click",()=>nuevoChatEn(p.id,"trabajo"));
      botones.append(addC,addT);hijos.append(botones);caja.append(hijos);zonaSoltar(hijos,p.id);
    }
    return caja;
  }
  function cabecera(id,titulo,extra){
    const h=el("div","side-head-fila");
    const b=el("button","side-head");b.type="button";b.setAttribute("aria-expanded",String(!plegado[id]));
    b.append(el("span",null,titulo),el("span","side-caret","▾"));
    b.addEventListener("click",()=>{plegado[id]=!plegado[id];guardarLS(K.plegado,plegado);pintar();});
    h.append(b);if(extra)h.append(extra);return h;
  }
  function pintar(){
    const q=(buscar?.value||"").trim().toLowerCase();
    const coincide=t=>!q||String(t||"").toLowerCase().includes(q);
    cont.replaceChildren();
    if(!state.token){cont.append(el("p","side-vacio","Conecta para ver tus proyectos y chats."));return;}
    // Fijados
    const fp=datos.proyectos.filter(p=>p.fijado&&(coincide(p.titulo)||datos.conversaciones.some(c=>c.proyecto_id===p.id&&coincide(c.titulo))));
    const fc=datos.conversaciones.filter(c=>c.fijada&&coincide(c.titulo));
    if(fp.length||fc.length){
      const s=el("div","side-section");s.append(cabecera("fijados","Fijados"));
      if(!plegado.fijados){for(const p of fp)s.append(bloqueProyecto(p,q));for(const c of fc)s.append(filaConv(c,false));}
      cont.append(s);
    }
    // Proyectos
    const sp=el("div","side-section");
    const mas=el("button","side-head-add","＋");mas.type="button";mas.title="Nuevo proyecto";mas.setAttribute("aria-label","Nuevo proyecto");mas.addEventListener("click",crearProyecto);
    sp.append(cabecera("proyectos","Proyectos",mas));
    if(!plegado.proyectos){
      const lista=datos.proyectos.filter(p=>!p.fijado&&(coincide(p.titulo)||datos.conversaciones.some(c=>c.proyecto_id===p.id&&coincide(c.titulo))));
      if(!lista.length&&!fp.length)sp.append(el("p","side-vacio",q?"Ningún proyecto coincide.":"Sin proyectos. Crea uno con ＋."));
      for(const p of lista)sp.append(bloqueProyecto(p,q));
    }
    cont.append(sp);
    // Conversaciones sueltas
    const sc=el("div","side-section");sc.append(cabecera("conversaciones","Conversaciones"));
    zonaSoltar(sc.firstElementChild,null);
    if(!plegado.conversaciones){
      const sueltas=datos.conversaciones.filter(c=>c.proyecto_id==null&&!c.fijada&&coincide(c.titulo));
      if(!sueltas.length)sc.append(el("p","side-vacio",q?"Ningún chat coincide.":"Tus chats aparecerán aquí."));
      for(const c of sueltas)sc.append(filaConv(c,false));
    }
    cont.append(sc);
  }
  buscar?.addEventListener("input",pintar);
  window.addEventListener("matick:tasks",()=>cargar());
  const dialogo=$("comandos"), filtro=$("buscar-comando"), resultados=$("acciones-comando");
  function nuevaConversacion(){
    nuevoChatEn(proyectoActual(), state.workMode ? "trabajo" : "chat");
  }
  function abrirControl(selector){
    if(state.view!=="chat" && state.view!=="workspace")view(state.workMode && !state.chat.length ? "workspace" : "chat",state.workMode);
    document.querySelector("#view-"+state.view+" "+selector)?.click();
  }
  const acciones=[
    ["Nueva conversación", nuevaConversacion],
    ["Nuevo trabajo", ()=>$("new-task").click()],
    ["Feeds y novedades", ()=>window.matickAbrirTrabajos()],
    ["Mis trabajos", ()=>window.matickAbrirTrabajos(null,{expandirTrabajos:true})],
    ["Abrir Chat", ()=>view("chat",false)],
    ["Abrir Trabajo", ()=>state.chat.length ? view("chat",true) : view("workspace")],
    ["Modelos y descargas", ()=>view("models")],
    ["Elegir esfuerzo y modelo por nivel", ()=>abrirControl(".esf-boton")],
    ["Permisos y aprobación", ()=>abrirControl(".aprob-boton")],
    ["Motores de inferencia", ()=>view("motors")],
    ["Herramientas MCP", ()=>view("tools")],
    ["Gemini Studio · Gemini 4, Deep Research, Imagen y Voz", ()=>view("gemini")],
    ["Reversa Studio · Descompilar y clonar apps", ()=>view("reversa")],
    ["Creador de Juegos 3D · Blender + Música + Voces + NPCs IA", ()=>view("juegos-studio")],
    ["Habilidades", ()=>window.matickAdministrarHabilidades()],
    ["Conocimiento RAG", ()=>view("rags")],
    ["Configuración", ()=>view("settings")]
  ];
  const normalizar=t=>t.normalize("NFD").replace(/[̀-ͯ]/g,"").toLowerCase();
  function pintarComandos(){
    resultados.replaceChildren();
    const consulta=normalizar(filtro.value.trim());
    function grupo(nombre,opciones){
      const visibles=opciones.filter(([titulo])=>normalizar(titulo).includes(consulta));
      if(!visibles.length)return;
      resultados.append(el("h3",null,nombre));
      for(const [titulo,ejecutar] of visibles){
        const b=el("button","comando",titulo);
        b.type="button";
        b.addEventListener("click",evento=>{
          evento.stopPropagation();
          dialogo.close();
          if(document.body.classList.contains("v-cajon"))document.querySelector(".v-velo")?.click();
          ejecutar();
        });
        resultados.append(b);
      }
    }
    grupo("Acciones",state.token ? [...acciones,["Nuevo proyecto",crearProyecto]] : acciones);
    grupo("Empezar un trabajo en un proyecto",datos.proyectos.map(p=>[p.titulo,()=>nuevoChatEn(p.id,"trabajo")]));
    grupo("Conversaciones",datos.conversaciones.map(c=>[c.titulo||"Sin título",()=>abrirConv(c)]));
    if(!resultados.childElementCount)resultados.append(el("p",null,"Sin resultados."));
  }
  function abrirComandos(){
    if(dialogo.open)return;
    filtro.value="";
    pintarComandos();
    dialogo.showModal();
    filtro.focus();
  }
  $("nuevo-hilo").addEventListener("click",()=>{
    if(document.body.classList.contains("v-cajon"))document.querySelector(".v-velo")?.click();
    nuevaConversacion();
  });
  for(const id of ["abrir-comandos","menu-global"])$(id).addEventListener("click",abrirComandos);
  $("cerrar-comandos").addEventListener("click",()=>dialogo.close());
  filtro.addEventListener("input",pintarComandos);
  dialogo.addEventListener("keydown",e=>{
    if(e.key==="Escape"){e.preventDefault();dialogo.close();return;}
    const filas=[...resultados.querySelectorAll("button")];
    if(!filas.length||e.isComposing)return;
    if(e.key==="Enter"&&e.target===filtro){e.preventDefault();filas[0].click();return;}
    if(!["ArrowDown","ArrowUp"].includes(e.key))return;
    e.preventDefault();
    const i=filas.indexOf(document.activeElement);
    filas[e.key==="ArrowDown" ? (i+1)%filas.length : (i<1 ? filas.length-1 : i-1)].focus();
  });
  document.addEventListener("keydown",e=>{
    if(!(e.ctrlKey||e.metaKey)||e.shiftKey||e.altKey||document.querySelector("dialog[open]"))return;
    const tecla=e.key.toLowerCase();
    if(tecla!=="k"&&tecla!=="n")return;
    e.preventDefault();
    if(!e.repeat){if(tecla==="k")abrirComandos();else nuevaConversacion();}
  });
  window.matickConversaciones.nuevoTrabajo=id=>nuevoChatEn(id,"trabajo");
  window.matickConversaciones.abrir=abrirConv;
  // Opciones secundarias de la barra lateral.
  const navHead=$("side-tools-head"),nav=$("side-tools-nav");
  if(navHead&&nav){
    const aplicar=()=>{nav.hidden=plegado.herramientas ?? true;navHead.setAttribute("aria-expanded",String(!nav.hidden));};
    navHead.addEventListener("click",()=>{plegado.herramientas=!nav.hidden;guardarLS(K.plegado,plegado);aplicar();});
    aplicar();
  }
  pintar();
  const esperar=setInterval(()=>{if(state.token){clearInterval(esperar);cargar();}},500);
})();


/* ===== «Feeds» arriba + «Mis trabajos» minimizado abajo ===== */
(()=>{
  const dlg=$("tasks-dialog");if(!dlg)return;
  const IDEAS_CACHE_INICIAL={"https://huggingface.co/blog/nvidia/simready-assets-robot-pick-and-place":{"titulo":"Construya una simulación de robot Pick-and-Place con SimReady Assets","fuente":"Hugging Face","fecha":"2026-11-13T18:00:39+00:00","icono":"🤗","extracto":"Este tutorial muestra una tarea de recogida y colocación de latas de bebidas que utiliza el brazo UR17G, la pinza Robotiq 2F-140 y la lata de bebidas para componer una escena en Isaac Sim, comprobar su comportamiento y ejecutar un ejemplo de recogida y colocación con controles generados por agentes.","imagenes":["https://cdn-uploads.huggingface.co/production/uploads/6abfe9e7d7cf09a9b38ef308/HFZWtQ2i9VN_agjeUw2HB.gif","https://cdn-uploads.huggingface.co/production/uploads/6abfe9e7d7cf09a9b38ef308/J7YL_C3mUh7MWUNJ_pVtN.png"],"imagenes_b64":["data:image/webp;base64,UklGRi4kAABXRUJQVlA4ICIkAABwpQCdASrOAQQBPnk2mEkkoqIkI5Dr+JAPCWNu/ELMTdWrZP1/ZTyn7czt+u/VecbsJ+w8p74/vhf8H1KeYZ/fvPV/0PVR/b/Q3563qO/2nozen76yHoq9NN/cclJe7/kOkW+E7p2G/6jwK6fv188WfzX9b/Y/1I/6D4E/2F8CXZv87+xPsF+0P179f/cAm1/0Wkj078I48d4N9RT+b/8MkEYvLVXwiGPaegyUgbDBMfWSecfqh3qMeD35B4QzrVJC/tCOSatbIQmc8HqxPcrss5PCSswpljDE3A15RzYxI5tiE89KDFPc7FeKE+feIUy3gqAYVsbzOvhanrSfKpjuZyy3Nnu50cOE4/giQ7n6bY9cezgKI9ug8P42KHsLsivn+GWJRW3hC7qkmRovDjK4vbaKme9VSfXxlm/1ccsLfN/S6kQ31rCElA6dFfLdMzH91A+rE7BaS/EXbAU/AfsjVo5YKIRd8kLDudugY0Ll8lIsQsmj620Nbfqbz04k2O0GSVZyvsAsi28tZuTY1ANd9DQCu4mF+eY04wxX1OfNuvvNY1wszWregqP/NjLUqN8jVOniXVe/+TJfARkvWzfyZl2liJF/FlixsFEea8plxXHBVriXJNd9l9UqpVQHi26osZohOpn3YmCBYM5VrXss0Xl2KitWyBesbrVw2yxSs/AxlYQ62vULIFH8X6qiNcos7E5uKlfZQ/+cspA2w60CG0ENhF9w686sBJYWbRHRdTqg64F8AW6Jo3M+YGNeMqMwDdhZQU1KGGuHpafqekVKXJfr38huaSYjk9xwC7XNxj56H6uDCYxvqfe6qqN9K82HnFH4ftKiiNG5jHjMib3I6l8uYwjE2KGtURn8yyomNbDIOESFgEOvXMgbx0ee6fP8coJkOmdvzVesQDYq5QAox/H07dIpnIYbQMOoXWi4SBj4QViOGPy6foq5v3qLOY4HRtHUBI2P9b3Morha936immpuOBHFqqNtNUN06vtkPX57cU+fLkzubpgIOTGTnw7ScpCjXzgqqHq+TUjBCSWmmGcyTshhRlPF6Y9RX5BwVY02NtHpl5godWb2tZKLvegtli103ztzdj7/PFTMfetzsaI6FejmBSz3s+gbrn6PKz8yjXjjEVA11uSXRDyQFMr/UR0Tzd+3ILOL1skBkkLbb6mZjR1svcfgs4uj9GZ0VL/7Hmc7pi/3SgwlBIKpSiSxDume53M8M84hBiB+Z9Tvz5wuTv28vbVVNJ8wdivW98mEkqsqBPrDc5Dxmten6QKziv6xPziH70PJpjm/yPulEKpIlpbQTwk5nsJ3wTcqYQxPrqtDVM3fixrEHxsKUdRGHGHgso/1SxBlErpSmkON0Rtjf4eFcokKCwilNJmmAiUuH1iqlWKk6GqK0Dq15/bu/bXMPyX2TzzEm+hzZGM6B44T0tRDGGlxRy5LYEp87n8uMiwG5Oaa/OoQ+/D6hiGBu8C5btUx1qPw5zjS+3IblDA5w53lhv7rbgiwmxhf/+4eP/wdX/+q91g0oe5gKu0utwE/yRkUGKKCTyLBgcLKksjx6dvVRxvo/UPCH///0Uyf/voO1B+3ynDi2teL4D1zWW/RnmXY09mA9iFUVKH/8uVHf/VV//81oDLV1EGRdLmuE0NtjDCTpD1WUnWhHQIE9c56tfn8R03XNWv/eVf//Inv/+8+ycbqO9dLLHa1EEgehiUprZ9S0kbYsfZq7gg1whEgHR7pj1Txo/6ytJVeW3zw9mH/TRZj7c1IYOAFBxIIlAAA6cXaxHW3gkprhUuA0divpstHUWttu5peHJFfflPGvUXp7uk5MMXkeNGs5jQyvtysFcWgnukk58Oj//hVcAG/bgB8ThZo+I9XWU1YaMNR3GiAyaq99h74FcijoD88elilWMSvVNCj6uFZxq4Cv3RRKiU0SxEq0PEZAkB/R7CR6NimvYvdrjt8UW+eg4qDJcYNTp/wGwAc3if5kYx7tcZrT0dVE4plv9gb8W0qg5CKO5h3XhBa9Vv9mdbCaJqFlRaUvZaLZpK4GhU5nUVKtrpyIk5oISXlEmwYjZXx+xI61DIJKxbyRdFMaSPlt3bUyHvVaTJdr1BHaHhh5igjeM7qfFpMr8FCrua1DT6anYwtTxETZmHwWqK9AX+54tpMkdKr85YAwUgN8PNzwfIXJac0PcMqs0gTQxrZ2PTIzpbVC3DMH+zb+fdDVGmxli9O5HYSsKcadEx23uFd0utdDOlLrPMJCs2gF1l77HEJlsCMUaouWilIFs2E9dSI4HF7fDwG1Tv13OOVph2PMjWNDVfV0AVNq7eyWEhAjOyp6tFmt2HjxDrJFGzgeVci2I98qqTrZoN9vqmQ/Nz+azh3vf3CsORFnBCHteDx6+argH72W2gT7CZ3aEUIBnlcFSRRVkmiyD/veaw+WqmRr3bY4OtBiXHENPAi+q9+SycFb0DU8sm2ku94w8AwbCU5GI47x4DcgFtuzqyEsS3YN/akU3LvLHHqcw9lzwP1ln6gfRBG1DKDFu9R3H+xP0bp4lvYcvRhBXIovdhK+XeQWZaIgrJGz51roIQnjKUGfZwfAEYrMAZsaUrsSBd4skg9hZObRDIFhtc/ycr0Szvk06DIez6a3x/Y0hCysan/9DejkV8vvbAKRtzJ8d+24GfMVyu9sf+/pGIsS8A9mupsDutgK2DnPRZQUrh2I+zB3p9Uvqu39NS9xBVHRh/TAa3f0+6a5qu9FP+d7SODkrEQ+rv2G/Px9loEyEUcmu4WQNWrXllEH61rR/aZegZ1a7ZH+zqUCQgemVrmadTFmVyK7iuTTQeE9r+r8uKgvlFf8p5d6WSERzgwSQ4pciYOglBSTn3KSCY/50U9LvmGbcLAZVfkfxdKE+LiGWf+z6RXTmTm8S9+T8YSDwTL+jOEvEcup5fQYM/QCS0Yp6tiZZfvsrd4ApCsdFKK2nuk7bERGTCeh9Rjr7Qt743lW3T+2PWrB9n6Kh+orii5mIgLWvUhl7SPXJ8qOo/ZxyMpMckX3J9BnUOtnXwUvcfyjvUFthf1lVmWz+3Hh05fDHBDqWQ18y/rttBXoajoYzlklmQKPoIpxTDDwnWxmF0EVAGVaUZkZn5J8pWwkKYvRuvFYO26jAA9A1KraMpJkNaKPCepl5w6nS82g4A0x0CX8TRf9+MBZEaC26taa//L7mLwtqznIgl048h17r6fNSCMyConwu9OIPoGw9af0U9rUHjulP8dA5Llc6v6bMRUx0DdiK7s7OiREggzTk9CbeTg/Iagti2eToBtJCUUx8DlszbqEmrk9sHKwY+7UfR+9bF1TAhRjsCDMRsl4yUDsqLgDZj0claoME85LUfQ6hkzIr1M7+gGN8gV1ZWpWM6Q8PGD3as9JMNlvU2wZXnDm+LBJQKmx+lE390w51BDXQ7REC3PkSmXC0qqL+ZyYbTr3UdP96iSn0idpw8XjqdhNMhMjvZbn2Em7b9d5T7YrezfNYRsmHZ+p3NmhejMZzMb7Uncj2qh/i9MwB5/uoDsqJbl9sDrpSg7Ri1FTs56I6PwyqYTtwYq+ueCT7TCUMo3KfK/3zfejmNrc01WUsfFnSqzbc+hWUy2aCJjXRCuvJPiHCBZdzFvGMncGcvziRdPghEpVG0Rs33PxrrPIXJdJG4jmJ6mBtfHj2I/uAlz8F5qTE9hRTk9qTqUYxur0zGUWsgTZEVZOg4YBleA8vBawXwFO5uV9QRz0BHnMFHhG1QRGNTObQcrV2S8pKy7Ri9Z/k79EMfZ7x63Aa9aVizxcM7GqEPi64xyBxxvEk4gJHRFkLrG7e6J9Y1qlR193c7CUGrI0r71qQXSEFaUwi6lZI0WCUPCc25aHtjiJTZ3zFpDw04wf+YsYfuJkOY1y1FGTxAGf+FOvzhQFLDTmzwdkDrysRegcAKCAFCsfWjrdzypG3Qk9hBqDMaDK/RbwS6G1eIGkCHY9BfCWjsqRmQzaCsrrouVNGDQMnJ35Ig9Bp9rrrwfwmDg7lIXODQdCKaE+GRZEzFAiWczawC9BUmzXLBaB3517LlonPavX2zW2HdTUS7IRtCehygAGnInHOwHIphJVlKt7+yNIxcBkhLB1Pt8XuqmtQFXTPoWyvkgB22TefgWgoerU8IPX21QhDSECZdlnux4lgkFvzuMeIjQzARGDF87eRhrQqtRdJoaxKIsiunsrEmSHfoUjXLAs1O4P1YA8WnA2AidKHjCCoBoGCbptAch0TpPQw6JIJHjgKKS/ZclwHpqtV7Y8Q5ElztNB39j0sW0t1IS5wQFPW7ZGS8uLSDQ5Rz1PhyErMUFN+BsyCEzYYSfdSxXi89DfVQEEad8S6N+CmerGBj5Tk6uEChDQ7g/zrU55e3YzCa5SlKHe3WM9nBgEqxMGgHlE2aIhhg9aEgQAdV8i4bZNRS+JYPp4MNXTKVKalSNYPk+Ftddxr0aJh5QnMpf49hODZCx2907QCpY45ymC/l/l0dTbObfH2eQqRiA9mdt+38GjsVXqipUpu5477FJNHuyA6gJlH8ruMekTOo+uCrAzTOXucY3/Z3GjpaZlknl7xSUGm+AEm/P9cS8aUPl5SDjwWFGzGxeCYcjtO3QS5iXcPvGbH7HyMYE9/SMtopN8e9lsV9t4cWWfle9QajVStlVlxI0GPv4u66rsB4WKC7X5j0Aya5hTDilxj6U3Nz/RnhfRzm+YiOdfTh3ip4iu8+k0vgqJAeJBh/EOo6awqiqQFpMsOTKDnwUZocWhwk9Fn0ud/hh+ZYWsN1fFoufjeI9znOlr460dYTeWaTm+hA6bW/RmJar7TN9hg6+VJ9/mYSmttscdpeAmsExyjBSWz7VFuuVPkkYRyrePaAOdyhQMILS3YPopfR8zdKWNkR6rba3eyBns7CCEDBWiNu5qd7G2RjWqRgX4ONlDQACHlFAjMmey1avAcKualMk+dTuXdgt7Y8S184AbySb9P36D2071t3St2LdO95PB+eLqInlsg6Hp0ajgaR1NbAkgxiZJwcQQQOCYxOAAbhY+4+D8X6MZtxRLHPLYQYhmWf382QzcpUNnoSWXwvUiDoHQH/oJExTJB+8f9zBr/IzAKrE6rCxVs0gJ2H1CYp+9IYSZ9Yl+7b2bsZvr2dtXrS/QCrwgQQumvbffBNw8h2jQa9LHf7dz3PZkI0GjPbdqxwYXZqv5HM/iyoDJ3rIdIgREZTezAHOUj5sKyNQKhEMwhIWDIUUIfbFCiKTk66//16N4TaGTGsec0e6KxUrJKggMc3znlC8Arh9umrc/lO+yjyBqQJ0sEXHiAd+vBEmtkFHt/5QeMX8y7Cm5w5ap09TRD6RgRTWzJiOYPMeOK4dAeQ8r94F4xkti+Tb2P5cIWui/1xHr88XSA/NsP5Rm8t7rLnVgdxxXUq5hTzWVgX9pbsSPISdnP7b+1mzSxx2wTnsg7o6+ieBR8Y4Ao7tFa9qaDeUf4o0Os4rdJRHKZcf3y5dL6T/KOVQAAACoS7W9AhLxk5tnzfvhWou5+0x+ZD0LsA9HoWHpkUgy8PLQjLHA+62oH1PnrVVIB0MrEWPP8tCV7sS0GGkFPjnJf0RDAyDtJGk6VaPCzoxwIoszAUWhhJUtsrrpDioULluC7anNPlYxktFb/r0PljmdkL5Xy8Nne0LPgEnz/rl33oZxMxAvkug0PdGYgsJYdcM+i0dr0yj2PKsFni0ShCXi5QN62C/g6fBTpLqDWwa9jj+TPfBkzZ1NkaaqdfqwK433e5fR7xHQA0WS0vN5w7L1j7X8yrxvV64g9zW9WBQXsfKdVayZe1qV/CtJJ5FVix458HgDgyuFOES2qVJv+rP34NHbyz8Fk5pu5dHtD3TBSoED4XnrrUxhXVXw9Vo4fnDfQ9E/EbjXNqH5mawYIgmHIw8bIF/JedRbd5BLAvss+7uMwkqqRHxOMmIxmf0wL+xLiiVC0hu/E+3NyEfmGQlAFqfFSCxNv56296sBiBloGSjFg/KpTPvFYEK6cS+i/b1H3fArpiQGZd7JVs2xOYsaCUorNY4Oes51jK2k+1XdL2Kz3QWAibeG4TY5fmI+AnpnHfFlkpDPm/+SfhTvb+nVs10nqJTglKm2gt/e5xjlgDJCRP1uvbS1b0UyYzOVLFJnOtwk3L6Sh33Kz0NLTZZ231e2CeSPLwG8vjd/C2dwlv+K8z5ZpgtTc4h6UVBA4Xmp1A+ozJ4ZjvknfNgq2yjSO6YNDY5PhjAIA727NokV6O2TtC6VMYryp5GEy49BVTi3cnHn97tfuPbRCP+KbhVW9D6Mmn1SkZXHdGP40Dn9wAZFb1XgFDt5uy50omIpuDGtwyu9pQjuzl7OAyhOgeWkE8IwntfC/atEjwZ9NdLCnxnh3OP1oD4EqakvgbuxB3dttahiwY/vFWFaSC8GR3ONq8msCmfSMAvjgY5gFC8dlb3ASUUPt5MsinIa6fTdVkqcWbj1LFQqU4o6Y5W6NIuS6hrlngMnLZDrU0xK+eYLUX5z9p9bGACeSFH7OBBu+xIk/zHPH27XJLa12dZNSp96SfscYvPNfiQytzY4zIK3e8ZT4oQSOoLcKZHgM3vPDEmfrvjLAj8XtejlMvKc46Gugwf2xjwIbsF84voDMzIG0HVEuuWC8r4Ra3t8NV4bCkLG88JVSORStUgAyhYIKkd5HmsTr8mn12wM5JONiieZo+bm+r1TNVcg97QBv81MEQdYWycLtckXMxWIHOnvAAZTWWrMqZJPDzSzvTTAUw9NpjoLA6rqnG0AYrpMzdJ7TkB6FS/PvirnadXwgue9oLZiI3y6puZ3ZfBcLF/GraLk6jMX9nb57DLBD6COyAErZsTkWmA0DxVJm4K1NQUDDeMlmoHMPYFpYhbVLP36lG5vW9QMgBjMICU87xXL7df6fZDbaCz+Aj2wLoABrW/XO5ngbAhI9FGd4iwIyyx04jw4fJM3Nb4aM4YokIiz13NNgILrzisifE1M/XQ1gkMJYFA9Gszy7iJy/JOrd6SmOuMm3JkeKKuAfVfHyM0ADeKZsu+P8p01IJ/j0H2XdYFX+dtTXMGKO4mn4R0MRkcDJ2nBiSMlwu10ZKPQK0t/jRdcfSTpHhqtm/T303UKkprAhk6hwekN/MlrZVMxGt1RU7o6jXp9vMKaAJiQ1eiBo606mk3ZDeJib0pvaGMZiWKiOQbRschGt7nC3QoaG4Z0t5hTebMhXJ0DkWUF98LqVXcjwa7/Hvdwk89V4HH1AD3JEhuVj0Z2FqKE0jYMXm+yuR5lLk6w068SKzoqaXinf6s04016c6PiHRp8RTB8gVzcQk0IfOPtNS5YWe8/fYW6QUuVZbjlbWk/tuoBvszTJXe78f4QWlpdm0z/buyQa75rPL/XUxMB63cj1+OcCEj4/VWjLjuf8w/CiEG7mOC/ZBOS3yh3NyDPccpQ+nQ7Sp39KbPg4YbXYjtkgmDHFi3zpGp4Q5Y4nFfhTE7X8Guq8FLFqC1ZvVSxkhlm9BmP92ZIQdqSNbTHE0UL+uB2HhEic2XqD3F0GQ1PA+Y3AACUO/yys6QoNketMJgzbiMUZrXF/IwpWoAuFPIOXSVLy0dGEzZj+6coM/KjQCBfCJABbFlAp8uPC8pVMpaix3HLeNDsmP7EtuNqBKX8u5vWkNiCP7Ge9L9/W4R5U3mCxwO3KkLnc3Kd5twUZUx3ifAcSnXHqS3t9tYqRLYwRiKBynNcpllIsCwEO7Cl/xHQV+/rtYlTpnUMtYOgEQMcgWEBvDP5LV8tdRWhzXizkWvPJfrsccufHxgDxQdon8fWW11ciliMdLW7FCABsa+ZB6hz3nrAfhrWG0mYVWgtI5kHbZea2E8NDE1QvfoQHy6XaQVSMZ8dFmsF7adkaKv+dzt6gvZ5NRpAnZG7BgTlpgaqkIX4S9HJ5YRz5DGvrHiXGAux2dxp0cnUEwSI2UMI83CdeAdNzixjhmNHQtVplqiVAhz0cRcaSWyCf+2IixPPwf4VfvUZpJBmmKX6qENkBx8DhE52gGwgZ4tK6/+oo04Pn6VEiYIfLWA00F85HR2L472bVrBEDPi8JShDWwtrJu8fVMNiI3G8RDXISifKTuErSgsAr5tJNMOms9Hzm9b/2QnAoszn3QtJMqjSANwFW1/Bhi3SDEOIxeSQq9c/8ooCDGS288/Eg6asR/aJpCR6mWQKNqGdW/69ebLb1a+btGIx9Hg5SG+lPPU3z9BP+HIE0OYBMc5XW7kwJH4gcXKMZaZKNGycFTd3VvtqdMI6sH8pWO+acoffGa6PCOQgRrFhscfT0VQ7LykiQCn+dFUIl/Hs1zv347zjPXDLonJKvnYcyvc4Yy/LQhmZ7yh4wxxbHoXdereEaYNxdcXWD6SUzAmJUjj+L8y5FHO/pwZhwydpIO88er1s12s6IUo9Hg+s1Nm8PTJz2AlbZC3/QHmTT4+dB+A65dyq7EwEl2C+TjcUKtwLwX7MGkgmgH8VHow/R8kZM3AAAAACwKkftOsVbYt/5pae0DnkFSThJ9o1udvVj++EGlWkorFWew0N0Dtd9PVbSE2Oqsa5krV8iDTW8d2lz38PJySoW8IlPClsL1pe6oAQNFldyxqkBRsLGjziImdh9tLufMDxWLw4QHiYTK3pQgmghHpeV7XKUozRc2x0FFNk9KNxTT/mM8pGkIHUEMPbuooFdCOqiFR5C0cbShMm4lVHxPfrpH+BrKuVtWdOX0ZQOyZ+GtojJisZuUsifg0RO1ZkMZPQ9OJIEaPw4oOXf2joEAFRqo+r3V0nqlNq5gS3fEZaO2poz62OIpv3Gcsy7z2515naOSAGZC2iRjhY9LAsrCgc8um0IgWQGoTfSvMD8M/ovOv9zhrLpcpLP8vRamarHBUIzE2egFwPwmV+aS4y+n6RO8YInhnCDoKl7m62WKlZh6vMoADkXiY2Hqbu9QjlQb1GfhePYhXM5ldCICnVF//UyuxgHLTYyo+zd7maQyeNMuvJb423VNYdznEp4/x6LWhTYZNpcPvcInkf4lNuqi4AB1RYnGBRTEsVDMIgp+RYIXe7xK+tdEZSIIYtkT6nCBKMWN33FTuOMGUcKryiBN3Adgt+/UIf0n/t7rnHcOhDpuNQgpdBPEgqdHzt/68ImQPdjV89fyDtVeHQs39RSFKZpH9+lp7TAcltnwlaLQM8JTGhJAyi3MopBXPECc2+wkxXYZkV/vbN1jaAstm2CrRSP2qKKg6RBXpFi8K8MMxKatUI8cvrasCYR18iFUzbGva5xHXVRLDwK/EHGgzjC0049FD3neyJysem8SJxHEhSgW/13U+rJtYACAGMqut/5wt1VrthPUIiG9U4rrjsuBwAeIXMOuSekw4iS1tKEDJ+sPRUnl1La63N2G6c3mxl5BleymKMjv159JnFKJq0+FPFTh27Gxiud2WI4o2KOdZEK1/p8qTWUcFsc/q5VQhDuM/UzpdwVaI15kvImUunWEDGoA9szhuLRUxuLOpRpme8N8imqs/so8x+KcLUctOzmxsjeMwxkYvCKR/Z9emP6/XcberY9WKA2cOEGI77H+Zwz7EAa2HMfAgioWIHCP1pCqBzbZUsHiBQPa1UDpcS4j5JRoddxoZXUftibsjVenXp/+1e9fhSQsjSkC/twcpeASN4PihfrYwdqPRRXfGbpxEIVvfhWKxdChAOH3PMKqtfZgRw5dt/p2WhaWeqtvSX3ZnGoqPnm5ro8fZYVX2o32D2arp0XHjyqa37RKciqPMs+2N6wLdga9vgwM9Yw1lRlfOVOKr8pjABdwDYs/jaVk0FL2wUqzapQGFDgwFOPOvyUKQ/cMvH/C36Yn0J2WPzbJ6iROqsGzmsPiWbYYtFrG6loR/0rw3QzuRzt1XQ/f/taw2VoK53CDbcAQUt7edX3OM18sUAs7kebS2nrFB0HXT/5qkc5An4mzNMYQE3YJF40JM6HoSQiQE7fzkxj8nhyyz2avFMBZZO5NjonEiY6S0ja5QmD+/p0iZz3ehecXZ6WV5LhjF2MDD03sYibbOKDwXaa74YZoNBJyYXVo4NMYB/ArcGUfXObwGYAnGld7oJ+dvb3hA28XIBpMIX+Rj43BO5WiXF8FY96JIvl5GWPDBWSh8TmzbCWqmoSxXqyrlNw9AtPn1pzkzcP7mbW6gsFGWxVD5UMGeysgOb0hbJk0mDGHc0NSZCTf77cvENLOtCjRBAzRC9CDyPyBEG7ldWlpn2zedLXhcPJDj4pWGLrXWR1+CcmhzWMUW61cr3Vv5zCuX0gGWDFqNpnfM4gpqlzuV5IXo/n3zgtmNigsYLNugX2Pt4H8ByeLTSwS5RCrhi79ZRj0ONNmRjJgNBDxN6SdD/9x6psNza0p62kGxTeEksQI8z56dvSp3lADJOSeEbhH78UTdcuVfE7wd43r9HTUubBAUSKh/Cp4+QY5IUypLO5cYQpD9XZtIzL28uBywwzis5FHMEuqybbYaOHEveA9+r6r1Ptgp29LajX6s4ZlgsroBJvBbrXvdKf5j9IywbryhVVtYb9ZcDoj0ucYcsX5/5nKt+Vy6e/L8S0zScySO9S7hZBujrW8t5H+FXAwfP3f9fgbOfP/6/4e2DFBdeKhDuGEWSMz4oXscYUZTeucXMYNUZbPgWCWsaH0Esl8nmbYSJAPhjOAf4v9DBc2mwxaA24aprDmsKOA3WY4TcC7242QVMhalsp3sB4t8zZMRd+BJ/H+EwDYbqXQeYUsCv9RS+NZlj45R1ycHm88CQrolXZ8Cv2Pr7ey3gdI0DoRhyMPr/xO3wfFXca5kiPTwal4r7nDdXAVYU4ZtiKNpMbo5PwAGOR7F/O9prdp+6312dbxSoJLo9XsbcqUtLPCHfNaxkG/XgrSDLB51HWweHd3vPUuI8+xD8Rch5N/VFi4lv/bwUJYhuDs5SAfTGPvAsSfYPzgj/MfQ1OasXPo0PsH3kBSLnzyh5ZaRXaARwAfEFfH/vOMRV3Q5PQVHNwyCOUGKs/YGNbyDYDEyYFv/HrQXqPoFWIdKzpDmEN65KhNFJAe/2aXhdYD3G357EqK+IQjcaKe6XCSXUPPnSq9u3wUiEpq7nrpQPJYjDcL2lNqfzTiHOEynSc2YUM5AZRdcyCxCz29l/YDpc0+uWU4qmZlZWckSFoAlHjf3LR0PdhlZvwlkkGMFZeZAmDfQgpPsy3vzbike8U4g8qWcHOAmqdwMzarSGfN0GFOjfrw6gb2moGdQ7JT6FyGkJRZ652HPOJCgGAf4x3zfIR8Lz/rWBBmqlFA2T8WyR6U4R3jJ6ik7VUeUVpcYwtPVunODoGWHF2UdnyDeX3z0zffdQ7S9+rycxc34+xir7W8QP+5QPgJV0voF3UccEIHQmidG/CcKdZ/CPvFdikwEruSTwVULYLGzXFNuqVECMnMujgcaZIhjOyMHLaesA0LfY0Oz1esOeXH2qwbTS9lQ3LTnZMwsCngQCZ6gGdX4AZtulyhcmP2AGHKfGn3eveilko3HQLF1/feXJmKOv85p+Bm4BWhSagtCNTxRt7A/GUBLZRqQfnoKwOp4/JEdKcSS3zwzuZS8DRVWsYZg9KoedB3dzOdDl29Db85EGq+dL9DOREqKCOLDYWhnX+IfH23SmlIJ8dZo7g5TNpy7jPHQHZW25p/AL3la2942NlqKgxmv0BgxgD1RmcJOgya+BTa5l5uOzrb2aPpr+lgGmi6q61P8Wc9Odq9Y2GCxYPHMAkA4flB44tw1bmNCeh/kY5MVBJG9Cye7ELN1kIGZCpec1dZCCDthfCk05KJaFr46Qpk6Z5E6A2ubDwbdArg9zXrBFE1y8FPAAO/gY+ASzDbGB8bW7eXRQNEiXzJE9xdN+I2CVg7+fgfyDmQ+PpoolIKQy7NRN6u+98YXqSKdheVLNtflUAt5TnQ5FT3fi95fXzeGMtcVU3LU1Bi6tjI48LwCAPX/RGKCFSKGNCXTTmP89jV3ha9K9oyMdAKFjz60pn7HBQ9OgKA6WPzTL7iE4TCm0Q6nhWwRuVHQueK1qWuWbKkNrBml3uJbcMTTLMFbGOsxYXiY4p5qxVSQhNlMX2CLDjmmFTHDrAWb57Bg8YWQ0+97jhANSzYRCcOICKKTfnL4eIbWBZtZKHv6iEA4cA2aagRoINGe12iDFy+7093RyAZip3+PZQ/KEOIAIeP4LgsGY79/MehXWP5hzitnzBF9tRJaZMPYdkSAz4CCExdT3Zb6JJTl4RlW7cHxstK1JjNfRa42C1+Z/WJUvhNZItKocxqww7mA2Yo4Hgger4cUJRJuGYAAbf5g4fWjukLXZdVokB8ePWlxmKRKgZ2gjoJqiNiNC4KhG1lcRxAAAAAA","data:image/webp;base64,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"]},"https://github.blog/news-insights/company-news/github-availability-report-october-2026/":{"titulo":"Informe de disponibilidad de GitHub: octubre de 2026","fuente":"GitHub Blog","fecha":"2026-11-13T00:20:16+00:00","icono":"🐙","extracto":"Seguimos compartiendo actualizaciones mensuales sobre el trabajo detrás de la disponibilidad y confiabilidad de GitHub.\n\nLa versión corta de octubre: agregamos una capacidad sustancial de Azure escalable de forma independiente y eliminamos varias formas en que las fallas podrían escalar.","imagenes":["https://github.blog/wp-content/uploads/2026/11/oct5-actions-jobs-starting-late.png?resize=1024%2C466","https://github.blog/wp-content/uploads/2026/11/oct6-requests-failing.png?resize=1024%2C460"],"imagenes_b64":["data:image/webp;base64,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","data:image/webp;base64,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"]},"https://blog.google/products-and-platforms/products/search/gemini-4-hydrogen-search-upgrade/":{"titulo":"La Búsqueda de Google obtiene una importante actualización con Gemini 4 Hydrogen","fuente":"Google AI","fecha":"2026-11-12T18:00:00+00:00","icono":"✨","extracto":"Llevaremos Gemini 4 Hydrogen a la Búsqueda de Google a nivel mundial para brindarle respuestas más intuitivas, visuales y precisas.\n\nEsta actualización lo ayuda a navegar preguntas complejas al comprender su intención, realizar consultas simultáneas y mostrar información estructurada como tablas e imágenes. Puede probar estas capacidades mejoradas visitando la Búsqueda de Google hoy para hacer sus preguntas más matizadas.","imagenes":["https://storage.googleapis.com/gweb-uniblog-publish-prod/images/HydrogenUI_socialshare.max-600x600.format-webp.webp","https://storage.googleapis.com/gweb-uniblog-publish-prod/images/video_6186_wagtailvideo-r9fw495t.width-1400.format-webp.webp"],"imagenes_b64":["data:image/webp;base64,UklGRr4YAABXRUJQVlA4ILIYAADwiQCdASrPAQQBPnk4mEokoyUpIjH6wSAPCWUS8RkZ0OV12JdNm92cgtHEzJnbZ8Mps9q+eq+R/0PYN+qN8X+53qs84T0zf6DppPXL6KL1lv8Rkmcej2wy2v77jn3kX8//0vEMgE+uH/K0kX+z+V95PlAf+c/2b/ffcB8vH/Z50frD/ye4V/OP6//2+x36KBDTEY+UEBP82IC6XvLgZmsLCAYm9Mv6uavhAdNZ/Bl6Xb2DVhv6naJ38rB3pObGklC18E8W8C1J2kYuIy4k51OCBGOaS04JGdsL2CJvECH1Xx5A0NoKhPMDdYg35RYeF++HAKjZMQK7yG9FjgrYwx2Nz+cD/4fOYPXFtQZXTg6MbiG+qa5KOsM1ujJ4dHnRsBbpUzbyj7/vt8HtSytOvD/LMdPWnVspB6B2FTK299VPiytbivi5ibFJ93X5Nl8XJtvgJEV+AdvG0/Ek43uefxW4EpSQNC6XfsUd4s6IzqqVv8PYR1wQpPgVjuYVgDGrp0/DRtuSva42IDdQmGMeIGfBeWWKr4EOkYMpyuwStKb6EoYzpK70FBCXY9tyEpI7+tQ8tEN8ZGI1b7H/luotladYfxsSVP2JpXc7zzYzqByb/IjV1Fg8DopV7U8ffdPpBICoQjVJTXBYfon4+/uaCt84lzGa8cObVpE3QdkSOIuKdKIoRkk9yPayDVALkRVRwOw6Snfali+JfwzHuSu7JgYoPYt3KrxoTcGuwVa2qY9xYmmSijyiA9/tcONORVEtSNsOVMhkQ2OHUH/gRS7ZF+hSIIrjoNOWkJR5GL78rCzlV3DfMuNg03d+ZjkUIcb+VRhCmx5IUkA2Nt8F+UbdWftPmXCWuqo5va0suOnj4JBRfK/Q73fDzOWWdSX0BcwxG/VYNQhHrlotWlSyTEqTQpaymEWn51XTCtHH9GYrZKPqREPF6cKJD3PT5AHt3wmdDi+Tw2PLG/MbBX7FMDKLiyQIfRbj5H/jB+t/ZPE9OA795t6U4Ww5aV0hNKWkdTyd7hSlWkUAGjS9QclWc9C32yeHgG9JGzeqL9dNPejGuLQ5p98deNCSIHqWtJUvLqi7o7PRLK0+wkuUe0lCrfokHi5WuXMriao8fGFYPJ8R//SLsl8WZdl+VzC47DtJslX3//eI+tqNjPlt0hJWVzErxWAVwYlIoXF1hF/qGAcHlgo9airyrrjav9vrIYCQZl+0ZGLbAy5OvIMrVFObaXnqnH6WKNeawLP1snC1ZN6cxWbF7oxjKHtY5iVrFli+ci+mjYwbSLZc/HnNkse2WNcXM/G4w8w1WzA3OUWjIpvWsx/lc95bhWJcA29Nb89K1T1DYNpg5qyBhJSWR4nm4IlnSDT/3T7v+dLDOgDWIfHT57CGvJBoS6afvVA6iyEpQ8vKa8RPj9mlZLHPfnodmongcEa0GwNy1DeEsaSxs9sMyVCK95isE6EFUbYi5Ite/r0hpL0OTdm5nmoPYAD+7OMv/5If/IL/PVxg//z67/8y/+jfQsZwgDRv69RTBeGUxoQZAjZhPNe+5y/FkpvI5zJuzz7TdQ3HpVg8kyDFjwW315iuuWp/V/JypBrkVC8CoYa0lSqrY4MBEvT1VZ2F2f1rhR+8pLr3WewP6oMsDTtI0u5TGJTlK7xvm6J+F/fpSoMXblxLV6E7ja18eEbOD3MnV4NJz98OGQZ4f6RV4Vco8PbqI4aGOT0L0yj09iWAV92mSsql72mcOcFaju8P/oP8hSWPLJ/uhH6Ie0RzNTm8IqqTpdMtsV6pKbvmUjs+Yoz6dSkOIpqgkrhUliYNBo8DB5k4ZtdhzhFBie8ps8Et/9XGnMXewgi2Y4B6JPe7M95ewFDFYvMPN4sWj4Si+Pg7kA6LWUfzB3OQs9j1tBjVVH85BK0gUddIkUDfY5pPCyhPs3XZwFgDM+OUwOk2S0w9SHLtSVZ2vhv9UI1V32fZQ/2VUSBaE2rZMqrQsj5h/I9GQ2PVwS6AcxSYN/tnf+UUVLwHeOwGwV12kxiieIAQun3CmEHoUKdzU+0v4glFTzPm8W8ST74D8uEWaRyF5U5QgDC7DUehB9NheePkG+IXbSHMQxB+VHXd6PA6zzsbrPz/81NIJcGkgv7NreUZldsIkoUNcmtZKN0g6kyTF72EieN7VjS9zvpziN0VfvGnZNhHHSh7D18XkBj5Xkp7O3Ou0RxdoBMEeAiJ3m+IKWozmMBv9e9133mO6FEZ8+vW4zAJq6VQWYVVs61MQuhMojIH4P2/98cYPNrn7L3puk0qaONuzXS/8FzFIxVsySFR1qtMjC9YvCg+fQBW+sK//QUAAItNC4VMohPmqCbX+XtP/1i+VYX7Mm3G2R0MeUnzW2eIY2lWMn2XXDsFPd6asvnsB4Yf77gFEFv2LOr8l/LNZ6OWudNx9n2CjWCAEBHlhJNQ8DpnIHrGJF/mon6pLJ7bWiYiR6pTQYeCBB95jPjFcbWSIn/eEVS8Njv9Si2aV/2p924OQS6+jOA3vVXe4kcThhiJBFMrXWtp8MyvP5xBfQug9CcS4NcAZ3DBV7ep+mdhJ95jBFP9ATrNF/eYUP1I1eifjS5aSKfqpEn5FChntnBjVg2CI+a3ob2jbjE7Hso0gP8jb3L1VggiFEV3D8gHgRQOA3ru5U8ynbGNbt5+07WwJyfJ2mMS6vObK/VfrHdKlixLEjt3AerWxIMjysQgiWEN8QQOy55FSgjFyZ0Wp5OLF4DWwB2ia6WHozHwFMBTfSWWX7wWoBPzrWYxi2uqzvSo/OHvHuVGVdlSQeMPYv2HHdgeAoRpyAlkQjJZl9cENDFs1uJHidp5hXmvnz4or2kvYLhAI26zEzqQvl3HPZyiJCiOz6FOloREcCY8s4H/FTIdSpD+3SzQ/vEO40LKRHKMHPnDBeCsN1xv+3J0XlhhwQrj2asnsgE6DzIkMAtHm9/hBW2iaja9U4+qm/yPg3NYK3kHFoY2JGL2htjSZuh1F3ryw4ZUZjkCo+76j8gatACsIvuphzNW5jSHDJDoK4cMFSUp9aA2sjNRapo9TFtH5PKC0JlAngxPUR3srQROqbBFGd77ImuZOIlfq8LPQub2Wsr8U0qDx59VBiBrdrKBeKbPkRX1wIU+IuQzVhE+R9cBJxtATZi+3DGObUFgXI0wchPGKxwWpOrs1Bx6ZdpLjnu4yBvbA5Df3lRlFz7JwaIhEoI8lmjjMvP4urg0FXYhaa/6Ip/mAxQKZ3XHhYvlJdI622QKQSJ0yhc/3DuG61HUjyuFO6SNBJutCMqOnbrAlDI/GVobhAr4/8rNIHXEnc9+3eVqZFeRAN/LWHnwCzNBNrZPSwEjMVwBCbc3POB5uxSHgiMjrwJaSZLfEnYYYVs9wOQMoXU1AqeeCjtt8BzjW16R5iUX053Rnl1hetN8eVJvk9V8T/8k+fQpBvMeF+ztsuGkv32s0WKJvtqHLaBTzO6ORVz3+9xwY3hvKImjHpX89USecYYCRyO7ThfzG5of8REXvpmet0NeVHNoPs8CjUosaj0bM9xawrhnzwVpnkoxThy4KtY7tcURD/RBnjibW0vpWRLRerhxTLRoBT/auVGKBbpk3QF5sqdxPcG+zAPn6Xz+77KW29zMCbkzqnHzWUlBpZ67i6V2WV+upwrlVkM++gAkwid6P5sXpKHNgC5KNXh1RBPpydj5gSmkS/X4+Y99K2nTjsZGxQdE92p1Gsh1Bx5Q1jtbSnSRLueSSaEvnHyH9WmLycF4wo495XsZjjf+ca5ZnCBJZsc5y+XOZZviYuYbdqRcGZpZK42cGrGpcaDaptn7Ea630e34AhIUX1lsi0SJIBFB2yYaKU7dT5OL4dtmjn8X6yFmsFEYaSdKgo7vfHeuuPgUMOMAGeXW+tl+45I9esvc5uG2x6bH77hl4E2R5sVv9mrZgVEmIr0pgJwPGIJ9EcyUyy3cXRP0DLtHylGwR0IHoX9FP/Mvb4PKUgVnx5uGOc8SPuMcN0umyfvDr0pv/rS+l5HY/fntrMp6sfzaXGSHcXSZqar84nS9aPNe/Jkm+jv0h4GKiWR4XmgTa3F+NE3xr4qsK9fm2PeCJplMlyPH3St1D2sxTP1YFIlj6mX7UPaleILnsnmX3nCl7ohHHJXGnw0KpX+1UbvbeauCJbdwPiXJDxUIZk1fndEEFNbuGrK2W2VZGgFIxBmMZtYvJOE7zScwVh+HddMG3hbaYQW9YK/MNzaz3Jkvbd2HKLYjS2ydhTozQ4dAk3dUvR5R2UI1gQ5SAhV0mbO7tUxwfhF+khopRfFuc/LgSlzvlAR/zdfNTSuSJ7Olp1iBaO5S3LnvTehajiuUCiPLQ2pb1FDwK/ZxNZXCqI0nlQDxhsZkrSkrpBzOH/BxX3ShmThw7DCyRZ3KtaA/t16x8aOsnD6nQl/bDvDIjB4yzMl1WIW8CWey++HNKwWr7zZJ1yv9nP4thiuoLw8hlic1unu7Kuh5UQFf/0nebfT7vbnyqMXTcqSr8dY/znEIhYx5NZHFr97bYZ0A+nXkFxkp5shO6PaKDGZsb8oOPeuHU0TKKH23hURDmxZP+0xlIXl2vq3/1Kp+yjT5+hh9nVKN6KII7sT4hTNGH1E0Mg7oSBMeFjXff/C2mmUMAUK5uHf9YY3ABSLR287BxuupFZcAKAfv6voRFKCA/+82Hbfk7bK3fJBrikQiZlV9ECb+WK2LTa9hABtvnLUlulKN9gPUdBSqTHEUQqJMN7P58PF0lL1jgqhvsZnBs9ObTRZkzKBF1w4SSSXwThYhPHe9pxl6Q1msrixYfz1VRfsptA3H/TREF8th/TV1dcCqCqDXGMvJuxwlmtCoOg3eddsJAdYw07fyBrMcDEca8gAeqrmtCctbpJ/HPhcJW/aOHqbwiQ3QruKJUTIJhKC3R4vZt00VQXDNRS7n5oIah8RYB4FsjOZIk5gBWAmTUa+WrZILw119nEglap8bZKgA31P9Nz8uQGhM/E9wQ3txIE/xd6fvdopkn/Mm7rksJb6HT+sgaTit+PyuFaFv4tiO7lf/tUbFNH/yeWMsQhMTYRraYGsiuRo62K6U/w8Se9tkrNucpnubc4umagOtkiBvj9H4isUqXHFV8nU6pMaFsHJQGe1+hs5r//HEjT6AcMV30oyKLmr7A5ZWM2r/LHDsou4Xho1wdEaAfw7Vvd4wz9AlSPqKivVmf7yXR5xdBFUU5rNCReY+d09MANKR7JFnK8l/n8JPPWdCUPfMRYg+aNywWK+Fkv91IhS/2DDe45G92aQuRaVfJ3RnSLSX1xFeeFNQTCOf8RkKObSCd/Fc2OCfs2JgYq2TBvhacSuuFDTnzLAnhCtroG19NFg73OL7yy0UgCHHaQD61gkM4OkKo90SdCXZPBLywdDVCA8zs4HqQFhPTRBDLhf1xy3jasW0gE2NE+PU0u3j7UjvyQpDpPUP1QO0Ok+tThZrLTzdlFKkyZmf++d1Ik/1XWOvi1LruEZEwa7uL+vQJAAQwq0H1pBTcKVRun/fACuZLhYa3tVHhXMOHnomqYBsujfIb81IqhCClvshGAabesfb+kiqNBHaSpkivielG9+4hGXX0w8HrK2t+RqZrEpj5gegiY1HODqsLB2AMHJ/wjTZ+yRnvQr7cO2dcVP1FA66EZYY/irZgqkhvfPDnDsUl2mY1aS7zL8RPrj8s/CZduxU+nQjBS9qnBBDcaa9WK+gaBifCcsQuLsxeq6cziFshh8AZd/A/WuDI5rPN6r4UjjWVUol1ClMbyeKuFThjDKly/LRTxjIShb6mBai7tJli0kJrCo982Oe569iRAh7I9K1OZQ75ulYQK9QekdIq330b7MPPyLfdpPQFL5oFL3IgPAlJ3l/ai3niOM0EiPiy9XbIE66bKpowI/QChGfXoH0D+53oChmWFZUMwFda7IpahYhJowUA6l1dM9Elf8ckUFnDc83SVPdYXERZk+CQrcNkF12efjYU3m5LOO9qTaEdaluG1RFkhvulVigNL+FREQ5xbGu43oFwj5Nun193dPMGJ66ce2xugQSkRgVnrvNBiYlaywoXCOIpP8IcsAT1au9QOS/iAHbOKA4k5Pnj77YzKFF+IP9O91zFoqQv/HKWjpPRU7fXKTTGNZrZLP8iNXE2BwqbSoOddpZk31TOENQEZqgLxQyTrEoyR1TsXwc1Z1Gp43aeVJwQ27ePHQjnnCmFdfe7vm4i5Q9dHFNBx97K4lMPn0A/11EgDEC3crVL0XYUg65pWwD74vGH9lP2Z32HofrM3vxKPx405BV/b6Y8NFZiqvdC1DtjbECV/M5R5SP4YLr099WFoVFNc0TLyID/BJcmtv2wKhc7r8h+kqnr6tbEcsrnkAOhU2o2QJOkdb4YVFjzqa0L3EUXqAxsleFzlW9NIGLd6W2yUvhE/z+jWSblJm3vES4aXW76V03j5ovkkDgwbc0cVIuanRh+/zwZ/Nz/Eqv8tkfTsrCZMfyHONh9jgA7OWBjdUrD+J5jsPHF5NlfVE1JbBxn+hVCFrbWPylehvjH7nlBMjFjY/l+0c+DYBw8kIRd9txlNSGpJuQkjpEI+WedLZO2G+9zvCPzNyY6Lc8KfmptMG8WgmKiSgsIWwQMS2k6t7ZYj4q/nGhONllJQScG9W1LLcUrG/PW03TYO+zDKT5Nsfx+2kva+AcIWprXn8eFQ77MEEiOFUBGbwh2Ti4eC98QB4sKhI0sTI3ME2/6NDTHUYCQ0p6HIEuY85q87Ovz6EREsP+AM1aHL1JiiwRYBxHRiHAhwMDi6R8T2sKDinDXpaHImpi+9uIDkkqpWndLusw7LTEXDFr4Jo7g2kPfpjYAIG+ysM90D8A5fhLYKQ8FxIT7T5qasZQZtJ9n53IImrAB0k1X8EI0kIDuQv0DhOne+AcOi6dpsjJY7wTQf7px4CTujFFogApot4wgqebsNFexnR8x19ZMe4S//+wDP4ybbTo2WcUbWCOA6Ic9gCQ7rZs1jyWIOx8EX2sQeWz2vvUlp78GWdLm8PEwBRwlDvtnirDyz0sP0Eu8iE6HZdu0DBiB+2mP/QFSBqK115N/7msZSB/inC9rlwUm9yjfTTBu78bunEYCd6qoNqdO5zmCPMfnqMr83Tw0JGpLdGrJk5mSkTIIIhLeL2uWfkAFMXaaUIO+ePYWPuQrL9hIEtsNcj3Hw+t4++S/+erg5ATZTS4d0cYhJktvtSUTu6FrPa91CEjEcLz0ztPLv18yIaPN48TkYf3yqwUfixqb3gGcdBXRNB8bodSZf83tZS1ZeqcnEHtl7wJfFdonuBOpGtU3joNUpBWwPVyz97W8PaJOt/tgG2IRPaPemJ/1auEJrZdSINE0wMShJysWpsSwJnichee7w0YXzWTWv9nnGftQ5Z/PLXOVqX/cVa3VELCg3xvPsvilSQOPZ8FOZuV/CIKUfcw7oYn6Byp27cXkNWX/WFXUKoUV8DfdXLI+/umtE0YYnfwAQjrPUUJyr51E2/9Uap67GNz3rYdX5mfZjZWXe/sukfEes16UBF4B58gxweOvpuF8vpRgefZDjUR+HBb06Sl0ria4TGJ5K3sQnnfZGnB3im+NkvaOhR3hklSfCTYf8HxUJx5BF1MN3bHmHAg0FTylepnAxKHFDt2sUfUD6OvRUERPK7bA/wxiTZxhqNpPf/0Ubcxv/9lebyEtvPjp2MQh1aoalHz3UfYx96FV+Z45GayhBQRY0tZg4YxNXTp8Tn/Mbmwe7mw2E+zk6QhZQlKmB4HR1WF7kL671NyLw78osjfBSFOZ4EmKrevAWvi7ggiP0uMOncH4cGZsXv1A5rHRkkkdc1+86L5jlQ7/lKEFNwK1yJSFZFRLwJEmch0/eRjVdHz/wu5J5d34kLrSEQeqA2qq4PQ9PW5u4Yj1UPnsQPSO8NEW87959I7uR4qlP/d6I6eArr6r3vEstEwqOohMuiaAmAWU4JvVqbv4Vi8SjzwpEbKAKU8pHreaf5TMgZG3Bm3fa7W7Ba3zl6eSNNKx3hoUMxap5JpR1JZsSrCX5RDWuiHGt7Sci7sv1f8TQnSAn/om2Mw0lMMDISXF7TwsRQDfmW+tlJrMFzPRLHYhO3pXjT/i1SG4x5HdkQNDW0vz8D+jtmRd/YkZI3drLDcP47HInIe+22h3aiXT5pNJ+iSKrcH9/Nr149bfV8FHguIIVjWJTg7OSTDqtFsWObQo4ZWK4AyA/Ov6nuPVOBKA/xUD3gOl0vYra16f3fyGl3nTtS2w0H5k1w+2AchnDtvtBJsHyo0Uf7yjw/2HCJLu0B0gM0ixuPm58A8dD5kR7QoiiGtqy2jOMiRmNp9ExqTCkIJkBGEZj9Ggy03CDTnnoGpOkEtCvNTEXLRywpvUT3QpuUMBmvpcw+jmc/QNopbGSqBgskYU+la++WvEqs/UAAAkeUb5B1ZAAAA","data:image/webp;base64,UklGRkYaAABXRUJQVlA4IDoaAACQjQCdASrPAQQBPnk4mEokoy0tovI6ibAPCWVuvflmSsEJoqbu8ZyM5cR5Hv2++Hjo82vp3PLsrf8n17bgP+yeiXzivSf/dumU9Yb0AOlt/weSHZ7+BPyC1CPZXAP655jXud9883CbpKnZgcjHpIaTNRAc9KPYLbrQjOq/hHV6JD6YgaT9e2v0qYqD0/DCfiosEa4m2ga9lHPeEKh0cOrEQv45S0TJzQNb7K5rqXy3bwYRW8yOTPsAm5UtHjaJ1dxD+zD20YmXldYahw3/qSiteRUQpONVnHmpa++a+db3lhwt9YBjMKNd758eGNGRzyMoe0b6ldYUz+yYUeuqUnxDPmvZ3KbkPbXuqyb2t0LCq78zg7iWx5knBpfK4JxBH6bacmkP1ptfVkrfkacsfPq96b0QuwG1xtGoaT5LmuGT5X/6bM5vg79L2iXcZ9OYmba3x7swNwJWvhNxqs5HBTefbj1UocU1DyG5QG7uZ4JzHRZ//Jx/PouZs7I7VXiPGDIj4fvu6wQ+I4kQB/0NpmXqC7pJHY0pwOXYliOXv9zC+qAGIT7NbXeKi3JpbkJLJj5i0ro8Ozxf0FLflnj2BFqdhFLIWEv5x/D4yIrZkzEkWs25YmKM2gyTURL8m0wzJwuBL+GAmOAtwkUEd1HdhyRLBex3bd9ZqMEbmsvyqNjliX4AxdT+MPfTsr3YvnRGRpVFP2RDZkt2C0XOKmdYqudkIZF0Y3DJWRgyftXFvbuh/ZR9wKOZMw8FESn4d7p9wOSU0bl2x41/5y5+sHbgkz9G9KrY84/No8adayBaX0OGJu+tZDs2b6EAOqB3P/MXWoSVzZc/1ljv2pZuu/t+z19ZgLwjqmzd3B5Jy5jfk4nwVxw/5Fq+FYx0q/gZjSl+N2fP29irU0JRGD7PNaWhZA7aivpXyF3iVXh/p5FBewDbgeYrnu8mhM3eOPEGS+Z4JMnEUs+AMhd36Z4x8Z3mVOqU+xDRC3yuPA0XtG1r3uFCQqjA+np632pdvPe7dvOcdUurHdhK8Qu7uWI8XTHsNSmRn29sjY9b/7pX7vD3IAC7r/xTYuVeiVXHM5kZ1S37V+UcYHCh4WAx/YlRNEuPbOv8DiMt0j2E5/gCejJ969f1Za0htdgvISThNb7JfMsykF4aZf8xgiLZuY318aQDPCqWKVnykp1kVYkGemPfg4aNxs8ifeMnJ0rRYJZcoERhJ+uyCmI98zmt6CmjmTUdiPpJVjKIufHa4rCEmCvqU5d+jIwCEwijRepy69d2AFZPSnB0FwGcONtiSTicmVXA9N7MYyIImcjU7om7CKn/epxyFm+FbelMG/1zy2IAI0WLKH4ePTiNMyRbMSW8YM87BiKOC4wrClZDS1yEV1wdzqF/zTmTUw5guNZ/tmekKieh0xu6aw2JDJA09KGFiC1+m+Gw2OMfH4y8PzqxgGUPYoV2byUtR6CV/2LWudRuDbupCdvz277DTO5jkx1sWLwAz8f2DfmuVIyT4HyUJy5rb3sv3eAwBfgAAP7Dtv//jXv4g/1g87H/+dU/+H//D/tKAu6k9zdwOyl8rPomcyL2gDZ5u0TH3UO1J69gjQw6VoKK7ymYW1ZmDw1p9F/LoBtCxneg66o7IKiZBt+DBq5vAz4Sw0pf+i2XVu1Fp4yDehdMRtLxE0oVUwKWwAAAaZW2XtCv00lPO6SLAgRTnLFCp4IK8lD51tzUeHlWJXGwK8H0OVqmOrxIyLLSH8j+jNarEfX976tX98ldGrP3zs7GTrYwGZ5PV5Q4vdL/Vt0v/3HgVWL0WlD+qwZo1j2aodaGJReAvo5m9N/6RxwWJg7PHlE4lgLJBlG45QJAAhngaQymL6/wrshypeun1CjhNHYxXwGs6bxi3zJVooWM7+EGdbZsZIOfMMt6bfQ+EmjA2yGOkPSpUUwU9ZeANI7hKXabvJgQTVqKlN1q7nro7h7qzdvv+gLAuQF+6y/j9D1bp11m6f9QuPc61P8ZwXVn1DBipsXtFf5IaBRE1XpyfOomWNeJ4nX+KBbT793BncCGmwJce2K2+++GICJ4NKp1sWbPnbSjw9onsqzk3EIHrtME76MNZLnAtyyI3u2LACmYfp4OdqUx2Ul4XbPFY6hCEUvhHmsT+WUGSNUI4/gBBNPEbljZFv5tjssBaDmOsSdMnQ4lQjUXuiHMm+Ya+O0O5juOPJHoSMUdw8zXfIWjoIMQLP+btN01yuYKzGB88F0kwfqdNcwIEH1sSwfDNgwAG0dWJIt5iftQMwVuPgYl78wVF4lkiCsKQWsFbkQSGFU/FdX6YiO7YFepZGxzrVPcO4hLSkW1nJmehxn2f1CN0/Up3DigONZrne+IAGSYPTjFoHXxacN9hgegolFjPZ/fRgGbz+IemG2o8k7bHimGetWtABjruwkDAY1iB45L3mZQThqaHRXC6tq0mPGRstqOKH2+o8TFukfVI4bzzYD2eJxLzakh2J1tLusgQikg8RwfpIfo6pHaZOYt4tlx2z6Ox22LO4HnN/4C5VFx+prQQ3kGuqFlSk/r5XwKHndeSGWlMRWQOk+ixoiSRZ/raC+VF4bGglQjwfJe4BGbATplJFfakD/R6xi/4reQWOssCbXpaAuVzXgJ7D3IraCR+Mb6y0TKrm5hvMucxBaAykbwB+Bh+y17kS0U27PTwCFc5EFRK/nmEZfn0BuljaGPaXQwWvJOsqLunmQZxXrjkqPUPFmwdutGG/tz9efjOgCRfyn4KVx8mYbbJKB0RXQXaVEqdvOA1KWYW60+qkKY0iYfu4UGv06vG5mnX2su55utKCJM3/m3CltCp2P8iy0tdQFgn30AKDjeOmydXY7PrS7Xw2U2S1CHyGb4d6ruhUH+WQQRm+7nURQ5nh9IH3ivkSlm+FMaWT5pD1ZtYM8PhQnXhv71tf3njjM+OepYxGgbaypsXr4xuVOUHSy17R40x392eA99ydazyiH3nPKxLkJ/hQsE/gcAtU+uxRShZtd8puhxUxYkhhrulIXCi7D5rxnv8fJ8PoF3Z+U64Y4JWSnx1e4rfIyCkIClL2DZTg/6TQLnnVSz5oLD+tmCg9rBnEt32u6Xn1rTjpIufj1EqJcAM1KNj3depe6XIAgnOBRSdrVuA46rjiCBgmIIEdOJdAuhvBAvqUfAmiHTf2GlEGIas6O1ndes2XeinS51gYjEDy3hgpJCmJMH5J91V6Z/eZvXsdlbnsawEFMJyF+rEzqh4EgBWt9mr9PhHP4fbLXP0dzvv40wnRvAgZei2CxyPIq1lYoUQW2SenWVC1v16LfzKn402PciayXWupNxCwkDmYqvgL/cK+vbIki8kperUBT/mwio1cKTNe1vydj9DCwXsMpjpwZ44bygBBC9U95C079cOhqFH3C3FndtXeir35lhTkSHXNX0XbgRZfEkRgiZi4ZY8hiP5BqKRfCQ/1TAfUP5vAjvsQEyIqjGWKxskgCFcwLDqHCFetMfsc0iVqzZluxMZ2fXf9XftV7ciUEagvrElBsyJO6aTrnyPqCPQ6khdqIc164WUAopLCa7Ym5GINS6Y3hDMmcKtnUiszSGGC+28opHea2pqDWmtncfgenEhXPRc02q5l6Rx0vZEwRYWSps0DX3HxyWsMokkfXR3tW2WnNhO9QLn3qdymtA5EidjvI8Jj7NJxjkVs19X3XvMLpONSblYBcsR1RkfgVIe23f8r3cHrqWbMPipTeAxdxbauAfh95wog6fIyxgH9R8BRhGrQN2Zi1UMzpChMH+JwKSUacMpafUrirRZqlAt7h0e/nIfJ+fUdq5g+jBSQ3hredeisYDq5nNF8CgDyYfCszPDZzaJmFTvovB5F3b/cevy7Yxr41CYisBXyMIz0Nyps+qrsuF7gkAP0oRKaIrMMu18aE179bPEtCbn/l3QCDMO+5uvWxm0QCdo6EX4orbm4Qu4zrdIqOKJyH3x+qbGniMArh0FHqqGy8t0+8ZPaHx1dSF7WqeZogAGegYI/d/5pcPAhDJXKUqnc9AnXfiqcut8rTUv/+YddAovCkObt3mUN8Z18jII2KNR/iO7vB+UtL2sQQdg5hCpQ7LUQNbUB2nmuQjwOfyFgy2obI47d6eQUqWN2430tNSHC7aCKsOa5Ame+UGKMSnH1ytmiVff0SjQp0711QytcCMB+zRHKnJo3oA73LIC4hwBIoRVYgCDXf01amNtz3Tkxtd6Qt77Ru6TpJvyAzsUR6JnRrq5YiIGr6l8nPQFBjWx6h0Ruifvt0t9rzmvn7M+S1zTY2hZpElYOkyKCd++DNxhh2Eizra+2eSojTr8Nj8aS3X9t/+XjZj9Zm5772FCtnuDjTmeZHPpAa8meGEgSBGbRwJl+9mclhPs+PBzS5ZUeO3c4LB27FU9yaHn3yj63Dhm5AHBP71dUv63IN6v/SWc0BPp1AFrywiTTt3FG/VbRBYI62rC19OGh5K0F3HxP7i5QCSsQGeo/HWpiTDNlxqAPUu79pYNCXXEDX8CQ0ZCVozpgwfkJGgYDKBAYGcUg/eOWbzx7U+wEnYLI5nt6+JmApDcyYgVDDvDDEeySCAA0mU+5JyP1JPEH3a9A7/piG8OXKTupy5AKI5UufskIaDAkwFJnUwLXpyvzMR/53PT/l2cAnUjITjwFW9NbA/SS+rbYaL1Ve51IlBNhQEsewqK7G6lUON5HjqHXXBEGkrWHlWzt4yDP0gyXKtmKDuX2yZ6C6Eivb2JIxJgORACsbYgEXwvZ01zT+fS8bpiAlhYVeGcW2E9b5MaGhIox3gwxHPUILIkqPE9N5KM7QHt007fvGa1PPV8jIv6jsH0fFytYuPDTzf4XYrkBI40FkZRAc+3OTmoytxfMgFNT2XJ+73Vz3z1A52HYtErqOTr6yC8bUMhgkh4jNwMyix4npCLheBKU5Nb34v9XcJyInrXIIiCTcv4D3uAlNjk2f0buKDeejQNLXhkSUJaqdRuk/QAm0wwfpswJCer5ru/dirSS9g7+wh8XqeBCF+lV7LFnJhDIfFSzv3kxXNGyhgBZsB/InGG2bhMykvycEVZBf2tVrHaWBB0OGsqa2G0zf2Piw+2hv4CGrBRNE0x4S1WAXHVB/Q5VXP+4bjlscq96C5LzIQ719NtEKuLDvPiceWOe2gSJAs2/dL+UNDh+o6rXj74BdHphhJAFqlMqNXW2mZIZyEyQU0WM6l0PmWh2FBny8mcSRQrBbDJVYx6DoyKJReaSjt5plVv5Oa7B2F3Tnz4dh+e9wUgObaSuaWdYU8iTDHbFfby0Tajbz8g/7/GI9Vp7YmyrBi0iEnXz/ewliGQC6gu1yQXJcVjz2mazW2AAYCd/WPALhBY5Vd1vfJ8nU2aFb+a1KD/wbRiUCC2NSY5t5cptWEGtsek8PCtG37qv2xzs38efnqK4dfE0ZzwoP3hv+g5hZMCk43S9Y+nhf3Yg/PdD6TRj0wUavqrjvep3Nx3fRGTSK2LWydm5PTejBPIFscsYyJzzmq9X7ZM2lELqEUxY8lM42/jFPnlKmQdRfn/m5KD7A3secc7D9tSboYFHkeERDIi/zqm+Ejakwo55PurG3Xkr5j9jvRnibJTI7IO0VmkgvyQJ0+tyI93KckBoCu8A6qmKmeraJMwekIdQxymeFuYcL/BLZK/wHyx1EK1hiVNuAFD0UcQQNZvw/RtzwqdCNZ/ovub4Jw9GH0q+7EFn3/wgqdbzuX9GfnzZQtz6zrdciF+Nw/dPMSdbSgdnSXgQ++i5A9Z687gOBr4pRDxaEiwmCiBGEIGiUsM6uxKRWFp2v/hD/X8I5GbM+k7VuURseu42pS5aoJvM2RIwnRE030SV/MmziBuxzUFUgaGW45sjPy21CfYBF5IAGrgrIVgmrn4loWvkf4AreoZE9yXxBKuMtnqxPbPehAQ2QSzm7zXI/ragh2wKC5F2uAOBIO8WmqHiHyRJXE4fUnnsWtkKI1rGQGgKwQUwqpnRyAIiOUzaaP0cljUJ7i8ojLErNot40S2HXmeRA/0DAE3346gSM0AGpawkMd/gttiFzdvMOjfQmsCs7i8MMlDAuje5eUeBT9NQA/PEEnmBqKMwlU4+llZkGtPv5V9HQA/P3twvpABLFHDQYkiPSgr3yHcf32yUyLeoXHkhQeBOfNoE68w3TbgrQQDBpEKDqgrSWYfIY9Sq+YFKLjOpK+24XLC4FitA2x8dZlNxzWAZTG1J45AMRC7Eq6HkPxY+2U51pAjDEkm4wyHUeMiwXPTipx1wlR7fz9vhb5PIjLAyJU9MuAeXwQ5hRgtKRz7DfuhOvJr5j6ilF+R6ScqABel9ogkarK4Hd97cJEjXpWWXrrxzq6vQ4hfKTtQ8tKU34pqohI7x2bCb2tTQ7vPg/UsTZd+6HaQbfc3cpaWjp8kFQzU+V4R2k+XF7sibT7qoK2oCbewj265OAFpDhcPSbH2LqJlUI8BXtN0WblmC7+isR4aiDWd5UnQux0dpdxW7wn9N6aH7CENRf7NNqcx7rFk/XKAAdDwFWCx8CSg6oXoM/6hfHKN1kWe9y6FimJHgCsX4BTg0mo9gpvOraPvg3FBF7f40bkWfB8ivuobsqwE6t59lkkpbX+TG8GJuB9zRPX3N9wnX+HHi7rQoUlVav0r93tJWQDQbs+OTodeC6SEfsqP70fnhOFtZv13B+AlzRCCPi/pLcwgYiUKgOhqntBCHyMYM/vi3YhR1uTCGOe1wsc5DbWEQcI1gdVBzfgR9WXJR4VeAVPBRjqmmJdDL0we1IGfIn7qtnRkqsy2m4aCIHKlg1xUiWEFqZ3y0czIEyNC/Sbu57jpE7o08Ofd5P1jEJE/jIrdLsuFOz0szKv4XS2g6ehfNruJMMwNywtj8WH0wGD1poDQ/HGk8Dc8DdZSOUFgKOrNX0ew5IhC3dMrmO5FLrSQ7f4pTU4dt1+gbwb/pbvc0RKBLOTqkmw9JvNgb7pDyYUD605loW/hbRXenT6u/VvcPP00XNGqp+bp1vOiMeOjXFPCSvQ4kokCI69UNM0yhNpUONo0YTfrDTx/fhAbfuyqxtsRtf+CPTnN5WLFjyylh6JU52g3U5V9flvimXvP6sy18fhC7TdPgFjLV9nLLiTXIMLOewTfrVQi9zGdvvVFAn6C5UrEoNhtu8ILI1N5JXR5IcZTKkQkfR7A3Ju/lQV75/U9HzaRzwiL/bK1f1lvntvTzwnGdOcsSBwX8G2dY7aMLC+QEwtTlQLk6PM0Y7gX3+EG8I0sb5RGDWEw7QzEeFdNtVfXqNChGLVKJ0LWa3/BhMZ/yJQsbLo+3RFtn4yFkx/5iliieWIkSAYRX7OrrTxPJFGkd9P3YLvtAoZIiMpbUcOhKh0PyBSFd3QTDUd/9nORU/NIOBcytwzdHVoDIp4inrLqnI7bQQKU3WLKlRruYBnfodUJwCku0ZPqDRtA5hZKdvAUijJh894Byu8cH4NNELosfHEkc5KzeVEapten/yntdST2V9wxh+2LLOQJ+4uy8X6cAHQc1jrUYindtM5xCH/iJY8WGanVfTmwK1O/nRVB0LHQw/lz/s1wmtK2gfFPV7MpNxda1/KTICBrglTCu0RGqmNhckwf8PnnbqRv/qjgVz+DBOBfXyUqW0qkxk0VR0bJ9j65VMaXxbjIqcequ+EnCs2pxYjQcT0JglQJ2dWHifSUxyz24dWsRIj/dDxPTAMXH/mwo6oMmLuEN1ydkvO+4KrVHbpavfOiOl8TQZAQKttaBSAmgsuR7V46D2vYUPANGhizH45s2/rFI7dAqraFDgFrFz1i8ttk9uRZEw93kzCYl5gIl3g7jNnvKMBnQE58XKrZlcJHzEDh5t6KaoaRhU3TJBxQYr19O+pE9P5RjgjEyS9pKfG2q8A9TMqX8wvZZUGLNXXt7Gv0vD9vB4OG+K25drUo/LqSECeNKwOC2Dv24xSo5Mz1ceejffz+/zNNXd6w7yeXJB3TPqQ45QKuHQRyyZAsU8Ibzhd/z5ru8d6aC1es6q9iVv6O6Mo5kezazmX8Q6jX3DxeWD53VC7D3EdYgWSiZ0bP7Gk7LdGH6a+tAVvHzY5fUmjCAQpkDPwFr3hnasBI0KXsUOtk5c+5/vbZ3H3gLorw37PTFQyel5V+FcNwrP00x9qjBO2B3+1ZC2C0xI+nIj/TGLMGyYUr0zEH/zZIjswj9iZUGBIaP08RFnYqLAVpUZghldFDOd6Q0N0joZIj3ulrarU6M57khwxSTbyjZTJH3u7LTTymzCk33+dD7KUG2j8tY4n7W+RZ9fw37OTnEj5lM/ECAI0n+k67qKSBIPVFCS1SBdR70VFIF4ZcbfZrTjdMH9PqXEIkPBMqONka4quebGX4QTb4NIiMy8theDXrDlzrT3QaoFIHnIr4vwx8chJ4dC2tQTNDyUZH81+cr+fftuESU1EZf0mryQrdG4WTjuEZ8gRFqjcni+lXP4umHtxW/AyUuiLaqGcZO1Opitgt/QR2epg7vSvO0XuJn2WEKKpUIYcNKgr1cVtA6cOOP5F7kVBS7vN4yeoyt0LCVm4TaDwEa8XJpDeFvJl6foF28ffGP+Qi/vE9b8ppNlPeAAaW0UskiOBfW6sQfCyXid0gJIUONGJHnzBMF89IHMWeXKD3c7a0UikwtF1+KG5BynUbpXjx9vgcV/Q1lRsyScESNhHal4ggLdRb5t+RnZKdxyghNGXx86jl/gyDnBF8EpgXAYHo90J6Hzkvmy9p0b28hw1qhP9YELd73LtQXv0eoq4jCrVXHt+9Llh9V2WGBfsVZBcHt51e65q1CvPGScoMmJpfRuRnqgXLkp5ddYjmzl5qSap/Lm3bANzFCQTfHTgdn5iQMvJV8u+GcE+JE0MJ1zLIBHGZPYBIhFUbC/42YFVp/XpEf+zzwbc+1Fan8gwQ/9D9VYQWtu3iM5QgVZmKbIiA+2eMz9xu/HgqOb0/HRqvREAAAA="]},"https://developer.android.com/blog/posts/smileid-camerax-android-identity-verification":{"titulo":"Cómo SmileID amplió la verificación de identidad a más de 18.000 tipos de dispositivos Android con CameraX","fuente":"Android Developers","fecha":"2026-11-11T00:00:00+00:00","icono":"📱","extracto":"Las aplicaciones de verificación de identidad para banca y registro de tarjetas SIM requieren capturas faciales claras y de alta resolución para detectar suplantaciones de identidad y falsificaciones profundas.\n\nCapturar fotogramas lo suficientemente nítidos para realizar comprobaciones de vida y anti-spoofing, sin bloquear los dispositivos con poca memoria, es un desafío común para los desarrolladores de cámaras de Android.","imagenes":["https://developer.android.com/static/blog/assets/1007_ABL_134_How_Smile_ID_Scaled_Identity_Verification_with_Camera_X_Strapi_788bf73f23_1eG2SV.webp","https://developer.android.com/static/blog/assets/Donovan_Mc_Murray_9413499dd8_1V0INl.webp"],"imagenes_b64":["data:image/webp;base64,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","data:image/webp;base64,UklGRpYfAABXRUJQVlA4IIofAADwrwCdASoEAQQBPnk0lEYkoyIhLxRcOJAPCWdrdcgP/Zufrz7X817Bfzvrpr/9rfZj7lf17iJIr/ifFX+X2LE8h2vXqkD1c9lXei6Lq3/yC/+ILVjU8cVnUJYkQ83VLPTNuM5KtX25yyhRelyxbqyv4TxMnxffd0yKmHuosv4rM3OzSzdFrZ+myq3jaxECEIAVDXiX7fdHUdychtWJglgD008kKHpd9sHqk2/d2EdBXCHO2emVJFCLIdB+73h2vIdXGp3ebz/uXXv/6nkgO9wjiiO1BlJsanP2WMIwnfE5ynihZUe26VxZbpau5zc26G1EH/QexBKqlbGT7T3Avit4n0dEMEOkz+OUOrfWiG5iCjxmKfdcCBDBb4reYmqVRPFNkfmB4d7kH9w2NS+XAHOeTLpNoTc7HJ/f3BuLOsfnldcoNIf9WQm17E/tDQE4R5QVrecxVC1l4GjSCJmEkRTCxYEpnuMkUUmf46ZrRJTulav13KtlXRZgTQeb+39IFF9r/vN2V2JszaShxmDq7OiugNE2heHhK0EISrjScSBInDjBML1aJYXcdzXaHe4HsBR36oec+XCrisLjN2p7Q+fZ9X2kqlCuavYeHJpR/8M8dqzDwvZQdGzJiG7wGNdOp9FA3CVtuvpB189J9cJwtAGll+Q7V7agyorYBrHVhCq/pDIXTBgBUsvyLtkJeoACf1cRf50gC9hA6kaoH+XIWTH+7QU7BV1HAnQbUt1MtG5qQ+Ggprsy6+YlP4KdhCivHJZW5il4EmkmMa+2Q/QaoxaLrWUv85PlDetRPm3+3lYV3LizqIzz2eRMkzo7TPWNg4SvSPMXQYJ+PJ0FKXXToZfLEgECv0y1TYhLo3J2lS+ceavYZWkGd9FgMVgaGfw8wokquH2DOWNXXdFkj16BZmz4jyDdVG7GyKT7v1l7RTKVXVflV3npMpBvgpNPa+IEpB8WjH3CA9nlfBo0noLeH71WYR08ymawWAv4zykoBXWo1wEWiz9K+DiOknNy97tvzHZyLYUQA9OUBvU4SwZcCXbZUfr4wdgXBNvPpqUIgW8wJsaQDJnfMSFxcxdlIuKVmWeqlKOCzT71wIpxhlDnJIeG3Z8/BvnlLD+l4zote4w2L/tudDFVHJWseoHL0Vl4plG2EMPTSU9yK5AD3ousTVkjSotTZ2J2z3ER1MtG8jfObJfKMijTVgDoXgSc31pJ9JmmkmlySF12NmNYCcNdpn97fG2KnZE1C/rLpRtEQ4GjuMoQ1Vzxtj2dySWj0KRoMwbQLDmysaGPO1mTpz1huZuzm49faIvUeNMgfsckLwWLLjGXspciQ/d8okF3XKvjBT2ChzzEYRwUOu4NpcF1XfoYoHSkb3XEwqxeKxkbkbrnfsgpPmHdviDDD0GWVE16FrXeICVnAifmpnCj1PXp1IkfD3NIkBgK/YoaxPu4q3dieLRtXgu6UDo6KH8dhFiEscOxyxpFW3hnW1blIJ+inIbNnnM1p+7TCSal7I2Kvs08jcwDeNFcHbKJkpzHWdMPgmsiIdad2ZXfr0t9zFm1/ChsX9KsLdFja+yAoHZ5F1SHLJNYr3xZHq7N9X+kljftaEmPh/q5N0NKTPZ3Uv5Nwg9ILuFqetW7jkbcnuC9SZO9hrBisMI3zPbLJ30/4Ue3lbyIshQRDDCtcAJPpEHM+GhV4FWKJAOknXuNOwUStAtUOJtVngXLlBEqS4gLJWn9cVEC3KT6M1fjHVIS8ZLOrYAGKBlrAKokUxCoZ0EjdusKVzO0HH//KWdCMlRDOoN2h8hxB9sf6n7GDncJSz+rEJn1ltt/yfh3BpBP3AjdLW52UW0kx+BeETlo2SHaTna0IYl8jSwgJTc00MZZ3Nc1kly+/+Ng24m0mwAA/vQInoPwvk6I/Dir7OMK7+1CzJ8ToBsrqFWb4VCfv99x5HbrW4a2FxF3fsE1IrtnzlHmAcqbY8KIjMk3DZfN3/BKWps4ZHhC3qLfxUzeECqUiUhmsMIZPsHRtEXmTvp0HDNYrOpaq+bOxkJ/8LjmzU1P2qM6BcOd1oK8bWilHgiy9Z8RLK3t7Y6njsfGzAbwidLtW6rosz5suj4/zkJqYDK4S+yc68RiKvp33/TXO/PZQT+HqVOnGYyHvw+Z4D7W8lzPJ7HzRUuD6ZjSwbJYMS6zuAGPTzMLJJy+uz0HKlhLEMmA5TmzNvZtprq1jBPfw3Ub46HzfROO9VD+S6H9eLOK0Zq5k7c6g1Ueft78K3JCgbMeYtAUsIcbY/XMPR6CUZXI0vBynt9HI0dV+rgr6Zc1+xeL0xOopGkt072cRQOJ3rYip6mhkJagPWDltfkQwVqx2QPQS5RHOZ6J5QJS39fTCf2drVjJDNjGWnIszGWS+A4FUIsxDbqtNhnRvBJpz4VGH9weRaQ+M97b9GSDdPIndx5leMna83W9wK8n+cltU++bRojiBLnLns+e9nmu/CBSIXadH42SLA1d1+ZBeSeU48t0WNpjKe3ooIDZvjuMs0FPex7WplTHVa8RsYtX/wDmDAfzU4m1+D5ExuY2UMapR+XmaGKMwb1fLNUiEaMWaGosiMCP3dwqAQfm3t3xwcIWnOqVWiz6jMMYICbczM8JqCz4HXWi09LqLILlM8oqm9h5hOLaAPK53scIyz/6vZEhwOlB4kphv/3ZB23uibA4+vc+VXbqJwzFk8l/PYSTz3md4zVFIQOZBJ5DTd7qC9aDw8kFBW9OocGZdDMq3hCeKnCSB/fWfhIKPJMT170HC0fHvH1ae1X29M3JyVZZqbowgCGROiQNzY9ZZ0nELjJSXGCRng9WroeS1rUDm3OudcIN3uoVebnQWen4q6Ol/QnEAkaGFVRSWxm2H5skNljuCa9kewg+JxoZr93pBUn+cq7rhWavQ+fP2kL8etjxvuCHsuK7+vdQLZL3GthIG/8i7KfQnCLQJUYRSAs+axfXaSYWvLqGtLbzd2tFyTBAnuQ7yOsptm7sHwugPIu5GGWopm2Ep/5vEFqs/VQPOEqUGJVXK2qe0V6PaTod/OT0eUOJAAIiuU0OZfs2siU7oGYLAH3b5Tot6Qe6fW5z+KWsoHs7YO4QjuS8fVUS0nSbO2QZJx0qy25IUVGdeqA0H9UYfQt1S/2yYITcjTTw1h8JjmGDoXmHiBrPCasC0/kI5XOyO9pmHbnnefsNnn2LNVJXKDX86x86I58iIQCEE5XD4UFtRSPDlDlFQFlPaI3tNPK2PGNfULhu4Id60qiJk69Bwg/IO/m7rcSkd7fdXFXtAuB1vNd0zmuMfN3Nrp+kUPGkHbUy4TssQhHzsKys4u0iYGECfP6EiGexfuyApktRVjy9bRN7ZXSlBIzQ9pt7EN5ZPjlloix2zHttPKR8orooaG90rMexXg/7ia8ekaM32Dhnaq+kSD/KHrgf2jWqMlBjFmL+O1RrV4wQP1C+7pf4pEejhe+I3T2+7kthF7Q1RsrO83ncCpHXguh+zHwdOM9j8OxJ2EQQnVQBFft9C7qAtGHg1DDrwizIFbQI4SkfwkPpWysbazWbejIxMrps4kf1t4TbcXkYKTcKI496tlMs+nm/rrwX+jev3Ao2WklJiby/AqfVHzdWlC6R6O+A5/oQBTC3JqihTBUdDtAhMAbsAPjkOsBr/fudqfaUd1TOYZASEP1fsyOP3SZ25K+uSXTFk5jUr8CO/f+7w0pmUaBvY27B5V1+2Nj3ypAv2BsNeNDS7zkvZs3KMbXEwHiSgxkky9/6oWJjxYG87DCnhkUvoUAlNuQ/Uuwd+GzqCQKrldh+LKMppBBI4lczL+vFYuTq44ZFtnYZZTPFneBhoc2i2oAFBH9UGUHa3Ac9qmoSG5YZ6z3+rRLVTWilGEutii1SX445F2PIvEHZpu+Rd+qBpNFV7ciEqt8x6WGtRpr5IqFMJ94W5bEXnsMy6lI6V/b34xz99cj4h+3kxsN6Zc3QVFoki/n3hVsMImc0IpIqdLrgD2oJXoKHDPPaT//sNyK29PWBxNTIEdP1qKcj3bs1FkItMxqbH2/RsNFW+2q699KrSKsC7a3o7HPkzOptBITUTZi3jRN+S5f7angVVoTZplwQGqBYJptCfVDCI+27ke16lG4TZzm7OL8pHlbb4W9fMoqtrH52y1XecP7lv7enx02jwMjtV/+I6BmOM1T0UZ4OD2iR1T4UdHL8ELEHPuciLlditBgqIe1hdLsXiIrtno16oFEuF+pzwIItk78a8fcTSOSGd8WliDoGKWPE+gjnerQXUWdABMqyX9/Y5dGOk0Cg6bk78aw5q8DzNbWv6AnoVS31oxH1SbLdt6/3ubrqcIelj88abkM1ricOcI6eyOXtq7dwINrj0Ooo39cHvEKwXt3MwO9cUrispk3dcxZtCEgUR+diD802he6kogWx3TlRieG6fb37XuMmsn7OF9oBnYeGX27pUOc8Gfrd2bRI5HR6uN9aaNqyb1LPvrr5p9TUzyhxQzPgG9u7Uk8eTrBle7T8N8xvzU9qrxCdC92hTAImpH88yFstYxIquLbt4z2TEk8lf9ADF+5pdLyaIKCHop6LrbnXGrtT4m4pxnC+b2QJg5BUWRGRf2z8leZwc1NrG8sZEJFU3shoUoPnOkAH2w6fMa6z6XC1NM2CdTlJQa6NkUh2/NS/tgxfWlJQTNEBTlMqJ2CoWjYD9RRcjUBsmDt73IOdnt/RQH4BIdcQ16k3x8WRIYod01RwC3x9j3FXAZ04ijgNTNLYO5MZvLa9svPl3B41Z2RqD18VtELSqvwfCwEIxeK7wpmjtzCQc1b3O4IwViI5H7zh7Swcbz5Ty4iqGzlZOowyEnt/lnIjPPdeR7vcd+weQrvLtqQFa56gBC94K6w3cW3Q2VXcgmttfnRvReoggEAze2FDmpWR5/B2+Fc/9vRTctRS/zjj+M6TtitdZTNzfFc7SyoSX3JCc97llztqHMX+FALhY7K1YIzrbEfCHjM3SLnNS1daK73cPKnRGDjG1So2lxHkZG926NytW/T/pAvIw4KdYgoxMZpkT8+DCRlmadWRAd8WsUvXcmlSTejXhMd0/N+h0SZG+sDb/AkfQ5SQRQatshRR6JIsWj+XAbjfChFjaFxz96FckDlxqTQLwoS2IUMjZkKl+DPnNd/K+PiMX7Onm5H5VTFDIzXtjnyMojNF0rtTSgUbVwZ003gSMa65sVBlRoGbzSThqTvWwaaZhKtdr0jMj5/tQdhfZ/LKoniiTr2O5U6K8JgQTJC532XnRstsseDB4tQ3NEWTVh6zIisV+wIafEZEjx1dlEIqQl2PPxh/Japb9x+4k4yOxfD2l4B7+Wpr4JIWOqiWvziLcXUs8ahmCLlawdnOxuodNfTHH1ti2K2Dl3DRKlvRaC4edHHpUPLnVduxacLoPDcd0zUPQ2K7oE5km6ewGRGM/n097MmYG/UcQGMvZdqxP4fJNTRf4rT+S4K18rpYtMrBJbOG/wmksA2c0JWQs+QDonGmDRhtILqfYvihD0x+FtD/oPm/lM6EoM2/eB5NDtaK55+e6m7G7mDUEs1CSI6YCCtS/5cSN4rVsnsc+fxfBV5tKouWDVES4nTABEK448u/6nFJ4hZmG+OqL/kEhA1C4G5R2EqF5gmkoXH1+iRs7CIgy0QWIdCym9Wg2Mfjp+ww6kTTaTNvne0v8V/viDNiW8FXSMI5aDxA2EgFm62H/QbECAQhb0eW/jpzlWLxdlvJEm9xiLJMcGEuVuLpOjJsNQ56ii9HnhlfWvaGy7qh6U6AsQ0OQM4pQkEfcPKF/ntXLgfjGYAwNOUrcItk24lvZ3xAdt8ihSGaY7M7VOBGmjOWQ82m1qHsaTK5RK9YObmi6mozkFRv0njCsAyGkNjqFXWMjRxfpKzkeKUiYrC028PMH9d0GdfNqE/8WciHM9PZ2YxFvULwBdCjeOpZ1aQZjybp+xsSxP8eYmlPJaiKcW+KTSF5YKVtuMQPlULmBoy9f0FHrlkB77qO1HhcgVFaHZAoCsc7bGFErqZKOD3BXAVEtGxUc1KP1gRe7O4ug/im6mEGcQBe1MIPyWVOL3pvjG+P9QiDFvYgS2ttZyKIPFkr9fohsNK7hKoYicPYWEt+yB6qPEaJiVrpZmFYJhm0a4hZDWhQaB1aRKLcmVW3X+5fs8hPpMY3fljdM2nh73YI3aR1YmMFWU7p0Ibt8gwucHTyqTiHSq3+I+lTQsYvbOlnUkA8/aqeB14o8j8w2SWhdwqhqjpR3h8LJilSVw9orXEeWLipyxCQfjKfcuoPDkTZpaF3eKmeGgPRYid0b4h/b6n/sPG64MuM/l+FBjknLzTydg0uW1NfuHR5WeBnBtWvgQeGWg439R4TRPX8ZHAUw/CEShSi8EdmjShiD/Blt1DjACQMKq+rRbuKFW6n8Cb2OPfsLY60dFQZhEsCOpY8Gg3R0fXXO4gKeRSXI34/BS6crKCni+SGioK6J3+nfR1QydjF/fZ1g5gYn0V4fPMU/UrTdI5RLbdWdL4AtSDtYX8GdydxdUzhYOQRPWo4GMvoHZ0aQACVSBCj8o1si6Iv/GC4dhbWlqGPdtwT1L978N/CV1dyO/k6Ypp1zRM2bHAb1gArGS9cXzFP0dQwLpdzLTgiJ8VfXwUGz4fc8FSnJOBj6sPjGREbrlh/Y1+Gf4abLmRcRcuFB4ptLmeS9xoEmBNBpAYb4s30m2BTbYP20l6W9tG335SXKu/Uqj4LFN+mQS0CCETlRulHHX2quJfR0oVS4l8sGH57j/szH8RMyetbQjkIa6sTQCskdVQ7y0HPlV66KMCyiSv1XPs1Yd9iY+RaTCBUpno0pe38RMJbtYt55aWozDfUzK3/Y4J1EV9Z0oWSPnZqr90jgoht5XQrDmNpdksQvSeI9xWPvcMHatbK+s62BDiPHoYCu5fiO/8mEyK9MuxxiHInMEKQwaFpTtD7RT0oMn6u7JARxA/9E078PnpIExIx4a2q/b3DDld55b3k6Wj5/5AZ3A88xFuN7C2ghT77yDu2v13cmp4EA2NiHL/KdANH0iL5KASK9seEf+EgCXmWW59jFv5Ikul09XOwgu7m8FzcBinLouaFYzdWjRnxd399c/kWLj/5gZJ0vqam62KY9s5mYdpC582heffu+2h2coWrPQ4iJ41bwQ1wK3GJH7Oe2I6AHsCAUJcW4kKJzQIG/1bxU1rruLpOtmRvrenprMlEU+ZW5R5Y33/oPtkk4Rdel74Fpmj3nsDoo5HBM9BIc1RhtaPaUSqba571OK21mKYZX6ON4Px8uehlSe3hmJ2eNQwXP5cSOYVFLSUVSiOEgEY9RhjaoJCGNbj1Wk78j2yJvZ3W1PvQBHd1gsrR0z0hgXMeyGwz8fQtQPv9bEryWM7Q3P+3lxGlvu9piQeXJQVKz6P/F2yKv1xWMpKl+4A6nPH6e5X0lOPeQzi+YtdXE2np4PmKNrPP9SLVDed+6fRP/VLEKM7ZO3mIPQ+YvQFrXuudkF90Ibo6Avlw0d7wJXpVTftcQ6p1eEbQPYXAoAlSd9sw/SeD5nzLGUV4WJ5PevdY3vdg3PQDy2kTFyZBwQrC21BGBfYbl8Xu1DDO1W2Ai7fpn1wni0ZhjM5fbMdTf961SmEY1K+u8vsc0/NAaLT3gQ9YrNwc8W+n9+AWnNjZ1h3NJtDoTzKjaaLxguXk6Gt9lFehxgDBhzCk8ikvpLQ71m93k5ED4tsAFzx0OMRFi0iEXapZnANK8QGHpfx99NHB06RAdXwycaTmUBAZ5KD39+5BL3FoHP7H+SmOlp+p2U92KQLUkD7610hoBOE/lzGiZMbOy8cvIZ7gKwH4YjKaDb5pLlR/jT/5ovrx2vNwrPIbGUZtoH/fY+fp68r/1uUJwnm92htitu6u2ShGZiKQzvw5dvrAVsQTXN0NPPqL1H6O+J8qwKUZLfrCSExzwCXMKEQfgwVH1UJ8jl+hyk1DIK6TwNl8Cpa4gwXcCCBp7X7PmV17DitAvDatNq9+s6W6iZNAlcW3iKqBqjcNMHh7EQ/Jgp+wgD1e9mLzyjiEsfMYsnx6z18AZCU1efKBnObmAc6Kh5l2V5zxdk0Sstb2QHexThYDExQfxDWdrINpxtJAcbwcOleQydlg5VUyJfwsE+0KQWF7rlEiQj3HKVoCgV/klOK67vrkHydhWO07ayBWMR0qBmz7BHYL0ThtsjVyc5FSomj5XPy962hZEI8nJdOT/Gs5cPNetVvaNYhAvfihnfjnBUMczRz39lPCp2PTzUiVrh6gtJJmqW44Nj4PCaWvB6CZVSk1NhEk3+lTfpHufLxQm/7W8n14zD0ZHBMeO6xWr6uuREQYI/Rb/q6k4bAenAqWs1LS871T4GQE9yMp/YhNsB5QFEYxJFcbkh4S8tMMBbo5bXSZP/vHFDd1d9G499trOZuqQV7afQXhhtWJcMog5jzhoI/tWKXQTshkIc65eWztb7/4J3QzFkL0OKWIr401Sw4yKOwWaXzBlDv+gUuzhHpaSx9g88HxXAJU26xS73cAqdhc7U8dQTi9JDrdxt/F2ISeUNdSHo9bhwAwdufftpj667xHABYgSKAN45xs9qmou6hhPXLklMzIs2BEQhjsMX1pP5mu2Fm0Ey6H8imMCta7UygAZmdY8dyG62rlLvIE/nPbfUtdbTcCXKz9n4nMj6hdvd4c9rkq91BmC3dwmjTZy7/Bg56I38flTGjo/QdeaDPRdkojiXIH3xIlqQjbZgU0Y+uikXSj6sPWjaeaNHuRBUTXSBpcDJbGn0YDnzJRIMUHBmlTACj/n44mQday8/r5cDqDxot1YNGRpPTW7vO2LliwUQK0xUWkPR7IUFzrUHG0mmZ4B7/suhd36p6YfuEwWjhMGZRwqbDj6L91kWckE78+9Lat0N0Ju7R5ZV9Im4wBv8vy2nN0Q0gHsCR5hZVyc+0mHzCpK1ECkrOMY7RuU1bhrFACc1lq4IMa+D1Jyy1tjPWDDZjR5QTqPdaK/E62BlKNQfF0dOoH/vJbOEx15uh4IZsVBLUIvqpcyHsga/eMpsoZxIL0a7LeeRj669+Yq0y29Ealc5GveD8BW9hY45oBo/w5gLs4uowmNYCYqHJj1SZM3vo+yotAnWFnFLr8sIxwmFROycMcnm6j/Po0XC+90itAcaBhTolXapPYbmQptG5WlZLBqa4kwoUNpiqOETel+hybyyJDitC3P/dg1ljfVIrQb0VMyTuUZBnVygtDJvDgoLN7Rluk2ElQ/iS30Vbe0OuKecYETPS2/F56I+5qV0hG1ecuy7wVCjg+j5/aX3Pfvsj5iA5I3pYhmWN5r+iLO0WdUcapkdhS0vFLtHX8BiuAQ42Q0eX6NsQuJlM7PGMLVmE4YsnHvbgsg35OSk2Wt05ibGkS7Jv2aBhEEsRIGjUH5CUfFXaOCYRVuKGkHiRF/7bzuVWC7pHk8sRgZWmqUsVF+RkPO6S2MC8l8EeEuC449M0ilkhy096YsrcJnjcWfJwtwr3DS1vwg1RLM8HgRAUGhfzrluStXRJFfI8oVv6VTOHJuQ3FUA5NYeTzv5X4TuV7s9i1dZAkSF2ywFM2B+cZadm23RDSsiOiUmRS1aR+9R5y/niSVZ0096q0i0Y9OxxkbhH0HTk96/32CedvLwouwC1S0KTmoFQUARryNnxJS+XNYYwsMugLSGirFVwAD9TnWja3lsHOBLWMXbi43NHOgV+Kr51BcDQsrAoGFuUKFpbvXTVNgT6MKAUbqvqRdGxlLE4paT6wa1vicrFkMWZaR71C3x9lQMSp8x2dcVhLybsZ9wea/V3wKq+xYUHQCYip0qIxbq4oYLaun8hmt1oXsB0Vs5jYJqFjV96qUBP6mBUleA02Np7Cm+g47iI2eeARJMFcSPI/d6+BXTrzkVrJHxRkVdZSvQRmcy45k8nKSlocTLkJ4QymuXbpnj4S85ALRuw2Z04TQo1J7uUotOJklIygX5KJ9Le9UxxsZJRMy9BeI1LW5EO8vWW7rPVNCicx6A2BVdnpFNeVGwHk9tStvJZC24prp4ZX0b+YpS80Z9Fxqd3FFsecsNYY9G3VSZBfZyw5kFC7y9FkKWPpXZYbnpMftkNsZY/gPALbo+yq5wdA6CYdSxOrdJ5eTtAKL4x5Lf8tp1i8wqa9VYLHHRmZr5dk45GQ001dI+SM2Z8mNkLPx2uwhfjDuQuCETpxmCvsDxUQWihbpkHcw9kmpKAw5OtGlp6RD+SbXqPS5mByCWP0fqzbp9f7pugeb8W9GIWHYfCMIzRYfnEZ9nbRN6aXCxWp5n7/TV4SYWSY+BxKXPgY5UC9LbCwwnNgWioukRg/Jlf4VUG4cacuVEWBB9eToZZUlniS4I+/vdIe6IwISpKWs/WWJ02HuRPPFUDQ+IzK3Lw6D/Hx0/p11IdUolbrMvE8rhJOoRvRd4iHyva750gfzZ7obURwRAg74Ys0LnCK+ihqNz+pjgf4YWDtsbItc98mgIBYVgamjFBQjwqBW7N7N43jifzBClJAiKCACCscAvMpsjud0xIqlaE6Ek8UKAT837G5ZYF5x22ayWY1mYStHoOxLX5SyiyhQuSQXeegcm7jOzHGliVNC5lKEpHgIHfvGcoHiU3Pv3aEF+ysWZTXhkbjjnMc+RoEay0zP6Ecs7dhi2r6RYpMFr0vMKD2KbMy4N31qNbzzZH7piQxY8g3IU63AKiNVQpHGUA0bRXEADGDAAGJ3ltxl3RgY53vnhma/9Yiwi25gOiMcFioEEU3SDOYQBd334wA"]},"https://github.com/ggml-org/llama.cpp/releases/tag/b12396":{"titulo":"b12396","fuente":"llama.cpp","fecha":"2026-11-15T05:41:14+00:00","icono":"🦙","extracto":"Actualización técnica b12396 de llama.cpp: vulkan: optimizar la multiplicación de matrices para N estrecho (#31990) vulkan: optimizar la multiplicación de matrices para N estrecho Agregue nuevas configuraciones de mosaicos \"estrechos\" para coopmat1/coopmat2 que estén sintonizadas para N<=32.\n\nIntente manejar wave64 agregue n=16 mosaico para cm1 aplique la heurística RDNA split_k para estrechar_n en general.","imagenes":["https://opengraph.githubassets.com/3819bb3098a06cfebed4aa4d6ec07cfb71e4686800e0e179f2093fc481d0233f/ggml-org/llama.cpp/releases/tag/b12396"],"imagenes_b64":["data:image/webp;base64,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"]},"https://github.com/ggml-org/llama.cpp/releases/tag/b12395":{"titulo":"b12395","fuente":"llama.cpp","fecha":"2026-11-15T05:25:27+00:00","icono":"🦙","extracto":"Actualización técnica b12395 de llama.cpp: vulkan: use GPU copies on UMA with uncached memory on Intel ( #32024 ).\n\nCompilación oficial lista para inferencia local de modelos GGUF en Windows, Linux y macOS con soporte CUDA, Vulkan, Metal y CPU.","imagenes":["https://opengraph.githubassets.com/1fe24ea0bc48aeadebf91a7ec13f21f8868f68bb4bd0b01f636537a1ca545fd9/ggml-org/llama.cpp/releases/tag/b12395"],"imagenes_b64":["data:image/webp;base64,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"]},"https://huggingface.co/blog/allenai/xybench":{"titulo":"XYBench: ayudando con el problema detrás de la pregunta","fuente":"Hugging Face","fecha":"2026-11-13T17:02:35+00:00","icono":"🤗","extracto":"Los asistentes de IA verdaderamente útiles deben poder ayudar a los usuarios que hacen preguntas equivocadas, no sólo a los usuarios que hacen la pregunta correcta con la cantidad adecuada de detalles.\n\nEstamos lanzando XYBench, un punto de referencia de más de 8.000 preguntas que prueba cómo los asistentes de IA responden a solicitudes basadas en conceptos erróneos, como preguntar cómo espesar el glaseado que sigue resbalándose de los cupcakes cuando el verdadero problema…","imagenes":["https://cdn-uploads.huggingface.co/production/uploads/638e39b249de7ae552d977b5/aOWdQgZ8ioJcx9Eii4iob.png","https://www.datocms-assets.com/64837/1794335992-xybench-stackoverflow-results.png"],"imagenes_b64":["data:image/webp;base64,UklGRsgMAABXRUJQVlA4ILwMAABwTQCdASpsAQQBPnk8m0okoyKhoXlpCJAPCWdu7mDfUB58SuFRoVCPA/u0B2/MG54/mP/Zn1fv9d6ofQA/uP+k6zz0APLl9kT+zf9f0rtWd8uf5DrM8vdKNJC/1HCfwAnf9oFgp4I8c3eN0BPE2/7/9X52frf2E+kJ6OQhF6k5O6IdScndEOpOTuiHUnJ3RDqTkTj4Pnsj+hkK5XNFh+SQ90S9vLm7S3GaunLnuXDzHOK5K5R9vX44CYvpda1vTu4EMXLMDaPtxE4ugSP2FeU0QJPG52ubxED5b9iVhkQzoBeMo1t3O+I5sRNAcztV/50+xiRRFl8N9PrkakA2qkHetOe4+KZ3WZIhe3eRrr04HhVudbwwHQLUzeaqlD45/6RKdWyYJpr9tuE8MmjKsK3et+INepOTtnV2B4lcSmWeopPEpeIJSgDlJon488Vq9AP3gQ4+Ghmv25lkjRqIDdgx48VeujhqAPVLT3YhZTnApsEL3FuIareVFwhhg/iH2QTRkf+zYB4MDTiKVgzZIQJu7U+VxIaK3TVtgoBkyMeHzXVho6HHUAmtJh3hBgPpqREpsE0f/rMqq9iGanqNqXBy86WGSCk3mWXdNtWghY454p4SymM4vkmcn1nBI3TAbDq+kUUP+fCOrfOt8iFaHFFiOaZTu/AMoaZGzbiYlFdBbPR/z9rqi0qQj3uiOD0oj4UCziwvNk7IwsBqBd9w9YrK++cx01Jk5+dDxOfPzrUhBHQocReplbmoMsmsTevWXmvxMt4AWq8b+j0D/m70t8o9EyeuHzXVho6k8KCo9Fho6k5O6IdScndEOpOTuiHUnJ3RDqRwAP7+zHOl8EmoVhAAAAAUHivzdtu3xBgyaWRkx1PWG+uP9OMXXk3a6zouAeSyb5Ucg45co1pyBzYvo7lvx8t7RVzIEgYBxyuCaoSIAcyb0Q9t+J2iY6xQLWTjoK1rLQVeFdL/eLP9266FQZ8L/wWyEQj8GMVnixrDrsk22MID2C1V+COdC20zoO/ihYWMmPZLo9zMTyrsJPtJatBwaKQyu2KVbYW55zOUWAdXia7y08dB/LB/VvYOdMkO0yWAapXZ7pF+PGR1RJM7TVtdQmIYY0XyqcNXATZUMzgvooUuckm8s+Q11yRWJjOUynKfT1NfRAlIl+oRVednzVjaki/7TMR/tFJCu7euIqGmahc9VmsZHAW6uRlhvmKyYfuWQhM1BcVmZ9lAu1fxaq3dCQ7GXvOVyrzYpYcpIAThlJcF50h4glkzW3xiU/H2WnydMGdJpjK/O/zVbHmL9pEPH0fF1gjgced+l5lvlLeLy4IptElAFaEdxf5LjlFlIJ7ma2Q2XcO1QYaS8Ypbs3O4v6XGsOSeNPkfQiBJjqEsWJ3eivgbDiD6AUDwgs2AeCJulSFu45pYNB+/+IdoMIUTajXTqX869NU64GO6FHpV+3ggTzfDdSr8weKrEPlxIAIcmB1Fm4mwAyTg13QCl+psGRnAV+Qdp5FkbbWendLpVXCNXxy+6tQcE/MVmTDiTWUs5u0mm1+eWKzz5mJImktZE8POxkacabza9//fkojbvhouPw9tMzEYeB9gci/I5nPqSXrFvhy93cX9KBWrqPSrJTVFwVVwL29qr0nZNeI+CitCn0R67a+JvvFqEFuQoBD4qOyDH7wOVnRnisn2GnOnT2A4AewpSws1ps4wBIzrNzmEhWuR/zbyu3SdQ4BrCw6NMHop745YCKUn+q6JGbhVXZqP9ECfth0mHzvgfYBcC7OHSK3dC92BR4b/FuZysjDQX99Mfnzvp/G8HiPVUVkfjV9tpTEc+1MPOg9bYEyKMxomU+zDaPSJ99JW7DVx3EDkWKJhi3vFePQhjh+XOCowPvE2/Du/Tz/Q1icxB4Jp5EOYr9q1sH9dJ58K/GPPdZ++4BdDXGYZlAqwwC/Q6pW+924dxB7k3ivUvGgOPaeeovn7nAwHrPBS0hfAISKDbsy7OWEn2E89fZT32ZbiRXvpvqcGjY7bGW4AuP9xLvemhIs99qQqNwkrMdk+SPYMhwdOgp4CAwKZK8E3WBBVIpiGHu/bzWdBqWbeRU+1eHKBsGZ1/fVF9wEMRDV6b8xRXHhA7MhxSdyGmI26p1PZXO4WYYFrp7or6zsperlv/4sfAxHesvE7uLCeENxebr5FbKZuwz/BgZOkwvGPlZm4DyS7tRQmWf+zXcOG46EPCq+KFYMhh+HTTeVMMVG+0uEHbGwMlvCPMvQaEauptSp1TenUUeDSe6NvfQ4z1YUuMAa+d7ggP9mc/a2NRT9/Be5CNGL8+OGxbndNmSg4IeKuBiPPtA2gu7Zv5lr5RGRfxk+Qtp+B8VHo+fnVRL3yQSef314BITg8BsCmSvh7J0RAHeBAz1uwMa5aQqiV2FvLLcU4uOCt+17MiBdibX4AiofgzI8HbpSWa+2SyMefuCysIweGfMD3RfzSKEEw8pv5foGib4jlVd9GX+vbKkcespsnIpwznLViPgFy5kaT0JLFrTN8qLseB3vjwUwlOrPzHf+tZzSGjZuiWyeldjvvOVAXyOsacUW0ji7FIIr3LNaD/8WsvK1h37D5ARa+wxZLgogbH0gvU8vvvkYzeLH0W4g++QYqrlFEQB3r2wx9JKIfeh+5BlzijUf9G8MfA5IGiEYQFW4icXp7S/oJjtQROpR3l2aej1ndGsI8RoNkTa2UZvb7tMc52x+IRRbv6tCBvjVqwlrf3+nbv3uxHb9Qc2Xse/Kg2iwrJ5JHnqKVfNZQxmDZ6LXLtFUFFSdJQUcjeNkiCs3RGGfyzB62XjxpBx1dnU6ExWbNsn8VdLgbqZ7NC6SH6QbZ5cLsxcQGeB74BB+yu1bgJDKC6SqtoaaATtD4fmGtN8UHvQqHrHjCVpk6JEI+lP7jpF9HwZEczp6Mm1R7jvqVWkvOJ+opG4mmJy5Mlci76x+V/Y6e/ykNp1wExJNCYmVAoWkpYugWyK3lhYt2KY18MAqSsaQ/QjRKYbbf6X3/wyeLCvtw5Hdye+OPxBBU5a8vI8W7uJ89ZN14RHhCa8cz17jmuzXfJwkd6UZzWC7wDDr4eZxRCXLkLg+fMEfoiI9A0t0OcgsncIOH87R06P71m4gOijwkXfrCvICvin1vYjYvg4K+CbSd4eoYXtuBgMRXai51lTcSOAMyZTMiPxYacOgS64dWvfQy+64JJqhTUYIzvgjFSPrW5S7MLEYk3FUHJSvl6bUa09lr+dMv6WmH5t6dQOC25kV9Uk/wOfFqltwJMay9zmIn6mSs0Iz4+WOQwFqJd5ECfRJnALDbAeZ42bk6CNo+xcNmNvBJOYBp5zL3cE1E8je1DUKlMSqNf5gUtoEvm06ZN5cEujbGuDWLrp7Xpb1y4I42x3nseCDR1IrOI9BTbARSiYGl0b2TYRjDEo5Gs6pKsd9odgeSyuYERRe7u78f6zzCCAaSxF9AeJz+0KIksqH2Wlcyd1MzgyCUIUKwL+WvfukwJWvKQj9NaBFNOApWJY+m5WGlH6pmmrNDDlrePK0+0EYDjR2GOWd1dywYJytYE+e38CKyWJSKUq6+546GjmYG6NjpNXbSREBYTYnhsJ+E5erWjPi5jgfu+XBay7+b9Jlgq4e9J35iwSJtqOprKwBdNw/xfh/ESE+4b7+mmPXEPGwmjX/w3UsNJalTovjUfIW1gSlcKeB8hfNNR5iaRu6BPgxG85qOQhphoqK5nosThjSgXVFv244fLvNu53xtQanZOrqdKmHuIiHok+b39nRLLzYp4i7zeZdaosXAVIGxXQHqDKW0A4HYGRUGvnKhF0T7IlBCUrqHk6P4Iv2W8S0y2TB0Cm+ZnGJvthPR8axnzYPVO5x73PRyuBjRj3atbGMErp8PzfTIN6KMALMbqyOszqmYWl8+4xLkgqDkA6iqV+rlcHAoWKWRlCW2NVxqXI0B/209CmwDOwyqYuyIZZHZZL4AfRYvdImCnMhf0pxRMmEquQkEcQjO2D+uuxXT78JsWtFRbxXQr5NmXgAuqU1lvts1PzQxFYcA0sR45dM17821nC0mk3ry+KpJeu73ZvEjJ5Vg8AJNjvQpk2W5izBDgsmuJA4JX1MIY2/WMzsgOt2XTqUMwiHvwLW17KLMKAZ1IlE79hj2sWLT/zld5/459gXgHu6G6JBfU99QgFw2/b6jx+Z908u8E0lAylOo8/bGPIb+VMKQO2IhCyJ0idTOW4xJhAGXY1gQTUaGdhcSqWbqchyY4NK5zECxbf0A6yn+GSWM2BH9h7Thma/ry8CRMY0g663wiv2aFzjwjHlpXSD85POFEekLxGOABGxw05cLKurUSfZbAAAAAAAAAAAAAA==","data:image/webp;base64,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"]},"https://huggingface.co/blog/ggml-org/llama-cpp-v1":{"titulo":"llama.cpp v1.0.0: una base más sólida para el ecosistema de IA local","fuente":"Hugging Face","fecha":"2026-11-13T14:05:22+00:00","icono":"🦙","extracto":"llama.cpp hace posible ejecutar LLM multimodales en una amplia gama de hardware, desde máquinas locales de consumo hasta servidores empresariales de alta gama.\n\nA través de la cuantificación, backends optimizados y una implementación portátil de C/C++, hacemos que la inferencia de IA sea accesible en todos los niveles de la pila de software.","imagenes":["https://cdn-uploads.huggingface.co/production/uploads/63148d3b996c52bf0142cdbe/2PgU1GxpJX_LVORaP2RRy.png","https://cdn-uploads.huggingface.co/production/uploads/5f17f0a0925b9863e28ad517/qD9H-b23e-X70mlX5XIx1.png"],"imagenes_b64":["data:image/webp;base64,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","data:image/webp;base64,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"]},"https://github.blog/ai-and-ml/github-copilot/build-once-run-on-any-agent-a-practical-guide-to-agent-skills/":{"titulo":"Construya una vez y ejecútelo con cualquier agente: una guía práctica sobre las habilidades de los agentes","fuente":"GitHub Blog","fecha":"2026-11-12T22:54:52+00:00","icono":"🐙","extracto":"¿Cuántas veces esta semana le volviste a explicar la misma tarea a un agente? ¿Cuántas veces le preguntaste a tu colega con profundo conocimiento institucional cómo resolver un problema específico?\n\nEse contexto no debe perderse en una charla ni encerrarse en la cabeza de una persona. Las habilidades de los agentes le permiten capturar instrucciones repetibles para que usted y sus agentes puedan reutilizarlas.","imagenes":["https://github.blog/wp-content/uploads/2026/11/5b5fed0ce69f241f469053d4f178383688adb2fb7ef44dff82c1a2dd6a626fa1-1920x1080-1.png"],"imagenes_b64":["data:image/webp;base64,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"]},"https://huggingface.co/blog/ibm-granite/llmon-an-llm-native-markup-language-now-in-granite":{"titulo":"LLMON: un lenguaje de marcado nativo de LLM, ahora en Granite 4.1 3B y 8B","fuente":"Hugging Face","fecha":"2026-11-12T19:07:35+00:00","icono":"🤗","extracto":"Los LLM dependen de su contexto para generar el siguiente conjunto de tokens.\n\nA lo largo de una larga trayectoria, el contexto se llena de numerosos tipos de componentes: un mensaje del sistema, conversaciones pasadas, instrucciones que actúan sobre los documentos recuperados, respuestas de herramientas o datos del usuario, requisitos que limitan la salida permitida y cadenas de razonamiento.","imagenes":["https://cdn-uploads.huggingface.co/production/uploads/6484ca4d5ff9a3d2ee52a83b/6KFZDHIJkxpICiErHLqAw.gif","https://cdn-uploads.huggingface.co/production/uploads/6484ca4d5ff9a3d2ee52a83b/3UqXuyb58P8n3NiHnJiK4.png"],"imagenes_b64":["data:image/webp;base64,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","data:image/webp;base64,UklGRhQsAABXRUJQVlA4IAgsAAAwpACdASrgAfsAPnk4mEkkoyqhJDGLMVAPCWdu7mFQCA/eVDqtO3yivk8retr6gNup/ReiO9Ce8RegB+wHWs/6jJevLn9P/GXv8/qn5K/330p/F/lv7j/c/2r9U/+g8O3Un/M9Cf5N9qvyv9n/dH1e/yP6w/s76N/Ez+q9QX8Y/mn+L/rH7t+e/sTNK/2H+s/xH7lfAL6s/Rf93/gP3h/0/tj+w/5H/J/u77kfnP9N/0f3BfYB/Iv5//kPzw/w3xt/jP9V+f/otfaf8r/0v9R8AP8s/pH+x/tv+r/br6TP5P/zf5T/XfuR7UPzj/H/+P/K/6j5Bf5h/Zf+t/g/a/////z+Bf7of///tfDX+6v///+hUkgJBUxTilFW8lYBbGGgLqCXhUTXnWxtCreLFIESFM0xJRHyD5V6PvfpDW5cYEbX3MDqokEJbxnHdJmPulnoGv1+yvUnP9hAuRzVvA5zfMIwCCMxrJjBp3+i5OjlUZMRGFEbD9jhofpgpiRwG4T7KO6419cRt9sI3d8pla05p42T89tYWh81/8SMclB2l/a5m5ee3kdacgjQ9m4gnaoxFx3fnmwb3X3FFYGg+UVNUr3WPjwQBnLse0Kh8oPKxAh1yrFQTaQC+dVjVjacdp5qlUADerb8jPb9UWibfpW38juOdcj8JGlpSiLdP/IVCaTSKwQ3/fwMs5t7kTvnAjB00YL9U4m40HxDot9agz8uuCqfrwdtqANTd2lIRCCCT3Yjq4k57tQOJ+myWS74TK9OO6hZFLNbhiXENk0aNEucKuLl1y5cuXLliphWD91QY7gC1xYER25vnNGCff80f8l360PAH4oZ2XrARB958De1oVwPOVA/1zMYwceAIXi8jNejIJ6SsET3GsBZeJOi9NzHTcvJvu1ZxKe2rOJT2wb35A1xIBgevTfr0e7CE2VTyNKvzRlx6FBn2hrC03QIYUT4JU5S50tr0lX/KauuF44jaULyvWP1xEhla59K01ExKqZsVOudDe8/2jkiVQVhZlFJOk12Y+aYrGU2XSeg4VL2CoT7WuyySY2Q0cpPe7/QioxkFlNgND0b1VDBqMsinHDv0153LPfawhV7nuIjDJxWebMvQitrZP+UQVdE054secnzus2BdZDICRcgoQAGjr03DFeRx/Tq2Pg8MaD4g0hPjjTPll55CJ2l3gHQw6vUISB0Z4hNhEeO9k8myIiH0RweZjzJ8I/sM+14HluwXUS1bTIcSHJZR/bXpSnTE/2hTRcNBrG9THXAbaax9xJ20mS/jVRBJ+s5ckNGN6+GF7S7ihfLJj2NucnkeWzmeUEK7wW3EvS8G91Wro1kYSJXkgSKWPkTQ2oN9BoafiDCFYYCVy8+W3HoshUDGMwsbsjkm6MHcPLvJa/W6LSekXwK30VAI/TZcTK9/AfVnVjdVE8rOE+r5v/YJJf+W137pKjem0n70dqj8yb/em3LJsJpyRrdFzGquCrRPcm3BMoCn2ioCslb8848suyvZMj8n2ESgzMUo/5ZP5OtZ5vVZhcJ4ktzN3syN4o19KM98bDob/EbtAvLGnwWT52SDQEAkUIJtW/zwsXMvnF1IfI6Y/j3f1lWs0s4DFvy7VSKj38mkXAj1hTk34g1piqfMnQFr3pcNA0eibCDHqFkUr047SNx1hRIRj/vv/nqHdWQvw2SVM7eyKEKPw4BgnKm+oemwmozs2Goeod8AX82QWMLhC/dZ8z9uivveqVnqQ9OO6hZFK9OO6hjzlenHdQIAAD+/weh24R5nbKzMkMHoPx0VKS336iR/QTgWwsjffnbYP201JZy4OXUqE+44ql7SXbCstgQmTGwPpsqMzAk3AhDbTEoVIfAMje2YULtSpCf85GBzmkc9oSH8Az5X4l9EYkJShNIUE7bFWR2xq2PDEKzmsIEP2zNfs0zvqJmqCySY4Fmn2nTfxjxDfE2mrlJvD0f4jrXfhcDZVKKOiTE/+iTka+3P2ldnelrJrIxKcYrTHlpN1qzjcxVHfBGtdRPY5ndhHD9bGtj0fkb1EfQHCiQpX5/wGVoekIE4VT2xJRPgZ/OPu0fJDYjts8/Lpgpa3DNWxx6RjYC2oEwhkii8JeEwJTmldJdM/8P9inNm3jfHoBlrmWf3OmaiF08e9IqEcwDEMhn2Vs9TuilNOQY7yUzySr/liRCqiZqwctZEbuXd3nl/B4Dz0614odhTEJ3KV5j3IT/zlJ53jZ8dOdzr8Fm2MGGmgIAdFLoG+B/p1GIszq0qwCtqcr0ZLsIp4Aq3lFQL6XyuR67LoCNpef0nl/7k5UXNRAIiEEvmP/FNmTixpfNIajD4kdKGhvWU1ZxSpDhCj9HYPl9qOubY/ZIuTf+tYq66c0XcNkW1yk2DimgeNL7hh4Xbug8E4qilx/Cnkhc7+jteMvOv8xoisqhKrX+b7iUbI8gP5jaqLiAOWDx4zBxTrblbc8AQJyLiM0kHt3lap+ta0DHbEl8QGXwHhHa8ZeodICK+EEiekEqhaBKaJxyv853C3fL7Me+EY0rZwST6Ps3imO5sMOxV9emO/kJQSoyKvV20yUOyG1e0p2y0GSzfmCeOt/LCP+nCIopbZ8WalygKYqmamdjb+dXvioY/dkElTkZ7n/IYMdyr/YAtM8X6TvKy95wQyqfAdz+N5ZfoVb8ok5un3b0Nn+BODLgmc+srEYetAXrMpaGhs/Tuc/YEXEN194LVtWdmHiX+exdbjJfABy9WB+RnpRAUnPuwpLWUZuw7nyUIIhchVI9a6YRbvG2C17PB/m2wIDwuB+4IE54Dn+C3iXXD7CFd8Mcp58dGOR4Ht7UrAx/tKKNLr3XbcQ9MTyFUywZnP/x73ULtJKL7fwmToJmssfaQM0KRmSIhVbhRnnumB80vRXRkLpMD6nh8XEV7sg3escx0gU9MN/x5cUgPgBlz9fgbZlncLV0wuorwO+9qfTizhhW0vBFI//+iumzYsnKK4lruiunczttFTUvMsk0XRo+c2ApnSHcG6m3d1CUbhFlEGXCfetNVu/w8NA5IZAhNmJMW0rn/IY7MqyWXtMX4Fgmo4kkEy/JfbZob8yzJIrTNPSg/Qn1C7ZYGLImTngV0SZLjrJXG18QSe+nqQg6rFHR+HHoKivsFNeGiPZ+eGSIV4W+KPI4b4gkpMZUlemGKhjKoMdj8fCvZIRMj2uRv2gvGYHvG/KZgkqUsCZluE3+42EjazjmU7gL/pxJoeHtkwfizpyGmlYn5yP4YufPNvipx4+CiBJ9RI47ByoAhd0La1VS73fv+797TGscJDwrNvKZaxuxxz3mSbzh6x3YwVCEEX1DvOlBJzXkfeyVL72UuKFM0zfenhmHqHsl0o7EOSCfK36eBPiUaP8vFF8dCv8qUTRK6MP8e/IQJ2ieKwFLp4Gex/AbKw5nmNxjed9vaTINjC57H+tLi72VLKA1esSTEzI9u6HM3DrnLXhZTEF1ASIkMoWbFSVU6TPNON2pi5rlGb4ErsqlQyJ8Hj7jP1z+NMkp3Td5K0obNE00pJbGcwurkkkrcZ5Sbbdj91UCRx4R0OGJBh0EZGnUUdcTd3xqUh99r5P1R7CsX+CrSV9hnBf45xGQwQsnyPhBFOVtgqaeipBBAyVviKadYGyGcWcCEHiXbPJYZeM3WjbBw2OSamsZ5fPhTreFjnvg/xTz0xAYtLmv16S72F+tRGH6zr86LzL6bK/HmTUHl7PaP/9GYAhWNQeNLbP0yZeqzX8p/W/YZMtsr+qh+Da6zl7TB6ClVBkNJzqi3ekWQ7amwtKJwhrSlps0nRrM3hCmnPEeOyQ8fRUQU8NGV3T2/utpFditR9vDJEbP3rtF3ObawDPoOkZSWpap/AHTDpXuwW1lSHi6uBzOBaEVKAGCcoLiaztsKucNYjmqdaGW2AHqz91PQ27hsBKXUpzx0xBDbqotrNThII2aII3ug7Nn11HOLJif1UD5evWG6/Dm/h13fV/cXjA1PQ1ikweyF8hdTNhWu165DDj2lGfyaVV6ICJ1kkUw+BYaHr+LkPIlm4En1O5G3kHdxH7eEtOrn+r4xEqq20i/JHOPfOgYdp73/AYdPDNtxJMT58ZkBjLxQfz5Pw84pt+MaOW9L3w7winWgdZ5/wtFZclR3f9t6rME9r7vUnwDm6V+rfh8M4l4U7G6Y+u144N2YPiqAzPFnA/WfYQdxjoCKo7Xpe+fsuWezt34lRXTQ4NGe5xSkE4+6xCK/fQqbzCEMNR/59nN8LZbNFgGgmJG60NLQkAzKoX8xIwBefAWkgpADr18wrfQ72TuBIl3bNw8KpInA/LVks/5S57xJMx4n6WF2u5UX+3MuEUWYXpqvxM3dX49fSj3+EBq5warmhAQSw/lwadecoi/0jY/aQxUV60IjM29YhTtzi6i/lLmatbe5la94nL6ur2L7pS4ghodMirWMsK3+6YcEX6ubrb8QI0XPkRQHlNr/7paDbj+OVN4t+EBD+1FT1q46dBWypQVb+kRvtq1yCn5UbijhXHhQLNSrohUvunx5hCvuZGr9eFrH6Y23fQYR15+EWCiAnqM3/3BuazZHlrgH5Qh2ctGsJn8/LaqZ5fZQMtesCPyiqHpYCPAUb9u5ngPoUP3WPmdc4+4+1bmkHKSWN0t9Lvr5s9T9kRnUnNM/O6JRPNU+BWLdqKAitfcFUzzQc4oTmgVMNVluMMu2cWdStxfb56NH/ylJjhmhSdaUwHTIItl4BFO8swwclvph+IEgQ7KW8yn+RRP0IqBvBusIjc4PrWovxPD1v4tuf/WNorMBab21xwoMjLJMNvc9rSOHT6C5x7dvCZqETYw226vt7U8WkvHAO1/RBPc6/mPv0qawiVutW7hhv46lIEWAQOZcuceTP+SAx5uDyf0diDOaoNDxSUtql0GNFayaqMFxtCDpQobNZzEdsGuUs8XFZVli01lPBXoiWvhQpdT23yc9Sd7y7ZX87uxPGX5wCv0irZbJxYO+EX9u/i3qy8/8OgnvBTDDEUrYFLdhGeor55peT08YJTvCBBIRpStPgd4dg1BDCV0MtVNMbSMoVbZIBy0ricMqiYCoAOPMDSGlIEhCH8XVpCGdh01E4w0sd6b1i6gAzyUuCraJGCk/XsyJbqy3xnquTzOWILa4Z63xud7Z4dpu6V1NiToJ6kcyER/5SkEVRjSBMMpQW6rS0YJbkyh2d2WYDxaWAE2FIqv0zQAC8XFdLxtHTXhUFnsG19n9E0l5krQrbdL5sRlB4WrPLC1v0DZfP4z0WES2q1tPUTYQjBUZ8hfcAZhdw2IzrpPsWyJ2izNN6U55I8uRtTsjCG06NSPXQkQT4DX8bgOHguH+TZNfPY4nlvZ2PKaH3cQDO+a+GRx7014a9PmwlY/mnbdQpkNZJjKBDR08SI3jJ7nqrKUC+PF/cX6WR+DZXW8hG4p0zaHNaT2DqOxI6p4zqy5dQHFwRkfZuMHvlby6VVCMFPThmioMWvaL+lhMBHRqUiK/AIZDLxFKfbZ4AxkdZW63C+Pf46ZfKMtiNruIfS5GXdA53RUgvoMJYns3d6F+dLZslwn/SoCYzR4iCkHtl7C9Y6vXgZEZw5qyTWRC27TdrrEfvVmdqBiWbD8VAgqOPMS4NnEuWGc4+d5VtW6oKaqGaTSbSU4WcT0/hkzH4KVR89E1k/yJqKTi6ODRwXjsC5LxVTmBhjUKAasBFh5YBIaXTbwfWPpSSciDgh7CuE7Ma9pY7GoAqosj+IcOAfauaSai6rJp+7nDDVIx7z6x7tcS6a4l27vTtxUI9KJiG0wAS5gJ/fKhFhtNx56Y557uQt/8Thmrb+R5zrFy65Xbluu6BjyZtTjvoJl5G6ZO0z5H8WAYXTO8B5CFsA4rlTsBR5FUS/Jwln+X3iQ8ac80sPF6fwM0AZr/icrxiLsXepJY+uBI/L4fCEFf9tRVbFylebtgHd0J9BicDIp68aeSyf5QDSNOY4TPUEkqhZCXjElYXlj6cZEKmAfmFGIG9oiGOP2S4e6se9mv6Fd2yjPtzJOpfK4xjrb3zC+B4Qm+ldg9mFt9mo0XBNAYh2kYQ9TGU64sSl43vUJYT7Vrg8Bv4uGve1+TOAAsZuk2mSwkTzejnPPA4eBCYB502QUjkT67I/Bwq8O7R/yaTWCr5kT52oVe8GuV5iiNXTqUzc+yO0H3C9BnrjHyQRMTrMKNMsg2MErzVpNf4jNV9N0vTjX+N4AuYHDh9jNbbJuaHGzA7tbjyRWY0WdPxEYaY7YtdMKM3ZJNTcgKg/IiwcL19vzkSWwoCLkHwm0HxyeTDPH/JX7+/kwV9TZMBeXz9cXO4C6/eRG1nkkLYags9DgdE3rod7aEmz1vBiULHfUi1/o3by+TTI++3139hV+fSFiivAAqzJGKaQYq11beWKvpStbr+vdWr2aQs2PtRX1CIJ60/U3MCMQtlSjuByguj04d2A1yisPPLL75jF+++HnG8nR6rRNJSPjjAc/v2JmIWMKyqztwh2CWd9+7k181lEc88wx6Wks3IQSxXcmjHjODaCVhkUgR3QY22FrhvDLsxrT0eEo4OiFF9JtwggUSZzKiJyk6INvhK9mJnynp6/pM+xtEV08Y/vC1IUt7mPoMHDrQhsO8OjrUPCSWqMveB6r5dxMrEKSxZxUDcKAUPvjuqbBwuhHzvPZeFRSPxyAWD7a+P/r2laYt8RnyJnbQXDcBE5JJC+hbeyT15Bgdlm5rlle7wwuiOxwPA1MTct6Z9BAu9Lkyut2hMrFRCuhKrGPdiAN77CLYGdl8cwQzzNMKxc8WxH/LzvqgMYeLc1RKaJyCkgft9GNgQiZ1kKkDimDAaZE9tdLnW4H63Z2wUWhc3ls2He8zU2vc8q9/d53f6m/J8VJ4Vqtz/21f8i76gBpRbaf97a6hkw9QtMZqKCTGJYonbR1mKQZ9vxZHKsvmCMvCOg6yyAzXyhATLFwEdlt6KSKxryQyGRZ/UdRlOYhVp0YhuMXSFXByhpJfT2czTrqrkStbaH21+2tSLWhO9OxSvXHiOr9PT/ojQtM2thicHChRoDiH3MF8+5+Kgregsh/QGNQiWM2S3cyqjfd/VlOf5HchUO/rMA2TmnhuMEr2WDVuoxrgEZ2evFgeq0YOVGgeW7GmHpIF3LNaMJZDTxtBuJ+rJvMMQC3fu82zOR/Js9IYw0V7ACOR2J+sZqEDlA2ojmacYZDShr4S1Pg3pi4ksS1jvrH4hPmJlAlOrGXylVfC4UxAJxLKHUxi0C/MZWYxy6/8mf49b+soP8Beum/yu2sP+Ca+W+gyj68i2JTwrbFC3QXL6YwjGOZL886l06qgm1H1JNoHpYnsHb0kpmorIczX3KdAbIwKdDChdKZv2dtRScL1BfFYiRUjV7YYbc03VQkh4boemzTWj56QpTZBT/c2ZwzlNUmHrX//pzBlFrkXgD/2KGbDmoj0gz/YDYki1S6swZotIc8nhtvxqmWnUdow3dfvb0Tk22VN6HkrxcpSnu/sYZMiz0P+hz+7fL3uOjE0VLxlFqHDqN8/9wZ713Ws6lq7J0t/XTvVZONMv+zFOGeXKb1yQjXdrauz8aDXtaONWumdiinmvlvN1Qjougi6FOJ+2plsxQG6J/sVcE2l2TUl+EaGYxIfCeqmio4phK0lBmEpI2SwFiiVRyygWV0ccuPNsg5KfiqmXGOGJYgb99mhEaX1SHD9IlFf4QU9FvhKcu3TbLdeTzPwd+KbnnFwO61Pa3MRUjRbTHgYOl9RMnijQQ1nFA7CwUtQaiH01mFENz9Oe1F6neJmjRELHqSd0IzgCVdUtgH/Ucf5Pq4YK9PbJpTOaT7R8TsButfI1jZWs9tLzsAuUxjVKu86eL2/n0EAB37a9zJlIcbw4R6vccGAwo+3zNWm5RIgb9z10EOUuX+5Smg/rnzV6ZoSbxbzyOaDf6jYadqua9vzqV8mV4oUQ8bZDGR5uXgNdmXQkA4/guANVXmnBD49UMrpEt6dPc303sgilHuydcWN/4JRlnY905BWbds3U6zpyqPrYLKfs/upfPjnLrkSJY5Awx5f4/Khq/UMnHsWoA4d5mVMq/ZVZQFd27FiJqGy100p4Hw4qpii4Mvh+eKJKqCQHUqu7HirUcqrNybOctylrjGK8YgPgfrrY5AjLMV32f/O8vseH20aYSJaF6oeY3Wtl0dqQUyPfBZMbpd2gOJgXaa42PtwChpRRLZ6Pd04LbHk+hgwa4x7nCzyyTgoSAtL9PFHK6FUPswiyz/r6ZLtr+WZZusIayA/xsPdaZje0oXykS00qyUBnlZ4nENx9bKp+CBjCvl95wu4R/QFyx0md68ZDuLo+ldtzY2fYP3qrErK8XXamj1J97PTfRmWAZi62P2XMnY/sYF/D5GNGos8DwHL4BKiqSpND8tSHwjllOjmqz9IphG/I5tdxcGTlIV492ZxVsA89C/ms4e2jqMMBzXoBHucSg0TLGZnz1gLsZcpJSN7ymgXnOW4wqNX4YiEdHRntasmAtXnm4n+WegyjenrFnfplPNT/uUo3Ws5YP57fye0OXhJ0xQDHkqS8XvqA8CMlyojXskbolEZrJNkKRl4AxJ3VnATqLymxULhsAN1U5UQOuBwjdzciOkoj3/9GYA4fBwSAXQvOoOPqih6ZRinBqDkJamRK2JBARyM8myZyUlyZZ/kgnwY4zuDGmUxGnQwi1CSZnr1CzknKBAh/kfuudoTB/yJIfVkQu+iV6SED6VDkeg46nf7e2Jy4o3Fy0C2WNKzVnNlB4a++ByJwkGBsIfGc1aGR/CMQkwe+atn/2dg62cJTlVnH5oxjS6ZUjN7EOwG9YfDFLq/eM6WfmzIrGFgjnDJJdthio02exfq0i8/rrZC55w4ODOuJinYtciKT+UyUHyv8WI1lNh7DehbKzvCRMY7TupTXKIRewdqFEMzAip40ZZDH1GnJdKX6dAxR5p6nSafdAf+eiUlDaOp6QV8A7dNMLfCUnb2W2RhLfFIHO/CNul0MVUroYQxzvxwq3WELgsxihkbTaHpC8TdRbL4q06+QX0St01uG3afMpw/E7Xj9LYWvtqdAO0ovqHPNq58wQ8fhJMAiJp6NmRDkD9HiArf6dCRMIdfonKJzHO8qa74hgINWU1apqLdMjqI0WeT06ue9Z0QZBje6YhigYTgX/PaWxtbUzf+tK5bBO6nFCq5V/hId3PR9GAdIH4iLAtFX1WG6yPBzCVaa05fnMUSpU2vq5RQ2fu5ErR04znSPdf9sTiIbDB9TxbrocfjL0iQO6Py6Aqm36owf0DNWNKhBDehGGOBNB6CgVwYGsSBhtxDrkJi8P2o5f1v1aJiqpNY4Gls661iqR8fhpQl9rTA3JvGGMmKB/E8vOeB4awBCrOaFtpd6vFH0IcU+/72D3++B6x11f+0s5rNAOC0iMuG1jkZed7uED4MmzbvWe0CHN3QRUZoYws8c81hMPxDB2vWKp3AXpALsdGq2AI9F/cx92ErZTc7SukjTzu/okpCgpKaJPKaPbekHZSDfezNEstOCyQGwKg/Kmz/eHxjAs2aO5u8BOpgf2oDCWviEbmMcThqTEVwVUa+1FpGbONpdwUAUi+Ml4iXGCQHo0FEwtyxyOgZ7FYzblWbxs/Zs1yhhJBxH+LeMpiYVsmq0e5LYcy6YGNT4w8mSATe20wac3ZFvbfHPiiZN9ai/jwgosGxnUtvnud48rRC3ObI8UsGuKw7AqEEAEJcVklw8VxNJuR318LUubLG4JxsYWGLiVu5ojFDQUWyFN9RUv4oMZl0Sm5/0pkdch1xJFmrW26f81fj21zzJYFMdVfdktF+aHmhFnedXW4D5f3vcRvG81S5WBvNUuO8skRGKwzmnqjdehK92lv3iPqlQixJhkqHQqzWSCV8Hs03tEduWQuTqvFU6JPbUjKaKl4VsycwSz3w9/ce97IOJ5uwyRgNUetpacv2igzQ1uD5uuD+A5+WTWnarMCr7zJcZEq2vVfDnDeUL1Xn+vQGe2wQUTOK2pZn4tyHO4PWyVMOKcOENbJy6K879I+fGuSAwvvOv2VEmrtunM2Wc1DuWsk5vZJQYp50GdwfnwDsie+ToaphbDj64FEQlO4F4ygPsojurJuBRSd0j9+hPBXcu/hJrlc6cGsZ4OOyE66pCNGAKam8Brj7sT3lWtMdSAxKZqDVbcmSfv4HX6vs06SPhpjo1GWQ2XM+XV0FFp1OPdzz74iBp9ClHcDiR0qVDyuSoQN9bMcI07xPCIgwo2E1iFNk8832MS5HP5IDKcehKGUnR9pLP4RsdlemX/2HGhk35JX/w1864lUNSnufR+UU7Y/U8vZOB5VblFE4XtgmZjvztDkbfpNAUEKdSam5Y/zFwyLlhvbHb0tTIV85vdTWZClGybI3oKaWISQHDKSJRoyqiyrg3/PYZ8zdylptVKIoG5hqyJvkWgXXBywsVGwLzCCTuirmT9F07STGwB9GFiZ5zAJlUNAGoHMvf8K4jOBW8ygNnkDkaeRse+2uxe5pyR2aybqTDJi6jVTccsE4cpwD24iRAClZ3kASuJuZ/zX7zWs/4/fQVPD1EpwcdXWBxjYyUo3/NfvNaz/ibkX612G2EcPMN2WY2u8JWOLA13sO1ZTvLc8K/v2GAPxXeRfExZ9i/IEX0G8/Ut4HJQPltpQdfiRcbF7qViov0RtRKFxvZelD+UYh0LL5J9cSYCy7VV3a8Yn8VXT+LGAjik0BtmxhLo9dMqHz7/FuoD05Z70vybiKNQYk8DuKJrU1S+X7dKd3IBpts8A3Xl3PlKbeVRNmTZDQnDMjamLe5eIYRtbRDA993S6VlHpfYpaU46qJ+7M7hqZqmiDmPM4bDwtasyfhByv4w8GMHpRv6Mxwu24d7tuZunPKhXZ3D53oNrWMsuL+y8O5lmNmRmNhzDAbGe+Td+2TQ681xpoOdvUoBNGKBovhbGLEjq8t5n01Wcke4Mtd5XFfURoSg8UYwzBmQG9F+EtQK35bqXNQYNqeLCtrq1cU4kCrec2p3hcdojqoVyHRJDcSocvt/ZGlrjKjcKzkRxiPYboWsThzGXJSvJtEjfICEaEnWu+t8N9utWkmIJyk++QKzk/XUxk0moti52getlb7MtS4Yx9jH/bsjWCk269L1QIZWWyv5/cfvJQWe3vrW95xplDyjXytDg1spMvkxVfR8Kw3J/4eIhDx/EpRpLOtlslJSzIAnN54ZCfQCgm+tCUpbBIbiVKRI8iGj7wEZyuHCxCnJzuAOIj3ZdBLEyKccNXbgjZYB0uVb3pJ4JhnqnRc/r9sMX3bvh3bCaG7eYCikB3i1O+m1d65Focqb9NDLL5K52XSFbEcx7hDXAbXHl73D+PGVDADheSC836mNXQu5EdfG1xnhWhqG4Ig2yMB3d9zSE7BheEYJtFqpZIDqwfoiWGV/SV+EyxINH8J8aC/X0qe0i8eSQa8S10X1byQGL0XcoeF2RVEwR6nllE9Bzho+C3OL8X9tZk8NFsxbbKpG8syiWOwLBWlvGz9syYxDgH/NQTGbqiDbePU9Xmx8NYoWTFK/JvdQGL+g4irCK+I5kzC95I84IBSZghD98hnHy/A/BhPBYrxVz5+kpGB6UehNN0pxr03sbaFQtnGndnGAABo9HbWLhtoAGKRCpVOq8XZXoDph6y9cX8IhbOs6Ox8JC+QbchoCS3yVZs2svC/beOerJRVqJEVizQxJYtGFMB8csd1Xj/EhcS7vYNPGc+5YqY08Y8XQRYamRg2sw7+VAxL6uo41CgzcpEv744VqZVQITWz9obHIwymQsXuYPZzgi7pBz4z2sO47RgQjlr5WPwbOtM8Wgpez9AERkt+dE5D7+yIiu9YkH0vjl3nbZgGwFEVGlbUv+cQue6FjbYHR1MDKFbbAaOMX07NEczS4lpl8CuyQ4paQ783slP4xYV+ZkLoyd61ou3d94zMhKCZoSxEiQEaBO+lncxhpLlciHA1mIbxqUizVSmL57EFIQ3weGdmpv5fw9zjaepjcc27e8APxq7FXBwKDLAfrTDuA2rgx/8yU9Lx5DGat/Q/+nWnnShfCpvVYVyiZRpqYfogWxG0DjWiWDxD/xd/xkemjwUfv6vm2m5TJ9j9bP0lEqEuX0Q/kzLIpBITPVSCPBi/CFPEq6O520i5wMx0GwcxcqmgQUXBK5R/nc8ypCxuTFYEcYsVnNMMmb8qg1GDiGei+6LLqAigpbcSa9ZzlSSx+h8DIsb/94kOA3N0JL0rhYkOBFV0CPe8twtYpAJbWNkEBTJtBJvo/EdLSJwP5xcRoDVp0RkNPdSvj4IqJDVa+L4s2/dkh4+tS1gFimJKgC/4X/SAA1/6WGCALosMBy2eWXEZlUxxHM+bO2E47UAVXWw5y/cuTeCz6xL11Nz5eGqxcibgYx2uJ+RQnDjRf4Ztal/N9vvMGlABaO9+OaCii/HuYOlTwGDq5ba2U0xtlxGQgWwwVSOGjbUUoBK5cihjkZgBbTN/a5F9gtefeaV8z8g9F5lCklrW5qrxWgmC2J8zvEZvKlmOUnXkbVk+VVZ5tmIrDSuU5yRegKtcEnahT9KoD9cVRLfXf/K2X1mRODv5mOOprvGQajWWYTVLidfAT3fZxsCIQsfsnx9ImaL8reZ4EpyQRcsb3GdJoAAMAcGHvizy3GeVujimTLziNYQT05ycnfuXR9G2EvPnraL5UuZvtxIke2BjXLFZxtR0rRc0gwJD3t87jxCTF+alNkalJlTFjhUsjA9eM8OJdZfvIAABDoDs3ndSOcEL5/zU5G0kYaNPptxGQG7lhfGS/PXXsNgEdA1BQRBe0A6iW6wE39hmqKMTHyARQ1uPlol+FNheQS+N64O3jnfG7XT8J5zBSbip6ea2k/O48DGordv/0E4XDgAPtbiABn4JHegFDOp4SRjGVuYYfBr9fvjly/IxX8sR4K2JEB1vpvs49s5ltB1f0SkirSLGJXHfXVaA2C3xNdg6LIlQvQsJh/ozctVxSIj6HbBaojKfJnit8oewNCeqi1OQAquZSObFWmQ1zeAW4iAfBoTMCAHzUYgs8VgykHxNpji6t+OVraZZIDKGL2ZqnnqQKuwptbEFJ+s8vCALmM3/fsAAHIi0/JRV0LnN8TmFfHYkAt+wGmT8B+1yjzkESZu0tnte93NzWgyxj705BYa+ZftNhtqXM1Bam+Bo3kn138/8LXCg+K6OcaWBpAU+0Bh/lt3TyNY42z48X6R+EeO2Akd8uMbkmx+7gkMAMgP8qaVwU3LHGNHmcfE92zNQKOpVeOIhXuTYBJYEReJ7xmct0m9ElT230fIhir0BqE0p+SHUvrX9+Wt4l5hyb2a2ThiuTmMT6t7JMLeSsnvbfSBrRKpno1XeUCELuDAiTitwZ7DOnQ8l8ZD6zu81mCvcpxbwA2m29yUuObLyY0ssqYkSlelk8eAW0dUppPPrVNVtRimgczsLiatZKxBcPZqZFbLeAALGpyjN+DBLLz3JdJyICUJ3NETg/RezDhydJhPlUk2BcdFLmMjq9BKb1Of+VDrtGNRJ4DVnO6cf7U+MoFFRLKIRK5VGVsLoskZtvg1Yeu6yiy5xf4z8GJ4qtqGKs3QLQP6cvXdAHAhHqSuzSSOXigjCtu+x5E0phTwtklyADZF0yG6fRt8E0MuuaV9aJVnDgW3kSdhuIysZd4B4JRPEYgai3we982efhGqYiSZtxhbTBHUKt4JcnvpaxVr7WXw3DgZdDxFByGn31w81sC0Z+5nto6SaWsh87sCNSnTe4b97jXHYOwtTIMkiGDqP0dZ9XiEqHZLiG4ACErTHxTBIodykID+9NwGf28rxvhaNCzXXr+DDJGDCPQqG8csa9aceQCx8k7pM6xuPIGkgxLBYkcRnEtrvV4nSsGNxGADazNT+MX88ibPVFkT2IQF8vtL+bf961HdmaU50sk+v8AMPsSCWDhYTyhmFs1uRu4kRxW6ZRr2EgiZMiDztt4nD4ZPNJPxUPNJ+ZDbqwZtYyCeNGR/pGe/D6m/ymuTB8jgvEgOnQZN/UiCvI7jHvLCks4gSgxK7FaxRJ0QsawCke8wPGPY8AsWGTqCQqhuBp+u9wZzqp2NvUrhT1VOXhGJXrF/jEu+/0eTo9EfKQR74GFmVmAUe9xE+d74dnHe3S5RQ14mFX5zHlCN1/vEyIRy29qsGGwTcCTVOeYGQhGvTYbdXGxckadA6aCZJrT7avbaMQhlf2vrW8FXykl3NiJW/mtFHBhLpdNh6plHF9AZFBq7Yqdn5BPR0NF4ugNy4GkpNQMjaIONjMKj+A9UOT3vnNGXOQ/k6vE1DOXzcM4v54kONEP0pv9GNpVui4YFi3iJvC2M+eVZEj2xNHS/D5cpm+auPscAt8Yctp/Bw3ehhv+HNCp2zRItAHOyyb7vKHzImz9WS7GKM5+jHpKFJ+ppbrEtdIjdg5PP/CdmsImuTi6B3+VKEHF3FEc0LutsF81V+H0mTM0jtH3Pu3yk/XqJhOdQzr9/bu4BgUJNd7zc2NiyRVGZT0jdv+wCshKFZtuCFJI9EmoFJ9KimXLXl82CCWhmdyDeuGVnsxAiA/wcV6mfmD2PvhNQ+BkYzQAlvOMALG2eVm9OhnvcdOklqWVAN0pGiADfvTxCNJBQWronE9cDyYcTrrw7UqA+Iz1S0yYH03DLAdvn9S6Ya0WGAca9MSYkUZFCmJq0dBfc82Alb3cmL6B9Pg3snf9aqLan0NmxHrKOTR4bfckkMnZL9/M/3PCyNbFPIn5YG27CyV2JEpM8fRK04SHHNf8ao9BpIaGQwwzUK3A1qxyMcM2hR11rs1O8XI1g4PPEIh4Fm6eRoxdjsHdZ9/1b6MzVJflhVxUZr0dKJ+MTQRwn/z2XzNYRHOOHuiMlv2v9+muA4bRSTCFJEHERchKWhVFBD2STI525xTN286veu/JtRLNGRhxtXhn6ocvvxMhbToqpscAuJyomvqMK22hxAK1LITbWAC8dEdmfKmJGNiKOeuVR6wQXyw33kV56H+YQK/dU0kcqnrdkcdKAAAAAAAAA"]},"https://huggingface.co/blog/3d-lora-finetuning":{"titulo":"La guía definitiva de ajuste para modelos de generación 3D","fuente":"Hugging Face","fecha":"2026-11-12T00:00:00+00:00","icono":"🧠","extracto":"TLDR; En este blog, proporcionamos scripts y contenedores de ajuste para ajustar TRELLIS.2, un modelo 3D popular en sus recursos 3D, que puede ejecutarse tanto localmente como en Hugging Face Jobs.\n\nSi está interesado en realizar ajustes, puede utilizar nuestros scripts con pocos argumentos (suponiendo que haya actualizado su conjunto de datos a Hugging Face Hub) o modificarlos usted mismo con este repositorio.","imagenes":["https://huggingface.co/blog/assets/3d-lora-finetuning/thumbnail.gif","https://huggingface.co/datasets/huggingface/documentation-images/resolve/main/blog/3d-lora-finetuning/sole_orbit_base_vs_lora.gif"],"imagenes_b64":["data:image/webp;base64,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","data:image/webp;base64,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"]},"https://blog.google/innovation-and-ai/technology/developers-tools/gemini-decisions-api/":{"titulo":"API Gemini Decisions: decisiones multimodales rápidas y calibradas","fuente":"Google AI","fecha":"2026-11-11T18:00:00+00:00","icono":"✨","extracto":"Presentamos la API Gemini Decisions, impulsada por nuestro nuevo modelo Gemini Decision 1.\n\nEvalúe hasta 1000 preguntas de sí/no, de elección y de puntuación de rúbricas en una sola pasada rápida en texto, imágenes, audio, vídeo y archivos PDF. Presentamos la API Gemini Decisions para ayudarlo a tomar decisiones probabilísticas rápidas en texto, imágenes, audio, video y archivos PDF.","imagenes":["https://storage.googleapis.com/gweb-uniblog-publish-prod/images/gemini__decisions__blog-header_2784x1566.width-1300.png","https://storage.googleapis.com/gweb-uniblog-publish-prod/images/decisions-architecture_f0NFXU9.width-1200.format-webp.webp"],"imagenes_b64":["data:image/webp;base64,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","data:image/webp;base64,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"]},"https://blog.google/innovation-and-ai/models-and-research/google-labs/tabletop/":{"titulo":"Pruebe Tabletop: espacios colaborativos y personalizables para que los grupos planifiquen, jueguen y hagan más juntos.","fuente":"Google AI","fecha":"2026-11-11T16:00:00+00:00","icono":"✨","extracto":"Ya sea que esté planeando un viaje familiar, organizando una liga de recreación o organizando una comida compartida, coordinar como grupo es más fácil cuando todos pueden colaborar, construir y decidir juntos en un solo lugar.\n\nHoy presentamos Tabletop, un nuevo experimento de Google Labs creado para la colaboración en tiempo real.","imagenes":["https://storage.googleapis.com/gweb-uniblog-publish-prod/images/labs_tabletop_blog_image_2784x1.max-600x600.format-webp.webp","https://storage.googleapis.com/gweb-uniblog-publish-prod/images/Google_Labs_Tabletop.width-100.format-webp.webp"],"imagenes_b64":["data:image/webp;base64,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","data:image/webp;base64,UklGRiwDAABXRUJQVlA4ICADAADwEACdASpkADgAPnk2lEakoyIhLtnaIJAPCWIAxRIxNgORLIQnl6sttx5gPOd6LfqM956fWBjja0Gsqz289swxoPLHVS0hpvJEGTvQ35eYmpYHBUTwaHuFdzk3VuRA6/HM9+T6H0zep4X2sBtXeaGPIfl9dmFmD5bcfATcmb1VWJnjopjyv0QSSdhzR4WjegAA/vKIU/hlblf8Q57d/gVZyTITukU5c0meTvnbZijXwZji2UT87XFb/ZZSeP5944IoOas+nP2LEc9n+C6xJTSAVsZ1kNzSVgx0cMV4YtYpk317BzwHcDrpy7AwmUGP9ecfjEPKRxFJJLLNjPW4ubmxMmVSLFp8mPqP0ZcDQNhKJ0G41OH02MXRw+hGfdOFzV0IvbEnwloTTqEGb8/EE39BMJydTP++7IdNs43hiYwEix7tX1vDsBhpfcDeeo6+6+wqb5fR3F+cIIrUeYBrx6cw0bja33Me50zAd276ceBr6ybmPy4MVejej8sICykRtHhdomN3TRa3c0XR3z0kkGV2ZZno516anakuoUgbdoPAoeRmkWNBsH1MSvJs24RpGlIG5qfRH3isXiS7ibfS2gzSgMi1PY2E33COsXMoMRiHMjqvCKlypD2cvbFaXbzhhgwLhai6kEEqle1SWnoToDAdV3ZuyfOXCwEphYeXz+hikGnudk/U+B6E2KZ5cU9TexiCXBXBnJqYlKMtnek99zp3pgIVQwJYPcz8bR07wLg607spmnPAKmuiy4cT6AQjpfbbW1ZhNUxWkdddAxsNofP6PD9XDwNd6f1lkLNx2O/TvI3dOlJHS5+pNpacz8t5cTHKrRj9rQeTmynuBBQ3Rrg8tKzDUWMNDiYAEkTRB2mJ46yM6ie2PiVUG6i5O8cfIMpHiD4MFjqS8wV0fminvPnYQv7IRcc2KIsniEX8+qyzHTvmX3fnHm6UcCGloo9cH9AVPBXNbrkzp1tznhD4eaWGAB/96Ug8GhpA3g005nT53H5BhFI16uTPPpYq8Can5j7saHMnrsNeJMja7DyfK/lvcg/R3sDo6ZAvkgDlpvaAAA=="]},"https://blog.google/company-news/outreach-and-initiatives/arts-culture/esther-mahlangu/":{"titulo":"Experimente el arte y el legado de la Dra. Esther Mahlangu","fuente":"Google AI","fecha":"2026-11-11T09:00:00+00:00","icono":"✨","extracto":"Descubra la retrospectiva en línea de Google Arts & Culture de la artista sudafricana, que presenta más de 45 historias seleccionadas, recorridos virtuales y sus primeros recuerdos cobrados vida con IA.\n\nProfesor titular del Departamento de Cultura Curatorial, Pública y Visual, Wits School of Arts, Universidad de Witwatersrand, el Dr. Nontobeko Ntombela presenta la primera retrospectiva en línea del artista Dr.","imagenes":["https://storage.googleapis.com/gweb-uniblog-publish-prod/images/esther_video_still.max-600x600.format-webp.webp","https://storage.googleapis.com/gweb-uniblog-publish-prod/images/Esther_Mahlangu_SS.width-1300.png"],"imagenes_b64":["data:image/webp;base64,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","data:image/webp;base64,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"]},"https://blog.google/products-and-platforms/platforms/android/gemini-intelligence-november-features-devices/":{"titulo":"Gemini Intelligence: nuevas funciones, en más dispositivos","fuente":"Google AI","fecha":"2026-11-10T19:00:00+00:00","icono":"✨","extracto":"Gemini Intelligence ahora está disponible en más dispositivos, incluidos Motorola Signature 27 y Pixel 10. Vea cómo las capacidades ampliadas en estos dispositivos lo ayudan a hacer más.\n\nGemini Intelligence 1 trae lo mejor de Gemini a los dispositivos Android, ayudando a que sus dispositivos trabajen más para usted. A principios de este año, anunciamos Gemini Intelligence y este verano comenzaron a implementarse dispositivos, desde el Pixel 11 hasta las series Samsung Galaxy Z Fold8 Ultra, Z Fold8, Z Flip8 y S26.","imagenes":["https://storage.googleapis.com/gweb-uniblog-publish-prod/images/Gemini_Intelligence_Signature27.max-600x600.format-webp.webp"],"imagenes_b64":["data:image/webp;base64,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"]},"https://github.blog/open-source/git/git-security-vulnerabilities-announced-7/":{"titulo":"Se anuncian vulnerabilidades de seguridad de Git","fuente":"GitHub Blog","fecha":"2026-11-10T18:00:00+00:00","icono":"🔒","extracto":"Hoy, el proyecto Git está lanzando nuevas versiones para abordar seis vulnerabilidades de seguridad.\n\nEstos incluyen la ejecución de código arbitrario al clonar recursivamente un repositorio malicioso, escrituras en archivos no deseados y corrupción de la memoria al procesar fusiones o parches binarios. Las correcciones están incluidas en Git 2.56.1, con backports a Git 2.55.1, 2.54.1, 2.53.1, 2.52.1, 2.51.3 y 2.50.2.","imagenes":["https://github.blog/wp-content/uploads/2026/01/generic-security-github-logo-blue.png"],"imagenes_b64":["data:image/webp;base64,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"]},"https://developer.android.com/blog/posts/open-source-google-sign-in-unity":{"titulo":"Impulsando el inicio de sesión fluido del jugador: presentamos el inicio de sesión de código abierto con el complemento de Google para Unity","fuente":"Android Developers","fecha":"2026-11-10T00:00:00+00:00","icono":"📱","extracto":"Dado que Unity impulsa más de la mitad de todos los títulos móviles en todo el mundo, las primeras impresiones importan.\n\nPara los desarrolladores de juegos, una experiencia de incorporación de jugadores fluida y confiable es esencial para impulsar la retención desde el primer día y el compromiso a largo plazo.","imagenes":["https://developer.android.com/static/blog/assets/ABL_Sign_in_with_Google_Plugin_for_Unity_Gaming_DESIGN_Header_and_metadata_V01_26433b75fe_Z1DTBjX.webp","https://developer.android.com/static/blog/assets/unnamed_29_8358471ffe_MSkhy.webp"],"imagenes_b64":["data:image/webp;base64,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","data:image/webp;base64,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"]},"https://github.blog/ai-and-ml/github-copilot/beyond-code-generation-a-developers-guide-to-agentic-engineering/":{"titulo":"Más allá de la generación de código: una guía para desarrolladores sobre ingeniería agente","fuente":"GitHub Blog","fecha":"2026-11-06T22:15:59+00:00","icono":"💻","extracto":"En octubre de este año, GitHub registró más de 1200 millones de confirmaciones en una semana, más de un 400 % más que el año anterior. Esto es más compromisos de los que recibió GitHub en todo 2025.\n\nLo más probable es que esté generando más código que hace un año. Pero pregúntate: ¿te sientes un 400% más productivo que el año pasado? Crear software requiere más que una buena indicación.","imagenes":["https://github.blog/wp-content/uploads/2026/01/generic-github-copilot-logo-stripe.png"],"imagenes_b64":["data:image/webp;base64,UklGRrQsAABXRUJQVlA4IKgsAABQxQCdASrOAQQBPnk2mEikoqKkJdHb6JAPCWZu4RSikwgkG7uIl1++hH5P+/fuB/Yfd8rz+U/tf+Y/7XtA72ukP2Z9VPmP/x/4b01f+f+0/5r4SfpX2BP8t/jfXj6L/7T6BP41/i/3H//Xw6f4D9yv/l8Kf6r6gX9Z/63/2///tiexv/o/Uo/h3/r9OT97fhv/dD9vv/X8Qv+W////o7e7gef7L/avZl9G7gev1t111lof+r/vXt0/uvD3gF+xeCDAP+W/2vzsfvf2C9WvEA8xPDi+y+h16P/95/1PvI+Cf2F/6vcYLt+wu1FNApQxuGNaCCQW0h2fxhGwQRZODybwUmHwgqI+0lNZyPQRJqg7XJo8hAzFqKX+qY0zN5GrBTnDO8vElsRgUGfdO4t9M1eb1pHkuzk+5J97PAr5wzwhQsvQSaXzE+LSc/514nc/sIj6CArfhoqowjP6snqaaTw5drz64+ckAJtFlMI+naNhIyEO+6X9sHQF8OE7GmNtCfWekCpGzTD0WI0oAnsXIBN6jPxIXQ9vJXKEcYqhDMsv/honJb7+s4V7PA4j/UloundFpwInkpqU1vOqGhfFtBPTzSkemv6EVyja8cZ3zpOUL+sIF6ihAccRHmJF+/GHYAPbiGrWQW8ggXSjWJedb0NNuNKYbX6l/XwNbXJblx3Q7XqBC3RRtGamZ5B6+pVmYAd+eFsVGgD/dueFAQZpOwVuGonSas6sRSrpTbcWRzK7Y4k08grfcdLy+4jC/mqLP8cscXQGSeQjsHvEmGM/Oh5DlRwDaa6iETO0PK2aq0asxQIkEOf4PVfnZKrxaEbaBE7YbZv022f5GSqjuzuYJ5Qpq7PLj1ZmHUQWat3Ca3XbZlwtj0iXP7V3iNerT/bZs0xz3ixXFcuXka/xrzebKtHsDXO1NxM/vEWgUixveCU0kHNuGrv9p2N/Owt7MLMA5zGADlhX/7L+seINYzKcMbG+nrpy4ynvS9do1wl2o0dX4UNyMjnNBXSW05eG55SUKDaY03TpydE6ZDDpgQf8KW02+D9VQXkz47dj8SpzKLqCoYbgFMfhGucbmbVTBElNkBqptqjM3wBVoU6+HhYGZLBinUtQVFLqNa1StuhDKSUX8+icdsusziHSHc3puCCEBufvp+iwjoo936AVvUBXdfvcbs87rqjdru3r/KIyA8+a46EoA7Sw3B7sJ2/Tcw+8zueb6PZ7KyxecoQ/4qMW4KqR8R1Nqq6eueytt46UWf9UWFAcJlMZJv/u1JiQ148vfiOBYXHyuHKYM6AzbCooha7oFQqa7IGYnnYMlloDHwJkdXF03OgGR1VEvvQtqqZK0eET0tQJZSfFaSjoB32zpCMOT3xSqpdHVTSnPdKWFghO+9FySpwpFudc1iFC34Fl/hZwDTYzQZtuaWik1j0YtS7vja+yzIZGvuljAxfH2983YraqcYdhoXJnWRp8+TPPdX0C/zwd4ZxGgi7FrKUd22RdqeMngQNWl9ER+drmxKe1wJSOSsgtNVWNayfa4sAQwGgZJFgCCy0x0DPUiy3HXhl1+h3W+NFJ3JULLGlgLYfYe9Pw9RX5OzBJolQPLfFLjDadTuIGEdU4JpCmOe+bGMYe7HcKlCr7SxJso5Dx65mfHk+vZEIITGPQ5pmi823gRNIEx/147Bos44tV1pQ/Vwie6qb9DnWfT1bmMlpeRsUSCn9B8maVfL630fWoFvJBzmy2d3ORN0CcLbpaEKInreOZjEbfirRmprNR8gp5XFUw/IVKJbydQnTFhnjsTZ+9UpVMJMzPiXimaCF3CUrNfUcYJ9yfs1yqZzNuUvYm5B4E02GlT/VtAR9j4CeHM+doEkLVHwZ1pkc0Le2sH8mXqujQqGK22axwYw91hHreYJNloYBbUok/qsZxwfyUEctvMNGVP0mUtFEjZr0U6EGidXAwGNppn/iIHg//awfhBzpSTb0kp6jFloV8v429yPW7nAg66vUXfbf+iBp6bS9lc5FU5t9phqumxWNnBM77u1Mc0JbVMDAtIALHZ3IvXCGYpZ9L0NyUWpfT1bMrNUictPxgQzELEgK/M72HjaOMpQKSRYILu3u/3PiLdedmkT6snPI9jQAA/u5NVEZZBIFvsDYn/NxJr8TdCiUcfTVhKwGk+3IbRWKXzdf/xhIzD6Nk2yQBzj/x8T/QqSrci+jNOktpq+Tx+83umhtJGq5pxICH0gc0fnTdFZB4X+Mv41ZdcBUSgz++zgvZBJpoxo7EPrOgQQp8CqDTiQENMRcXSJbqwdoR+joLB2IznVzV5iX3AWLtgkogigViEpXYCVFytVdMf4qgba1U1F9kIVMA+LRhxuMh67bP5J0SUPI2S6WqUe1WlRzGasKyH6XQMAXfOArfo8EtDm/xaVT7wWxX/ZLQIQ0QoYhSIgM8m3EQOz6dxdwcAc0T+1VHzj38pBO9SHkAf43Mz/mQkfQT5nm7qK+9L2wcM7MrUK+ZgWBr+KJ6gXv5yyPt0fa5xLrcb8v7/JS/vE9Z6isIbutLmqWavEz24/J0gsr+WCgHtGBt6/GA/69V+wR3VhAREisq35O5i5EXeYgahgeSwvvWMgBjNQ2we/+HgovOLXU8FC+dd3gqN1MpPBNbS+oL6P14RC8zM3WLf68MLRxh7tnvTaFovTOryB5tr5idwRYUIF4qoG86mCBXv3tglatVUTgmKd4xOhGymwBPBHrI16Ea/KNYLQZMq75zT+of/jyH6WPXpUmxmDNSLk7DdrBg+sChQ+pQNqeVfPlPjJeeytLi+S4awYGE0czNkTpEcNeuakU9ud0XFdww1CAIuXRLddnnp0lZxlTvWkI3nELmNoNVPeE4xsUJJgtjbaZwiea1IDyuNQ8a/o3gGxvUwAt+kO86TQQ1hzo12Y41zuM7n9X30L+VFKzpn4Zdb6y2pUnh6EnRU4s5Ndu0MI5zfEwLt95UK7z5htKwISugGpC1dtmkgbvF78uY/zvFlld5A5yj36rLiQ+xJmVQUh+jupIeB1DJlm4wIQHUO8t8dPlJ+VEDBeT0grnAAaqTf0evGTMxMFUb7JjXNqAcNwqihCbZzXklCMP2xRlGIXv0LSuHJY+gQ2qJOoFhUOnSivJypKlwmirmjuYYVe+x9OPgAs1+QwjpkJwHzyLXThB4gVYJcVdfyNQasfwjZV7RluPpsEXA7gN5cmytxBjc8xC0sPJQBCctMeEY8/YLzvGkw3FwZjMUKhF8zUSeNDu+MdaThT4DXJ7/mqWI1QhEzfSEN+iFNU/4BEKMLQTBvotqQnEL9GuoajMjVF5KvE49cZoOAbok40k63g25taQeBXze71QYfPPMo7KThOzE86rq35gcB4qwO0ctTpV5d0cVyVv0QysDLwvOMaeGwW2iwBWXo2ujhTWb+gr75tbZnk7bMvxIjnj/vkW2j1Q1wQpQB52fnELKjALkxh890nHIFJVHz0+moHgyLsnrjusZCvbSZpM5wisO6di5cgtfEAk5lZ8Z4a12gV8pIKNGIUNCFaDMQY0F2nJNijoEHBG/yjsdE+eWQQ07DmTjSgTKDqHfD2+UFlBtkxXyijYrdZypFM0QT59hjZ04hE0B+hlZaDg7oBmKMdxdAUzMpu518zbTos3CpplcGSYapMGFrauxLFbmA30CWxfA+UaE0BHdjn2p7433SZs3Z7HbSd3CG+WkWSzvKbB+BqqFm8r9cQ6pLq8IRhLdb0GaXrRDS/RyIom43mr0IeTevJEhGymCGdoap7wm2GoBcjaQsibpU6kxCzhFfMD415213miGIJNQbTd9gS8a111HH2zeYA5rsCMmcZF66iw3pGXAt3oV0el293ZlYUJdBXZQOpRmmHzcLvbtzK4cj/RZ3bEh84IORDIr4Ri+kzZz+G+04JM3og7XjdAtXacWTa4F4j+Y5202JWGgGlbsZjbbJKNvKLCTMRDRStMY5O83Wpdf4RmhtUXyibjs2l4Ia/PiBKJodXmZqtOQ/yFzgnzcnCLY7QpogR8niYT0wRfv/C9AJN7uOODeL+OChRJWA+taFgu5vC6Re1oSPpq3O47UOj+MBtsW4d0zdwSUqiL7vKQXZdbKMtXjnVtu2m9xVxjcgyYrINdJoygwiP2D7odyE7ESqYHm5csk7dy8wDbjmmgfLN7hF6OZPBC+jafipk+3GP3+j0jKsgR9VS0Kut2XmiAdqHf+DoOKMxCc0GYUEAzT3Rv+Qgf6QbRDwgrnD5umS0o214aubKL5bwpnGMVRQb34LoFRYViWba6EWJ5tzSdlsajmcVNHNOwCAR9Zl7pkyWTwINU2oOfisK/gYzXVMgvxX5tjjTPmaS6vUobtA04hHjyj0Z1h5kHpGzG9JS0JhxCkcQQ2vt20IG+YvQg87ANFFqwAum6J16cptjXZVPRlM2PlCLxecDU+a5xxHz5o55MS6XW4ql4D3D26Sbri2xHpmHkSVRe/M6IqUsIcOtxy77fQGD/75n7GU3xxl9HcTkPF/OZKFoOdEyCaUCt2HrlbzmdprbPtwEDT4PHgQ7eg2PF6fdAWmPd1VzzRLidwv60spKB0gAhCvgutqLe6yfyeBwbjeRQRX7X4euDxFeq3qoKn1XijeHWE1/z+I18EY2pEXRX7uKFKfY8wpAsH7hk+w+Zwy2e8oNosKjMRczrBOuMBcUS0iIHN5Dqx1qw5UGP+cPRzhNB+fT/KEs1U6tm0TJo0l+D2C9jYdmB9N3cvsxMqeI7J+di6HOT8bTvgOyYYePZZbkHZk2oCWiob89nBjbgGY0xOzXH2k0k8i1WEFP4mHjWBGY2DlIvXD7nW7Xxdkva6aqgVUJp3TSrkdN7FKZbyBmlIYZ0UV0xr9ZvmeEj+G8Q+K6SwXm/UBkmZOt8CgVlP/OEai+0eN3tyzFLBzYfdcNGA4oR/HsWQvTohqF2gecl3/d70UPGeHasYAvpHtPB72LQV0ds80Xb8tnC1hRJol/vwL1EC8Tw++2KFsf+VR1Rc0AKszHFpA0M/baMPNE0XIL8phNzWJVwIwLeq+4FdryfvU3Eox9kbWTg/PPGMUjEqrbVGL23VHqUC5y6COMc9CmQumvVGqDSo4vQNTT73J9XizCkO7LmR+w8cLOSzPe3AxlwRn2Hpd58d1/C0k1BHtdRaoKNTKtjM5aaRHXk59NW+dJ/8gYfmRkfdyrFt0nkv9Ug8hr4NIqwO7oU8Syc50MoDtxQk1d/AizEoXWeGvpSAox8821lfSzLecAcfuO+HI7a6uJTAgy6k6yxN8uUY/kSm12A1nD8HKP2Pstlbjhy0vlhDndnOgZz7K+WKbay5fnbYzSk0wegRPPWXaf3OdgYndeMij5GM7CBQSn6vQ1j835MFIzhJDcASrdEBeKhU81gKoVcUrS+i64pbYhrnrVQPdY4BqPeiNpWfaDVsbgxOd30KSZiO/lL+RtyrWt+JgOSxy54bbKRJiOol6HxsZAJPAuz+IzqlzQifMrIS7e9ASweq8xzaef0VPnLuyQuwySGlStKa8PiuxUi6Su6qrC9M3lhmBeuDBvtgWPQo9+yOYCPYSyA07YHbT2I017sSqDK+SzqkePjORrT0W86RTOYXlPnxkOPtTdV9EV5oefH79RICrPP2ggZUOeyt4erX3zBv0oJS4rqnFvljR1x7CMwT1kEC2kp0IKAsvlYKUiRP6fgGPpWNjff+qSgI6iY0uFoymYMwpVi49KiAlBQsfG4eivRs8tf60xt1MW+zpVwwcR89phLT5NRbSP+nK4U/AV9ciJ2u62Msaijk6VLCyw9V8/8dukx5rXLNNj7bUKD813lk3/amFuPPoA8MnFM02czbr4WaRP48u1z0jY+HlZyj/P5kLJ8K96MoIBR7emQO7uyhGps/smyvrGaAhCQEZSA96dzYeyagS0k+/OJgecNJ259C4zlXawu8r/K+w9CfOSjndUVoAfcrxOqTNgGOhAazR+iHDNzRlU64RYUB3t3rqKc7IfyiBHQbnq9X+9rP22y3YJJWkc4Psu6wDM2B8V5nDMV1bVkF7xd9cJeqcE3zAKgwd1B91EGzgGlGOae+DTTQA2aWg/EfIVTFlhQybWGeDMrLpDz8Mwey9li9BjA0XJU8Zw9qf5qRh3ig/YG7mMw3nSUglvB6bQG8diADZ0TYB0gAZJaCR5RUECNafkNmOkSFj09c2Afh8aOdErZ/gMmiHTsidHjfuCTfF446oneq6xLYI685GY3gq6fb5mTvKLQ2WyOI/H91RbfP3RG3io9wt1Fr2g4Aw0mDDnbT7QUshV59ypJbSZ4TcqDN8oSvMGDG7JqqUtZE2t2S+GbsHbTb70QJgI2aT/+1ncAaqgdkVPAxRTtnlMFlTLAXBrWkB0FZaemLtsOVNwEV2tS3IO1C71OT/rIdom0yXKLFzL5pDbP0ywvrHzJWsSXISGgHe66DTe07f7DfG/yKPTfioK5VgiI70Eqn1yR7VmJLLWRUbPVFcXRo6FdIcgeqNQ2yylSHPRqGc7tUGBX0CIuu9Ptk0fd29GeqRUCCe8rcihid3+yib+WvmBpnH6OCfqFS33XyEJeGrBzJj/3ftjtFnqhbdJgmwjxFS5VG35TcRqIfdb5mpU0wwUrlpBdoCpxlDtnw292XMmfqbQz75tdxQbs5tzlAWBsYQ5I7spG45daBiALLjsBWIKdTsrGx1x1WrGILhu1ZUoaQ1K8/h9+FDizMUPO+iXjnNeZ/Zkslanjx4IBkH4EVBKHH631cVyQ8FdiKEhUjM2d/L3crCsYpdSoLuqgwJlveAs/pcAlWxsTyxKHgfg/AebMna9n5ybSIGEQnFyAWIBIL/8i61gAEtjk9n5j7VzTOewZcMt0hcnDXpq2qESYJP3JYNR1JLWhmwja/YI+9abnTIXZhXxN2io3/ZbTrShw2MCf/lmROXNGPqZI0MEt9AoLDKuR7IlJX9TOtx4tMwoyn9I613wfneIqh+Q3g6dp9KZ4HpS5POjyFynokP4hgvI/d2J9UJXXLLI2US7Pg2ej/xjHhARq82tq9a+z1+BO1ZcCVhdWkIrTZ67ZY4hLwvmVoA24KimCKAYs7gKEJ12Z6TD0vbKAwJRZcAcRLVzehKiEIHHjtXvMtmFvKX5Hvc8FyW8SVGwNzHLIscGWqEFh+4Rhh4Wi5pYfGsCi9gJ+TIyxGM2+kgZGEGwCBgW/ZUdfonEcIJnwTjQXWyz3BwngPePQUSwNZ9apsVCa8hLXBWoNjRBCd2Lz+Wl7qOFOD4WxCeyEnIvw6Htd+KSYJdK7Us5L1iVIE1HeuAZmS4nC2OWh7lk35w/PO7Uj+v5+dgfFIShT88Xp9g2GmmwYYeSobWOfCjEigCQAGQqlCCgQb6QdWrTOsvcRXlaG5tAN2ZrdG3vEilo++OkFiKmUAB1rqTP9eGtAe5Qz1YKkSZ+sggdFC6QGX1UYw2Nwm8nyHT+0gEgqKwXJpJ2W/IGSl1XKSXe/n0kachBT6i3KqF1+sNFk8Oh8TdGZRrMWnKdzkaJ2jYNizBNYwgITKUNvrMU7/a9OHcDWc3tnjne4Dj+VXTFTfgrQaLl6nPdNGghGwVufZp5OR0WY8NNpxrFjed8jYBA3/Ji3OHdggAxhzsgmglMB7MuqN82O5Uprq5SLH0UK5PpeRCyqndxBg+JXYPGGGg2SCVktunEXGkPXs9an5a52GKIc8Gfq7o0JVp6M9131FTaCo/u+g3iHm3cV0dgHDmcXkGBcCMiR3sLuja1sdCO00kiuy3mhnpFNMAih/vrxJiPll695nBoBTn8RNI/YlAzcBCvyI7VOaMOB6K9Uqkqg1IFmUq0qCKNEajid3D7n4FrCfjU+bXaJir/SjB83Z0sV4f1IYSXwxdDJDVNoXXcJQLy7vXHFsbcjreG0aAfCw/MuwqBzDd2IDMjVi7JyNmpphkryZxc189xw1DSWqL458kDK9W61dnQAQZjYRE5uKpl5LWFJ9iJTG77oan45MCeXIMUUr+p1iaw6kbWr+27+oDng1H0NXvEevYBDCXrAc/QImCS4c09DB0RVZ58Rr7VFLQ7q3AOElzEo03Rqf7RpHLSjrm5XCWt5U5cMJcnKlclMWU1OlfqXTGg2giciBTrr3Nq/RxxLi3jTZ0JwdBk/rEYLKYxxRdcLZibo0PTrQz/dOgNPSyLX8q1kUBvqvsV1iBF/2GA+fEhXqlovgcM0JroclchZpdgJlcYoc6AhLlPcVluQp5bU59OLu1vaIYVXrP7gm/7ultrEK8H3W/rIm3Zui42IziJ762j8mDiISkJXObeOmPRt9Kaug/aw0J2f+ANNO3XRhgY2oED+7AWHQ5K2B8icpQGdDbVH9JFWOK5YaV/LVUMkvfZi+D2nyrXEw/rexYg75qd9KVnwhuIKP3/FRzSRUHvP1aAqrc8Dj50X5Y+fuQsguzE/b2qwTWBIyvaRzAyxs9CIgXMRL0Bc5q+KaKu5Fl2msA05s1AW+2bv6ejKTQVTq0Nyy2vhYiTyDVg9vUfTdTOKT1oQq2a3tgspHZ+TQRRrtnOkGl2sHlQiNOlEaGC0d9VUqEATaefUwuER8FCCE9YCz5bgHwo+L9E8r4TxDdRpEg41JceOfIUIVSNoAAobbklGoDFtdIin3UIMIsq+NTHh5McXQp0Am8QMLAbC15YObSOfREXTQMIolYGSe4S0PohDtrBARwYjy2GMu3INcDuqFUtBSC122CV8THHwTT32e/sUVWv4VqbK2iuJ3BdamxXGZPnikyw6+8Dpea7+nxWZnIs02/axAR5QP5HW9Jgc1ppv+DDC/UkhOXbFXk1Qv35r98AIWBHBMPKkrKPYUoudPPonkKgZp7CyIById4glcfU8v1dWc0bIr5/g1FXsnaEErILkiFl/RIhZXi6JUPCVh02krTQ7vXMSQOjMSFSFLQVFYZrRYbk+89/Tr1x8D0iAFvcYEWKbDqPxz7zFfKIYJHzlkhZo4ShlT81RSH+AkdBSQCDNzyv5XbJ7nsxbZehAOsOM8+NSUFwgrVxBaDNBj9MSn858dsmS3ycNp2zZxlYtmvts4EuAne0/DCmnE+6NA/xpg4xgnkbzZmopL2RlYyho+8GTW9oEQdb24xZd8LJftYTO7mHvZ7xUp+UNYQqmS10JMm7In21O6M2JBWPrSLJducbvOVsX7wFO32xg8MCkjMGvgKExF67qrmr5wrCbNJboDoBWZFREnExWXMgn4h47FtCctjlB/4pXIUtcyg4eAM6Tc3QMVCt+xBwMhJlyhkd1S1AVfRLKi8I97zsUHi4lbf+z0byjaMoB+YV6xwi8vM7+LMdZSv5xsYvZspft2sQmM+jmReNu6lKObGQZnMnCsfDCzY7Ta36776UuUySNtV07oeBG2eQ2QBQsh6tuGzD0H/usCqtw1oA1YdVRYSTSpcUno/i7xEnCWANYhPmXdZbr/p34ioYOvJfmUoiFl20O/gP2nDe401eB7C9gEWJ6dkkhAhokuvCgliunATMmDw0oVt/CHxdP99TmCDDjeJEshxwSsM4mFSJIje+Uvp2hktId1dKGs8yZag9HSIAGuFTJjG2YZGXkeeP4BfzZbqnclr/zCUUQwBg2N9N4lq4ofNq7crzBcRZ7GitphOQ7ZnpfZYAPZKfgpc33rnHNNyJHLwND4qyDRpoX6OmzqPV8Lhy8it8jaDleQ5IF3xU5sH8hKb4reh5J297/SlPsEqPIFgp/Hoc7CkCQqYsK8PSh8gi7Z0X/9/XIZ2q3j5PAAOmazqUfO1mIkD8srgHA0rUyGnuU7wuIOgT8jYrX+4xm11b6+eF/JKnlcAFnEMi7akzKZ+VO3LWfOxHfFspLFgXkubrE8P9MLr6mVww+bmNWaQe2QFoEGd4/rbUGaQ9Us4TKCM/w0qeSoj2zXPNcP5kcMTS9DsWIekLLVY3NOz0dA0cjW5uSgCPaHAhIDf2oyMQRNTggx5SsXfLOOU1SjEN+H1y15/RzDZahye8+6FqXQdXWEWbnh1tvR9LZQIJvHurKsqphX8u4wR4sASz79SYzjhiYz4ozx0hSU5F9f3UUez/kSZpNPk7IaTGJjRl+sJVHJdj1gELkt6JWjpN10HHMlqOQQJilDAN/OQsoAA7AUN+JEiZQoBhsBYMm6vzNkH4A6RCNXeGC3nPweSluQj/6eGSUB6TlXvL3jjva+yWZypkE+ZOPVZiYZUm1weVJDmGQrCG6A9IGrmFJaBfRNMaMD+IYaDdyKmrBIPIL/UzR33ZPdO9dQTXZEwf+cDiZ0ZAwpI/N630gwlqPeYVaifkvVFOEFaITKSq3yi7G9xcxisjCzcRGdyTyYktFAOBXayNE36h1XQo4K6RMhJpsLj8U7sN5tUbg0Oaa7bEaaX9XvMoINn/1tDk6I3SiJ9stzz/4JESY+zQVBc0sd9n6pqgA59naIPOLYePHES6L29sOYFSXz8326jt2bJnGJCfnF5t7dvMpn1A1BPIBykEE1Iwks5JuxrERood6iyoKno6XKvS7bbaG1vddIZ6GxYrSxJX5ikHEqwfz9lJm23bVW+TtdOshKC13fwl/EYT7LSmu81FPrCotAgidLUEFBla5jr8hn8yAjFzOrEl7YpRpltK2HrDRqJkJcifDc6DqHMoiPXrvFLWQkhswMBjqUnF4us2h+/NBpCyKboVxR/By9GFCKJgmyDCk92J54QLtAl905huVg54PxRWQ8GWJ/hgLme5wbDoOFu+tusIo1NGnGdFAjtD4L2g+nzWtbeszK6WWo73fPVH1pc1DdTROHLPDVXhbOuENlx0tw3LrsGy5F0shxe0O+IHcpr/I0iwTq5She1pgLcA6b+Rcza9WbZX8gsBm5peVSHKDKn1AqR8SLk0FycHbB2QJ8ixdNVN3c0gmkY6W+ETg25ZHSH3SywHT9YQc97EBfUAIdGjFuykZkXZa/Yfp/MalO+BauB+5v6DG6t5mYJYFQTvVyLYoLhf1t89dQy/D+j4Rqcf2hTRyOvGDY2N81TfBJJ2OKLiLvNZTRv45r8OqkdVttjRJqBNZNoKGI8F0YugwJ+1HIe6kaE0VgWWPeKPM8aIXqtjSqTQJo+o+YFgs1GhxTAtF2y8f6eKp1ijVNvf76v04ojKAG7UVUKX303G0uROe/qcxibZjuyQkhdcRMHu8tsw6RFi+kO1Hn61AmseHtIwhFTP5SBo+m0o+IngeBc2SS4+AybQWrJwAE927y/ez68OMlpu27itHWtGUvbpswYnbA2XE5yHYSJtLJUtdg6tFoZ3qoxguRMk7uJfQ25adGcKf6qx6+YfFg0kXW2G0DToRxTVhNzMitS9ZT1e20kCT1gEZalmPiSbWdJ8pBlq3dZoqnRRl+YJUZfh/Dyzlkt8i8ChYwwo2avkymIhYW3X038gEbPqire1L5HEWgSwYNj+wZpTiBhTXPf9sSBxR0bopaVe8jgUYR/gsmxXL54MOeMs0IVfH9nJZChlZ8CZ3EL5dv0UxONkpiUq3yRrWcOiVzEPw2QEIDIA2iGjBBuqd71jvm2NAO4n9FQS38wspOioPROXh8uAmiRbmfivtWN4vygTFxjc6ga0EKwmStGh2Tbw7Ak1T6mX8cHws+oHxYtZiEaPnoLY/MJeVg3lEp0P1wkSsBP/lIBK3iWw182lgw7sFR+cU6N7/z2MohYYwYs+fnXxrFANZg031lA+Erf4w0bdXtcnpHwFCqVbLiJVH8ESXP0A9JsHxFQti6O6DeSfRSRMNSfIPWNE1Oesfzia2BWHG+fSR49q+N7qY7YXsTAeceHDM4gGG2gKMc4RT8TedwOgmiK+WMhLMLQqlXQo89bpx3ldlScjpwRHci+RbpjjHloHd4vpLspDRaHtViyfzpkKHbzxcHca0yTnu+OXkth29h+lMkgqL7Hewc5g+OmmAZFhoOFOCuNBaTbTiLFc3ka2NkicJXR2rYJy9t1MG1YP4sdD95EkZ5NidJWmyhZFThCdtiN0eJH2z8F+3Fsm8vjD4lZ//OUgwRnPSULrhmj/9RRxQ5L1hKL4bQsTTYKm928I57NsuxopBiGqgu1/r0mAuh0kLiZ2Y19S1B0MeF0lVfGELYyjzPFG22Ir3EEb31lxLQJLck6fPRLZR+tJVKh98YPn5lF9z2+HwCvHjb13Ahp+pn8ZOaDwEiQA8ycxO2XKymiS4C8/5xM//eVU66V0qRypukakBC30y2DrZXUrEcfLNOqSa5uRj/SJTop20LKWNbz8YXzUp6sGJPV3RZe+LodcdHQF9YeklH7qS9YChQzmQYqEO24yGVhGNFOM1Ws3WCQRTlBAsC3u4Fjas2f2SJp3O3gJpldU0q2vL+ZASchaDbyEnmJ7ki7wCYnFVW5SqXimWKLsVxPrIPtoBjWmgQIYP0FTicv9BoWikc44JOlA79JHxwfsIyZ22+TWiHbE4eR2RC3KhwUdlse+nCeymzHqpV7xTyPymbbH4Mo72CX/McOk1S9M1z9ZrXLiEJkhyOiL0OUPjmgJKtfYw7KR1KKjFO3JGj74OcuSDxWx77gEwhwvoWU5wEZuKtRu7HXuDfdAvajy5L/l8R6neh02Gs0jTmU0GLAwW+UZBXQ8XxSnkCdGn21oDdHqoNmr+25zPhLlg4oozq31YKjxCgLc1ef5xrpT6uI9ofQoMEE+kDqky5bBEA4gNfv4SNE3y1MrkEYjrV1JhEqghmlKRyp6cz1i0NiwbPI/GC6C5e5KOUdzbhuU9srDAzOe2vUo0LgPULYfSnH7Xei9cGrZosXQ1KUkkxRMNZjjJeQNYMKhyKi+xPsrzcL5eRAI4AOQSUP34C5azgywgm2euKUXVL32kbXCLSQI9R//gCB3drs39kcMDrFdAMhnAZjTyy8tduDkoXxYdS/k8GPCselS+WofgKaA5GGd0SNrhkvqPSpkY1z3aAOtB2PYYYj7VekwrUzNaz+h+qjAV5txhFlI6itJOBSAj0V4BzB3wNx5hGvXbwiFAvN4f8MOfGYdw5ILRu4EZik3gu/4Sx1oj9UfbsdJsDNgBSaWVIFaL35cyapID+621+Kuw751VONfmwxId9h1ttztYnrc7Qkb3BkzwhfvFiXKBjVDU/RieMGeYoODElOyy0yke2U+Ot3RehXx2BMaXS4cnw7zb2czznNmyYb4W6/MgCQHQtF+xt7EE8IbEmnAS01sJRBNKle0qDs+oiBKZBDpRQxV7WUFyetvtk0d82BPhOx83ovsxwxZOdI6CvEIME8MoMKTCcyxIQrIxoVoBxU70cASXU1b/Mtxn/ahUyIKZZMSt1Kpsc97nf5/yxRNM8ZriZM5WtWvecP2mTjoENKSdokz3IbjUbzsLnmL02v22uWzPMIGh2DX13DYR0K3+pDWaOofJZAs3Z6KRUg+djYS3V5Kvfy+PUpIDg7wo0B3r+IEVw8oBB0yzrM4ujG1Ed2IPwhUCJ0UCJVBzYd0zvonclolKPrsYnwGjAOD7ew1gAD9UG4jGiN0HbnzyW7I5bTSbDsMNsnBnAVnMif2c35UMgl/LzFZNhVXD9LOu3aXRSnja9ZtetdAw210gSf98mi1wmpH9aFvD4BoR24i2TIl8hpHekNJ4PwlbWY4Z4rFRox9FGDBxOp1xoSxz2xmom6c9bDPa8JADlz6eiOSlKpZyXIDrsPApJ41PN2FFpn8gmOjspBcoYvcM7iJUMIEf6uW/JXxLB2B7XmIZQcOymmxmOIpUdWPSevnlzIN2tApj5R8yoRYtCPEfT+TFQSHrEcBrg6chyYqMrRzLOKuyPlC/M+sYVrzc4aLQd4Wp75UK7kZrP18jGQL30SKvFMxc7aUwdXceoLCgySU1wU9TdZMrPyIMEfnBJtesjKK2WopfpOGxyAMoHqcLAO2eyLPzt86rSJP65qanPo2HBdlyaXHaiCXuTxr6wd7iUuM1umGFd1TKcUhnjIqkWcEeSBMb5n/DwDVXIUJcmXKivuLVKq0VmSh0hjiyzdeiRoGo3fBJGzDlC6XwxbUew6nJ/R66jVJFBRkBVBUlnbLsABN4EzTe7lGNxcTEbNOqwBd960ixQluVY5d8PdGdkdr47rhzwgNVTDP03O1ht1g27xEVFXtXE77kHWiEJmT3lyjPw3hUOJTebLAurCckDeJ/k46nubGNeOFik9m6Ky+n/ENd9+7YwGOHAdC+DLUO4B8H47xIEJ/UYgydMfpqKDt1/9OM67EoXHO00P/pUv3ftesQzCB0okCEEnf+rNL+0+wMy2TrVb19n7JOCHLsHa8yyB/WUw4tdNPGqVkg2tOsigChp8BFPfCT4Xys9GLbkkMpU8+V348GeJUIq6WlZPJKOe4EBRQJAajZQ8MXOzIOmzNufdBW9fGYoS8OJQSygKGaQWs4jmlsoPC2q3V6TYZMecvCucQ9ecI74RrEt1g/gkCwHlqlaQVC7gSWOZXXc0nlYXkfrSJOIFcEnLTCC8OQ5gTNBhCDRhaFE7SxnfRVvfPldohkUIsbGGEEYXaBypSWGij/vCOE1eM7a01gDcklDEfp7bk53GTw0cRNbN3JO/k5vuBxsMZEj3ejnUfafS20ll2+SSjQN568OEcob/xZpBEVXXADDLvx7dx6BTsHPP+JaiAE+dvFoj47LXe5eLdmuzJCYJeDs9RZbnSDmWowBfZ/Y8cbHWq/EUw4EeJJbdTrL1n5XyuD966hnlUA63UW4PZ7xvL3FRF5FWnzRG21gXA5ex7uiYhHjPuqnovfS3nJvPHYU8mRMPqhB62YGzohohZnp1sA284PbNzAtOjB2O7wAoEIuKxHjWIBfWzx913fps2PwFQGGBi5a4FZ3cUO1shLJYb3fIPPdxpHZB0SplJD4Mpj/QY17D5izKMMp5D/tEjzHnauyqMd8yBZPhCxwSH6FiNAdc6+yxLOliDxWSnn9gg4ARdLbPZ6p82IIs3IPIjZaRB5aw2BKq8BSuImtRR0CIqa9jv7IGCjWF7b+0PRVj9vBkQqxnx8CFQxZHtz+1mso9KfV3veyLMKZ+8iQbNYPxkefew9SgHEZcCIYc+Xa/lZlXtSdueeVJy7DxTOJ2bdhQZINJS/+9msHFkwsbsvUbdy3yHUK2q2LYPgWKGQwCilh9+1RCn8TNEZroHXRPNj/wIfmMB2PGzE3kPHrKgEADU1wDyFlEdCGtru34m/5F6Zq+OIZEKRubSYXfYXVuE413itruJ4qZyhycrsQpBTRSn8yIDvsThU676WuCTlTUL8Ez8i+4n/AbguUkLqe7pmMTjAxSgP3cAgAAA=="]},"https://developer.android.com/blog/posts/build-android-xr-devices-tools":{"titulo":"Cree una línea en expansión de dispositivos Android XR con herramientas listas para producción de Android Developer Summit","fuente":"Android Developers","fecha":"2026-11-06T00:00:00+00:00","icono":"📱","extracto":"Desde una inmersión total en casa hasta experiencias visibles mientras viajas, la creación de Android XR te permite conocer a los usuarios dondequiera que estén.\n\nEn Android Developer Summit, marcamos un hito emocionante con el lanzamiento de XREAL AURA, las primeras gafas XR con cable con tecnología Android XR.","imagenes":["https://developer.android.com/static/blog/assets/ABL_149_Strapi_A2_B_8fa837edce_Z1vNdw4.webp","https://developer.android.com/static/blog/assets/Amyzeppenfeld_50a8b9e7f8_Z17af4b.webp"],"imagenes_b64":["data:image/webp;base64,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","data:image/webp;base64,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"]},"https://github.blog/engineering/architecture-optimization/inside-githubs-new-git-storage-architecture/":{"titulo":"Dentro de la nueva arquitectura de almacenamiento Git de GitHub","fuente":"GitHub Blog","fecha":"2026-11-05T20:23:21+00:00","icono":"🐙","extracto":"La semana pasada en GitHub Universe, anunciamos nuestra nueva arquitectura de almacenamiento Git, capaz de manejar miles de escrituras por segundo con lecturas que escalan según demanda.\n\nA través de pruebas internas, hemos demostrado la capacidad de admitir 5000 agentes simultáneos que trabajan en un repositorio, enviando 7200 envíos por segundo a un repositorio, todo mientras atendemos tráfico de lectura con una latencia constantemente baja.","imagenes":["https://github.blog/wp-content/uploads/2026/11/customer-growth.png?resize=1024%2C483","https://github.blog/wp-content/uploads/2026/11/request-flow.png?resize=1024%2C584"],"imagenes_b64":["data:image/webp;base64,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","data:image/webp;base64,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"]}};
  let blobUrls=[];
  function limpiarBlobs(){for(const u of blobUrls){try{URL.revokeObjectURL(u);}catch{}}blobUrls=[];}
  function aBlobUrl(dataUri){
    if(typeof dataUri!=="string"||!dataUri.startsWith("data:image/"))return "";
    const coma=dataUri.indexOf(",");if(coma<0)return "";
    const meta=dataUri.slice(5,coma),mime=meta.split(";")[0]||"image/webp";
    try{
      const bin=atob(dataUri.slice(coma+1));
      const arr=new Uint8Array(bin.length);
      for(let i=0;i<bin.length;i++)arr[i]=bin.charCodeAt(i);
      const url=URL.createObjectURL(new Blob([arr],{type:mime}));
      blobUrls.push(url);
      return url;
    }catch{return "";}
  }
  window.matickAbrirTrabajos=function(id,opciones){
    const expandir=Boolean(id||(opciones&&opciones.expandirTrabajos));
    const col=$("tasks-collapsible");
    if(col)col.open=expandir;
    if(!dlg.open)dlg.showModal();
    cargarIdeas();
    refreshTasks().then(()=>{
      if(id){
        const c=$("task-card-"+id);
        if(col)col.open=true;
        c?.scrollIntoView({block:"center"});
        c?.focus();
      }else if(expandir){
        const drawer=col?.querySelector(".tasks-drawer-body");
        if(drawer)drawer.scrollTop=0;
      }else{
        const panel=dlg.querySelector(".ideas-panel");
        if(panel)panel.scrollTop=0;
      }
    }).catch(()=>{});
  };
  $("rail-tasks")?.addEventListener("click",()=>window.matickAbrirTrabajos());
  $("home-ideas")?.addEventListener("click",()=>window.matickAbrirTrabajos());
  $("tasks-close")?.addEventListener("click",()=>dlg.close());
  let busquedaTimer;
  $("tasks-search")?.addEventListener("input",()=>{clearTimeout(busquedaTimer);busquedaTimer=setTimeout(refreshTasks,150);});
  $("tasks-filter")?.addEventListener("change",refreshTasks);
  dlg.addEventListener("click",e=>{if(e.target===dlg)dlg.close();});
  $("tasks-new")?.addEventListener("click",()=>{dlg.close();$("new-task")?.click();});
  let ideasBusy=false, ideasEntradas=[];
  function preferenciasIdeas(){try{return JSON.parse(localStorage.getItem("matick-ideas-fuentes")||"{}");}catch{return {};}}
  function listaIdeas(clave){try{const a=JSON.parse(localStorage.getItem(clave)||"[]");return Array.isArray(a)?a.filter(x=>typeof x==="string").slice(-200):[];}catch{return [];}}
  function guardarListaIdeas(clave,valores){try{localStorage.setItem(clave,JSON.stringify([...new Set(valores)].slice(-200)));}catch{showMessage("No pude guardar esa preferencia en este navegador.");}}
  const IDEAS_GUARDADAS="matick-ideas-guardadas",IDEAS_LEIDAS="matick-ideas-leidas",IDEAS_OCULTAS="matick-ideas-ocultas";
  const ideasTemas=$("ideas-topics");
  if(ideasTemas){try{ideasTemas.value=localStorage.getItem("matick-ideas-temas")||"";}catch{}}
  function temaExtraIdeas(){return (ideasTemas?.value||"").split(",").map(x=>x.trim()).filter(Boolean).slice(0,4);}
  function categoriasIdea(item){return Array.isArray(item.categorias)&&item.categorias.length?item.categorias:["Novedades"];}
  function coincidenciasProyecto(item){
    const texto=(item.titulo+" "+item.extracto+" "+categoriasIdea(item).join(" ")).toLocaleLowerCase();
    const palabras=["matick","morlet","blender","freecad","llama.cpp","ollama","gguf","android","baja latencia","scrcpy","gemma"];
    return palabras.filter(p=>texto.includes(p));
  }
  function fechaIdea(item){const t=Date.parse(item.fecha||"");return Number.isFinite(t)?t:0;}
  function puntajeIdea(item,prefs){
    const texto=(item.titulo+" "+item.extracto+" "+categoriasIdea(item).join(" ")).toLocaleLowerCase();
    const coincide=coincidenciasProyecto(item).length;
    const peso=Number(prefs[item.fuente]||0);
    return coincide*3+Math.max(-20,Math.min(20,peso));
  }
  function actualizarFuentesIdeas(){
    const select=$("ideas-source");if(!select)return;
    const actual=select.value,fuentes=[...new Set(ideasEntradas.flatMap(i=>Array.isArray(i.fuentes)?i.fuentes:[i.fuente]).filter(Boolean))].sort((a,b)=>a.localeCompare(b));
    select.replaceChildren(new Option("Todas las fuentes","todas"));
    for(const fuente of fuentes)select.add(new Option(fuente,fuente));
    if(fuentes.includes(actual))select.value=actual;
  }
  function fusionarRespaldoIdeas(entradas){
    const servidorNuevo=entradas.some(e=>Array.isArray(e.imagenes_b64)&&e.imagenes_b64.length);
    const mezcladas=entradas.map(item=>{
      const resp=IDEAS_CACHE_INICIAL[item.url];
      if(!resp)return item;
      const corto=!item.extracto||item.extracto.length<240;
      const sinB64=!Array.isArray(item.imagenes_b64)||!item.imagenes_b64.length;
      if(corto||sinB64){
        return Object.assign({},item,{
          titulo:resp.titulo||item.titulo,
          extracto:(resp.extracto&&resp.extracto.length>(item.extracto||"").length)?resp.extracto:item.extracto,
          imagenes:item.imagenes?.length?item.imagenes:(resp.imagenes||[]),
          imagenes_b64:sinB64?(resp.imagenes_b64||[]):item.imagenes_b64
        });
      }
      return item;
    });
    if(servidorNuevo)return mezcladas;
    // Si el backend vivo aún no se reinicia, antepone las noticias enriquecidas y evita repetir solo llama.cpp.
    const vistas=new Set();
    const salida=[];
    for(const [u,r] of Object.entries(IDEAS_CACHE_INICIAL)){
      vistas.add(u);
      salida.push(Object.assign({url:u},r));
    }
    for(const it of mezcladas){
      if(!vistas.has(it.url))salida.push(it);
    }
    return salida.slice(0,40);
  }
  function renderizarIdeas(){
    const list=$("ideas-list"),count=$("ideas-count");if(!list)return;
    const panel=list.closest(".ideas-panel"),scrollAntes=panel?.scrollTop||0;
    const tarjetaAncla=panel?[...list.querySelectorAll(".ideas-card")].find(card=>card.getBoundingClientRect().bottom>panel.getBoundingClientRect().top):null;
    const anclaUrl=tarjetaAncla?.dataset.ideasUrl||"",anclaOffset=tarjetaAncla&&panel?tarjetaAncla.getBoundingClientRect().top-panel.getBoundingClientRect().top:0;
    limpiarBlobs();list.replaceChildren();
    const q=($("ideas-search")?.value||"").trim().toLocaleLowerCase(),fuente=$("ideas-source")?.value||"todas",scope=$("ideas-scope")?.value||"todas",orden=$("ideas-sort")?.value||"relevancia";
    const guardadas=new Set(listaIdeas(IDEAS_GUARDADAS)),leidas=new Set(listaIdeas(IDEAS_LEIDAS)),ocultas=new Set(listaIdeas(IDEAS_OCULTAS)),prefs=preferenciasIdeas();
    let entries=ideasEntradas.filter(item=>{
      const url=typeof item.url==="string"?item.url:"",fuentes=Array.isArray(item.fuentes)?item.fuentes:[item.fuente],texto=(item.titulo+" "+item.extracto+" "+fuentes.join(" ")+" "+categoriasIdea(item).join(" ")).toLocaleLowerCase();
      if(q&&!texto.includes(q))return false;if(fuente!=="todas"&&!fuentes.includes(fuente))return false;
      if(scope==="guardadas"&&!guardadas.has(url))return false;if(scope==="no-leidas"&&leidas.has(url))return false;
      if(scope==="proyectos"&&!coincidenciasProyecto(item).length)return false;if(scope!=="ocultas"&&ocultas.has(url))return false;
      if(scope==="ocultas"&&!ocultas.has(url))return false;return true;
    });
    entries.sort((a,b)=>orden==="recientes"?fechaIdea(b)-fechaIdea(a):puntajeIdea(b,prefs)-puntajeIdea(a,prefs)||fechaIdea(b)-fechaIdea(a));
    if(count)count.textContent=`${entries.length} de ${ideasEntradas.length} ideas · ${guardadas.size} guardadas · ${leidas.size} leídas`;
    if(!entries.length){const empty=document.createElement("p");empty.className="ideas-empty";empty.textContent=ideasEntradas.length?"No hay ideas que coincidan con estos filtros.":"No hay novedades disponibles; puedes volver a intentarlo.";list.append(empty);return;}
    for(const item of entries){
      let url;try{url=new URL(item.url);if(url.protocol!=="https:"||!url.hostname)continue;}catch{continue;}
      const leida=leidas.has(url.href),guardada=guardadas.has(url.href),oculta=ocultas.has(url.href),card=document.createElement("article");card.className="ideas-card"+(leida?" leida":"");card.dataset.ideasUrl=url.href;
      const meta=document.createElement("small");meta.className="ideas-card-meta";const ts=fechaIdea(item),fuentes=Array.isArray(item.fuentes)&&item.fuentes.length?item.fuentes:[item.fuente||"Fuente"];meta.textContent=(item.icono||"🌐")+" "+fuentes.join(" · ")+(ts?" · "+new Date(ts).toLocaleDateString():"")+(leida?" · Leída":"")+(guardada?" · Guardada":"");
      const title=document.createElement("a");title.className="ideas-card-title";title.textContent=item.titulo||"Publicación sin título";title.href=url.href;title.target="_blank";title.rel="noopener noreferrer";title.addEventListener("click",()=>{if(!leidas.has(url.href)){leidas.add(url.href);guardarListaIdeas(IDEAS_LEIDAS,[...leidas]);}});
      const tags=document.createElement("div");tags.className="ideas-card-tags";for(const categoria of categoriasIdea(item)){const tag=document.createElement("span");tag.textContent=categoria;tags.append(tag);}for(const palabra of coincidenciasProyecto(item).slice(0,3)){const tag=document.createElement("span");tag.className="coincide";tag.textContent="Para: "+palabra;tags.append(tag);}
      const b64s=Array.isArray(item.imagenes_b64)?item.imagenes_b64.filter(x=>typeof x==="string"&&x.startsWith("data:image/")).slice(0,2):[];
      const imgsRaw=Array.isArray(item.imagenes)&&item.imagenes.length?item.imagenes:(item.imagen?[item.imagen]:[]),urls=imgsRaw.filter(u=>typeof u==="string"&&u.startsWith("https://")).slice(0,2);
      const srcs=b64s.length?b64s.map(aBlobUrl).filter(Boolean):urls.map(u=>"/app/ideas/imagen?u="+encodeURIComponent(u));let media=null;
      if(srcs.length){media=document.createElement("div");media.className="ideas-card-media"+(srcs.length===1?" una":"");for(const sImg of srcs){const pic=document.createElement("img");pic.className="ideas-card-img";pic.src=sImg;pic.alt=item.titulo||item.fuente||"";pic.loading="lazy";pic.decoding="async";pic.addEventListener("error",()=>{pic.remove();if(!media.childElementCount)media.remove();else if(media.childElementCount===1)media.classList.add("una");});media.append(pic);}}
      const summary=document.createElement("div");summary.className="ideas-card-summary";const partes=(item.extracto||"Abre la fuente para consultar los detalles.").split(/\n{2,}/).filter(Boolean);for(const textoP of partes){const p=document.createElement("p");p.textContent=textoP;summary.append(p);}
      const actions=document.createElement("div");actions.className="ideas-card-actions";
      const accion=(label,fn,clase="ghost")=>{const b=document.createElement("button");b.type="button";b.className=clase;b.textContent=label;b.addEventListener("click",fn);return b;};
      actions.append(accion("Analizar con Matick",()=>{dlg.close();view("chat",false);const input=$("prompt");const propuesta="Evalúa esta novedad para Matick Studio LM y Morlet Reloj. Distingue hechos de ideas, explica si es compatible con nuestros proyectos, da un primer paso verificable y cita límites. Fuente: "+url.href+"\nFecha: "+(item.fecha||"sin fecha")+"\nCategorías: "+categoriasIdea(item).join(", ")+"\nTítulo: "+item.titulo+"\nResumen: "+item.extracto;input.value+=(input.value?"\n\n":"")+propuesta;input.focus();showMessage("Petición preparada. Pulsa Enviar para que Matick la analice.");},"primary"));
      actions.append(accion(guardada?"★ Guardada":"☆ Guardar",()=>{const next=new Set(listaIdeas(IDEAS_GUARDADAS));guardada?next.delete(url.href):next.add(url.href);guardarListaIdeas(IDEAS_GUARDADAS,[...next]);renderizarIdeas();}));
      actions.append(accion(leida?"Marcar sin leer":"Marcar leída",()=>{const next=new Set(listaIdeas(IDEAS_LEIDAS));leida?next.delete(url.href):next.add(url.href);guardarListaIdeas(IDEAS_LEIDAS,[...next]);renderizarIdeas();}));
      actions.append(accion("Copiar enlace",async()=>{try{await navigator.clipboard.writeText(url.href);showMessage("Enlace copiado.");}catch{showMessage("El navegador no permitió copiar el enlace.");}}));
      actions.append(accion("Copiar resumen",async()=>{try{await navigator.clipboard.writeText(item.titulo+"\n"+item.extracto+"\n"+url.href);showMessage("Resumen y fuente copiados.");}catch{showMessage("El navegador no permitió copiar el resumen.");}}));
      actions.append(accion("👍 Más así",()=>{const p=preferenciasIdeas();p[item.fuente]=Math.max(-20,Math.min(20,(p[item.fuente]||0)+1));localStorage.setItem("matick-ideas-fuentes",JSON.stringify(p));renderizarIdeas();}));
      actions.append(accion("👎 Menos",()=>{const p=preferenciasIdeas();p[item.fuente]=Math.max(-20,Math.min(20,(p[item.fuente]||0)-1));localStorage.setItem("matick-ideas-fuentes",JSON.stringify(p));renderizarIdeas();}));
      actions.append(accion(oculta?"Mostrar":"Ocultar",()=>{const next=new Set(listaIdeas(IDEAS_OCULTAS));oculta?next.delete(url.href):next.add(url.href);guardarListaIdeas(IDEAS_OCULTAS,[...next]);renderizarIdeas();}));
      card.append(meta,title,tags);if(media)card.append(media);card.append(summary,actions);list.append(card);
    }
    if(panel){
      const anclaNueva=anclaUrl&&[...list.querySelectorAll(".ideas-card")].find(card=>card.dataset.ideasUrl===anclaUrl);
      if(anclaNueva)panel.scrollTop+=anclaNueva.getBoundingClientRect().top-panel.getBoundingClientRect().top-anclaOffset;
      else panel.scrollTop=scrollAntes;
    }
  }
  async function cargarIdeas(force=false){
    if(ideasBusy)return;ideasBusy=true;
    const status=$("ideas-status"),refresh=$("ideas-refresh");if(refresh)refresh.disabled=true;if(status)status.textContent="Consultando fuentes públicas…";
    try{
      const params=new URLSearchParams();if(force)params.set("actualizar","1");for(const tema of temaExtraIdeas())params.append("tema",tema);
      const data=await api("/v1/ideas"+(params.size?"?"+params.toString():""));
      const entries=fusionarRespaldoIdeas(Array.isArray(data.entradas)?data.entradas:[]);ideasEntradas=entries;actualizarFuentesIdeas();
      const fecha=data.consultado?new Date(data.consultado).toLocaleString():"";const errs=data.errores||[];
      const conteo=(Number.isFinite(data.fuentes_ok)&&Number.isFinite(data.fuentes_total))?` · ${data.fuentes_ok}/${data.fuentes_total} fuentes`:"";
      const avisos=errs.length?` · ${errs.length} sin respuesta: ${errs.slice(0,4).join(", ")}${errs.length>4?"…":""}`:"";
      if(status)status.textContent=(data.desde_cache?"Mostrando novedades guardadas":"Novedades consultadas")+(fecha?": "+fecha:"")+conteo+(data.actualizando?" · buscando nuevas publicaciones en segundo plano":"")+avisos;
      renderizarIdeas();
    }catch(error){if(status)status.textContent="No pude consultar las fuentes: "+error.message;if(!ideasEntradas.length){ideasEntradas=fusionarRespaldoIdeas([]);actualizarFuentesIdeas();renderizarIdeas();}}
    finally{ideasBusy=false;if(refresh)refresh.disabled=false;}
  }
  let ideasFiltroTimer;
  for(const id of ["ideas-search","ideas-source","ideas-scope","ideas-sort"]){const el=$(id);el?.addEventListener(id==="ideas-search"?"input":"change",()=>{clearTimeout(ideasFiltroTimer);ideasFiltroTimer=setTimeout(renderizarIdeas,id==="ideas-search"?120:0);});}
  $("ideas-topics-search")?.addEventListener("click",()=>{const temas=temaExtraIdeas();try{localStorage.setItem("matick-ideas-temas",temas.join(", "));}catch{};if(ideasTemas)ideasTemas.value=temas.join(", ");cargarIdeas(true);});
  $("ideas-refresh")?.addEventListener("click",()=>cargarIdeas(true));
  setInterval(()=>{if(state.token)cargarIdeas();},180000);  // cada 3 minutos
  document.querySelectorAll('[data-focus="task-board"]').forEach(b=>b.addEventListener("click",e=>{e.stopImmediatePropagation();window.matickAbrirTrabajos(null,{expandirTrabajos:true});},true));
})();

/* ===== Menú «/»: comandos y habilidades al escribir «/» (como en Claude Code) =====
   Escribe «/» en el chat o en Inicio: aparecen los comandos y todas las habilidades con su descripción.
   ↑/↓ eligen, Enter o Tab la ponen, Esc cierra. Al enviar «/habilidad petición», el servidor le da al modelo
   el SKILL.md completo, así un modelo pequeño la sigue aunque no haya entendido la petición. */
(()=>{
  const COMANDOS=[
    {nombre:"compact",tipo:"comando",descripcion:"Compacta la conversación a 1,000 tokens como máximo y guarda la conversación completa en el RAG. Puedes agregar indicaciones, por ejemplo: /compact conserva las rutas."},
    {nombre:"autocompact",tipo:"comando",descripcion:"Activa la compactación automática al superar 3,500 tokens de historial. Usa /autocompact off para pausarla o /autocompact estado para consultar."},
    {nombre:"gitreverse",tipo:"comando",descripcion:"Analiza un repo de github.com o gitreverse.com, genera su Prompt Maestro y lo reconstruye en Matick. Ejemplo: /gitreverse https://github.com/dueño/repo"},
    {nombre:"reversa",tipo:"comando",descripcion:"Descompila/analiza cualquier app (URL, APK, JAR, ASAR, EXE, DLL, ZIP o carpeta) y la reconstruye desde cero en Matick."},
    {nombre:"gemini",tipo:"comando",descripcion:"Abre Gemini Studio (Gemini 4, Deep Research, Nano Banana 2.1 y Voz 3.8 TTS). También puedes escribir @gemini en cualquier chat."},
  ];
  let habs=null,cargadoEn=0,menu=null,tip=null,lista=[],sel=0,campo=null,ultimaQ=null;
  async function cargarHabs(){
    if(habs&&Date.now()-cargadoEn<20000)return habs;
    try{const d=await api("/v1/habilidades");habs=(d.habilidades||[]).filter(h=>h.valida);cargadoEn=Date.now();}
    catch{habs=habs||[];}
    return habs;
  }
  function crear(){
    menu=document.createElement("div");menu.className="slash-menu";menu.setAttribute("role","listbox");menu.setAttribute("aria-label","Comandos y habilidades");menu.hidden=true;
    tip=document.createElement("div");tip.className="slash-tip";tip.hidden=true;
    document.body.append(menu,tip);
    menu.addEventListener("mousedown",e=>e.preventDefault()); // el foco se queda en el cuadro de texto
  }
  function consulta(){ // «/pal» al inicio y sin espacio todavía → «pal»
    if(!campo)return null;
    const m=campo.value.slice(0,campo.selectionStart).match(/^\/([\w-]*)$/);
    return m?m[1].toLowerCase():null;
  }
  function puntuar(it,q){
    if(!q)return 1;const n=it.nombre.toLowerCase();
    if(n.startsWith(q))return 4;if(n.split("-").some(p=>p.startsWith(q)))return 3;if(n.includes(q))return 2;
    return (it.descripcion||"").toLowerCase().includes(q)?1:0;
  }
  async function actualizar(){
    const q=consulta();if(q===null){cerrar();return;}
    ultimaQ=q;
    const hs=await cargarHabs();if(consulta()!==q)return;
    const items=[...COMANDOS,...hs.map(h=>({nombre:h.nombre,descripcion:h.descripcion,tipo:"habilidad",activa:h.activa,origen:h.origen}))];
    lista=items.map(i=>[puntuar(i,q),i]).filter(x=>x[0]>0)
      .sort((a,b)=>b[0]-a[0]||(a[1].tipo===b[1].tipo?0:a[1].tipo==="comando"?-1:1)||a[1].nombre.localeCompare(b[1].nombre))
      .map(x=>x[1]).slice(0,30);
    sel=0;pintar(q);
  }
  function resaltar(nombre,q){
    const s=document.createElement("span");s.className="slash-nombre";
    const i=q?nombre.toLowerCase().indexOf(q):-1;
    if(i<0){s.textContent=nombre;return s;}
    const b=document.createElement("b");b.textContent=nombre.slice(i,i+q.length);
    s.append(nombre.slice(0,i),b,nombre.slice(i+q.length));return s;
  }
  function pintar(q){
    if(!menu)crear();menu.replaceChildren();
    if(!lista.length){
      const v=document.createElement("div");v.className="slash-vacio";
      v.textContent=habs&&habs.length?"Nada coincide con «/"+q+"».":"Aún no hay habilidades. Créalas en Administrar habilidades.";
      menu.append(v);
    }
    lista.forEach((it,i)=>{
      const r=document.createElement("div");r.className="slash-item";r.setAttribute("role","option");r.id="slash-op-"+i;
      const ic=document.createElement("span");ic.className="slash-ico "+(it.tipo==="comando"?"cmd":"hab");ic.textContent=it.tipo==="comando"?"›_":"◆";ic.setAttribute("aria-hidden","true");
      r.append(ic,resaltar(it.nombre,q));
      if(it.tipo==="habilidad"&&!it.activa){const t=document.createElement("small");t.textContent="apagada";r.append(t);}
      r.addEventListener("mousemove",()=>{if(sel!==i){sel=i;marcar();}});
      r.addEventListener("click",()=>elegir(i,false));
      menu.append(r);
    });
    colocar();menu.hidden=false;campo.setAttribute("aria-expanded","true");marcar();
  }
  function marcar(){
    const filas=[...menu.querySelectorAll(".slash-item")];
    filas.forEach((r,i)=>{r.classList.toggle("activo",i===sel);r.setAttribute("aria-selected",String(i===sel));});
    const it=lista[sel],fila=filas[sel];
    if(!it||!fila){tip.hidden=true;campo?.removeAttribute("aria-activedescendant");return;}
    campo.setAttribute("aria-activedescendant",fila.id);
    fila.scrollIntoView({block:"nearest"});
    tip.replaceChildren();
    const p=document.createElement("p");p.textContent=it.descripcion||"Sin descripción.";
    const s=document.createElement("small");
    s.textContent=it.tipo==="comando"?"Comando de Matick":"Habilidad · "+(it.origen||"Matick")+(it.activa===false?" · apagada (igual la puedes llamar con /)":"");
    tip.append(p,s);tip.hidden=false;
    const mr=menu.getBoundingClientRect(),fr=fila.getBoundingClientRect();
    tip.style.left=(mr.right+8)+"px";tip.style.top=Math.max(8,Math.min(fr.top,innerHeight-tip.offsetHeight-8))+"px";
    if(mr.right+8+tip.offsetWidth>innerWidth-8){ // no cabe a la derecha: encima del menú
      tip.style.left=Math.max(8,mr.left)+"px";tip.style.top=Math.max(8,mr.top-tip.offsetHeight-8)+"px";
    }
  }
  function colocar(){
    const r=campo.getBoundingClientRect();
    menu.style.left=Math.max(8,Math.min(r.left,innerWidth-menu.offsetWidth-8))+"px";
    if(r.top>240){menu.style.top="auto";menu.style.bottom=(innerHeight-r.top+8)+"px";menu.style.maxHeight=Math.min(420,r.top-16)+"px";}
    else{menu.style.bottom="auto";menu.style.top=(r.bottom+8)+"px";menu.style.maxHeight=Math.min(420,innerHeight-r.bottom-16)+"px";}
  }
  function elegir(i){
    const it=lista[i];if(!it)return;
    const resto=campo.value.slice(campo.selectionStart).replace(/^\s+/,"");
    campo.value="/"+it.nombre+" "+resto;
    const pos=it.nombre.length+2;campo.setSelectionRange(pos,pos);
    cerrar();campo.focus();
  }
  function cerrar(){
    if(menu){menu.hidden=true;tip.hidden=true;}
    lista=[];ultimaQ=null;
    if(campo){campo.setAttribute("aria-expanded","false");campo.removeAttribute("aria-activedescendant");}
  }
  const abierto=()=>!!menu&&!menu.hidden;
  function enlazar(id){
    const t=$(id);if(!t)return;
    t.setAttribute("aria-haspopup","listbox");t.setAttribute("aria-expanded","false");t.setAttribute("aria-autocomplete","list");
    const enfocar=()=>{campo=t;actualizar();};
    t.addEventListener("input",enfocar);
    t.addEventListener("click",enfocar);
    t.addEventListener("blur",()=>setTimeout(()=>{if(document.activeElement!==t&&campo===t)cerrar();},150));
    // Fase de captura: corre antes que «Enter envía», así Enter elige del menú en vez de mandar el mensaje.
    t.addEventListener("keydown",e=>{
      if(!abierto()||campo!==t||e.isComposing)return;
      if((e.key==="ArrowDown"||e.key==="ArrowUp")&&lista.length){
        e.preventDefault();e.stopImmediatePropagation();
        sel=(sel+(e.key==="ArrowDown"?1:-1)+lista.length)%lista.length;marcar();
      }else if((e.key==="Enter"&&!e.shiftKey)||e.key==="Tab"){
        if(!lista.length){if(e.key==="Tab")return;cerrar();return;}
        // Si ya escribiste el nombre completo, Enter envía de una vez (/compact, /mi-habilidad).
        if(e.key==="Enter"&&lista[sel].nombre===consulta()){cerrar();return;}
        e.preventDefault();e.stopImmediatePropagation();elegir(sel);
      }else if(e.key==="Escape"){
        e.preventDefault();e.stopImmediatePropagation();cerrar();
      }
    },true);
  }
  enlazar("prompt");enlazar("home-prompt");
  addEventListener("resize",()=>{if(abierto()){colocar();marcar();}});
  document.addEventListener("scroll",()=>{if(abierto()){colocar();marcar();}},true);
  window.matickRecargarHabilidadesSlash=()=>{habs=null;};
})();

/* ===== Palanca «Escritorio Local» arriba del Panel de Matick =====
   Encendida: Matick puede ver la pantalla y usar mouse, teclado, ventanas, apps, Spotify y YouTube, pero el servidor
   solo le da esas herramientas al modelo cuando la tarea de verdad sale de Matick. Apagada: no se ofrecen ni se ejecutan,
   y si estaba controlando el PC se detiene como con Esc. Estado real en GET/POST /v1/escritorio. */
(()=>{
  const card=document.createElement("div");card.className="escritorio-local";card.id="escritorio-local";card.dataset.estado="cargando";
  card.innerHTML='<span class="el-icono" aria-hidden="true"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg></span>'+
    '<div class="el-texto"><strong id="el-titulo">Escritorio Local</strong><small id="el-estado" aria-live="polite">Comprobando…</small></div>'+
    '<button type="button" class="tool-switch el-switch" role="switch" id="el-switch" aria-checked="false" aria-labelledby="el-titulo" aria-describedby="el-estado" disabled><span></span></button>';
  const sw=card.querySelector("#el-switch"),est=card.querySelector("#el-estado");
  const cabecera=document.createElement("div");cabecera.className="el-cabecera";
  while(card.firstChild)cabecera.append(card.firstChild);
  card.append(cabecera);
  // UI-TARS 1.5 · 7B: la mano experta de Escritorio Local (estado y paso actual en vivo).
  const uitars=document.createElement("small");uitars.className="el-uitars";uitars.id="el-uitars";uitars.hidden=true;card.append(uitars);
  // ShowUI-2B: ubicación visual rápida y navegación ligera de escritorio.
  const showui=document.createElement("small");showui.className="el-uitars el-showui";showui.id="el-showui";showui.hidden=true;card.append(showui);
  // OmniParser V2: lee la pantalla como lista numerada y afina los clics de UI-TARS.
  const omni=document.createElement("small");omni.className="el-uitars el-omni";omni.id="el-omni";omni.hidden=true;card.append(omni);
  const vistaJuego=document.createElement("img");
  vistaJuego.alt="Vista actual de la partida";
  vistaJuego.style.cssText="width:100%;border-radius:8px;margin:6px 0;display:none";
  const nombres={reproducir_spotify:"Spotify",reproducir_youtube:"YouTube",control_multimedia:"control de música",abrir_archivo:"abriendo un archivo",
    pantalla_ver:"viendo la pantalla",pantalla_zoom:"viendo la pantalla",pantalla_seguir:"siguiendo la pantalla",accion_y_ver:"usando tu PC",
    raton_clic:"usando el mouse",raton_mover:"moviendo el cursor",raton_arrastrar:"usando el mouse",raton_rueda:"desplazando",
    teclado_escribir:"escribiendo",teclado_tecla:"usando el teclado",ventana_activar:"cambiando de ventana",app_abrir:"abriendo una app",
    gamepad_action:"control de juego"};
  let estado=null,ocupado=false;
  function pintar(){
    const cuadro=estado?.activo && estado?.jugando && estado?.vista_juego;
    vistaJuego.style.display=cuadro?"block":"none";
    if(cuadro)vistaJuego.src="data:image/jpeg;base64,"+cuadro;else vistaJuego.removeAttribute("src");
    if(!estado){card.dataset.estado="sin-conexion";est.textContent="Conecta Matick para usarlo";sw.disabled=true;sw.setAttribute("aria-checked","false");
      return;}
    sw.disabled=ocupado;sw.setAttribute("aria-checked",String(!!estado.activo));
    card.dataset.estado=!estado.activo?"apagado":estado.en_uso?"en-uso":"listo";
    est.textContent=!estado.activo?"Apagado: Matick no sale de la app"
      :estado.en_uso?"En uso ahora · "+(nombres[estado.herramienta]||String(estado.herramienta||"").replace(/_/g," "))
      :"Encendido · solo cuando la tarea lo necesita";
    sw.title=estado.activo?"Apagar el Escritorio Local":"Encender el Escritorio Local";
    est.title=est.textContent;
    const u=estado.uitars;
    uitars.hidden=!u;
    if(u){
      const c=u.config||{};
      uitars.dataset.estado=!u.instalado?"off":!c.activo?"off":u.trabajando?"trabajando":"listo";
      uitars.textContent="🖱 UI-TARS 1.5 · 7B · "+(!u.instalado?"no instalado":!c.activo?"apagado":u.trabajando?("trabajando · paso "+(u.paso||1)):
        !estado.activo?"espera a que enciendas Escritorio Local":"listo para tareas de varios clics");
      uitars.title=u.ultima_accion||u.resumen||"";
    }
    const sh=estado.showui;
    showui.hidden=!sh;
    if(sh){
      const c=sh.config||{};
      showui.dataset.estado=!sh.instalado?"off":!c.activo?"off":sh.trabajando?"trabajando":"listo";
      showui.textContent="⚡ ShowUI-2B · "+(!sh.instalado?"no instalado":!c.activo?"apagado":sh.trabajando?("trabajando · paso "+(sh.paso||1)):
        !estado.activo?"espera a que enciendas Escritorio Local":
        (sh.ubicaciones||sh.tareas)?(sh.ubicaciones+" ubicaciones · "+sh.tareas+" tareas"):"listo para ubicar y actuar rápido");
      showui.title=sh.ultima_accion||sh.resumen||"";
    }
    const o=estado.omniparser;
    omni.hidden=!o;
    if(o){
      const c=o.config||{};
      omni.dataset.estado=!o.instalado||!c.activo?"off":o.cargando?"trabajando":"listo";
      omni.textContent="🔎 OmniParser V2 · "+(!o.instalado?"no instalado":!c.activo?"apagado":o.cargando?"cargando…":
        o.analisis?(o.elementos_ultimo+" elementos · "+(o.ms_ultimo/1000).toFixed(1)+" s"+(o.ajustes_uitars?" · "+o.ajustes_uitars+" clics afinados":"")):
        "lee botones por número y afina los clics");
      omni.title=o.resumen||"";
    }

  }
  async function leer(){
    if(ocupado)return;
    if(!state.token){estado=null;pintar();return;}
    try{estado=await api("/v1/escritorio");}catch{/* se reintenta en el siguiente ciclo */}
    pintar();
  }
  sw.addEventListener("click",async()=>{
    if(!estado||ocupado)return;
    const nuevo=!estado.activo;ocupado=true;estado={...estado,activo:nuevo,en_uso:false};pintar();
    try{
      estado=await api("/v1/escritorio",{activo:nuevo});
      window.dispatchEvent(new CustomEvent("matick:escritorio-cambio",{detail:estado}));
      showMessage(nuevo?"Escritorio Local encendido: Matick lo usará solo cuando la tarea salga de la app."
                       :"Escritorio Local apagado: Matick ya no verá tu pantalla ni usará mouse, teclado, apps o música, ni ejecutará comandos. Sí puede leer, escribir y programar.");
    }catch(err){estado={...estado,activo:!nuevo};showMessage("No se cambió el Escritorio Local: "+err.message);}
    finally{ocupado=false;pintar();}
  });
  window.addEventListener("matick:escritorio-cambio",ev=>{if(ev.detail){estado=ev.detail;pintar();}else leer();});
  function colocar(){const head=document.querySelector(".rightbar .right-head");if(head&&head.nextElementSibling!==card)head.after(card);if(card.parentNode&&card.nextElementSibling!==vistaJuego)card.after(vistaJuego);}
  colocar();addEventListener("load",()=>setTimeout(colocar,0));setTimeout(colocar,1500);
  pintar();leer();setInterval(()=>{if(!document.hidden)leer();},3000);
})();

/* ===== Morlet Reloj (teléfono) conectado por la red de casa =====
   Muestra si el enlace escucha, la solicitud pendiente (Permitir / Rechazar) y los teléfonos emparejados (Desconectar).
   Estado real en GET/POST /v1/enlace-movil. */
(()=>{
  const card=document.createElement("div");card.className="enlace-movil";card.id="enlace-movil";card.dataset.estado="cargando";
  card.innerHTML='<div class="em-cabeza"><span class="em-icono" aria-hidden="true">📱</span><div class="el-texto"><strong>Morlet Reloj</strong>'+
    '<small id="em-estado" aria-live="polite">Comprobando…</small></div></div><div class="em-acciones" id="em-acciones"></div>'+
    '<div class="em-remoto" id="em-remoto" hidden><div class="em-remoto-cabeza"><span aria-hidden="true">🖥</span><span>Escritorio remoto</span>'+
    '<small id="em-remoto-estado" aria-live="polite"></small></div><div class="em-acciones" id="em-remoto-acciones"></div></div>';
  const est=card.querySelector("#em-estado"),acciones=card.querySelector("#em-acciones");
  const remotoCaja=card.querySelector("#em-remoto"),remotoEst=card.querySelector("#em-remoto-estado"),remotoAcc=card.querySelector("#em-remoto-acciones");
  let estado=null,ocupado=false;
  const boton=(texto,cls,fn)=>{const b=document.createElement("button");b.type="button";b.className="em-boton "+cls;b.textContent=texto;b.disabled=ocupado;b.addEventListener("click",fn);return b;};
  const hace=iso=>{if(!iso)return "sin uso todavía";const s=Math.max(0,(Date.now()-Date.parse(iso))/1000);
    return s<90?"activo ahora":s<3600?"hace "+Math.round(s/60)+" min":s<86400?"hace "+Math.round(s/3600)+" h":"hace "+Math.round(s/86400)+" días";};
  async function accion(cuerpo,aviso){
    ocupado=true;pintar();
    try{estado=await api("/v1/enlace-movil",cuerpo);if(aviso)showMessage(aviso);}
    catch(err){showMessage("Morlet Reloj: "+err.message);}
    finally{ocupado=false;pintar();}
  }
  /* Ver pantalla y control táctil desde Matick Link (en el teléfono); quién está viendo y botón para cortar. */
  function pintarRemoto(){
    remotoAcc.replaceChildren();
    const r=estado&&estado.remoto,lista=(estado&&estado.dispositivos)||[];
    if(!r||!lista.length||estado.pendiente){remotoCaja.hidden=true;return;}
    remotoCaja.hidden=false;
    const viendo=r.viendo||[];
    remotoCaja.dataset.vivo=viendo.length?"si":"no";
    if(viendo.length){const v=viendo[0];remotoEst.textContent=(v.nombre||"Teléfono")+" ve tu pantalla · "+v.lado+" px · "+v.fps+" FPS"+(r.control_hace!=null&&r.control_hace<20?" · controlando":"");}
    else remotoEst.textContent=!r.ver?"Bloqueado: el teléfono no puede ver esta PC":r.control_hace!=null&&r.control_hace<20?"Controlando el mouse ahora":"Nadie está viendo · ábrelo en Morlet Reloj → Matick Link";
    remotoEst.title=remotoEst.textContent;
    const interruptor=(texto,activo,clave)=>{const b=boton(texto+(activo?" ✓":" ✕"),"em-chip"+(activo?" em-activo":""),()=>accion({accion:"remoto",[clave]:!activo},texto+(activo?" bloqueado.":" permitido.")));
      b.setAttribute("aria-pressed",activo?"true":"false");return b;};
    remotoAcc.append(interruptor("Ver pantalla",r.ver,"ver"),interruptor("Control",r.controlar,"controlar"));
    if(viendo.length)remotoAcc.append(boton("Cortar","em-no",()=>accion({accion:"cortar"},"Corté la transmisión al teléfono.")));
    const tunel=estado.tunel&&estado.tunel.url;
    if(tunel){const b=boton("🌐 Copiar dirección de internet","em-chip",async()=>{try{await navigator.clipboard.writeText(tunel);}catch{}showMessage("Morlet Reloj fuera de casa: "+tunel);});
      b.title="Para usar Morlet Reloj con datos móviles: "+tunel;remotoAcc.append(b);}
  }
  function pintar(){
    acciones.replaceChildren();
    pintarRemoto();
    if(!estado){card.dataset.estado="apagado";est.textContent=state.token?"Enlace no disponible":"Conecta Matick para usarlo";return;}
    const p=estado.pendiente,lista=estado.dispositivos||[];
    if(p){
      card.dataset.estado="pendiente";
      est.textContent=(p.nombre||"Un teléfono")+" quiere conectarse ("+p.ip+")";
      acciones.append(boton("Permitir","em-si",()=>accion({accion:"aprobar",id:p.id},"Listo: Morlet Reloj ya puede usar Matick.")),
                      boton("Rechazar","em-no",()=>accion({accion:"rechazar",id:p.id},"Rechacé la conexión.")));
      return;
    }
    if(!estado.escuchando){card.dataset.estado="apagado";est.textContent=estado.error||"El enlace con el teléfono no está activo";return;}
    if(!lista.length){card.dataset.estado="listo";est.textContent="Abre Morlet Reloj en tu POCO, en la misma Wi-Fi";est.title="Matick escucha en "+(estado.ips||[]).join(", ")+":"+estado.puerto;return;}
    card.dataset.estado="conectado";
    const d=lista[lista.length-1];
    est.textContent=(d.nombre||"Teléfono")+" · "+hace(d.ultimo)+(lista.length>1?" · "+lista.length+" teléfonos":"");
    est.title=est.textContent;
    acciones.append(boton("Desconectar","em-no",()=>{if(confirm("¿Desconectar "+(d.nombre||"este teléfono")+"? Tendrá que pedir permiso otra vez."))accion({accion:"olvidar",id:d.id},"Teléfono desconectado.");}));
  }
  async function leer(){
    if(ocupado)return;
    if(!state.token){estado=null;pintar();return;}
    try{estado=await api("/v1/enlace-movil");}catch{estado=null;}
    pintar();
  }
  function colocar(){
    const ancla=document.getElementById("escritorio-local");
    if(ancla&&ancla.nextElementSibling!==card)ancla.after(card);
  }
  window.addEventListener("matick:enlace-cambio",leer);
  colocar();addEventListener("load",()=>setTimeout(colocar,0));setTimeout(colocar,1600);
  pintar();leer();setInterval(()=>{if(!document.hidden)leer();},4000);
})();

/* ===== Aviso «Matick está controlando el Navegador interno» =====
   Los clics y teclas del modelo van solo al Chromium de Matick (no al escritorio): sin borde amarillo ni aviso de Esc.
   La ventana C# avisa con matick:nav-nativo {clave:"control", valor:acción}. */
(()=>{
  const aviso=document.createElement("div");aviso.className="nav-controlado";aviso.setAttribute("role","status");aviso.hidden=true;
  aviso.innerHTML='<span class="nc-punto" aria-hidden="true"></span><span class="nc-texto"><strong>Matick está controlando el Navegador interno</strong><small id="nc-accion"></small></span>'+
    '<button type="button" class="nc-ver">Ver</button>';
  const acciones={captura:"Mirando la página",clic:"Haciendo clic",escribir:"Escribiendo",tecla:"Presionando una tecla",desplazar:"Desplazando la página",ir:"Abriendo la página",anuncio:"Omití un anuncio de YouTube"};
  let reloj=0;
  function colocar(){
    const ancla=document.getElementById("escritorio-local")||document.querySelector(".rightbar .right-head");
    if(ancla&&ancla.nextElementSibling!==aviso)ancla.after(aviso);
  }
  aviso.querySelector(".nc-ver").addEventListener("click",()=>document.querySelector('.right-tabs [data-rt="nav"]')?.click());
  window.addEventListener("matick:nav-nativo",e=>{
    const d=e.detail||{};if(d.clave!=="control")return;
    colocar();
    aviso.querySelector("#nc-accion").textContent=(acciones[d.valor]||"Usando la página")+" · solo dentro de Matick, sin tocar tu mouse ni teclado";
    aviso.hidden=false;
    if(document.getElementById("mb-follow")?.checked!==false){window.matickMostrarPanel?.();}if(document.getElementById("mb-follow")?.checked!==false)document.querySelector('.right-tabs [data-rt="nav"]')?.click();
    clearTimeout(reloj);reloj=setTimeout(()=>{aviso.hidden=true;},8000);
  });
  window.addEventListener("matick:work-end",()=>{clearTimeout(reloj);reloj=setTimeout(()=>{aviso.hidden=true;},2500);});
  addEventListener("load",()=>setTimeout(colocar,1600));
})();


/* ===== Elephant & Goldfish (EGM): diseñar con el Elefante y revisar con peces dorados sin memoria =====
   Funciona en Chat y en Trabajo. En Trabajo, los peces dorados también leen los archivos que el borrador menciona. */
(function(){
  try{state.egm=localStorage.getItem("matick-egm-elefante")==="1";}catch{state.egm=false;}
  let menu=null,ocupado=false;
  const nodo=(tag,cls,txt)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(txt!=null)e.textContent=txt;return e;};
  // La NPU quedó dedicada exclusivamente a Modelos de Decisión (clic secundario en la tarjeta Decisión).
  window.matickNpu={manual:()=>false};
  function botones(){return document.querySelectorAll(".egm-btn:not(.qwen-npu)");}
  function pintar(){
    for(const b of botones()){b.classList.toggle("activo",!!state.egm);b.setAttribute("aria-pressed",String(!!state.egm));
      b.title=state.egm?"Elefante activo: co-diseño sin código. Clic para opciones de Elefante y peces dorados":"Elefante y peces dorados: diseñar y revisar antes de programar";}
    document.querySelectorAll("#chat-form, #home-form").forEach(f=>f.classList.toggle("egm-on",!!state.egm));
  }
  function crearBoton(dentro,antes){
    if(!dentro||dentro.querySelector(".egm-btn"))return;
    const b=nodo("button","egm-btn","🐘🐟");b.type="button";b.setAttribute("aria-haspopup","menu");
    b.addEventListener("click",e=>{e.stopPropagation();abrirMenu(b);});
    antes?dentro.insertBefore(b,antes):dentro.append(b);
  }
  crearBoton(document.querySelector("#chat-form .composer-controls"));
  crearBoton(document.querySelector("#home-form .compose-shortcuts"));
  pintar();
  function cerrar(){menu?.remove();menu=null;}
  document.addEventListener("click",e=>{if(menu&&!menu.contains(e.target))cerrar();});
  document.addEventListener("keydown",e=>{if(e.key==="Escape")cerrar();});
  async function abrirMenu(ancla){
    cerrar();menu=nodo("div","egm-menu");menu.setAttribute("role","menu");
    menu.append(nodo("div","egm-titulo","Elefante y peces dorados"));
    const est=nodo("div","egm-estado","Consultando…");menu.append(est);
    const add=(txt,desc,fn,cls)=>{const b=nodo("button",cls||"");b.type="button";b.setAttribute("role","menuitem");
      b.append(nodo("strong",null,txt),nodo("small",null,desc));b.addEventListener("click",e=>{e.stopPropagation();cerrar();fn();});menu.append(b);return b;};
    add(state.egm?"🐘 Apagar modo Elefante":"🐘 Activar modo Elefante","Co-diseña conmigo antes de programar; no escribe código.",()=>{
      state.egm=!state.egm;try{localStorage.setItem("matick-egm-elefante",state.egm?"1":"0");}catch{}pintar();
      showMessage(state.egm?"🐘 Modo Elefante activo: platica el diseño; luego genera el borrador.":"Modo Elefante apagado.");});
    const bB=add("📝 Generar borrador de diseño","El Elefante convierte esta conversación en un documento.",()=>accion("borrador"));
    const bR=add("🐟 Revisión con peces dorados","3 revisores sin memoria: comprensión, crítica y preparación.",()=>accion("revisar"));
    const bS=add("🛠 Resolver hallazgos","El Elefante acepta o refuta cada hallazgo y actualiza el borrador.",()=>accion("resolver"));
    add("📂 Abrir documentos","Carpeta datos/egm de este proyecto o chat.",()=>accion("abrir"),"sutil");
    document.body.append(menu);
    const r=ancla.getBoundingClientRect();
    menu.style.left=Math.max(8,Math.min(r.left,innerWidth-menu.offsetWidth-8))+"px";
    menu.style.top=(r.top-menu.offsetHeight-8>8?r.top-menu.offsetHeight-8:r.bottom+8)+"px";
    try{
      const cv=window.matickConvActual?.()||{};
      const e=await api("/v1/egm",{accion:"estado",conversacion_id:cv.id,proyecto_id:cv.proyecto_id??undefined});
      est.textContent=e.version?("Borrador v"+e.version+" · revisiones "+e.revisiones+"/2"+(e.archivos.resolucion?" · resuelto":"")):"Sin borrador todavía · platica tu diseño en el chat para generarlo";
      bR.disabled=!e.puede_revisar;bS.disabled=!e.archivos.revision;
      if(!e.puede_revisar)bR.title=e.version?"Ya usaste 2/2 revisiones en este borrador; resuelve o genera una nueva versión.":"Genera primero el borrador de diseño.";
      if(!e.archivos.revision)bS.title="Corre primero «Revisión con peces dorados».";
    }catch{est.textContent="";}
    if(!state.chat.length){bB.disabled=true;bB.title="Envía al menos un mensaje en el chat para que el Elefante arme el borrador.";}
  }
  async function accion(tipo){
    if(ocupado){showMessage("Elefante y peces dorados ya está trabajando…");return;}
    const cv=window.matickConvActual?.()||{};
    const cuerpo={accion:tipo,conversacion_id:cv.id,mensajes:state.chat.map(m=>({role:m.role,content:String(m.content)})),trabajo:!!state.workMode};
    if(cv.proyecto_id!=null)cuerpo.proyecto_id=cv.proyecto_id;
    if(tipo==="abrir"){api("/v1/egm",cuerpo).catch(e=>showMessage(e.message));return;}
    ocupado=true;pintar();botones().forEach(b=>b.classList.add("trabajando"));
    const nombres={borrador:"🐘 El Elefante está escribiendo el borrador…",revisar:"🐟 Los peces dorados revisan sin memoria (3 etapas)…",resolver:"🐘 El Elefante está resolviendo los hallazgos…"};
    showMessage(nombres[tipo]+" Míralo en «En vivo».");
    if(state.view!=="chat")view("chat",!!state.workMode);
    $("chat-stats").textContent=nombres[tipo];
    try{
      const r=await api("/v1/egm",cuerpo);
      let texto="";
      if(tipo==="borrador")texto="## 🐘 Borrador de diseño v"+r.version+"\n\n"+r.documento+"\n\n*Guardado en* `"+r.archivo+"`. Siguiente paso: **🐟 Revisión con peces dorados**.";
      else if(tipo==="revisar")texto=r.informe+"\n\n*Informe en* `"+r.archivo+"`."+(r.veredicto==="LISTO"?" ✅ Listo para implementar.":" Siguiente paso: **🛠 Resolver hallazgos**"+(r.reauditoria_disponible?" (queda 1 re-auditoría).":"."));
      else texto="## 🛠 Resolución del Elefante (borrador v"+r.version+")\n\n"+r.resolucion+"\n\n*El documento actualizado está en* `"+r.archivo+"`.";
      chatBubble("assistant",texto,[]);state.chat.push({role:"assistant",content:texto});
      window.dispatchEvent(new CustomEvent("matick:chat-updated"));
      $("chat-stats").textContent="Elefante y peces dorados: listo";
    }catch(err){showMessage("Elefante y peces dorados: "+err.message);$("chat-stats").textContent="Elefante y peces dorados: "+err.message;}
    finally{ocupado=false;botones().forEach(b=>b.classList.remove("trabajando"));pintar();}
  }
  window.matickEGM={accion,pintar};
})();

// Acceso de solo lectura para la vista vertical (vertical.js).
function geminiCatalogoDef(){
  return [
    {id:"gemini-4-hydrogen",nombre:"Gemini 4 Hydrogen",corto:"Gemini 4 Hydrogen"},
    {id:"gemini-3.8-flash",nombre:"Gemini 3.8 Flash",corto:"Gemini 3.8 Flash"},
    {id:"gemini-3.5-flash-lite",nombre:"Gemini 3.5 Flash-Lite",corto:"Gemini 3.5 Flash-Lite"},
    {id:"gemini-4-argon",nombre:"Gemini 4 Argon",corto:"Gemini 4 Argon"},
    {id:"gemini-4-carbon",nombre:"Gemini 4 Carbon",corto:"Gemini 4 Carbon"},
    {id:"gemma-4-31b-it",nombre:"Gemma 4 31B",corto:"Gemma 4 31B"},
  ];
}
function geminiNombreCorto(id){
  const k=String(id||"gemini-4-hydrogen").trim();
  const hit=(state.geminiCatalogo||geminiCatalogoDef()).find(m=>m.id===k);
  if(hit)return String(hit.corto||hit.nombre||k).split("(")[0].trim();
  return k.replace(/^gemini-/i,"Gemini ").replace(/-/g," ");
}
window.matickApp={get state(){return state;},get busy(){return chatEnCurso;},view,api,showMessage,refreshModels,selectModel,secureAction,addWorkImages,renderWorkAttachments,lanzarEnChat,stopChat:detenerChatDesdeBoton,pintarChipModelo:()=>setHomeModelChip()};

/* ===== Botón ✦ Gemini real en Chat y Trabajo =====
   Permite usar Google Gemini API directamente en Chat (conversación/visión/Search) y en Trabajo (con herramientas reales del PC). */
(()=>{
  const K_ON="matick-gemini-modo";
  const K_MOD="matick-gemini-model";
  const K_THK="matick-gemini-thinking";
  const K_SRC="matick-gemini-search";
  state.geminiCatalogo=geminiCatalogoDef();
  try{
    state.geminiMode=localStorage.getItem(K_ON)==="1";
    state.geminiModel=localStorage.getItem(K_MOD)||"gemini-4-hydrogen";
    state.geminiThinking=localStorage.getItem(K_THK)||"low";
    state.geminiSearch=localStorage.getItem(K_SRC)==="1";
  }catch{
    state.geminiMode=false;state.geminiModel="gemini-4-hydrogen";state.geminiThinking="low";state.geminiSearch=false;
  }
  let estadoApiCache=null, estadoApiTs=0, popAbierto=null, popAncla=null;

  function guardarPrefs(){
    try{
      localStorage.setItem(K_ON,state.geminiMode?"1":"0");
      localStorage.setItem(K_MOD,state.geminiModel||"gemini-4-hydrogen");
      localStorage.setItem(K_THK,state.geminiThinking||"low");
      localStorage.setItem(K_SRC,state.geminiSearch?"1":"0");
    }catch{}
  }

  async function comprobarApiGemini(forzar=false){
    if(!state.token)return {configurada:false,sinToken:true};
    if(!forzar&&estadoApiCache&&(Date.now()-estadoApiTs)<20000)return estadoApiCache;
    try{
      const est=await api("/v1/gemini");
      estadoApiCache=est;estadoApiTs=Date.now();
      if(Array.isArray(est?.modelos_chat)&&est.modelos_chat.length){
        state.geminiCatalogo=est.modelos_chat.map(m=>({id:m.id,nombre:m.nombre,corto:String(m.nombre||m.id).split("(")[0].trim()}));
      }
      return est;
    }catch{
      return {configurada:false};
    }
  }

  function cerrarPopover(){
    if(popAbierto){popAbierto.remove();popAbierto=null;}
    if(popAncla){popAncla.setAttribute("aria-expanded","false");popAncla=null;}
  }

  function pintarGeminiUI(){
    const on=Boolean(state.geminiMode);
    const corto=geminiNombreCorto(state.geminiModel);
    for(const b of document.querySelectorAll(".gm-chat-btn")){
      b.classList.toggle("activo",on);
      b.setAttribute("aria-pressed",String(on));
      b.textContent=on?"✦ Gemini · ON":"✦ Gemini";
      b.title=on
        ?"Gemini activo ("+corto+"): clic para volver al modelo local"
        :"Usar Google Gemini ("+corto+") directo en Chat y Trabajo (con herramientas del PC en Trabajo)";
    }
    for(const w of document.querySelectorAll(".gm-chat-wrap")){
      w.classList.toggle("activo",on);
    }
    document.querySelectorAll("#chat-form, #home-form").forEach(f=>f.classList.toggle("gm-on",on));
    const btnStudio=document.getElementById("gm-usar-global");
    if(btnStudio){
      btnStudio.classList.toggle("activo",on);
      btnStudio.setAttribute("aria-pressed",String(on));
      btnStudio.textContent=on?"✦ Activo en Chat y Trabajo":"✦ Usar en Chat y Trabajo";
    }
    setHomeModelChip();
    updateComposerModes();
  }

  async function activarGemini(deseado, silencioso=false){
    const target=typeof deseado==="boolean"?deseado:!state.geminiMode;
    if(!target){
      state.geminiMode=false;
      guardarPrefs();
      pintarGeminiUI();
      window.dispatchEvent(new CustomEvent("matick:gemini-config"));
      if(!silencioso)showMessage("✦ Gemini apagado: vuelves al motor local de Matick.");
      return false;
    }
    if(!state.token){
      showMessage("Conecta Matick primero para activar Gemini.");
      $("connect-button")?.click();
      return false;
    }
    const est=await comprobarApiGemini(true);
    if(!est?.configurada){
      state.geminiMode=false;
      guardarPrefs();
      pintarGeminiUI();
      showMessage("Falta tu clave de Gemini API. Abro ✦ Gemini Studio para pegarla.");
      view("gemini");
      setTimeout(()=>window.matickGemini?.abrirClave?.(true),80);
      return false;
    }
    state.geminiMode=true;
    guardarPrefs();
    pintarGeminiUI();
    window.dispatchEvent(new CustomEvent("matick:gemini-config"));
    if(!silencioso){
      showMessage("✦ Gemini encendido ("+geminiNombreCorto(state.geminiModel)+"): funciona en Chat y en Trabajo con herramientas reales del PC.");
    }
    return true;
  }

  async function abrirPopover(ancla){
    if(popAbierto&&popAncla===ancla){cerrarPopover();return;}
    cerrarPopover();
    if(state.token)await comprobarApiGemini(false);
    const pop=document.createElement("div");
    pop.className="gm-chat-pop";
    pop.setAttribute("role","dialog");
    pop.setAttribute("aria-label","Configuración de Gemini en Chat y Trabajo");
    pop.innerHTML=
      '<div class="gm-pop-head"><strong>✦ Gemini en Chat y Trabajo</strong><span class="gm-pop-badge"></span></div>'+
      '<label class="gm-pop-field"><span>Modelo</span><select class="gm-pop-model"></select></label>'+
      '<label class="gm-pop-field"><span>Pensamiento</span><select class="gm-pop-think"><option value="low">Bajo (rápido)</option><option value="medium">Medio</option><option value="high">Alto (profundo)</option></select></label>'+
      '<label class="gm-pop-check"><input type="checkbox" class="gm-pop-search"> <span>Google Search (solo Chat)</span></label>'+
      '<div class="gm-pop-foot"><button type="button" class="ghost gm-pop-studio">Abrir Gemini Studio</button><button type="button" class="primary gm-pop-toggle"></button></div>';
    const selM=pop.querySelector(".gm-pop-model");
    for(const m of (state.geminiCatalogo||geminiCatalogoDef())){
      const o=document.createElement("option");o.value=m.id;o.textContent=m.nombre||m.id;selM.append(o);
    }
    selM.value=state.geminiModel||"gemini-4-hydrogen";
    const selT=pop.querySelector(".gm-pop-think");
    selT.value=state.geminiThinking||"low";
    const chkS=pop.querySelector(".gm-pop-search");
    chkS.checked=Boolean(state.geminiSearch);
    const badge=pop.querySelector(".gm-pop-badge");
    badge.textContent=estadoApiCache?.configurada?"API lista":(state.token?"Sin API key":"Sin conectar");
    badge.dataset.ok=String(Boolean(estadoApiCache?.configurada));
    const btnT=pop.querySelector(".gm-pop-toggle");
    btnT.textContent=state.geminiMode?"Apagar Gemini":"Activar Gemini";

    selM.addEventListener("change",()=>{
      state.geminiModel=selM.value;guardarPrefs();pintarGeminiUI();
      window.dispatchEvent(new CustomEvent("matick:gemini-config"));
    });
    selT.addEventListener("change",()=>{
      state.geminiThinking=selT.value;guardarPrefs();pintarGeminiUI();
      window.dispatchEvent(new CustomEvent("matick:gemini-config"));
    });
    chkS.addEventListener("change",()=>{
      state.geminiSearch=Boolean(chkS.checked);guardarPrefs();pintarGeminiUI();
      window.dispatchEvent(new CustomEvent("matick:gemini-config"));
    });
    pop.querySelector(".gm-pop-studio").addEventListener("click",()=>{cerrarPopover();view("gemini");});
    btnT.addEventListener("click",async()=>{await activarGemini();cerrarPopover();});
    pop.addEventListener("click",ev=>ev.stopPropagation());

    document.body.append(pop);
    const rect=ancla.getBoundingClientRect();
    const pw=Math.min(290,window.innerWidth-16);
    pop.style.width=pw+"px";
    const ph=pop.offsetHeight||220;
    const left=Math.max(8,Math.min(window.innerWidth-pw-8,rect.left));
    const top=rect.top-ph-8>=8?(rect.top-ph-8):Math.min(window.innerHeight-ph-8,rect.bottom+8);
    pop.style.left=left+"px";
    pop.style.top=Math.max(8,top)+"px";
    popAbierto=pop;popAncla=ancla;
    ancla.setAttribute("aria-expanded","true");
  }

  function crearBotonGemini(dentro){
    if(!dentro||dentro.querySelector(".gm-chat-wrap"))return;
    const wrap=document.createElement("span");
    wrap.className="gm-chat-wrap";
    const btn=document.createElement("button");
    btn.type="button";btn.className="gm-chat-btn";btn.textContent="✦ Gemini";
    btn.addEventListener("click",e=>{e.stopPropagation();activarGemini();});
    const cfg=document.createElement("button");
    cfg.type="button";cfg.className="gm-chat-cfg-btn";cfg.textContent="▾";
    cfg.setAttribute("aria-haspopup","dialog");cfg.setAttribute("aria-expanded","false");
    cfg.setAttribute("aria-label","Elegir modelo y opciones de Gemini");
    cfg.title="Elegir modelo, pensamiento y opciones de Gemini";
    cfg.addEventListener("click",e=>{e.stopPropagation();abrirPopover(cfg);});
    wrap.append(btn,cfg);
    dentro.append(wrap);
  }

  crearBotonGemini(document.querySelector("#chat-form .composer-controls"));
  crearBotonGemini(document.querySelector("#home-form .compose-shortcuts"));

  document.addEventListener("click",()=>cerrarPopover());
  document.addEventListener("keydown",e=>{if(e.key==="Escape")cerrarPopover();});
  window.addEventListener("resize",()=>cerrarPopover());
  window.addEventListener("matick:gemini-config",()=>{
    try{
      const m=localStorage.getItem(K_MOD);if(m)state.geminiModel=m;
      const t=localStorage.getItem(K_THK);if(t)state.geminiThinking=t;
      state.geminiSearch=localStorage.getItem(K_SRC)==="1";
    }catch{}
    pintarGeminiUI();
  });
  window.addEventListener("matick:session-ready",async()=>{
    const est=await comprobarApiGemini(true);
    if(state.geminiMode&&!est?.configurada){state.geminiMode=false;guardarPrefs();}
    pintarGeminiUI();
  });

  window.matickApp.toggleGemini=activarGemini;
  window.matickApp.pintarGeminiUI=pintarGeminiUI;
  pintarGeminiUI();
})();


/* ===== Modo Objetivo universal: funciona en Chat, Trabajo, Mascota y cualquier API =====
   Ejecuta la meta por ciclos hasta completarla y verificarla. */
(()=>{
  try{state.objetivoMode=false;localStorage.setItem("matick-objetivo-modo","0");}catch{state.objetivoMode=false;}
  const canalNombres={trabajo:"Trabajo",chat:"Chat",mascota:"Mini Clare",api:"API",hermes:"Hermes",gemini:"Gemini Studio",openjarvis:"OpenJarvis",tal:"Tal"};
  const motorNombres={auto:"Auto",local:"Local",hermes:"Hermes",gemini:"Gemini",openjarvis:"OpenJarvis",freellmapi:"FreeLLMAPI",provider:"API OpenAI"};
  const nombres={trabajando:"Trabajando","esperando-modelo":"Esperando motor",cumplido:"Cumplido ✓",pausado:"En pausa",detenido:"Detenido"};
  const iconos={trabajando:"●","esperando-modelo":"◐",cumplido:"✓",pausado:"▪",detenido:"▪"};
  function limpiarTituloObjetivo(texto){
    const crudo=String(texto||"");
    for(const linea of crudo.split(/\r?\n/)){
      const c=linea.replace(/[─━│┃┌┐└┘├┤┬┴┼═║╔╗╚╝╠╣╦╩╬▀▄█▌▐░▒▓]+/g," ").replace(/([=_~*+|/\\^<>#@\-])\1+/g," ").replace(/^[\s#>*_=`~\[\]\-•·:|/\\]+/,"").replace(/[\s#*_=`~\-•·:|/\\]+$/,"").replace(/\s+/g," ").trim();
      if(/[0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ]{2,}/.test(c))return c.slice(0,180);
    }
    return crudo.replace(/([=_~*+|/\\^<>#@\-])\1+/g," ").replace(/\s+/g," ").trim().slice(0,180)||crudo.slice(0,180);
  }

  const crear=id=>{const d=document.createElement("div");d.className="objetivo-aviso";d.id=id;d.hidden=true;
    d.innerHTML='<div class="obj-cabeza"><span class="obj-icono" aria-hidden="true">○</span><div class="obj-texto"><small class="obj-etiqueta">Objetivo</small>'+
      '<strong class="obj-meta"></strong></div><span class="obj-estado"></span></div>'+
      '<div class="obj-barra"><span></span></div><p class="obj-ultimo"></p>'+
      '<div class="obj-acciones"><button type="button" class="ghost obj-ver-chat" hidden>Abrir sesión</button><button type="button" class="ghost obj-panel">Panel</button><a class="ghost obj-abrir" hidden>Ver PDF</a><button type="button" class="ghost obj-detener">Detener</button><button type="button" class="primary obj-reanudar">Reanudar</button><button type="button" class="ghost obj-quitar">Quitar</button></div>';
    return d;};
  const home=crear("objetivo-home"),chat=crear("objetivo-chat"),ext=crear("objetivo-externos");
  const homeForm=document.getElementById("home-form");if(homeForm)homeForm.before(home);
  const conv=document.getElementById("conversation");if(conv)conv.after(chat);
  const extLista=document.getElementById("ext-lista");if(extLista)extLista.before(ext);
  const tarjetas=[home,chat,ext];

  // Botones toggle Objetivo en los compositores de Chat y Trabajo (un disparo)
  function crearToggleCompositor(dentro){
    if(!dentro||dentro.querySelector(".obj-toggle-btn"))return;
    const b=document.createElement("button");
    b.type="button";b.className="obj-toggle-btn";b.textContent="○ Objetivo";
    b.addEventListener("click",e=>{
      e.stopPropagation();
      state.objetivoMode=!state.objetivoMode;
      try{localStorage.setItem("matick-objetivo-modo",state.objetivoMode?"1":"0");}catch{}
      pintarToggles();
      updateComposerModes();
      showMessage(state.objetivoMode
        ?"Modo Objetivo activo para el siguiente envío."
        :"Modo Objetivo apagado.");
    });
    dentro.append(b);
  }
  crearToggleCompositor(document.querySelector("#chat-form .composer-controls"));
  crearToggleCompositor(document.querySelector("#home-form .compose-shortcuts"));

  let ultimo=null;
  let ultimoCicloSincronizado={id:"",ciclo:0};
  let sincronizandoConv=false;
  let restauracionObjetivoIntentada=false;
  let restaurandoObjetivo=false;

  function pintarToggles(){
    const hayActivo=Boolean(ultimo&&ultimo.activo);
    const cfg=ultimo?.config||{};
    const autoEnAlguno=Boolean(cfg.forzar_chat||cfg.forzar_trabajo||cfg.forzar_mascota||cfg.forzar_api);
    for(const b of document.querySelectorAll(".obj-toggle-btn")){
      b.classList.toggle("activo",!!state.objetivoMode);
      b.setAttribute("aria-pressed",String(!!state.objetivoMode));
      b.textContent=state.objetivoMode?"● Objetivo":"○ Objetivo";
      b.title=state.objetivoMode
        ?"Objetivo activo para el siguiente mensaje (se apaga al enviar)"
        :"Activar Modo Objetivo para el siguiente mensaje";
    }
    document.querySelectorAll("#chat-form, #home-form").forEach(f=>f.classList.toggle("obj-on",!!state.objetivoMode));
    for(const btn of [document.getElementById("abrir-objetivos"),document.getElementById("chat-open-objetivos"),document.getElementById("ext-open-objetivos")]){
      if(!btn)continue;
      btn.classList.toggle("activo",hayActivo||state.objetivoMode||autoEnAlguno);
      const sp=btn.querySelector("span");
      if(sp){
        sp.textContent=hayActivo
          ?("Objetivos (c"+(ultimo.ciclo||0)+")")
          :"Objetivos";
      }
    }
  }
  window.matickPintarObjetivoToggles=pintarToggles;

  function pintar(o){
    const convActual=window.matickConvSeleccionada?.();
    const mismaSesion=Boolean(o?.conversacion_id&&convActual?.id===o.conversacion_id);
    for(const d of tarjetas){
      if(!o||o.estado==="ninguno"||!o.objetivo||(!mismaSesion&&!(d===home&&o.activo))){d.hidden=true;continue;}
      d.hidden=false;d.dataset.estado=o.estado;
      const icoEl=d.querySelector(".obj-icono");if(icoEl)icoEl.textContent=iconos[o.estado]||"○";
      const canalTxt=canalNombres[o.canal]||o.canal||"Trabajo";
      const motorTxt=motorNombres[o.motor_activo||o.motor]||o.motor_activo||"Auto";
      d.querySelector(".obj-etiqueta").textContent="◉ Objetivo · "+(nombres[o.estado]||o.estado);
      const titObj=o.titulo||limpiarTituloObjetivo(o.objetivo);
      d.querySelector(".obj-meta").textContent=titObj;d.querySelector(".obj-meta").title=o.objetivo;
      const progreso=o.progreso||{},porPaginas=Number(progreso.total)>0;
      d.querySelector(".obj-estado").textContent=(o.duracion||"0 s")+(porPaginas?" · "+(progreso.actual||0)+"/"+progreso.total:"");
      const pct=o.estado==="cumplido"?100:porPaginas?Math.min(99,Math.round(100*(progreso.actual||0)/progreso.total)):Math.min(95,Math.max(8,(o.ciclo||0)*7%92));
      d.querySelector(".obj-barra span").style.width=pct+"%";
      const txt=o.nota||(porPaginas?((progreso.etapa||"")+" · "+(progreso.titulo||"")):(o.ultimo||"Preparando el primer ciclo."));
      d.querySelector(".obj-ultimo").textContent=txt+(o.compactaciones?" · RAG "+o.compactaciones+"×":"");
      d.title=txt;
      const verChat=d.querySelector(".obj-ver-chat");
      verChat.hidden=!o.conversacion_id;
      const abrir=d.querySelector(".obj-abrir");abrir.hidden=!(o.archivo&&o.estado==="cumplido");abrir.href=abrir.hidden?"#":"/app/pdf/ver/"+encodeURIComponent(o.archivo||"");
      const enCurso=o.estado==="trabajando"||o.estado==="esperando-modelo";
      d.querySelector(".obj-detener").hidden=!enCurso;
      d.querySelector(".obj-detener").textContent="■";
      d.querySelector(".obj-detener").title="Detener objetivo";
      d.querySelector(".obj-detener").setAttribute("aria-label","Detener objetivo");
      d.querySelector(".obj-reanudar").hidden=!(o.estado==="pausado"||o.estado==="detenido");
      d.querySelector(".obj-reanudar").textContent="↻";
      d.querySelector(".obj-reanudar").title="Reanudar objetivo";
      d.querySelector(".obj-reanudar").setAttribute("aria-label","Reanudar objetivo");
      d.querySelector(".obj-panel").textContent="⤢";
      d.querySelector(".obj-panel").title="Abrir detalles del objetivo";
      d.querySelector(".obj-panel").setAttribute("aria-label","Abrir detalles del objetivo");
      d.querySelector(".obj-quitar").hidden=(o.estado==="trabajando"||o.estado==="esperando-modelo");
    }
    const inyWrap=document.getElementById("objetivos-inyectar-wrap");
    if(inyWrap)inyWrap.hidden=!(o&&o.objetivo&&["trabajando","esperando-modelo","pausado"].includes(o.estado));
    const cfg=o?.config;
    if(cfg){
      const setChk=(id,val)=>{const el=document.getElementById(id);if(el&&document.activeElement!==el)el.checked=!!val;};
      setChk("obj-cfg-chat",cfg.forzar_chat);
      setChk("obj-cfg-trabajo",cfg.forzar_trabajo);
      setChk("obj-cfg-mascota",cfg.forzar_mascota);
      setChk("obj-cfg-api",cfg.forzar_api);
    }
    pintarToggles();
    window.dispatchEvent(new CustomEvent("matick:objetivo-progreso",{detail:o||null}));
  }

  async function sincronizarChatSiCorresponde(o){
    if(!o||!o.conversacion_id||!o.id||chatEnCurso||sincronizandoConv||restaurandoObjetivo)return;
    const convAct=window.matickConvSeleccionada?.();
    if(!convAct||convAct.id!==o.conversacion_id)return;
    const cicloActual=Number(o.ciclo||0);
    if(ultimoCicloSincronizado.id===o.id&&cicloActual<=ultimoCicloSincronizado.ciclo)return;
    sincronizandoConv=true;
    try{
      const completa=await api("/v1/conversaciones?id="+encodeURIComponent(o.conversacion_id));
      const msgs=Array.isArray(completa?.mensajes)?completa.mensajes:[];
      if(msgs.length>state.chat.length){
        const nuevos=msgs.slice(state.chat.length);
        for(const m of nuevos){
          state.chat.push({role:m.role,content:m.content,...(m.meta?{meta:m.meta}:{}),...(m.proceso?{proceso:m.proceso}:{})});
          chatBubble(m.role,m.content,[],null,m.proceso||null,false,m.meta||null);
        }
        window.matickBajarSiSigue?.(document.getElementById("conversation"));
      }
      ultimoCicloSincronizado={id:o.id,ciclo:cicloActual};
    }catch{}
    finally{sincronizandoConv=false;}
  }

  async function leer(){
    if(typeof state==="undefined"||!state.token){pintar(null);return;}
    try{ultimo=await api("/v1/objetivo");}catch{return;}
    if(!restauracionObjetivoIntentada&&["workspace","chat"].includes(state.view)){
      restauracionObjetivoIntentada=true;
      if(ultimo?.conversacion_id&&!state.chat.length&&!chatEnCurso){
        restaurandoObjetivo=true;
        try{await window.matickConversaciones?.abrirPorId?.(ultimo.conversacion_id);}
        catch{}
        finally{restaurandoObjetivo=false;}
      }
    }
    pintar(ultimo);
    renderCola(ultimo);
    sincronizarChatSiCorresponde(ultimo);
  }
  async function accion(a,extra={}){
    try{ultimo=await api("/v1/objetivo",{accion:a,...extra});pintar(ultimo);renderCola(ultimo);}catch(e){showMessage("Objetivo: "+(e?.message||e));}
  }

  const objetivosDialog=document.getElementById("objetivos-dialog");
  const tipoSelect=document.getElementById("objetivo-tipo");
  const talWrap=document.getElementById("objetivo-tal-wrap");
  const perfilRange=document.getElementById("objetivo-perfil");
  const perfilOutput=document.getElementById("objetivo-perfil-valor");
  const continuoInput=document.getElementById("objetivo-continuo");
  const perfilesObjetivo=["corto","equilibrado","completo"];
  const nombresPerfilObjetivo=["Corto","Equilibrado","Completo"];
  function actualizarPerfilObjetivo(){
    const idx=Math.max(0,Math.min(2,Number(perfilRange?.value||2)));
    if(perfilOutput)perfilOutput.value=nombresPerfilObjetivo[idx];
    if(continuoInput){
      if(idx===2)continuoInput.checked=true;
      continuoInput.disabled=idx===2;
    }
    try{localStorage.setItem("matick-objetivo-perfil",perfilesObjetivo[idx]);}catch{}
  }
  function actualizarCamposTipo(){
    if(talWrap&&tipoSelect)talWrap.hidden=tipoSelect.value!=="entrenamiento_tal";
  }
  try{
    const guardado=localStorage.getItem("matick-objetivo-perfil");
    const idx=perfilesObjetivo.indexOf(guardado);
    if(perfilRange)perfilRange.value=String(idx>=0?idx:2);
  }catch{}
  perfilRange?.addEventListener("input",actualizarPerfilObjetivo);
  actualizarPerfilObjetivo();
  tipoSelect?.addEventListener("change",actualizarCamposTipo);
  actualizarCamposTipo();

  function fijarInertModalObjetivos(activo){
    for(const sel of [".shell",".v-barra",".v-tabs",".v-hoja",".v-cajon","#clare-widget"]){
      document.querySelectorAll(sel).forEach(el=>{
        if(activo)el.setAttribute("inert","");
        else el.removeAttribute("inert");
      });
    }
  }
  function abrirDialogoObjetivos(){
    actualizarCamposTipo();
    leer();
    if(objetivosDialog&&!objetivosDialog.open){
      fijarInertModalObjetivos(true);
      objetivosDialog.showModal();
    }
  }
  function cerrarDialogoObjetivos(){
    fijarInertModalObjetivos(false);
    if(objetivosDialog?.open)objetivosDialog.close();
  }
  document.getElementById("abrir-objetivos")?.addEventListener("click",abrirDialogoObjetivos);
  document.getElementById("chat-open-objetivos")?.addEventListener("click",abrirDialogoObjetivos);
  document.getElementById("cerrar-objetivos")?.addEventListener("click",cerrarDialogoObjetivos);
  objetivosDialog?.addEventListener("close",()=>fijarInertModalObjetivos(false));
  objetivosDialog?.addEventListener("click",e=>{if(e.target===objetivosDialog)cerrarDialogoObjetivos();});

  document.getElementById("objetivos-form")?.addEventListener("submit",async event=>{
    event.preventDefault();
    const tipo=tipoSelect?.value||"trabajo";
    const titulo=document.getElementById("objetivo-titulo")?.value?.trim();
    if(!titulo)return;
    const motor=document.getElementById("objetivo-motor")?.value||"auto";
    const perfilIdx=Math.max(0,Math.min(2,Number(perfilRange?.value||2)));
    const perfilObjetivo=perfilesObjetivo[perfilIdx];
    const cantidad=Number(document.getElementById("objetivo-tal-cantidad")?.value||103);
    const continuo=perfilObjetivo==="completo"||continuoInput?.checked!==false;
    const notificarMascota=document.getElementById("objetivo-mascota")?.checked!==false;
    const canal=state.view==="externos"?"mascota":(state.view==="chat"&&!state.workMode?"chat":"trabajo");
    const cv=["chat","workspace"].includes(state.view)?window.matickConvSeleccionada?.():null;
    try{
      ultimo=await api("/v1/objetivo",{
        accion:"crear",
        objetivo:titulo,
        tipo,
        motor,
        canal,
        continuo,
        notificar_mascota:notificarMascota,
        ...(cv?.id?{conversacion_id:cv.id}:{}),
        ...(cv?.proyecto_id!=null?{proyecto_id:cv.proyecto_id}:{}),
        metadata:{
          perfil_objetivo:perfilObjetivo,
          pipeline_egm:perfilObjetivo!=="corto"&&tipo==="trabajo",
          ...(tipo==="entrenamiento_tal"?{cantidad}:{}),
          ...(tipo==="investigacion_web"?{consulta:titulo,plataformas:["web","wikipedia","noticias"]}:{}),
        },
      });
      pintar(ultimo);
      renderCola(ultimo);
      const objetivoCreado=ultimo?.objetivo===titulo;
      if(objetivoCreado&&ultimo?.conversacion_id){
        if(!cv?.id){
          restaurandoObjetivo=true;
          try{await window.matickConversaciones?.abrirPorId?.(ultimo.conversacion_id);}
          catch{}
          finally{restaurandoObjetivo=false;}
        }
        await sincronizarChatSiCorresponde(ultimo);
      }
      document.getElementById("objetivo-titulo").value="";
      window.matickConversaciones?.recargar?.();
      showMessage(!objetivoCreado
        ?"Objetivo agregado a la cola persistente."
        :tipo==="entrenamiento_tal"
        ? "Objetivo TAL iniciado."
        : tipo==="investigacion_web"
          ? "Investigación web iniciada."
          : "Objetivo iniciado ("+(motorNombres[motor]||motor)+").");
    }catch(e){
      showMessage("No pude crear el objetivo: "+(e?.message||e));
    }
  });

  // Interruptores de Modo Objetivo automático por canal (guardados en servidor)
  for(const [id,clave] of [["obj-cfg-chat","forzar_chat"],["obj-cfg-trabajo","forzar_trabajo"],["obj-cfg-mascota","forzar_mascota"],["obj-cfg-api","forzar_api"]]){
    document.getElementById(id)?.addEventListener("change",async e=>{
      const activo=Boolean(e.currentTarget.checked);
      try{
        ultimo=await api("/v1/objetivo",{accion:"config",[clave]:activo});
        pintar(ultimo);
        showMessage(activo?"Modo Objetivo automático activado en este canal.":"Modo Objetivo automático desactivado en este canal.");
      }catch(err){
        e.currentTarget.checked=!activo;
        showMessage("No se pudo guardar el ajuste: "+(err?.message||err));
      }
    });
  }

  // Inyectar indicación en caliente al objetivo en curso
  document.getElementById("objetivo-nota-enviar")?.addEventListener("click",async()=>{
    const inp=document.getElementById("objetivo-nota-input");
    const txt=inp?.value?.trim();if(!txt)return;
    await accion("inyectar",{texto:txt});
    inp.value="";
    showMessage("Indicación enviada al objetivo.");
  });
  document.getElementById("objetivo-nota-input")?.addEventListener("keydown",e=>{
    if(e.key==="Enter"){e.preventDefault();document.getElementById("objetivo-nota-enviar")?.click();}
  });

  document.getElementById("objetivos-detener-todo")?.addEventListener("click",()=>accion("cola_detener"));

  function renderCola(o){
    const cont=document.getElementById("objetivos-cola-lista");
    if(!cont)return;
    const cola=Array.isArray(o?.cola)?o.cola:[];
    if(!cola.length){cont.textContent="Sin objetivos guardados.";return;}
    cont.replaceChildren();
    for(const item of cola){
      const fila=document.createElement("div");
      fila.className="objetivo-cola-item";
      const estado=document.createElement("strong");
      estado.textContent=item.estado==="trabajando"?"●":item.estado==="esperando-modelo"?"◐":item.estado==="pendiente"?"○":"■";
      const texto=document.createElement("div");
      const titulo=document.createElement("div");titulo.textContent=limpiarTituloObjetivo(item.titulo);titulo.title=item.titulo;
      const meta=item.metadata||{};
      const detalle=document.createElement("small");
      const tipoLbl=item.tipo==="entrenamiento_tal"?"Entrenar TAL":item.tipo==="investigacion_web"?"Investigación web":"Trabajo";
      const canalLbl=meta.canal?(" · "+(canalNombres[meta.canal]||meta.canal)):"";
      const motorLbl=meta.motor&&meta.motor!=="auto"?(" · "+(motorNombres[meta.motor]||meta.motor)):"";
      detalle.textContent=tipoLbl+canalLbl+motorLbl+(meta.conversacion_id?" · sesión guardada":"")+" · "+item.estado+(item.continuo?" · forzado":"");
      texto.append(titulo,detalle);
      const btns=document.createElement("div");btns.className="objetivo-cola-acciones";
      if(item.estado!=="trabajando"){
        const iniciar=document.createElement("button");
        iniciar.type="button";iniciar.className="ghost";iniciar.textContent="Iniciar";
        iniciar.addEventListener("click",()=>accion("cola_iniciar",{id:item.id}));
        btns.append(iniciar);
      }
      if(meta.conversacion_id){
        const ver=document.createElement("button");
        ver.type="button";ver.className="ghost";ver.textContent="Abrir sesión";
        ver.addEventListener("click",()=>{cerrarDialogoObjetivos();window.matickConversaciones?.abrirPorId?.(meta.conversacion_id);});
        btns.append(ver);
      }
      const quitar=document.createElement("button");
      quitar.type="button";quitar.className="ghost";quitar.textContent="Quitar";
      quitar.addEventListener("click",()=>accion("cola_borrar",{id:item.id}));
      btns.append(quitar);
      fila.append(estado,texto,btns);cont.append(fila);
    }
  }

  pintarToggles();
  leer();
  setInterval(leer,3000);
  for(const d of tarjetas){
    d.querySelector(".obj-ver-chat").addEventListener("click",()=>{if(ultimo?.conversacion_id)window.matickConversaciones?.abrirPorId?.(ultimo.conversacion_id);});
    d.querySelector(".obj-panel").addEventListener("click",abrirDialogoObjetivos);
    d.querySelector(".obj-detener").addEventListener("click",()=>accion("detener"));
    d.querySelector(".obj-reanudar").addEventListener("click",()=>accion("reanudar"));
    d.querySelector(".obj-quitar").addEventListener("click",()=>accion("borrar"));
    d.querySelector(".obj-abrir").addEventListener("click",e=>{if(e.currentTarget.hidden)e.preventDefault();});
  }
  window.matickLeerObjetivo=leer;
  window.matickAbrirObjetivos=abrirDialogoObjetivos;
})();


/* ===== Pegar o soltar imágenes también en el chat normal ===== */
(()=>{
  const p=$("prompt"),f=$("chat-form");if(!p||!f)return;
  p.addEventListener("paste",event=>{
    const files=[...(event.clipboardData?.items||[])].filter(item=>item.kind==="file").map(item=>item.getAsFile()).filter(Boolean);
    if(files.length){event.preventDefault();addWorkImages(files);}
  });
  f.addEventListener("dragover",event=>{if([...event.dataTransfer?.items||[]].some(item=>item.kind==="file")){event.preventDefault();f.classList.add("is-dragging");}});
  f.addEventListener("dragleave",event=>{if(!f.contains(event.relatedTarget))f.classList.remove("is-dragging");});
  f.addEventListener("drop",event=>{f.classList.remove("is-dragging");const files=[...event.dataTransfer?.files||[]];if(files.length){event.preventDefault();addWorkImages(files);}});
  renderWorkAttachments();
})();

/* ===== Tarjeta de permiso dentro del chat (real: POST /v1/permiso y vuelve a intentarlo) ===== */
function mostrarPermiso(response){
  state.ultimoPermiso=response.permiso_herramienta||"*";
  state.ultimoPermisoId=response.permiso_id||"";
  const conv=$("conversation");if(!conv)return;
  const card=document.createElement("div");card.className="permiso-card";
  const nombre=String(response.permiso||response.permiso_herramienta||"una acción");
  card.innerHTML='<div class="permiso-icono" aria-hidden="true">🛡️</div><div class="permiso-cuerpo"><strong>Matick necesita tu permiso</strong>'+
    '<p></p><small></small><div class="permiso-botones"><button type="button" class="primary permiso-si">✓ Permitir esta vez</button>'+
    '<button type="button" class="ghost permiso-no">✕ No permitir</button></div></div>';
  card.querySelector("p").textContent="Quiere "+nombre.toLowerCase()+" ("+String(response.permiso_herramienta||"").replace(/_/g," ")+").";
  card.querySelector("small").textContent="Motivo: "+String(response.permiso_motivo||"")+". Autoriza una sola llamada con estos mismos datos y vence en 2 minutos.";
  const cerrar=t=>{card.classList.add("resuelto");card.querySelector(".permiso-botones").innerHTML='<span class="permiso-hecho"></span>';card.querySelector(".permiso-hecho").textContent=t;};
  card.querySelector(".permiso-si").addEventListener("click",async()=>{
    try{await api("/v1/permiso",{solicitud_id:state.ultimoPermisoId||"",permitir:true});}catch(e){showMessage("No pude dar el permiso: "+e.message);return;}
    cerrar("Permitido ✓ — lo intento de nuevo");
    $("prompt").value="Sí, te doy permiso solo para esto. Hazlo ahora.";$("chat-form").requestSubmit();
  });
  card.querySelector(".permiso-no").addEventListener("click",async()=>{
    try{await api("/v1/permiso",{solicitud_id:state.ultimoPermisoId||"",permitir:false});}catch{}
    cerrar("No permitido — no se hizo");
  });
  conv.append(card);card.scrollIntoView({block:"nearest",behavior:"smooth"});
}

/* ===== Selector de Aprobación bonito, en Trabajo y en el chat (el <select> real sigue siendo la fuente) ===== */
(()=>{
  const sel=$("approval-mode");if(!sel)return;
  const info={ask:["✋","Pedir aprobación","Ver y leer corren solas; cualquier acción espera tu permiso."],
    smart:["🧠","Aprobar por mí","Hace lo seguro solo; te pregunta si es delicado (cerrar, borrar, apagar)."],
    automatic:["⚡","Ejecutar automáticamente","Hace todo sin preguntar, con los bloqueos de seguridad activos."],
    full:["🔓","Acceso completo","Sin preguntas, también en las herramientas MCP."]};
  /* Para el clic secundario de la barra (app.js): mismas opciones y mismo cambio que este menú. */
  window.matickAprobacion={opciones:info,actual:()=>sel.value,elegir(v){if(sel.value!==v){sel.value=v;sel.dispatchEvent(new Event("change",{bubbles:true}));}setTimeout(pintar,400);}};
  const menu=document.createElement("div");menu.className="aprob-menu";menu.setAttribute("role","menu");menu.hidden=true;document.body.append(menu);
  for(const [v,[ico,tit,desc]] of Object.entries(info)){
    const b=document.createElement("button");b.type="button";b.className="aprob-op";b.dataset.valor=v;b.setAttribute("role","menuitemradio");
    b.innerHTML='<span class="aprob-op-ico"></span><span class="aprob-op-txt"><strong></strong><small></small></span><span class="aprob-check">✓</span>';
    b.querySelector(".aprob-op-ico").textContent=ico;b.querySelector("strong").textContent=tit;b.querySelector("small").textContent=desc;
    b.addEventListener("click",()=>{menu.hidden=true;if(sel.value!==v){sel.value=v;sel.dispatchEvent(new Event("change",{bubbles:true}));}setTimeout(pintar,400);});
    menu.append(b);
  }
  const botones=[];
  function crear(lugar,antes){
    if(!lugar)return;
    const b=document.createElement("button");b.type="button";b.className="aprob-boton";b.setAttribute("aria-haspopup","menu");
    b.innerHTML='<span class="aprob-ico"></span><span class="aprob-txt"></span><span class="aprob-flecha">▾</span>';
    b.addEventListener("click",e=>{e.stopPropagation();abrir(b);});
    antes?lugar.insertBefore(b,antes):lugar.append(b);botones.push(b);
  }
  function abrir(b){
    if(!menu.hidden&&menu.dataset.de===String(botones.indexOf(b))){menu.hidden=true;return;}
    menu.dataset.de=String(botones.indexOf(b));menu.hidden=false;pintar();
    const r=b.getBoundingClientRect(),mw=Math.min(330,innerWidth-16),mh=menu.offsetHeight;
    menu.style.width=mw+"px";
    menu.style.left=Math.max(8,Math.min(innerWidth-mw-8,r.left))+"px";
    menu.style.top=(r.top-mh-8>8?r.top-mh-8:r.bottom+8)+"px";
  }
  function pintar(){
    const v=sel.value||"automatic",[ico]=info[v]||info.automatic,tit=({ask:"Preguntar",smart:"Por mí",automatic:"Automático",full:"Total"})[v]||"Automático";
    for(const b of botones){b.querySelector(".aprob-ico").textContent=ico;b.querySelector(".aprob-txt").textContent=tit;b.dataset.valor=v;b.title="Aprobación: "+info[v][1]+" — "+info[v][2];}
    for(const o of menu.querySelectorAll(".aprob-op"))o.setAttribute("aria-checked",String(o.dataset.valor===v));
  }
  const etiqueta=sel.closest("label");
  if(etiqueta){etiqueta.classList.add("aprob-oculta");crear(etiqueta.parentElement,etiqueta);}
  const chipHome=$("home-model-chip");if(chipHome)crear(chipHome.parentElement,chipHome);
  document.addEventListener("click",e=>{if(!menu.contains(e.target))menu.hidden=true;});
  addEventListener("keydown",e=>{if(e.key==="Escape")menu.hidden=true;});
  addEventListener("resize",()=>{menu.hidden=true;});
  sel.addEventListener("change",()=>setTimeout(pintar,350));
  pintar();setInterval(pintar,1500);
})();

/* ===== Globo del modelo: flotante en la página, nunca recortado por el cuadro de texto ===== */
(()=>{
  const tip=document.createElement("div");tip.className="modelo-globo";tip.hidden=true;document.body.append(tip);
  let actual=null;
  function mostrar(chip){
    actual=chip;tip.textContent=chip.dataset.completo||chip.title||"";if(!tip.textContent)return;
    tip.hidden=false;const r=chip.getBoundingClientRect();const w=tip.offsetWidth,h=tip.offsetHeight;
    tip.style.left=Math.max(8,Math.min(innerWidth-w-8,r.left+r.width/2-w/2))+"px";
    tip.style.top=(r.top-h-8>8?r.top-h-8:r.bottom+8)+"px";
  }
  document.addEventListener("mouseover",e=>{const c=e.target.closest?.(".model-indicator");if(c&&c!==actual)mostrar(c);});
  document.addEventListener("mouseout",e=>{const c=e.target.closest?.(".model-indicator");if(c&&!c.contains(e.relatedTarget)){tip.hidden=true;actual=null;}});
  document.addEventListener("click",e=>{const c=e.target.closest?.(".model-indicator");if(c){tip.hidden&&mostrar(c);}else{tip.hidden=true;actual=null;}});
  // el título nativo se quita para que no salgan dos globos
  setInterval(()=>{for(const c of document.querySelectorAll(".model-indicator[title]")){c.dataset.completo=c.dataset.completo||c.title;c.removeAttribute("title");}},700);
})();


// Impulso Matick: combinación de ajustes compatibles de llama.cpp, no un formato de compresión nuevo.
function parametrosImpulso(modelo, actual){
  const p={...(actual||{}),flash_attention:true};
  const ruta=String(modelo.relative_path||modelo.name||"");
  if(/Qwen3\.6-35B-A3B|LFM2-24B-A2B/i.test(ruta)){
    Object.assign(p,{
      background_safe:false,process_priority:"auto",gpu_layers:"all",fit_gpu_memory:false,
      cpu_moe:true,speculative_type:"none",threads:6,cpu_mask:"0x3c3",threads_batch:10,
      cpu_mask_batch:"0x3ff",repack:true,mmproj_offload:false,llama_args_override:"[]"
    });
    delete p.speculative_model;
    return p;
  }
  if(/Muse-Glimmer-30B/i.test(ruta)){
    const dflash=(state.models||[]).find(m=>/dflash.*muse-glimmer/i.test(String(m.relative_path||m.name||"")));
    Object.assign(p,{
      background_safe:false,process_priority:"auto",gpu_layers:"all",fit_gpu_memory:false,
      n_cpu_ffn:48,context_length:8192,threads:10,threads_batch:10,cpu_mask:"0x3ff",
      cpu_mask_batch:"0x3ff",repack:true,mmproj_offload:false,mmap:true,load_mode:"mmap",
      llama_args_override:"[]"
    });
    if(dflash){
      Object.assign(p,{
        speculative_type:"draft-dflash",speculative_model:dflash.key,speculative_tokens:16,
        draft_gpu_layers:"all",draft_cache_type_k:"q8_0",draft_cache_type_v:"q8_0"
      });
    }
    return p;
  }
  if(!p.background_safe){p.gpu_layers="auto";p.fit_gpu_memory=true;}
  return p;
}
/* Rendimiento medido de la respuesta, sin prometer un multiplicador fijo. */
(()=>{
  const pop=document.createElement("div");pop.className="velocidad-pop";pop.hidden=true;
  pop.innerHTML='<strong>⚡ Impulso Matick</strong><p class="velocidad-modelo">Sin medición todavía</p><div class="velocidad-valor">— <small>tokens/s</small></div><p class="velocidad-modo"></p><p class="velocidad-nota">Activa GPU y Flash Attention; en Qwen3.6-35B/LFM2-24B usa CUDA+DDR5 (P-Cores) y en Muse Glimmer 30B activa DFlash n=16 en GPU.</p><button type="button" class="impulso-activar">Activar Impulso</button><p class="impulso-estado" role="status"></p>';
  document.body.append(pop);const botones=[];let ultimo=null;
  function pintar(){
    const cargado=(state.models||[]).find(m=>m.loaded_instances?.length);
    const cfg=cargado?.loaded_instances?.[0]?.config||{};
    pop.querySelector(".velocidad-modelo").textContent=cargado?(cargado.name||cargado.key):"Sin modelo cargado";
    pop.querySelector(".velocidad-modo").textContent=cfg.cpu_moe?"CUDA + DDR5 P-Cores (MoE)":cfg.speculative_type==="draft-dflash"?"DFlash GPU ("+(cfg.speculative_tokens||16)+" tokens)"+(cfg.background_safe?" · Modo Fluido":""):cfg.speculative_type==="draft-mtp"?"MTP activo · GPU automática":"Ejecución directa Matick.cpp";
    const v=ultimo&&ultimo.modelo===cargado?.key?ultimo.stats?.tokens_per_second:null;
    pop.querySelector(".velocidad-valor").replaceChildren();
    const txt=document.createTextNode(Number.isFinite(v)?Number(v).toFixed(1):"— ");
    const small=document.createElement("small");small.textContent=" tokens/s en la última respuesta";
    pop.querySelector(".velocidad-valor").append(txt,small);
    for(const b of botones)b.title=Number.isFinite(v)?"Última respuesta: "+Number(v).toFixed(1)+" tokens/s":"Ver velocidad de generación medida";
  }
  function crear(id){const chip=$(id);if(!chip)return;const b=document.createElement("button");b.type="button";b.className="velocidad-boton";b.textContent="⚡ Velocidad";b.setAttribute("aria-label","Ver velocidad real de generación");chip.parentElement.insertBefore(b,chip);botones.push(b);
    b.addEventListener("click",e=>{e.stopPropagation();if(!pop.hidden){pop.hidden=true;return;}pintar();pop.hidden=false;const r=b.getBoundingClientRect(),w=Math.min(300,innerWidth-16);pop.style.width=w+"px";pop.style.left=Math.max(8,Math.min(innerWidth-w-8,r.left+r.width/2-w/2))+"px";const h=pop.offsetHeight;pop.style.top=(r.top-h-10>8?r.top-h-10:r.bottom+10)+"px";});}
  const activar=pop.querySelector(".impulso-activar"),estado=pop.querySelector(".impulso-estado");
  activar.addEventListener("click",async()=>{
    const m=(state.models||[]).find(x=>x.loaded_instances?.length);
    if(!m||!state.token){estado.textContent="Carga un modelo y conecta Matick primero.";return;}
    activar.disabled=true;estado.textContent="Preparando el perfil y recargando el modelo…";
    try{
      const perfil=await api("/v1/models/settings?model="+encodeURIComponent(m.key));
      const actual=m.loaded_instances?.[0]?.config||perfil.load||{};
      const params=parametrosImpulso(m,actual);
      await secureAction("/v1/models/load",{model:m.key,params},"model.load","cargar el modelo con Impulso Matick");
      if(!await refreshModels())throw new Error("El modelo se cargó, pero no se pudo verificar el catálogo.");
      const ahora=state.models.find(x=>x.key===m.key)?.loaded_instances?.[0]?.config;
      if(!ahora)throw new Error("No se pudo comprobar que el modelo haya quedado cargado.");
      estado.textContent=ahora.cpu_moe?"Impulso activo · CUDA + DDR5 P-Cores (MoE).":ahora.speculative_type==="draft-dflash"?"Impulso activo · DFlash en GPU y FFN optimizado.":"Impulso aplicado · Flash Attention y perfil óptimo Matick.cpp.";
      pintar();
    }catch(e){estado.textContent="No se pudo aplicar: "+(e.message||String(e));}
    finally{activar.disabled=false;}
  });
  crear("home-model-chip");crear("model-chip");
  window.addEventListener("matick:velocidad-medida",e=>{ultimo=e.detail;pintar();});
  pop.addEventListener("click",e=>e.stopPropagation());document.addEventListener("click",()=>{pop.hidden=true;});
  addEventListener("keydown",e=>{if(e.key==="Escape")pop.hidden=true;});
})();

/* ===== Esfuerzo: Instantánea · Media · Alta (como el control de velocidad de ChatGPT) =====
   Instantánea = Matick Gemma E2B Mexicano v4 (predeterminado); Media = Gemma 4 E4B (o el que elijas);
   Alta = el Qwen 3.6 más reciente. El modelo se carga al enviar el primer mensaje, en Chat y en Trabajo. */
(()=>{
  const niveles=["instantanea","ligero","media","equilibrada","alta","profundo","maximo","experto","ultra","avanzado","toda"],nombres={instantanea:"Instantánea",ligero:"Ligero",media:"Media",equilibrada:"Equilibrada",alta:"Alto",profundo:"Profundo",maximo:"Máximo",experto:"Experto",ultra:"Ultra",avanzado:"Avanzado",toda:"Toda",auto:"Automático"};
  const iconos={instantanea:"⚡",ligero:"💨",media:"🚀",equilibrada:"⚖",alta:"🧠",profundo:"🔎",maximo:"🔥",experto:"💻",ultra:"✦",avanzado:"✨",toda:"🚀",auto:"🧭"};
  let est=null,ocupado=false;
  const pop=document.createElement("div");pop.className="esf-pop";pop.hidden=true;
  pop.innerHTML='<div class="esf-titulo">Esfuerzo <span class="esf-nivel"></span></div>'+
    '<div class="esf-pista" role="slider" tabindex="0" aria-label="Esfuerzo" aria-valuemin="0" aria-valuemax="'+(niveles.length-1)+'"><div class="esf-relleno"></div>'+
    niveles.map((_,i)=>'<span class="esf-punto" style="left:calc(18px + '+(i/(niveles.length-1))+' * (100% - 36px))"></span>').join('')+'<div class="esf-perilla"></div></div>'+
    '<div class="esf-etiquetas"><span>Instantánea</span><span>Toda</span></div>'+
    '<div class="esf-modelo"></div>'+
    '<div class="esf-costo">En local no hay cobro por mensaje; un modelo mayor puede usar más RAM/VRAM y tardar más. El tamaño del archivo es orientativo, no una estimación exacta de memoria o tiempo.</div>'+
    '<details class="esf-elegir"><summary>Elegir modelo de cada nivel</summary><div class="esf-selects"></div></details>'+
    '<button type="button" class="esf-auto"></button>';
  document.body.append(pop);
  const pista=pop.querySelector(".esf-pista"),perilla=pop.querySelector(".esf-perilla"),relleno=pop.querySelector(".esf-relleno");
  const botones=[];
  function crearBoton(lugar,antes){
    if(!lugar)return;const b=document.createElement("button");b.type="button";b.className="esf-boton";
    b.innerHTML='<span class="esf-ico"></span><span class="esf-txt"></span>';
    b.addEventListener("click",e=>{e.stopPropagation();abrir(b);});antes?lugar.insertBefore(b,antes):lugar.append(b);botones.push(b);
  }
  function idx(){return Math.max(0,niveles.indexOf(est?.nivel));}
  function pintar(){
    const nivel=est?.nivel||"instantanea";
    window.dispatchEvent(new Event("matick:esfuerzo"));
    const manual=est?.manual?(est.manual_nombre||est.manual):"";
    for(const b of botones){b.querySelector(".esf-ico").textContent=manual?"✋":(iconos[nivel]||"⚡");b.querySelector(".esf-txt").textContent=manual?"Tu modelo":(nombres[nivel]||nivel);
      b.dataset.nivel=nivel;b.title=manual?("Modelo elegido por ti: "+manual+". El esfuerzo no lo cambia; mueve el esfuerzo para volver a él."):("Esfuerzo "+(nombres[nivel]||nivel)+(est?.nombres?.[nivel]?" — "+est.nombres[nivel]:""));}
    const auto=nivel==="auto",i=idx();
    pop.querySelector(".esf-nivel").textContent=nombres[nivel]||nivel;
    pop.classList.toggle("es-auto",auto);
    const pct=i*100/(niveles.length-1);
    perilla.style.left=`calc(${pct/100} * (100% - 32px) + 3px)`;relleno.style.width=auto?"0":`calc(${pct/100} * (100% - 32px) + 28px)`;
    pista.setAttribute("aria-valuenow",String(i));pista.setAttribute("aria-valuetext",nombres[nivel]);
    const modeloNivel=est?.disponibles?.find(d=>d.key===est?.modelos?.[nivel]);
    const m=est?.nombres?.[nivel]+(modeloNivel?.gb?" · "+modeloNivel.gb+" GB":"");
    pop.querySelector(".esf-modelo").textContent=manual?("✋ Usando el modelo que elegiste: "+manual+(est.cargado===est.manual?" · cargado ✓":" · se carga al enviar")+". Toca un nivel para volver al Esfuerzo.")
      :auto?"El enrutador elige el modelo según la tarea."
      :(m?("Modelo: "+m+(nivel==="instantanea"&&!/embedding/i.test(m)?" + Embedding Gemma 2":"")+(est.cargado===est.modelos?.[nivel]?" · cargado ✓":" · se carga al enviar")):"Sin modelo para este nivel: elige uno abajo.");
    pop.querySelector(".esf-auto").textContent=auto?"Usar el control de esfuerzo":"Dejar que el enrutador elija";
    const cont=pop.querySelector(".esf-selects");
    if(est&&Array.isArray(est.disponibles)){
      // Se reconstruye la lista cada vez que cambian los modelos (antes se armaba una sola vez y no mostraba los descargados).
      const firma=est.disponibles.map(d=>d.key).join("|");
      if(!cont.dataset.listo){
        cont.dataset.listo="1";
        for(const n of niveles){
          const l=document.createElement("label");l.innerHTML="<span></span><select></select>";l.querySelector("span").textContent=nombres[n];
          const sel=l.querySelector("select");sel.dataset.nivel=n;
          l.addEventListener("contextmenu",e=>{e.preventDefault();e.stopPropagation();showMessage((est?.nombres?.[n]||"Modelo no asignado")+": comparación con Fable 5.2 sin medir. Se necesita una evaluación común.");});
          sel.addEventListener("change",async()=>{try{est=await api("/v1/esfuerzo",{accion:"modelo",nivel:n,modelo:sel.value});pintar();}catch(e){showMessage(e.message);}});
          cont.append(l);
        }
      }
      if(cont.dataset.firma!==firma){
        cont.dataset.firma=firma;
        for(const sel of cont.querySelectorAll("select")){
          const vacio=document.createElement("option");vacio.value="";vacio.textContent="Elige un modelo";sel.replaceChildren(vacio,...est.disponibles.map(d=>{const o=document.createElement("option");o.value=d.key;o.textContent=d.name+" · "+d.gb+" GB";return o;}));
        }
      }
    }
    for(const sel of cont.querySelectorAll("select"))sel.value=est?.modelos?.[sel.dataset.nivel]||"";
  }
  async function leer(){if(typeof state==="undefined"||!state.token)return;try{est=await api("/v1/esfuerzo");pintar();}catch{}}
  async function fijar(nivel){
    if(ocupado||(est?.nivel===nivel&&!est?.manual))return;ocupado=true;est={...(est||{}),nivel,manual:null};pintar();
    try{est=await api("/v1/esfuerzo",{accion:"fijar",nivel});pintar();}catch(e){showMessage(e.message);leer();}finally{ocupado=false;}
  }
  function abrir(b){
    if(!pop.hidden){pop.hidden=true;return;}
    pop.hidden=false;pintar();leer();
    const r=b.getBoundingClientRect(),w=Math.min(320,innerWidth-16),h=pop.offsetHeight;
    pop.style.width=w+"px";pop.style.left=Math.max(8,Math.min(innerWidth-w-8,r.left+r.width/2-w/2))+"px";
    pop.style.top=(r.top-h-10>8?r.top-h-10:r.bottom+10)+"px";
  }
  function nivelDesdeX(x){const r=pista.getBoundingClientRect();const f=(x-r.left)/r.width;return niveles[Math.max(0,Math.min(niveles.length-1,Math.round((x-r.left-18)/Math.max(1,r.width-36)*(niveles.length-1))))];}
  let arrastrando=false;
  pista.addEventListener("pointerdown",e=>{arrastrando=true;pista.setPointerCapture(e.pointerId);fijar(nivelDesdeX(e.clientX));});
  pista.addEventListener("pointermove",e=>{if(arrastrando)fijar(nivelDesdeX(e.clientX));});
  pista.addEventListener("pointerup",()=>{arrastrando=false;});
  pista.addEventListener("keydown",e=>{const i=idx();if(e.key==="ArrowRight"||e.key==="ArrowUp")fijar(niveles[Math.min(niveles.length-1,i+1)]);if(e.key==="ArrowLeft"||e.key==="ArrowDown")fijar(niveles[Math.max(0,i-1)]);});
  pop.querySelector(".esf-auto").addEventListener("click",()=>fijar(est?.nivel==="auto"?"instantanea":"auto"));
  pop.addEventListener("click",e=>e.stopPropagation());
  document.addEventListener("click",()=>{pop.hidden=true;});
  addEventListener("keydown",e=>{if(e.key==="Escape")pop.hidden=true;});
  // Un botón en cada cuadro (Trabajo y Chat), junto a Aprobación.
  const chipHome=$("home-model-chip");if(chipHome)crearBoton(chipHome.parentElement,chipHome.parentElement.querySelector(".aprob-boton")||chipHome);
  const chipChat=$("model-chip");if(chipChat)crearBoton(chipChat.parentElement,chipChat.nextSibling);
  window.matickEsfuerzo={
    activo:()=>!!est&&est.nivel!=="auto",
    async preparar(){
      const nombre=est?.nombres?.[est.nivel]||"el modelo";
      const aviso=setTimeout(()=>showMessage("Cargando "+nombre+" (esfuerzo "+(nombres[est?.nivel]||"")+")… la primera vez tarda un poco."),900);
      try{const r=await api("/v1/esfuerzo",{accion:"preparar"});if(r.cargado_ahora)showMessage("Listo: "+(r.nombre||nombre)+" cargado"+(r.ajustado?" (ajustado a tu VRAM/RAM)":"")+".");leer();return r;}
      finally{clearTimeout(aviso);}
    },
    opciones:()=>({est,niveles,nombres,iconos,fijar}),
    leer,
  };
  const t=setInterval(()=>{if(typeof state!=="undefined"&&state.token){clearInterval(t);leer();}},500);
  document.addEventListener("visibilitychange",()=>{if(!document.hidden)leer();});
  setInterval(()=>{if(!document.hidden&&pop.hidden&&!ocupado)leer();},60000);
})();

/* ===== Motor de inferencia (Trabajo y Chat): elegir llama.cpp al momento y ajustes de carga por modelo =====
   Por defecto usa el llama.cpp que trae Matick. Los motores que no corren en Windows aparecen con su motivo. */
(()=>{
  const DEFECTO_CARGA={context_length:16384,gpu_layers:"auto",cache_type_k:"q8_0",cache_type_v:"q8_0",flash_attention:true,fit_gpu_memory:true,eval_batch_size:2048,physical_batch_size:1024,parallel:1};
  const pop=document.createElement("div");pop.className="motor-pop";pop.hidden=true;
  document.body.append(pop);
  let motores=null,modelos=[],botones=[],clave=null;
  const el=(tag,cls,texto)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(texto!==undefined)n.textContent=texto;return n;};
  async function cargarMotores(){
    try{const r=await fetch("/app/motores.json",{cache:"no-store",headers:{Accept:"application/json"}});motores=r.ok?await r.json():null;}catch{motores=null;}
  }
  async function cargarModelos(){
    try{const e=await api("/v1/esfuerzo");modelos=e.disponibles||[];}catch{modelos=[];}
  }
  function pintarBotones(){
    const activo=motores?.llama_activo||"";
    const colOk=Boolean(motores?.colibri?.instalado);
    for(const b of botones){
      b.querySelector(".motor-txt").textContent="Matick.cpp";
      b.title="Motor híbrido Matick.cpp: "+(activo?("núcleo "+activo):"listo")+(colOk?" · Colibrì NVMe-MoE (30B–744B)":"")+". Pulsa para elegir.";
    }
  }
  function fila(titulo,detalle,derecha){
    const f=el("div","motor-pop-fila");const t=el("div","motor-pop-texto");
    t.append(el("strong","",titulo),el("small","",detalle));
    f.append(t);if(derecha)f.append(derecha);return f;
  }
  function badge(texto,clase){return el("span","motor-badge "+clase,texto);}
  async function cargarAjustes(key){
    try{
      const s=await api("/v1/models/settings?model="+encodeURIComponent(key));
      return {...DEFECTO_CARGA,...(s.load||{})};
    }catch{return {...DEFECTO_CARGA};}
  }
  async function render(){
    pop.replaceChildren();
    pop.append(el("div","motor-pop-titulo","Matick.cpp · Motor Híbrido NVMe"));
    pop.append(el("div","motor-pop-sub","Combina Colibrì v2.2.0 (30B–744B desde NVMe) y CUDA/NVMe-Turbo."));
    const modoWrap=el("div","motor-pop-form");
    const modoLbl=el("label","motor-pop-campo");
    const modoSel=el("select","");
    for(const [val,txt] of [["auto","⚡ Auto (Colibrì NVMe-MoE + CUDA-Turbo)"],["colibri","🐦 Colibrì v2.2.0 (NVMe 30B–744B)"],["cuda-turbo","🚀 CUDA/NVMe-Turbo (GGUF / Visión)"]]){
      const op=document.createElement("option");op.value=val;op.textContent=txt;modoSel.append(op);
    }
    modoSel.value=motores?.matick_cpp_modo||"auto";
    modoSel.addEventListener("change",async()=>{
      try{
        await api("/v1/matick-cpp/config",{matick_cpp_modo:modoSel.value});
        await cargarMotores();
        showMessage("Modo Matick.cpp actualizado a "+modoSel.value+".");
      }catch(e){showMessage("No se cambió el modo: "+e.message);}
    });
    modoLbl.append(el("span","","Modo global Matick.cpp"),modoSel);
    modoWrap.append(modoLbl);
    pop.append(modoWrap);
    const lista=el("div","motor-pop-lista");
    const col=motores?.colibri||{};
    if(col.instalado){
      lista.append(fila("Colibrì "+col.version+" · "+((col.total_motores||13))+" motores C",col.cuda?"CUDA + RAM + NVMe PCIe 5.0 (hasta 744B)":"CPU/Vulkan + NVMe",badge("Listo","ok")));
    }
    const activoId=motores?.llama_activo_id||motores?.llama_activo||"";
    const actTitulo=motores?.llama_activo_info?.titulo||("Matick.cpp "+(activoId||"—"));
    lista.append(fila(actTitulo,"Núcleo CUDA/NVMe-Turbo activo en Matick",badge("En uso","ok")));
    const catalogo=motores?.catalogo_llama||((motores?.instalados||[]).map(t=>({id:t,tag:t,titulo:"llama.cpp "+t,detalle:"Instalado en Motores de Inferencia"})));
    for(const item of catalogo){
      if(item.id===activoId)continue;
      const usar=el("button","primary","Usar este");usar.type="button";
      usar.addEventListener("click",()=>cambiarMotor(item.id));
      lista.append(fila(item.titulo,item.detalle||"Motor disponible",usar));
    }
    const wsl=motores?.wsl||{instalado:false,distros:[]};
    lista.append(fila("ExLlamaV3 + TabbyAPI","Sin paquete para Windows: se tendría que compilar con Visual Studio.",badge("No disponible","off")));
    const linux=wsl.instalado?(wsl.distros.length?"Falta instalar en WSL":"WSL sin distro"):"Requiere WSL (Linux)";
    lista.append(fila("vLLM · SGLang · TensorRT-LLM","Motores de Linux: se pueden usar cuando WSL esté listo.",badge(linux,"wait")));
    pop.append(lista);
    pop.append(el("div","motor-pop-subtitulo","Ajustes por modelo"));
    const sel=el("select","motor-pop-select");
    for(const m of modelos){const o=el("option","",m.name+" · "+m.gb+" GB");o.value=m.key;sel.append(o);}
    if(!modelos.length)sel.append(el("option","","Sin modelos disponibles"));
    if(clave&&modelos.some(m=>m.key===clave))sel.value=clave;
    sel.addEventListener("change",()=>{clave=sel.value;render();});
    pop.append(sel);
    if(!modelos.length)return;
    if(!clave||!modelos.some(m=>m.key===clave))clave=modelos[0].key;
    sel.value=clave;
    const ajuste=await cargarAjustes(clave);
    const form=el("div","motor-pop-form");
    const campos={};
    const campo=(nombre,etiqueta,control)=>{const l=el("label","motor-pop-campo");l.append(el("span","",etiqueta),control);form.append(l);campos[nombre]=control;};
    const contexto=el("select","");
    for(const v of [4096,8192,12288,16384,24576,32768]){const o=el("option","",String(v)+" tokens");o.value=String(v);contexto.append(o);}
    contexto.value=String(ajuste.context_length||16384);
    campo("context_length","Contexto",contexto);
    const capas=el("select","");
    for(const [v,t] of [["auto","Automática (ajusta a la VRAM)"],["all","Todas en la GPU"],["0","Ninguna (solo CPU)"]]){const o=el("option","",t);o.value=v;capas.append(o);}
    capas.value=String(ajuste.gpu_layers??"auto");
    if(!["auto","all","0"].includes(capas.value)){const o=el("option","","Personalizada: "+capas.value);o.value=String(capas.value);capas.append(o);capas.value=String(capas.value);}
    campo("gpu_layers","Capas en GPU",capas);
    const cache=el("select","");
    for(const v of ["q8_0","f16"]){const o=el("option","",v==="q8_0"?"q8_0 (ahorra VRAM)":"f16 (más preciso)");o.value=v;cache.append(o);}
    cache.value=ajuste.cache_type_k||"q8_0";
    campo("cache_type_k","Caché de llaves (K)",cache);
    const cacheV=el("select","");
    for(const v of ["q8_0","f16"]){const o=el("option","",v==="q8_0"?"q8_0 (ahorra VRAM)":"f16 (más preciso)");o.value=v;cacheV.append(o);}
    cacheV.value=ajuste.cache_type_v||"q8_0";
    campo("cache_type_v","Caché de valores (V)",cacheV);
    const flash=el("input","");flash.type="checkbox";flash.checked=ajuste.flash_attention!==false;
    campo("flash_attention","Flash attention",flash);
    const fit=el("input","");fit.type="checkbox";fit.checked=ajuste.fit_gpu_memory!==false;
    campo("fit_gpu_memory","Ajustar a la VRAM sola",fit);
    pop.append(form);
    const acciones=el("div","motor-pop-acciones");
    const guardar=el("button","ghost","Guardar ajustes");guardar.type="button";
    const cargar=el("button","primary","Cargar con estos ajustes");cargar.type="button";
    const leer=()=>{const base={...(ajuste||{}),context_length:parseInt(contexto.value,10),gpu_layers:capas.value==="auto"||capas.value==="all"?capas.value:parseInt(capas.value,10),cache_type_k:cache.value,cache_type_v:cacheV.value,flash_attention:flash.checked,fit_gpu_memory:fit.checked,parallel:1};if(base.gpu_layers===undefined||Number.isNaN(base.gpu_layers))base.gpu_layers="auto";return base;};
    guardar.addEventListener("click",async()=>{
      try{await api("/v1/models/settings",{model:clave,load:leer()});showMessage("Ajustes guardados para este modelo.");}
      catch(e){showMessage("No se guardaron los ajustes: "+e.message);}
    });
    cargar.addEventListener("click",async()=>{
      cargar.disabled=true;
      try{await api("/v1/models/load",{model:clave,params:leer()});showMessage("Modelo cargado con estos ajustes.");}
      catch(e){showMessage("No se cargó el modelo: "+e.message);}
      finally{cargar.disabled=false;}
    });
    acciones.append(guardar,cargar);
    pop.append(acciones);
  }
  async function cambiarMotor(tag){
    if(!state.token){showMessage("Conecta Matick Studio LM para cambiar el motor.");return;}
    try{
      const r=await secureAction("/app/motores/llama/cambiar",{id:tag,tag},"motores.llama.cambiar","usar "+tag+" ya, sin reiniciar Matick",{alwaysAsk:false});
      showMessage("Listo: el motor es "+(r.titulo||tag)+". Se usa al cargar el siguiente modelo.");
      await cargarMotores();pintarBotones();await render();
      refreshMotoresReales(false);
    }catch(e){showMessage("No se cambió el motor: "+e.message);}
  }
  function abrir(boton){
    if(!pop.hidden){pop.hidden=true;return;}
    Promise.all([cargarMotores(),cargarModelos()]).then(()=>{pintarBotones();return render();}).then(()=>{
      pop.hidden=false;
      const r=boton.getBoundingClientRect(),w=Math.min(380,innerWidth-16),h=pop.offsetHeight;
      pop.style.width=w+"px";
      pop.style.left=Math.max(8,Math.min(innerWidth-w-8,r.left))+"px";
      pop.style.top=(r.top-h-10>8?r.top-h-10:r.bottom+10)+"px";
    });
  }
  function crearBoton(chip){
    if(!chip||!chip.parentElement)return;
    const b=el("button","motor-boton");b.type="button";
    b.append(el("span","esf-ico","🧩"),el("span","esf-txt motor-txt","Motor"));
    b.addEventListener("click",e=>{e.stopPropagation();abrir(b);});
    chip.parentElement.insertBefore(b,chip);
    botones.push(b);
  }
  crearBoton($("home-model-chip"));
  crearBoton($("model-chip"));
  pop.addEventListener("click",e=>e.stopPropagation());
  document.addEventListener("click",()=>{pop.hidden=true;});
  addEventListener("keydown",e=>{if(e.key==="Escape")pop.hidden=true;});
  window.matickMotor={datos:()=>motores,refrescar:async()=>{await cargarMotores();pintarBotones();},cambiar:tag=>cambiarMotor(tag)};
  cargarMotores().then(pintarBotones);
})();

/* ===== Clic secundario en la barra de Trabajo: cada botón muestra sus opciones reales y permite elegir otra =====
   Un solo menú flotante. Cada control registra cómo armar sus opciones con datos reales (servidor o página).
   Herramientas, Habilidades, Ideas y Elefante ya tienen su desplegable: el clic secundario lo abre igual que el clic normal. */
(()=>{
  const registros=[];
  let menu=null,ancla=null,turno=0;
  const nodo=(tag,cls,txt)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(txt!=null)e.textContent=txt;return e;};
  const registrar=(selector,construir)=>{registros.push({selector,construir});};
  function cerrar(){turno++;if(menu){menu.remove();menu=null;}ancla=null;}
  function ejecutar(accion){
    cerrar();
    if(typeof accion!=="function")return;
    try{const r=accion();if(r&&typeof r.catch==="function")r.catch(err=>showMessage(err?.message||String(err)));}
    catch(err){showMessage(err?.message||String(err));}
  }
  function pintar(datos){
    const cab=nodo("div","cd-cab");cab.append(nodo("strong",null,datos.titulo||""));
    if(datos.sub)cab.append(nodo("small",null,datos.sub));
    const cuerpo=nodo("div","cd-cuerpo");
    for(const it of datos.items||[]){
      if(it==="sep"){cuerpo.append(nodo("div","cd-sep"));continue;}
      if(it.grupo){cuerpo.append(nodo("div","cd-grupo",it.grupo));continue;}
      if(it.info){cuerpo.append(nodo("div","cd-info",it.info));continue;}
      const b=nodo("button","cd-item");b.type="button";
      const elegible=it.marcado!==undefined;
      b.setAttribute("role",elegible?"menuitemradio":"menuitem");
      if(elegible)b.setAttribute("aria-checked",String(Boolean(it.marcado)));
      b.disabled=Boolean(it.deshabilitado)||typeof it.accion!=="function";
      const txt=nodo("span","cd-txt");txt.append(nodo("strong",null,it.texto||""));
      if(it.detalle)txt.append(nodo("small",null,it.detalle));
      if(it.icono)b.append(nodo("span","cd-ico",it.icono));
      b.append(txt,nodo("span","cd-mark","✓"));
      b.addEventListener("click",e=>{e.stopPropagation();ejecutar(it.accion);});
      cuerpo.append(b);
    }
    if(!cuerpo.children.length)cuerpo.append(nodo("div","cd-info","Sin opciones por ahora."));
    menu.replaceChildren(cab,cuerpo);
    if(datos.pie?.length){
      const pie=nodo("div","cd-pie");
      for(const p of datos.pie){const b=nodo("button","cd-pie-boton",p.texto);b.type="button";b.addEventListener("click",e=>{e.stopPropagation();ejecutar(p.accion);});pie.append(b);}
      menu.append(pie);
    }
  }
  function colocar(x,y){
    const w=menu.offsetWidth,h=menu.offsetHeight;
    menu.style.left=Math.max(8,Math.min(x,innerWidth-w-8))+"px";
    const idealTop=(y+h+8>innerHeight)?Math.max(8,Math.min(y-h,innerHeight-h-8)):Math.max(8,y);
    menu.style.top=Math.max(8,Math.min(idealTop,innerHeight-h-8))+"px";
  }
  async function abrir(objetivo,x,y,construir){
    cerrar();
    const id=turno;ancla=objetivo;
    menu=nodo("div","cd-menu");menu.setAttribute("role","menu");
    menu.addEventListener("click",e=>e.stopPropagation());
    document.body.append(menu);
    pintar({titulo:"Opciones",items:[{info:"Cargando…"}]});colocar(x,y);
    let datos=null;
    try{datos=await construir(objetivo);}
    catch(err){datos={titulo:"No se pudo abrir",items:[{info:err?.message||String(err)}]};}
    if(id!==turno||!menu)return;
    if(datos?.clic){cerrar();objetivo.click();return;}
    pintar(datos||{titulo:"Opciones",items:[{info:"Sin opciones por ahora."}]});
    colocar(x,y);
    menu.querySelector(".cd-item:not(:disabled)")?.focus({preventScroll:true});
  }
  registrar(".icon-rail [data-view], .side-tools-nav [data-view]", boton=>{
    const nombre=boton.getAttribute("aria-label") || boton.textContent.trim();
    const items=[{icono:"→",texto:"Abrir "+nombre,accion:()=>boton.click()}];
    if(boton.dataset.view==="motors"){
      items.push({icono:"↻",texto:"Buscar actualizaciones",accion:()=>{
        boton.click();
        $("refresh-motors").click();
      }});
    }
    items.push({icono:"⌕",texto:"Buscar otro comando",accion:()=>$("abrir-comandos").click()});
    return {titulo:nombre,items};
  });
  const copiarTextoSeguro=async txt=>{
    const s=String(txt||"");
    if(!s)return false;
    try{await navigator.clipboard.writeText(s);return true;}
    catch{try{return document.execCommand("copy");}catch{return false;}}
  };
  const pegarEnCampo=async campo=>{
    if(!campo)return;
    try{
      const txt=await navigator.clipboard.readText();
      if(typeof txt!=="string")return;
      if("selectionStart" in campo&&typeof campo.selectionStart==="number"){
        const ini=campo.selectionStart,fin=campo.selectionEnd??ini,val=campo.value||"";
        campo.value=val.slice(0,ini)+txt+val.slice(fin);
        campo.selectionStart=campo.selectionEnd=ini+txt.length;
        campo.dispatchEvent(new Event("input",{bubbles:true}));
      }else if(campo.isContentEditable){
        document.execCommand("insertText",false,txt);
      }
      campo.focus();
    }catch{showMessage("Usa Ctrl+V para pegar aquí.");}
  };
  const alternarTema=()=>{
    const sig=(localStorage.getItem("matick-appearance")||"light")==="dark"?"light":"dark";
    localStorage.setItem("matick-appearance",sig);
    setAppearance(sig);
    showMessage("Tema cambiado a "+(sig==="dark"?"Oscuro":"Claro")+".");
  };
  const abrirPestanaModelo=(key,panel)=>{
    view("models");
    const row=state.models.find(m=>m.key===key);
    if(row){if(row.chat_supported===false||row.borrador)renderModelInfo(row);else selectModel(row.key);}
    document.querySelector(`.model-tab[data-model-panel="${panel}"]`)?.click();
  };

  registrar("#model-list .model-row",objetivo=>{
    const model=state.models.find(m=>m.key===objetivo.dataset.modelKey);
    if(!model)return {titulo:"Modelo",items:[{icono:"↻",texto:"Actualizar catálogo",accion:()=>refreshModels()}]};
    const cargado=Array.isArray(model.loaded_instances)&&model.loaded_instances.length>0;
    const items=[];
    if(model.chat_supported!==false&&!model.borrador){
      if(!cargado){
        items.push({icono:"▶",texto:"Cargar en memoria",detalle:"Iniciar este modelo en Matick.cpp",accion:()=>cargarModeloDesdeMenu(model.key)});
      }else{
        items.push({icono:"⏏",texto:"Descargar de memoria",detalle:"Liberar RAM y VRAM",accion:()=>{selectModel(model.key);$("hub-descargar")?.click();}});
      }
    }
    items.push(
      {icono:"◈",texto:"Ver información y ficha",accion:()=>abrirPestanaModelo(model.key,"info")},
      {icono:"↓",texto:"Ajustes de carga (contexto / GPU)",accion:()=>abrirPestanaModelo(model.key,"load")},
      {icono:"∿",texto:"Ajustes de inferencia",accion:()=>abrirPestanaModelo(model.key,"inference")},
      "sep",
      {icono:"⧉",texto:"Copiar ID del modelo",detalle:model.key,accion:async()=>{if(await copiarTextoSeguro(model.key))showMessage("ID copiado: "+model.key);}},
      {icono:"🗑",texto:"Retirar modelo…",detalle:"Mover archivos GGUF a recuperación",accion:async()=>{
        if(model.loaded_instances?.length){showMessage("Descarga este modelo de memoria antes de retirarlo.");return;}
        const ok=await pedirAprobacion("¿Retirar «"+(model.name||model.key)+"»? Sus archivos GGUF se moverán a datos\\modelos-retirados para poder recuperarlos. Los proyectores compartidos se conservan. No se libera espacio hasta borrarlos de esa carpeta.");
        if(!ok)return;
        try{await secureAction("/v1/models/retirar",{model:model.key,confirmado:true,security_approval:true},"model.retirar","retirar el modelo");await refreshModels();showMessage("Modelo retirado. Sus archivos están en datos\\modelos-retirados.");}
        catch(err){showMessage("No se pudo retirar: "+err.message);}
      }}
    );
    return {titulo:model.name||"Modelo",sub:cargado?"Cargado en memoria":"Modelo local GGUF",items};
  });

  registrar("pre, pre code, .md pre",objetivo=>{
    const pre=objetivo.closest("pre")||objetivo;
    const codigo=(pre.textContent||"").trim();
    const sel=String(window.getSelection()?.toString()||"");
    const items=[
      {icono:"⧉",texto:"Copiar bloque de código",deshabilitado:!codigo,accion:async()=>{if(await copiarTextoSeguro(codigo))showMessage("Código copiado al portapapeles.");}},
    ];
    if(sel)items.push({icono:"✂",texto:"Copiar selección",accion:async()=>{if(await copiarTextoSeguro(sel))showMessage("Selección copiada.");}});
    items.push(
      "sep",
      {icono:"⚡",texto:"Enviar a Trabajo para revisar o ejecutar",detalle:"Abre Trabajo con este fragmento listo",accion:()=>{
        const ta=$("home-prompt");
        if(ta){ta.value="Revisa, ejecuta y verifica este código:\n\n```\n"+codigo.slice(0,12000)+"\n```";ta.dispatchEvent(new Event("input",{bubbles:true}));}
        view("workspace");ta?.focus();
      }}
    );
    return {titulo:"Bloque de código",sub:codigo.split("\n").length+" línea(s)",items};
  });

  registrar("a[href]",objetivo=>{
    const href=objetivo.href||objetivo.getAttribute("href")||"";
    const items=[
      {icono:"↗",texto:"Abrir enlace",detalle:href.slice(0,72),accion:()=>window.open(href,"_blank","noopener,noreferrer")},
    ];
    if(window.matickAbrirPestana&&/^https?:/i.test(href)){
      items.push({icono:"🌐",texto:"Abrir en el navegador interno",accion:()=>{
        window.matickMostrarPanel?.();window.dispatchEvent(new Event("matick:mostrar-panel"));
        document.querySelector('[data-rt="nav"]')?.click();
        window.matickAbrirPestana(href);
      }});
    }
    items.push({icono:"⧉",texto:"Copiar dirección del enlace",accion:async()=>{if(await copiarTextoSeguro(href))showMessage("Enlace copiado.");}});
    return {titulo:"Enlace",sub:objetivo.textContent?.trim().slice(0,60)||href.slice(0,60),items};
  });

  registrar("#conversation img, .design3d-gallery img, .ideas-list img, .explore-readme-body img",objetivo=>{
    const src=objetivo.currentSrc||objetivo.src||"";
    return {titulo:"Imagen",sub:objetivo.alt||"Vista de imagen",items:[
      {icono:"🔍",texto:"Abrir imagen en pestaña nueva",deshabilitado:!src,accion:()=>window.open(src,"_blank","noopener,noreferrer")},
      {icono:"⧉",texto:"Copiar dirección de la imagen",deshabilitado:!src,accion:async()=>{if(await copiarTextoSeguro(src))showMessage("Dirección de imagen copiada.");}}
    ]};
  });

  registrar("#conversation .message, #conversation .msg, #conversation .bubble, #ext-lista .ext-item, #hm-lista .message, #oj-lista .message, #gm-lista .message",objetivo=>{
    const sel=String(window.getSelection()?.toString()||"");
    const cuerpo=objetivo.querySelector(".md, .chat-answer-body, .bubble-body, .msg-body, p")||objetivo;
    const texto=(cuerpo.textContent||"").trim();
    const items=[];
    if(sel)items.push({icono:"⧉",texto:"Copiar selección",accion:async()=>{if(await copiarTextoSeguro(sel))showMessage("Selección copiada.");}});
    items.push(
      {icono:"⧉",texto:"Copiar mensaje completo",deshabilitado:!texto,accion:async()=>{if(await copiarTextoSeguro(texto))showMessage("Mensaje copiado.");}},
      {icono:"🔊",texto:"Leer con Mini-Clare",detalle:"Escuchar en voz alta",deshabilitado:!texto,accion:()=>window.dispatchEvent(new CustomEvent("matick:desktop-pet-command",{detail:{command:"hablar-texto",text:texto.slice(0,800)}}))},
      {icono:"↩",texto:"Llevar al cuadro de escritura",deshabilitado:!texto,accion:()=>{
        const ta=state.view==="workspace"?$("home-prompt"):$("prompt");
        if(ta){ta.value=texto.slice(0,8000);ta.dispatchEvent(new Event("input",{bubbles:true}));ta.focus();}
      }},
      "sep",
      {icono:"✎",texto:"Nueva conversación",accion:()=>$("clear-chat")?.click()||$("nuevo-hilo")?.click()}
    );
    return {titulo:"Mensaje",sub:"Acciones del mensaje",items};
  });

  registrar("input:not([type=checkbox]):not([type=radio]):not([type=range]):not([type=file]), textarea, [contenteditable=true]",objetivo=>{
    const esRO=Boolean(objetivo.readOnly||objetivo.disabled);
    const tieneVal=typeof objetivo.value==="string";
    const ini=tieneVal&&typeof objetivo.selectionStart==="number"?objetivo.selectionStart:0;
    const fin=tieneVal&&typeof objetivo.selectionEnd==="number"?objetivo.selectionEnd:0;
    const sel=tieneVal?objetivo.value.slice(ini,fin):String(window.getSelection()?.toString()||"");
    const items=[
      {icono:"✂",texto:"Cortar",deshabilitado:esRO||!sel,accion:async()=>{
        if(await copiarTextoSeguro(sel)&&tieneVal){
          objetivo.value=objetivo.value.slice(0,ini)+objetivo.value.slice(fin);
          objetivo.selectionStart=objetivo.selectionEnd=ini;
          objetivo.dispatchEvent(new Event("input",{bubbles:true}));
          objetivo.focus();
        }
      }},
      {icono:"⧉",texto:"Copiar",deshabilitado:!sel,accion:async()=>{if(await copiarTextoSeguro(sel))showMessage("Texto copiado.");}},
      {icono:"📋",texto:"Pegar",deshabilitado:esRO,accion:()=>pegarEnCampo(objetivo)},
      {icono:"▣",texto:"Seleccionar todo",deshabilitado:tieneVal?!objetivo.value:false,accion:()=>{objetivo.focus();if(objetivo.select)objetivo.select();else document.execCommand("selectAll");}},
    ];
    if(!esRO&&tieneVal&&objetivo.value){
      items.push({icono:"⌫",texto:"Limpiar campo",accion:()=>{objetivo.value="";objetivo.dispatchEvent(new Event("input",{bubbles:true}));objetivo.focus();}});
    }
    if(objetivo.id==="prompt"||objetivo.id==="home-prompt"){
      items.push("sep");
      items.push({icono:"➤",texto:"Enviar mensaje",accion:()=>objetivo.closest("form")?.requestSubmit()});
      if(objetivo.id==="prompt"){
        items.push(
          {icono:"🌐",texto:state.chatWebSearch?"Desactivar búsqueda web":"Activar búsqueda web",accion:()=>$("chat-web-toggle")?.click()},
          {icono:"🗜",texto:"Compactar historial (/compact)",accion:()=>{objetivo.value="/compact";objetivo.closest("form")?.requestSubmit();}}
        );
      }else{
        items.push(
          {icono:"📎",texto:"Adjuntar archivos…",accion:()=>$("home-attach-image")?.click()},
          {icono:"🎯",texto:"Abrir Objetivos",accion:()=>$("abrir-objetivos")?.click()}
        );
      }
    }
    return {titulo:objetivo.id==="prompt"?"Cuadro de Chat":objetivo.id==="home-prompt"?"Cuadro de Trabajo":"Campo de texto",items};
  });

  registrar("#view-settings .settings-link",objetivo=>{
    const secId=objetivo.dataset.settingsSection;
    const titulo=objetivo.querySelector(".settings-link-label")?.textContent?.trim()||objetivo.textContent.trim();
    return {titulo,sub:"Sección de Configuración",items:[
      {icono:"→",texto:"Abrir «"+titulo+"»",accion:()=>showSettingsSection(secId)},
      {icono:"↻",texto:"Recargar sección",accion:()=>showSettingsSection(secId)},
      "sep",
      {icono:"⌕",texto:"Buscar en Configuración",accion:()=>$("settings-search")?.focus()}
    ]};
  });

  registrar("#view-settings .settings-card, #view-settings .cfg-section",objetivo=>{
    const sel=String(window.getSelection()?.toString()||"");
    const tit=objetivo.querySelector(".settings-group-title, .cfg-sec-title")?.textContent?.trim()||$("settings-title")?.textContent||"Configuración";
    const items=[];
    if(sel)items.push({icono:"⧉",texto:"Copiar selección",accion:async()=>{if(await copiarTextoSeguro(sel))showMessage("Selección copiada.");}});
    items.push(
      {icono:"↻",texto:"Actualizar esta sección",accion:()=>showSettingsSection(state.settingsSection||"general")},
      {icono:"⌕",texto:"Buscar otra opción",accion:()=>$("settings-search")?.focus()},
      {icono:"🌗",texto:"Cambiar tema Claro / Oscuro",accion:alternarTema},
      "sep",
      {icono:"✕",texto:"Cerrar Configuración",accion:()=>view(state.prevView||"workspace")}
    );
    return {titulo:tit,sub:"Opciones de Matick",items};
  });

  registrar(".mode-switch .mode-tab",objetivo=>{
    const nombre=objetivo.textContent.trim();
    const items=[{icono:"→",texto:"Cambiar a "+nombre,accion:()=>objetivo.click()}];
    if(objetivo.dataset.view==="chat")items.push({icono:"✎",texto:"Nueva conversación",accion:()=>{view("chat");$("clear-chat")?.click();}});
    else if(objetivo.dataset.view==="workspace")items.push({icono:"＋",texto:"Nuevo trabajo",accion:()=>$("new-task")?.click()});
    else if(objetivo.dataset.view==="externos")items.push({icono:"◉",texto:"Abrir monitor de API",accion:()=>$("api-monitor-open")?.click()});
    return {titulo:nombre,sub:"Pestaña principal",items};
  });

  registrar("#live-feed, .live-feed-wrap, .right-state-panel, #model-live",objetivo=>{
    const sel=String(window.getSelection()?.toString()||"");
    const items=[];
    if(sel)items.push({icono:"⧉",texto:"Copiar selección",accion:async()=>{if(await copiarTextoSeguro(sel))showMessage("Selección copiada.");}});
    items.push(
      {icono:"◉",texto:"Abrir monitor completo de API",accion:()=>$("api-monitor-open")?.click()},
      {icono:"↓",texto:"Ir a lo más reciente",accion:()=>{const lf=$("live-feed");if(lf)lf.scrollTop=lf.scrollHeight;}},
      "sep",
      {icono:"»",texto:"Ocultar panel derecho",accion:()=>$("right-collapse")?.click()}
    );
    return {titulo:"Panel en vivo",sub:"Actividad de Matick Studio LM",items};
  });

  registrar(".sidebar .conv-item, .sidebar .chat-item, .sidebar .project-item, .sidebar .conv-row, #conv-list button, #project-list button",objetivo=>{
    const nombre=(objetivo.textContent||"").trim().slice(0,52)||"Conversación";
    return {titulo:nombre,sub:"Historial lateral",items:[
      {icono:"→",texto:"Abrir",accion:()=>objetivo.click()},
      {icono:"✎",texto:"Nueva conversación",accion:()=>$("nuevo-hilo")?.click()},
      {icono:"⌕",texto:"Buscar en historial",accion:()=>$("side-search")?.focus()}
    ]};
  });

  const construirMenuPorZona=target=>{
    const sel=String(window.getSelection()?.toString()||"");
    const copiarIt=sel?[{icono:"⧉",texto:"Copiar selección",accion:async()=>{if(await copiarTextoSeguro(sel))showMessage("Selección copiada.");}},"sep"]:[];
    if(target.closest?.(".sidebar")){
      return {titulo:"Menú lateral",sub:"Espacio de trabajo",items:[
        ...copiarIt,
        {icono:"✎",texto:"Nueva conversación",detalle:"Ctrl+N",accion:()=>$("nuevo-hilo")?.click()},
        {icono:"＋",texto:"Nuevo trabajo",accion:()=>$("new-task")?.click()},
        {icono:"⌕",texto:"Buscar y ejecutar",detalle:"Ctrl+K",accion:()=>$("abrir-comandos")?.click()},
        "sep",
        {icono:"«",texto:"Ocultar menú lateral",accion:()=>$("sidebar-collapse")?.click()}
      ]};
    }
    if(target.closest?.(".rightbar")){
      return {titulo:"Panel de Morlet",sub:"Estado y accesos rápidos",items:[
        ...copiarIt,
        {icono:"◉",texto:"Monitor de API en vivo",accion:()=>$("api-monitor-open")?.click()},
        {icono:"⚙",texto:"Abrir Herramientas MCP",accion:()=>view("tools")},
        {icono:"»",texto:"Ocultar panel derecho",accion:()=>$("right-collapse")?.click()}
      ]};
    }
    if(target.closest?.(".toolbar")){
      return {titulo:"Barra superior",sub:"Matick Studio LM v2.0",items:[
        ...copiarIt,
        {icono:"⌕",texto:"Menú de comandos",detalle:"Ctrl+K",accion:()=>$("abrir-comandos")?.click()},
        {icono:"◉",texto:"Monitor de API",accion:()=>$("api-monitor-open")?.click()},
        {icono:"🌗",texto:"Cambiar tema Claro / Oscuro",accion:alternarTema},
        {icono:"⚙",texto:"Configuración",detalle:"Ctrl+,",accion:()=>{view("settings");showSettingsSection(state.settingsSection||"general");}}
      ]};
    }
    const sec=target.closest?.("section.view");
    const vid=sec?.id||("view-"+(state.view||"workspace"));
    if(vid==="view-models"){
      return {titulo:"Centro de Modelos",sub:"Modelos GGUF locales y Hugging Face",items:[
        ...copiarIt,
        {icono:"↻",texto:"Actualizar lista de modelos",accion:()=>refreshModels()},
        {icono:"✦",texto:"Explorar en Hugging Face",accion:()=>$("hub-tab-descubrir")?.click()},
        {icono:"▣",texto:"Ver modelos en este equipo",accion:()=>$("hub-tab-equipo")?.click()},
        {icono:"↓",texto:"Ver descargas",accion:()=>$("hub-downloads-toggle")?.click()},
        "sep",
        {icono:"⚡",texto:"Administrar motores de ejecución",accion:()=>view("motors")}
      ]};
    }
    if(vid==="view-settings"){
      return {titulo:"Configuración",sub:$("settings-title")?.textContent||"Opciones de Matick",items:[
        ...copiarIt,
        {icono:"↻",texto:"Recargar esta sección",accion:()=>showSettingsSection(state.settingsSection||"general")},
        {icono:"⌕",texto:"Buscar en configuración",accion:()=>$("settings-search")?.focus()},
        {icono:"🌗",texto:"Cambiar tema Claro / Oscuro",accion:alternarTema},
        "sep",
        {icono:"✕",texto:"Cerrar configuración",accion:()=>view(state.prevView||"workspace")}
      ]};
    }
    if(vid==="view-chat"){
      return {titulo:"Chat",sub:"Conversación rápida",items:[
        ...copiarIt,
        {icono:"✎",texto:"Nueva conversación",accion:()=>$("clear-chat")?.click()},
        {icono:"🌐",texto:state.chatWebSearch?"Desactivar búsqueda web":"Activar búsqueda web",accion:()=>$("chat-web-toggle")?.click()},
        {icono:"🎯",texto:"Abrir Objetivos",accion:()=>$("chat-open-objetivos")?.click()},
        {icono:"⚡",texto:"Cambiar a Trabajo",detalle:"Herramientas completas",accion:()=>view("workspace")},
        "sep",
        {icono:"⚙",texto:"Ajustes de Chat",accion:()=>{view("settings");showSettingsSection("chat");}}
      ]};
    }
    if(vid==="view-workspace"){
      return {titulo:"Trabajo",sub:"Espacio autónomo con herramientas",items:[
        ...copiarIt,
        {icono:"＋",texto:"Nuevo trabajo",accion:()=>$("new-task")?.click()},
        {icono:"🎯",texto:"Abrir Objetivos",accion:()=>$("abrir-objetivos")?.click()},
        {icono:"✦",texto:"Abrir Tal",accion:()=>$("abrir-tal")?.click()},
        {icono:"📰",texto:"Abrir Feeds",accion:()=>$("home-ideas")?.click()},
        "sep",
        {icono:"💬",texto:"Cambiar a Chat rápido",accion:()=>view("chat")},
        {icono:"⚙",texto:"Ajustes de Matick Code y Trabajo",accion:()=>{view("settings");showSettingsSection("matickcode");}}
      ]};
    }
    if(vid==="view-motors"){
      return {titulo:"Motores de ejecución",items:[
        ...copiarIt,
        {icono:"↻",texto:"Buscar actualizaciones de motores",accion:()=>$("refresh-motors")?.click()},
        {icono:"⚙",texto:"Ajustes de rendimiento",accion:()=>{view("settings");showSettingsSection("rendimiento");}}
      ]};
    }
    if(vid==="view-tools"){
      return {titulo:"Herramientas MCP",items:[
        ...copiarIt,
        {icono:"↻",texto:"Actualizar herramientas",accion:()=>$("refresh-tools")?.click()},
        {icono:"🔒",texto:"Permisos y seguridad",accion:()=>{view("settings");showSettingsSection("seguridad");}}
      ]};
    }
    if(vid==="view-musica"){
      return {titulo:"Música Studio IA",items:[
        ...copiarIt,
        {icono:"＋",texto:"Nueva sesión musical",accion:()=>$("ms-nueva-sesion")?.click()},
        {icono:"⚙",texto:"Abrir ajustes musicales",accion:()=>$("ms-ajustes-btn")?.click()},
        {icono:"🧹",texto:"Liberar VRAM musical",accion:()=>$("ms-liberar-vram")?.click()}
      ]};
    }
    if(vid==="view-juegos-studio"){
      return {titulo:"Creador de Juegos 3D",items:[
        ...copiarIt,
        {icono:"↻",texto:"Actualizar biblioteca de juegos",accion:()=>$("jgs-btn-refrescar")?.click()},
        {icono:"🚀",texto:"Ir a crear nuevo videojuego",accion:()=>document.querySelector('[data-jgs-tab="crear"]')?.click()},
        {icono:"🕹️",texto:"Ver mis juegos creados",accion:()=>document.querySelector('[data-jgs-tab="biblioteca"]')?.click()}
      ]};
    }
    if(vid==="view-diseno3d"){
      return {titulo:"Diseño 3D",items:[
        ...copiarIt,
        {icono:"🎲",texto:"Sorpréndeme en Blender 3D",accion:()=>$("d3d-sorprendeme-btn")?.click()},
        {icono:"⌑",texto:"Sorpréndeme en FreeCAD",accion:()=>$("d3d-sorprendeme-cad-btn")?.click()}
      ]};
    }
    const nombreVista=$("view-name")?.textContent?.trim()||"Matick Studio LM";
    return {titulo:nombreVista,sub:"Acciones de esta vista",items:[
      ...copiarIt,
      {icono:"⌕",texto:"Buscar y ejecutar",detalle:"Ctrl+K",accion:()=>$("abrir-comandos")?.click()},
      {icono:"🌗",texto:"Cambiar tema Claro / Oscuro",accion:alternarTema},
      {icono:"⚙",texto:"Configuración",detalle:"Ctrl+,",accion:()=>{view("settings");showSettingsSection(state.settingsSection||"general");}}
    ]};
  };

  document.addEventListener("contextmenu",e=>{
    if(menu&&menu.contains(e.target)){e.preventDefault();return;}
    if(e.defaultPrevented)return;
    const objetivo=e.target?.closest?.(registros.map(r=>r.selector).join(","));
    const reg=objetivo?registros.find(r=>objetivo.matches(r.selector)):null;
    if(!reg){
      e.preventDefault();
      abrir(e.target,e.clientX,e.clientY,()=>construirMenuPorZona(e.target));
      return;
    }
    e.preventDefault();e.stopPropagation();
    const r=objetivo.getBoundingClientRect();
    abrir(objetivo,e.clientX||r.left,e.clientY||r.bottom,reg.construir);
  });
  document.addEventListener("click",e=>{if(menu&&!menu.contains(e.target))cerrar();});
  document.addEventListener("keydown",e=>{
    if(!menu)return;
    if(e.key==="Escape"){const f=ancla;cerrar();f?.focus?.();return;}
    if(e.key==="ArrowDown"||e.key==="ArrowUp"){
      const items=[...menu.querySelectorAll(".cd-item:not(:disabled), .cd-pie-boton")];
      if(!items.length)return;
      e.preventDefault();
      const i=items.indexOf(document.activeElement);
      items[e.key==="ArrowDown"?(i+1)%items.length:(i<=0?items.length-1:i-1)].focus();
    }
  });
  document.addEventListener("scroll",e=>{if(menu&&!menu.contains(e.target))cerrar();},true);
  addEventListener("resize",()=>cerrar());

  /* ---- Fila de Trabajo: + · adjuntos · Pensar · Visión · Modelos · Herramientas · Habilidades · Elefante · Agente · Sub-Agentes · Ideas · Esfuerzo · Aprobación · llama.cpp · modelo · enviar ---- */
  registrar("#home-new-task",()=>({titulo:"Trabajo",sub:"Crear o abrir trabajos",items:[
    {icono:"＋",texto:"Crear trabajo nuevo",detalle:"Te pide un nombre y una descripción breve",accion:()=>$("new-task")?.click()},
    {icono:"▣",texto:"Ver Proyectos y tareas",detalle:"El tablero con tus trabajos",accion:()=>{view("workspace");$("task-board")?.scrollIntoView({behavior:"smooth",block:"center"});}}]}));
  registrar("#home-attach-image",()=>{
    const archivos=state.workAttachments||[];
    const items=[{icono:"📎",texto:"Adjuntar archivos…",detalle:"Cualquier tipo, hasta 60 MB cada uno",accion:()=>$("home-image-input").click()}];
    if(archivos.length){
      items.push("sep",{info:(archivos.length===1?"1 archivo adjunto":archivos.length+" archivos adjuntos")+" para tu próxima petición:"});
      for(const f of archivos)items.push({icono:"×",texto:"Quitar «"+(f.name||"archivo")+"»",accion:()=>{const i=state.workAttachments.indexOf(f);if(i>=0){state.workAttachments.splice(i,1);renderWorkAttachments();}}});
    }
    return{titulo:"Adjuntos",sub:"Archivos para la petición de Trabajo",items};
  });
  registrar("#work-think",()=>({titulo:"Pensar",sub:"Razonamiento del modelo en Trabajo",items:[
    {info:"Siempre activo: el modelo razona y lo ves en vivo en el panel de agentes."},
    {info:"Trabajo no ofrece otra opción: el servidor lo fuerza en cada petición."},
    "sep",
    {icono:"👁",texto:"Ver el panel en vivo",detalle:"Razonamiento, herramientas y equipo de agentes",accion:()=>{const d=document.querySelector(".ag-panel");if(d){d.open=true;d.scrollIntoView({block:"nearest"});}}}]}));
  registrar("#work-vision",()=>({titulo:"Visión",sub:"Analizar imágenes y la pantalla",items:[
    {info:"Siempre activa: si pides ver la pantalla o una imagen, Matick la analiza."},
    {info:"Trabajo no ofrece otra opción. Con el Enrutador, si la petición trae imágenes, Matick elige un modelo con visión."}]}));
  const menuModelos=(titulo,sub)=>{
    const lista=(state.models||[]).filter(m=>m.chat_supported!==false&&!m.borrador);
    const items=[];
    items.push({icono:"✦",texto:"Tal",detalle:"Abrir conversación IT, TAL Code y entrenamiento GPU",accion:()=>abrirTalPanel()});
    if(!state.token)items.push({info:"Conecta Matick para ver tus modelos."});
    else if(!lista.length)items.push({info:"No hay modelos de chat. Descárgalos en la página Modelos."});
    for(const m of lista){
      const cargado=Array.isArray(m.loaded_instances)&&m.loaded_instances.length>0;
      const gb=Number.isFinite(m.size_bytes)?(m.size_bytes/1073741824).toFixed(1)+" GB":"";
      items.push({icono:cargado?"●":"○",texto:m.name||m.key,detalle:[gb,cargado?"cargado en memoria":"sin cargar"].filter(Boolean).join(" · "),marcado:cargado,deshabilitado:cargado,accion:()=>cargarModeloDesdeMenu(m.key)});
    }
    return{titulo,sub,items};
  };
  registrar('#home-form .short-link[data-go="models"]',()=>{
    const d=menuModelos("Modelos","Elige uno para cargarlo en memoria");
    d.pie=[{texto:"Abrir la página Modelos →",accion:()=>view("models")}];
    return d;
  });
  registrar("#home-model-chip, #model-chip",()=>{
    const d=menuModelos("Modelo","Carga o descarga el modelo de Trabajo y Chat");
    const cargado=(state.models||[]).find(m=>Array.isArray(m.loaded_instances)&&m.loaded_instances.length&&m.chat_supported!==false);
    if(cargado)d.pie=[{texto:"⏏ Descargar «"+(cargado.name||cargado.key)+"»",accion:()=>descargarModeloDesdeMenu(cargado.key,cargado.loaded_instances[0].id)}];
    return d;
  });
  registrar("#emb-fila, #emb-config-card, #model-companion",async()=>{
    if(!state.token)return{titulo:"Embedding Gemma 2",sub:"Conecta Matick para cambiar entre CPU, NPU o GPU",items:[{info:"Inicia sesión con tu token local para elegir el acelerador de embeddings."}]};
    const r=await api("/v1/modelos/config",{});
    const emb=r?.embedding||{};
    const disp=emb.dispositivos_disponibles||{};
    const selCfg=String(emb.dispositivo_config||"auto").toLowerCase();
    const activoBackend=String(emb.backend||emb.dispositivo||"gpu").toLowerCase();
    const elegir=async(dev,etiqueta)=>{
      try{
        const resp=await api("/v1/modelos/config",{embedding:{dispositivo:dev}});
        if(resp?.embedding){
          window.dispatchEvent(new CustomEvent("matick:embeddings",{detail:resp.embedding}));
          if(state.live?.embeddings)Object.assign(state.live.embeddings,resp.embedding);
        }
        showMessage("Embedding Gemma 2 configurado en "+etiqueta+".");
      }catch(error){showMessage("No se pudo cambiar el acelerador: "+error.message);}
    };
    const etiquetaActual=activoBackend==="npu"?"NPU Intel AI Boost":activoBackend==="cpu"?"CPU (Procesador)":activoBackend==="gpu"?"GPU RTX 5060":"GPU/NPU no disponible";
    const items=[{grupo:"Acelerador de Embedding Gemma 2"}];
    const opciones=[
      ["auto",emb.modo_fast?"🧭 Automático (NPU → GPU; sin CPU)":"🧭 Automático (GPU → NPU → CPU)","Ahora usaría "+etiquetaActual+" según disponibilidad",true],
      ["gpu","🎮 GPU · NVIDIA RTX 5060 (CUDA)",disp.gpu===false?"No disponible en este equipo":"Máxima velocidad · llama.cpp GGUF Q8_0",disp.gpu!==false],
      ["npu","⚡ NPU · Intel AI Boost (0 MB VRAM)",disp.npu===false?"No disponible en este equipo":((emb.npu_nombre||"OpenVINO IR estático")+" · deja libres los 8 GB de VRAM"),disp.npu!==false],
      ["cpu","🖥 CPU · Procesador (0 MB VRAM)",disp.cpu===false?(emb.modo_fast?"No permitido en Fast":"No disponible en este equipo"):"llama.cpp sin capas GPU · deja libres los 8 GB de VRAM",disp.cpu!==false],
    ];
    for(const [val,texto,detalle,hab] of opciones){
      const sel=selCfg===val;
      items.push({icono:sel?"●":"○",texto,detalle,marcado:sel,deshabilitado:!hab||(sel&&(val==="auto"||emb.cargado)),accion:()=>elegir(val,texto)});
    }
    if(emb.error)items.push("sep",{info:"Último aviso: "+emb.error});
    const pie=document.getElementById("emb-config-card")?[]:[{texto:"⚙ Abrir Configuración → Modelos…",accion:()=>{view("settings");showSettingsSection("modelos");}}];
    return{titulo:"Embedding Gemma 2",sub:"Elige dónde ejecutar los vectores de memoria e índice",items,pie};
  });
  registrar("#dec-fila",async()=>{
    if(!state.token)return{titulo:"Modelo de Decisión",sub:"Conecta Matick para cambiar entre NPU y GPU",items:[{info:"Inicia sesión con tu token local para administrar modelos de Decisión."}]};
    const r=await api("/v1/modelos/config",{});
    const dec=r?.decision||{}, conf=dec.config||{};
    const activoId=dec.modelo_id||"";
    const items=[];
    const activar=async m=>{
      const resp=await api("/v1/modelos/config",{decision:{modelo_id:m.id,activo:true,modo:conf.modo==="apagado"?"asistir":conf.modo}});
      if(resp?.decision)window.dispatchEvent(new CustomEvent("matick:decision",{detail:resp.decision}));
      showMessage("Cargando «"+m.nombre+"» en "+(m.backend==="npu"?"la NPU Intel AI Boost":"la GPU RTX 5060")+"…");
    };
    const npus=dec.modelos_npu||[], gpus=dec.modelos_gpu||[];
    items.push({grupo:"⚡ NPU · Intel AI Boost (0 MB VRAM)"});
    if(!npus.length)items.push({info:"No hay modelos OpenVINO de Decisión en npu\\modelos."});
    for(const m of npus){
      const sel=m.id===activoId;
      items.push({icono:sel?"●":"○",texto:m.nombre,detalle:[m.gb+" GB",m.detalle].filter(Boolean).join(" · "),marcado:sel,deshabilitado:sel&&dec.cargado,accion:()=>activar(m)});
    }
    items.push("sep",{grupo:"🎮 GPU · NVIDIA RTX 5060 (CUDA)"});
    if(!gpus.length)items.push({info:"No hay modelos GPU en modelos\\decision."});
    for(const m of gpus){
      const sel=m.id===activoId;
      items.push({icono:sel?"●":"○",texto:m.nombre,detalle:[m.gb+" GB",m.detalle].filter(Boolean).join(" · "),marcado:sel,deshabilitado:sel&&dec.cargado,accion:()=>activar(m)});
    }
    const encendido=conf.activo!==false&&conf.modo!=="apagado";
    const pie=[
      {texto:encendido?"⏸ Pausar Modelo de Decisión":"▶ Reactivar Modelo de Decisión",accion:async()=>{
        const resp=await api("/v1/modelos/config",{decision:{activo:!encendido}});
        if(resp?.decision)window.dispatchEvent(new CustomEvent("matick:decision",{detail:resp.decision}));
        showMessage(!encendido?"Modelo de Decisión activado.":"Modelo de Decisión en pausa (usa solo reglas).");
      }},
      {texto:"⚙ Configurar modos y probar…",accion:()=>{view("settings");showSettingsSection("modelos");}}
    ];
    return{titulo:"Modelo de Decisión",sub:"Elige entre NPU (0 VRAM) o GPU (RTX 5060)",items,pie};
  });
  for(const sel of ["#home-tools-btn","#home-mcp-btn","#home-skills-btn","#ideas-btn",".egm-btn"])registrar(sel,()=>({clic:true}));
  registrar("#agent-btn",()=>{
    const A=window.matickAgentes,cat=A?.catalogo?.();
    if(!cat)return{titulo:"Agente",sub:"Conecta Matick para ver los agentes",items:[{info:"Sin conexión, el Enrutador sigue siendo el predeterminado."}]};
    const sel=cat.seleccion||"enrutador";
    const items=cat.agentes.map(a=>({texto:A.etiqueta(a),detalle:a.descripcion||cat.tipos?.[a.tipo]||"",marcado:a.id===sel,accion:()=>A.elegir(a.id)}));
    items.push("sep",{icono:"◇",texto:"Sin agente",detalle:"Usa el modelo que cargaste tú",marcado:sel==="ninguno",accion:()=>A.elegir("ninguno")});
    const pie=[{texto:"＋ Crear agente",accion:()=>A.nuevo(false)}];
    const actual=cat.agentes.find(a=>a.id===sel);
    if(actual&&!actual.fabrica)pie.push({texto:"✎ Configurar «"+actual.nombre+"»",accion:()=>A.editar(actual)});
    return{titulo:"Agente",sub:"Elige quién atiende tus peticiones en Trabajo",items,pie};
  });
  registrar("#hermes-agent-btn, #hermes-rail, #hermes-sidebar",async()=>{
    const A=window.matickAgentes,sel=A?.catalogo?.()?.seleccion||"enrutador";
    const activo=sel==="hermes";
    if(!state.token)return{titulo:"Hermes",sub:"Conecta Matick para controlar Hermes Agent",items:[
      {icono:"☤",texto:"Abrir vista de Hermes",accion:()=>view("hermes")},
      {info:"Inicia sesión con tu token local para cambiar proveedor o activarlo en Trabajo."}]};
    let est={};
    try{est=await api("/v1/hermes");}catch{}
    const prov=est?.config?.proveedor||"matick";
    const items=[
      {icono:activo?"✓":"☤",texto:activo?"Quitar Hermes de Trabajo (volver al Enrutador)":"Activar Hermes en Trabajo",marcado:activo,accion:()=>A?.elegir?.(activo?"enrutador":"hermes")},
      {icono:"☤",texto:"Abrir vista de Hermes",detalle:est.version?("Hermes Agent "+est.version):"Chat y pasos en vivo",accion:()=>view("hermes")},
      "sep",
      {grupo:"Dónde piensa Hermes"},
      {icono:prov==="matick"?"●":"○",texto:"Matick Local (127.0.0.1:8787)",detalle:est.modelo_matick||"Usa el modelo GGUF cargado en Matick",marcado:prov==="matick",accion:async()=>{await api("/v1/hermes/config",{proveedor:"matick",sincronizar:true});window.matickHermes?.actualizar?.();showMessage("Hermes conectado a Matick Local.");}},
      {icono:prov==="perfil"?"●":"○",texto:"Perfil propio de Hermes (config.yaml)",detalle:est.perfil?.provider?("Proveedor: "+est.perfil.provider):"OpenRouter, Nous, Gemini u otro en config.yaml",marcado:prov==="perfil",accion:async()=>{await api("/v1/hermes/config",{proveedor:"perfil"});window.matickHermes?.actualizar?.();showMessage("Hermes usará su config.yaml propio.");}},
    ];
    const pie=[
      {texto:"↻ Sincronizar con Matick",accion:async()=>{const r=await api("/v1/hermes/sincronizar",{});showMessage("Sincronizado con "+(r.base_url||"Matick Local")+".");}},
      {texto:"▤ Abrir en consola",accion:async()=>{const r=await api("/v1/hermes/abrir",{});showMessage(r.aviso||"Abriendo Hermes…");}},
    ];
    return{titulo:"Hermes",sub:est.instalado?("Hermes Agent "+(est.version||"")+" listo"):"Agente autónomo",items,pie};
  });
  registrar("#gemini-rail, #gemini-sidebar",async()=>{
    let est={};
    if(state.token){try{est=await api("/v1/gemini");}catch{}}
    const abrir=(tab)=>{view("gemini");window.matickGemini?.abrirTab?.(tab);};
    return{
      titulo:"Gemini Studio",
      sub:est.configurada?("API lista · "+(est.cuenta||"DPAPI")):"Google Gemini Interactions API",
      items:[
        {icono:"💬",texto:"Chat Gemini 4 (Hydrogen / Argon / Carbon)",detalle:"Streaming SSE, visión y Google Search",accion:()=>abrir("chat")},
        {icono:"🔬",texto:"Deep Research",detalle:"Investigación autónoma con citas",accion:()=>abrir("research")},
        {icono:"🎨",texto:"Nano Banana 2.1",detalle:"Generación y edición conversacional",accion:()=>abrir("imagen")},
        {icono:"🎙️",texto:"Voz Expresiva TTS",detalle:"Gemini 3.8 TTS y diálogo 2 voces",accion:()=>abrir("voz")},
      ],
      pie:[{texto:"🔑 Configurar / probar API key",accion:()=>{view("gemini");window.matickGemini?.abrirClave?.(true);}}],
    };
  });
  registrar("#subagent-btn",()=>{
    const A=window.matickAgentes,cat=A?.catalogo?.();
    if(!cat)return{titulo:"Sub-Agentes",sub:"Conecta Matick para verlos",items:[{info:"Sin conexión por ahora."}]};
    const sel=cat.seleccion||"enrutador",subs=cat.subagentes||[];
    const items=subs.map(s=>({texto:A.etiqueta(s),detalle:[s.descripcion,s.usos?("usado "+s.usos+(s.usos===1?" vez":" veces")):""].filter(Boolean).join(" · "),marcado:s.id===sel,accion:()=>A.elegir(s.id)}));
    if(!subs.length)items.push({info:"Aún no hay. La IA los crea cuando una tarea vale la pena repetirla, o pídeselo: «crea un sub-agente que…»."});
    const pie=[{texto:"＋ Crear sub-agente",accion:()=>A.nuevo(true)}];
    if(subs.some(s=>s.id===sel))pie.push({texto:"🧭 Volver al Enrutador",accion:()=>A.elegir("enrutador")});
    return{titulo:"Sub-Agentes",sub:"Especialistas guardados",items,pie};
  });
  registrar(".esf-boton",objetivo=>{
    const E=window.matickEsfuerzo?.opciones?.();
    if(!E?.est)return{titulo:"Esfuerzo",sub:"Conecta Matick para elegir el nivel",items:[{info:"Todavía no hay datos del servidor."}]};
    const {est,niveles,nombres,iconos,fijar}=E;
    const items=niveles.map(n=>({icono:iconos[n],texto:nombres[n],detalle:est.nombres?.[n]?"Modelo: "+est.nombres[n]:"Sin modelo para este nivel",marcado:est.nivel===n,accion:()=>fijar(n)}));
    items.push("sep",{icono:iconos.auto,texto:nombres.auto,detalle:"El enrutador elige el modelo según la tarea",marcado:est.nivel==="auto",accion:()=>fijar("auto")});
    return{titulo:"Esfuerzo",sub:"Cuánto piensa Matick en cada petición",items,pie:[{texto:"Elegir el modelo de cada nivel…",accion:()=>objetivo.click()}]};
  });
  registrar(".aprob-boton",()=>{
    const AP=window.matickAprobacion;
    if(!AP)return{titulo:"Aprobación",items:[{info:"Todavía no está lista."}]};
    const actual=AP.actual();
    return{titulo:"Aprobación",sub:"Cuándo te pide permiso Matick",items:Object.entries(AP.opciones).map(([v,[ico,tit,desc]])=>({icono:ico,texto:tit,detalle:desc,marcado:v===actual,accion:()=>AP.elegir(v)}))};
  });
  registrar(".motor-boton",async objetivo=>{
    const M=window.matickMotor;
    if(!M)return{titulo:"Motor de inferencia",items:[{info:"Todavía no está listo."}]};
    await M.refrescar();
    const d=M.datos();
    if(!d)return{titulo:"Motor de inferencia",sub:"No pude consultar los motores",items:[{info:"Revisa que Matick esté conectado y vuelve a intentarlo."}]};
    const activo=d.llama_activo||"";
    const items=(d.instalados||[]).map(tag=>({icono:"🧩",texto:"Matick.cpp "+tag,detalle:tag===activo?"En uso":"Instalado en Motores de Inferencia",marcado:tag===activo,deshabilitado:tag===activo,accion:()=>M.cambiar(tag)}));
    if(!items.length)items.push({info:"No hay núcleo Matick.cpp instalado. Descárgalo en la página Motores."});
    const col=d.colibri||{};
    if(col.instalado)items.unshift({info:`🐦 Colibrì ${col.version} (${col.total_motores||13} motores · ${col.cuda?"CUDA":"CPU"}) listo para 30B–744B en NVMe.`});
    const wsl=d.wsl||{instalado:false,distros:[]};
    items.push("sep",{info:"ExLlamaV3 + TabbyAPI: no hay paquete para Windows; habría que compilarlo con Visual Studio."},{info:"vLLM · SGLang · TensorRT-LLM: motores de Linux. "+(wsl.instalado?(wsl.distros?.length?"Falta instalarlos en WSL.":"WSL está instalado, sin distribución."):"Requieren WSL.")});
    return{titulo:"Matick.cpp · Motor híbrido",sub:"Colibrì NVMe-MoE (30B–744B) + CUDA/NVMe-Turbo.",items,pie:[{texto:"Ajustes por modelo…",accion:()=>objetivo.click()}]};
  });
  registrar("#home-send",()=>({titulo:"Enviar",sub:"Trabajo",items:[
    {icono:"➤",texto:"Enviar ahora",detalle:"Envía lo que escribiste en el cuadro",accion:()=>$("home-form")?.requestSubmit()},
    "sep",{info:"Enter envía · Shift + Enter hace una nueva línea."}]}));
  window.matickClicDerecho={registrar};
})();


/* Monitor local de actividad: consume el mismo registro que el panel En vivo. */
{
  const dialogo=$("api-monitor"), lista=$("api-monitor-list"), estado=$("api-monitor-status"), filtro=$("api-monitor-filter");
  const eventos=new Map(); let cursor=0, temporizador=null, consultando=false;
  const tipos={inicio_solicitud:["solicitud","Solicitud"],fin_solicitud:["solicitud","Fin de atención"],peticion:["solicitud","Petición"],modelo:["modelo","Modelo"],razonamiento:["modelo","Razonamiento del modelo"],plan:["modelo","Plan"],metricas:["modelo","Uso del modelo"],herramienta:["herramienta","Herramienta"],terminal:["herramienta","Terminal"],resultado:["resultado","Resultado"],respuesta:["resultado","Respuesta"],error:["resultado","Error"],aviso:["resultado","Actividad"],voz:["resultado","Voz"]};
  function nodo(tag,clase,texto){const e=document.createElement(tag);if(clase)e.className=clase;if(texto!==undefined)e.textContent=texto;return e;}
  function pintar(){
    const grupos=new Map();
    for(const evento of [...eventos.values()].sort((a,b)=>a.id-b.id)){
      const tipo=tipos[evento.tipo]||["resultado",evento.tipo||"Actividad"];
      if(filtro.value!=="todas"&&tipo[0]!==filtro.value)continue;
      const meta=evento.meta||{}, id=meta.solicitud_id||"anteriores";
      if(!grupos.has(id))grupos.set(id,{id,origen:meta.origen||"Actividad de Matick",eventos:[]});
      const grupo=grupos.get(id); if(meta.origen)grupo.origen=meta.origen;grupo.eventos.push(evento);
    }
    // Orden cronológico (lo más nuevo abajo) y la lista sigue lo último, salvo que la persona haya subido a leer.
    pegarAbajo(lista);const p=lista._pegado, sigue=p.sigue, arriba=lista.scrollTop;
    p.quieto=true;lista.replaceChildren();
    const terminar=()=>{lista.scrollTop=sigue?lista.scrollHeight:arriba;p.sigue=sigue;requestAnimationFrame(()=>{p.quieto=false;});};
    if(!grupos.size){lista.append(nodo("p","api-empty", "No hay eventos para mostrar con este filtro."));terminar();return;}
    for(const grupo of [...grupos.values()]){
      const caja=nodo("section","api-request"),cab=nodo("div","api-request-head");
      cab.append(nodo("strong","",grupo.origen),nodo("span","api-request-id",grupo.id==="anteriores"?"Actividad sin identificador":"Solicitud · "+grupo.id));caja.append(cab);
      const plan=[...grupo.eventos].reverse().find(e=>Array.isArray(e.meta?.pasos)&&e.meta.pasos.length);
      if(plan){const pasos=plan.meta.pasos, hechos=pasos.filter(x=>x.estado==="hecho").length, bloqueados=pasos.filter(x=>x.estado==="bloqueado").length, porcentaje=Math.round(100*hechos/pasos.length);const barra=nodo("div","api-progress");barra.append(nodo("span","",`Plan: ${hechos} de ${pasos.length} pasos · ${porcentaje}%${bloqueados?` · ${bloqueados} bloqueado${bloqueados===1?"":"s"}`:""}`));const medidor=document.createElement("progress");medidor.max=100;medidor.value=porcentaje;medidor.setAttribute("aria-label","Avance de los pasos del plan");barra.append(medidor);caja.append(barra);}
      for(const e of grupo.eventos){
        const [categoria,etiqueta]=tipos[e.tipo]||["resultado",e.tipo||"Actividad"],fila=nodo("article","api-event api-"+categoria),enc=nodo("div","api-event-head"),meta=e.meta||{};
        enc.append(nodo("span","api-tag",etiqueta),nodo("time","",new Date(e.t*1000).toLocaleTimeString("es-MX")));
        if(Number.isFinite(meta.input_tokens))enc.append(nodo("span","api-metric",`${meta.input_tokens} tokens de entrada`));
        if(Number.isFinite(meta.total_output_tokens))enc.append(nodo("span","api-metric",`${meta.total_output_tokens} tokens de salida`));
        if(Number.isFinite(meta.tokens_per_second))enc.append(nodo("span","api-metric",`${meta.tokens_per_second} tokens/s`));
        if(Number.isFinite(meta.tokens))enc.append(nodo("span","api-metric",`${meta.tokens} unidades de salida`));
        if(Number.isFinite(meta.tps)&&meta.tps>0)enc.append(nodo("span","api-metric",`${meta.tps} unidades/s`));
        fila.append(enc,nodo("div","api-event-text",e.texto||""));caja.append(fila);
      }
      lista.append(caja);
    }
    terminar();
  }
  async function actualizar(){
    if(!dialogo.open||consultando)return;consultando=true;
    try{const datos=await api("/v1/en-vivo?desde="+cursor);for(const e of datos.eventos||[])eventos.set(e.id,e);cursor=datos.ultimo||cursor;while(eventos.size>300)eventos.delete(eventos.keys().next().value);estado.textContent="● En vivo · conexión local";if((datos.eventos||[]).length)pintar();}
    catch(error){estado.textContent=state.token?"Sin conexión: "+error.message:"Conecta Matick para ver la actividad.";}
    finally{consultando=false;}
  }
  $("api-monitor-open").addEventListener("click",()=>{if(!dialogo.open)dialogo.showModal();pegarAbajo(lista);lista._pegado.sigue=true;pintar();actualizar();clearInterval(temporizador);temporizador=setInterval(actualizar,400);});
  $("api-monitor-close").addEventListener("click",()=>dialogo.close());
  dialogo.addEventListener("close",()=>{clearInterval(temporizador);temporizador=null;});
  dialogo.addEventListener("click",e=>{if(e.target===dialogo)dialogo.close();});
  filtro.addEventListener("change",pintar);
}

/* ===== Conectores (GitHub, Spotify, Outlook, Meta, Google Drive, YouTube) en el Panel de Matick =====
   Sección que se expande y se contrae como en Claude. Cada conector se abre para ver su estado real, conectarlo
   con tu propia cuenta (OAuth en tu navegador; GitHub con código), probarlo, apagarlo o desconectarlo.
   Estado real en GET/POST /v1/conectores; los secretos nunca llegan a la interfaz. */
(()=>{
  const ICONOS={
    github:'<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="currentColor" d="M12 2a10 10 0 0 0-3.16 19.49c.5.09.68-.22.68-.48v-1.7c-2.78.6-3.37-1.34-3.37-1.34-.45-1.16-1.11-1.47-1.11-1.47-.91-.62.07-.6.07-.6 1 .07 1.53 1.03 1.53 1.03.9 1.52 2.34 1.08 2.91.83.09-.65.35-1.08.63-1.33-2.22-.25-4.550-1.11-4.55-4.94 0-1.09.39-1.98 1.03-2.68-.1-.25-.45-1.27.1-2.65 0 0 .84-.27 2.750 1.02a9.5 9.5 0 0 1 5 0c1.91-1.29 2.75-1.02 2.75-1.02.55 1.38.2 2.4.1 2.65.64.7 1.03 1.59 1.03 2.68 0 3.84-2.34 4.68-4.57 4.93.36.31.68.92.68 1.85v2.74c0 .27.18.58.69.48A10 10 0 0 0 12 2z"/></svg>',
    spotify:'<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><circle cx="12" cy="12" r="10" fill="#1DB954"/><path d="M7 9.3c3.6-1 7.4-.7 10.3.9M7.6 12.4c3-.8 6-.5 8.4.8M8.2 15.3c2.4-.6 4.6-.4 6.5.6" stroke="#fff" stroke-width="1.6" stroke-linecap="round" fill="none"/></svg>',
    drive:'<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="#0F9D58" d="M8.3 3h7.4l6.3 11h-7.4z"/><path fill="#4285F4" d="M2 14l3.7 6.5h12.6L22 14H8.3z"/><path fill="#F4B400" d="M8.3 3L2 14l3.7 6.5L12 9.5z"/></svg>',
    youtube:'<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><rect x="2" y="5" width="20" height="14" rx="4" fill="#FF0000"/><path d="M10 9v6l5.2-3z" fill="#fff"/></svg>',
    outlook:'<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><rect x="2" y="3" width="20" height="18" rx="3" fill="#0877D1"/><path d="m3 7 9 6 9-6" fill="none" stroke="#fff" stroke-width="1.7"/><path d="M6 10.2V17" stroke="#fff" stroke-width="1.7" stroke-linecap="round"/></svg>',
    meta:'<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M3 14.7c1.1-5.1 3.3-8.1 5.8-8.1 3.4 0 6.5 10.8 9.6 10.8 1.8 0 2.7-2.2 2.7-4.9 0-3.5-1.5-6-3.4-6-3.5 0-6.4 11.1-10 11.1-2.1 0-3.7-2.4-3.7-5.8" fill="none" stroke="#0866FF" stroke-width="2.1" stroke-linecap="round"/></svg>'};
  const CAMPOS={client_id:"Client ID",client_secret:"Secreto del cliente"};
  const sec=document.createElement("section");sec.className="conectores";sec.id="conectores";sec.setAttribute("aria-label","Conectores");
  let abierta=true,detalle=null,estado=null,ocupado=false;
  try{abierta=localStorage.getItem("matick.conectores.abierta")==="1";detalle=localStorage.getItem("matick.conectores.detalle")||null;}catch{}
  const cab=document.createElement("button");cab.type="button";cab.className="con-cabeza";cab.id="con-cabeza";
  cab.innerHTML='<span class="con-titulo">Conectores</span><span class="con-cuenta" id="con-cuenta"></span><span class="con-flecha" aria-hidden="true">›</span>';
  const lista=document.createElement("div");lista.className="con-lista";lista.id="con-lista";lista.setAttribute("role","list");
  cab.setAttribute("aria-controls","con-lista");
  sec.append(cab,lista);
  const el=(tag,cls,txt)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(txt!==undefined)n.textContent=txt;return n;};
  const boton=(txt,cls,fn)=>{const b=el("button","con-boton "+(cls||""),txt);b.type="button";b.disabled=ocupado;b.addEventListener("click",fn);return b;};
  function guardarPref(){try{localStorage.setItem("matick.conectores.abierta",abierta?"1":"0");if(detalle)localStorage.setItem("matick.conectores.detalle",detalle);else localStorage.removeItem("matick.conectores.detalle");}catch{}}
  async function accion(cuerpo,aviso){
    ocupado=true;pintar(true);
    try{const r=await api("/v1/conectores",cuerpo);estado=r;
      if(r.url&&!r.abierto)window.open(r.url,"_blank","noopener");
      if(typeof aviso==="function")aviso(r);else if(aviso)showMessage(aviso);}
    catch(err){showMessage("Conectores: "+err.message);}
    finally{ocupado=false;pintar(true);}
  }
  function filaDetalle(c){
    const box=el("div","con-detalle");box.id="con-det-"+c.id;
    if(c.id==="alexa" || c.id==="google_home"){
      box.append(el("p","con-desc",c.id==="alexa" ? "Alexa aún no está conectada. Para controlar dispositivos, hablar o recibir órdenes se necesitan integraciones y permisos de Amazon." : "Google Home aún no está conectado. Su integración requiere autorización y configuración del servicio de Google Home."));
      return box;
    }
    box.append(el("p","con-desc",c.descripcion));
    box.append(el("p","con-estado-txt",c.conectado?("Conectado"+(c.cuenta?" como "+c.cuenta:"")+(c.desde?" · desde "+c.desde:"")+(c.encendido?"":" · apagado"))
      :c.configurado?"Listo para conectar con tu cuenta.":"Falta registrar tu app de desarrollador (pasos abajo)."));
    if(c.dispositivo&&c.dispositivo.user_code&&!c.conectado){
      const d=el("div","con-codigo");d.append(el("span","","Escribe este código en GitHub:"),el("strong","",c.dispositivo.user_code));
      const a=el("a","con-enlace",c.dispositivo.verification_uri);a.href=c.dispositivo.verification_uri;a.target="_blank";a.rel="noopener";d.append(a);
      if(c.dispositivo.error)d.append(el("small","con-error",c.dispositivo.error));
      box.append(d);
    }
    const acc=el("div","con-acciones");
    if(c.conectado){
      const sw=el("button","tool-switch con-switch");sw.type="button";sw.setAttribute("role","switch");sw.setAttribute("aria-checked",String(!!c.encendido));
      sw.setAttribute("aria-label",(c.encendido?"Apagar ":"Encender ")+c.nombre+" para Matick");sw.disabled=ocupado;sw.append(el("span"));
      sw.addEventListener("click",()=>accion({accion:"encender",id:c.id,valor:!c.encendido},c.encendido?c.nombre+" apagado: Matick no usará sus herramientas.":c.nombre+" encendido."));
      const etq=el("div","con-sw-etq");etq.append(sw,el("span","",c.encendido?"Matick puede usarlo":"Apagado"));
      acc.append(etq,
        boton("Probar","",()=>accion({accion:"probar",id:c.id},r=>showMessage(c.nombre+" responde: "+(r.cuenta||"ok")))),
        boton("Desconectar","con-no",()=>{if(confirm("¿Desconectar "+c.nombre+"? Matick borrará su sesión guardada."))accion({accion:"desconectar",id:c.id},c.nombre+" desconectado.");}));
    }else{
      const b=boton(c.dispositivo&&c.dispositivo.user_code?"Pedir otro código":"Conectar","con-si",()=>accion({accion:"conectar",id:c.id},
        r=>showMessage(r.user_code?"Escribe el código "+r.user_code+" en la página de GitHub que se abrió.":"Abrí "+c.nombre+" en tu navegador: inicia sesión y acepta los permisos.")));
      if(!c.configurado){b.disabled=true;b.title="Primero guarda los datos de tu app";}
      acc.append(b);
    }
    box.append(acc);
    // App de desarrollador: se guarda cifrada con Windows y no se vuelve a mostrar completa.
    const det=el("details","con-config");if(!c.configurado)det.open=true;
    det.append(el("summary","",c.configurado?"App de desarrollador guardada ("+(c.client_id||"…")+") · cambiar":"Registrar tu app de desarrollador"));
    const ol=el("ol","con-guia");(c.guia||[]).forEach(p=>ol.append(el("li","",p)));det.append(ol);
    const red=el("div","con-redirect");
    red.append(el("span","","Dirección de regreso:"),el("code","",c.redirect),
      boton("Copiar","",()=>{navigator.clipboard?.writeText(c.redirect).then(()=>showMessage("Dirección copiada."),()=>showMessage(c.redirect));}));
    det.append(red);
    const form=el("form","con-form");
    (c.campos||[]).forEach(k=>{const l=el("label","",CAMPOS[k]||k);const i=el("input");i.name=k;i.autocomplete="off";i.spellcheck=false;
      i.type=k==="client_secret"?"password":"text";if(c.configurado)i.placeholder="(guardado; escribe para cambiarlo)";l.append(i);form.append(l);});
    const g=boton("Guardar","con-si",()=>{});g.type="submit";form.append(g);
    form.addEventListener("submit",ev=>{ev.preventDefault();const datos={accion:"guardar_app",app:c.app};
      new FormData(form).forEach((v,k)=>{if(String(v).trim())datos[k]=String(v).trim();});
      if(Object.keys(datos).length<3){showMessage("Escribe el "+(CAMPOS[c.campos[0]]||"dato")+".");return;}
      accion(datos,"Guardado cifrado en esta PC. Ahora presiona Conectar.");});
    det.append(form);
    if(c.id==="github"){
      const f2=el("form","con-form");const l=el("label","","Token personal (opcional)");const i=el("input");i.type="password";i.name="token";i.autocomplete="off";l.append(i);
      const b=boton("Usar token","",()=>{});b.type="submit";f2.append(l,b);
      f2.addEventListener("submit",ev=>{ev.preventDefault();if(!i.value.trim())return;const v=i.value.trim();i.value="";
        accion({accion:"token_github",token:v},r=>showMessage("GitHub conectado como "+r.cuenta+"."));});
      det.append(f2);
    }
    box.append(det);
    if(c.herramientas?.length){const h=el("details","con-herr");h.append(el("summary","",c.herramientas.length+" herramientas para Matick"));
      const ul=el("ul","");c.herramientas.forEach(n=>ul.append(el("li","",n)));h.append(ul);box.append(h);}
    return box;
  }
  function pintar(forzar){
    sec.dataset.abierta=String(abierta);cab.setAttribute("aria-expanded",String(abierta));
    const cuenta=sec.querySelector("#con-cuenta");
    // No se repinta solo mientras la persona escribe en un campo o tiene abierto un desplegable.
    if(!forzar&&lista.contains(document.activeElement)&&document.activeElement!==document.body)return;
    const abiertos=new Set([...lista.querySelectorAll("details[open]")].map(d=>d.closest(".con-item")?.dataset.id+"|"+d.className));
    lista.replaceChildren();lista.hidden=!abierta;
    if(!estado){cuenta.textContent="";lista.append(el("p","con-vacio",state.token?"No pude leer los conectores.":"Conecta Matick para ver tus conectores."));return;}
    const items=[...(estado.conectores||[]),{id:"alexa",nombre:"Alexa",icono:"alexa",conectado:false,encendido:false},{id:"google_home",nombre:"Google Home",icono:"google_home",conectado:false,encendido:false}];
    cuenta.textContent=items.filter(c=>c.conectado).length+"/"+items.length;
    items.forEach(c=>{
      const fila=el("div","con-item");fila.setAttribute("role","listitem");fila.dataset.id=c.id;
      fila.dataset.estado=c.conectado?(c.encendido?"conectado":"apagado"):"desconectado";
      const b=el("button","con-fila");b.type="button";b.setAttribute("aria-expanded",String(detalle===c.id));b.setAttribute("aria-controls","con-det-"+c.id);
      const ic=el("span","con-icono");ic.innerHTML=ICONOS[c.icono]||(c.id==="alexa"?"<span aria-hidden=\"true\">🔵</span>":c.id==="google_home"?"<span aria-hidden=\"true\">⌂</span>":"");
      b.append(ic,el("span","con-nombre",c.nombre),el("span","con-punto"));
      b.title=c.conectado?(c.encendido?"Conectado":"Conectado, pero apagado"):"Sin conectar";
      b.addEventListener("click",()=>{detalle=detalle===c.id?null:c.id;guardarPref();pintar(true);});
      fila.append(b);
      if(detalle===c.id){const d=filaDetalle(c);d.querySelectorAll("details").forEach(x=>{if(abiertos.has(c.id+"|"+x.className))x.open=true;});fila.append(d);}
      lista.append(fila);
    });
  }
  window.addEventListener("matick:abrir-drive",async ()=>{
    window.matickMostrarPanel?.();
    window.dispatchEvent(new Event("matick:mostrar-panel"));
    abierta=true; detalle="google_drive"; guardarPref(); pintar(true);
    await leer();
    (lista.querySelector('[data-id="google_drive"]') || sec).scrollIntoView({block:"center"});
  });
  cab.addEventListener("click",()=>{abierta=!abierta;guardarPref();pintar(true);});
  async function leer(){
    if(ocupado)return;
    if(!state.token){estado=null;pintar();return;}
    try{estado=await api("/v1/conectores");}catch{estado=null;}
    pintar();
  }
  function colocar(){
    const ancla=document.getElementById("enlace-movil")||document.getElementById("escritorio-local");
    if(ancla){if(ancla.nextElementSibling!==sec)ancla.after(sec);}
    else{const rb=document.querySelector(".rightbar .right-head");if(rb&&rb.nextElementSibling!==sec)rb.after(sec);}
  }
  colocar();addEventListener("load",()=>setTimeout(colocar,0));setTimeout(colocar,1700);
  pintar(true);leer();
  setInterval(()=>{if(!document.hidden&&abierta)leer();},5000);  // ve al instante cuando GitHub o el navegador terminan de autorizar
  addEventListener("focus",leer);
})();

/* ===== Configuración → Matick Code =====
   Opciones con efecto real (GET/POST /v1/matick-code, guardadas en datos\configuracion\matick-code.json):
   apariencia del código, vista de pasos, estilo de salida, PC despierta, parpadeo, sugerencias, resumen y próximos pasos,
   sitios permitidos del navegador, Morlet Reloj (conectar, iniciar conversaciones, PC despierta) y flujos/permisos. */
const MC_VACIO={tema_codigo:"oscuro",fuente_codigo:"",tamano_codigo:13,vista_pasos:"detallada",estilo_salida:"predeterminado"};
window.matickCode={...MC_VACIO};
function mcAplicarAspecto(a){
  window.matickCode={...window.matickCode,...a};
  const r=document.documentElement;
  r.dataset.mcTemaCodigo=a.tema_codigo==="claro"?"claro":"oscuro";
  r.style.setProperty("--mc-codigo-fuente",(a.fuente_codigo?'"'+a.fuente_codigo+'", ':"")+"Consolas, \"Cascadia Mono\", monospace");
  r.style.setProperty("--mc-codigo-tamano",(Number(a.tamano_codigo)||13)+"px");
  try{localStorage.setItem("matick.code.aspecto",JSON.stringify({tema_codigo:a.tema_codigo,fuente_codigo:a.fuente_codigo,tamano_codigo:a.tamano_codigo,vista_pasos:a.vista_pasos}));}catch{}
}
try{mcAplicarAspecto({...MC_VACIO,...JSON.parse(localStorage.getItem("matick.code.aspecto")||"{}")});}catch{mcAplicarAspecto(MC_VACIO);}
async function mcLeer(){try{const r=await api("/v1/matick-code");mcAplicarAspecto(r.ajustes);return r;}catch{return null;}}
(function mcEsperarToken(){if(state.token)mcLeer();else setTimeout(mcEsperarToken,1500);})();

function renderMatickCode(body){
  const el=(tag,cls,txt)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(txt!==undefined)n.textContent=txt;return n;};
  const aviso=el("p","hint mc-estado","Leyendo las opciones de Matick Code…");aviso.setAttribute("role","status");aviso.setAttribute("aria-live","polite");
  body.append(aviso);
  let datos=null,guardando=Promise.resolve();
  async function guardar(cambios,texto){
    guardando=guardando.then(async()=>{
      try{datos=await api("/v1/matick-code",cambios);mcAplicarAspecto(datos.ajustes);aviso.textContent=texto||"Guardado.";pintarReal();}
      catch(err){aviso.textContent="No se guardó: "+err.message;showMessage("Matick Code: "+err.message);dibujar();}
    });
    return guardando;
  }
  const tarjeta=(titulo,nota)=>{const c=el("div","settings-card mc-card");c.append(el("div","settings-group-title",titulo));if(nota)c.append(el("p","hint",nota));body.append(c);return c;};
  const fila=(card,titulo,detalle,control)=>{const f=el("div","setting-row mc-fila");const t=el("div","mc-copia");t.append(el("strong","",titulo));if(detalle)t.append(el("small","",detalle));f.append(t,control);card.append(f);return f;};
  const interruptor=(clave,titulo,detalle,card,textoOn,textoOff)=>{
    const b=el("button","tool-switch");b.type="button";b.setAttribute("role","switch");b.append(el("span"));
    b.setAttribute("aria-checked",String(!!datos.ajustes[clave]));b.setAttribute("aria-label",titulo);
    b.addEventListener("click",()=>{const v=b.getAttribute("aria-checked")!=="true";b.setAttribute("aria-checked",String(v));
      guardar({[clave]:v},v?(textoOn||titulo+": activado."):(textoOff||titulo+": desactivado."));});
    return fila(card,titulo,detalle,b);
  };
  const selector=(clave,titulo,detalle,card,opciones)=>{
    const s=el("select","mc-select");s.setAttribute("aria-label",titulo);
    opciones.forEach(([v,t])=>{const o=el("option","",t);o.value=v;s.append(o);});s.value=String(datos.ajustes[clave]);
    s.addEventListener("change",()=>guardar({[clave]:s.value},titulo+": "+s.selectedOptions[0].textContent+"."));
    return fila(card,titulo,detalle,s);
  };
  let realNodos={};
  let carpetaProyecto="";
  function pintarReal(){
    if(!datos)return;const r=datos.real||{};
    if(realNodos.despierta)realNodos.despierta.textContent=r.despierta?"Ahora: la PC se mantiene activa ("+r.motivo+")."+(r.bateria?" Estás con batería.":""):
      "Ahora: la PC puede dormir con normalidad."+(r.bateria?" Estás con batería.":"");
    if(realNodos.reloj)realNodos.reloj.textContent=(r.reloj_escuchando?"El enlace con el teléfono está escuchando":"El enlace con el teléfono está apagado")+" · "+(r.telefonos||0)+" teléfono(s) emparejado(s).";
    if(realNodos.modo)realNodos.modo.textContent="Modo de aprobación actual: "+({ask:"Pedir aprobación",smart:"Aprobar por mí",automatic:"Ejecutar automáticamente",full:"Acceso completo"}[r.modo_aprobacion]||r.modo_aprobacion)+".";
  }
  function dibujar(){
    [...body.querySelectorAll(".mc-card")].forEach(n=>n.remove());realNodos={};
    if(!datos)return;
    const terminal=tarjeta("Consola de Matick Code","Matick Code v2.0 nativo (Matick Code.exe) en español mexicano, PowerShell 7 y CMD en pestañas. Shift+Tab cambia modo de permisos · Ctrl+` muestra u oculta.");
    const proyecto=el("input","mc-texto");proyecto.type="text";proyecto.placeholder="C:\\IA\\Matick Studio LM";proyecto.value=carpetaProyecto;proyecto.autocomplete="off";proyecto.spellcheck=false;
    proyecto.setAttribute("aria-label","Carpeta del proyecto");
    proyecto.addEventListener("input",()=>{carpetaProyecto=proyecto.value;});
    fila(terminal,"Carpeta del proyecto","Matick Code trabajará desde esta carpeta. Vacía = C:\\IA\\Matick Studio LM.",proyecto);
    const modeloCli=el("p","hint mc-real");
    const filaModelo=state.models.find(item=>item.key===state.selected);
    modeloCli.textContent=state.selected?"Modelo seleccionado: "+(filaModelo?.name||state.selected):"Sin modelo seleccionado; Matick Code tomará el primero disponible.";
    terminal.append(modeloCli);
    const estadoTerminal=el("p","hint mc-estado","Matick Code v2.0 sincroniza tu modelo y modo de permisos; usa /ayuda, /deshacer, /mcp y los 8 lenguajes.");
    estadoTerminal.setAttribute("role","status");estadoTerminal.setAttribute("aria-live","polite");terminal.append(estadoTerminal);
    const accionesTerminal=el("div","settings-actions mc-consola-acciones");
    const elegirProyecto=el("button","ghost","Elegir carpeta");elegirProyecto.type="button";
    const ventanaAparte=el("button","ghost","Ventana aparte");ventanaAparte.type="button";ventanaAparte.title="Abre Matick Code en una ventana de consola de Windows separada";
    const abrirTerminal=el("button","primary","Abrir Matick Code");abrirTerminal.type="button";
    abrirTerminal.addEventListener("click",()=>{
      carpetaProyecto=proyecto.value.trim();
      try{
        if(!window.matickConsola)throw new Error("el panel de consola no cargó; recarga Matick (Ctrl+R).");
        window.matickConsola.abrir({token:state.token,tipo:"matick",directorio:carpetaProyecto,modelo:state.selected||""});
        estadoTerminal.textContent="Consola abierta"+(carpetaProyecto?" en "+carpetaProyecto:" en C:\\IA\\Matick Studio LM")+". Ctrl+` la muestra u oculta.";
      }catch(err){estadoTerminal.textContent="No se pudo abrir la consola: "+err.message;showMessage("Matick Code: "+err.message);}
    });
    elegirProyecto.addEventListener("click",async()=>{
      elegirProyecto.disabled=abrirTerminal.disabled=true;estadoTerminal.textContent="Abriendo el selector de carpetas de Windows.";
      try{
        const r=await api("/v1/matick-code",{accion:"cli_elegir_proyecto"});
        if(r.cancelled||!r.directory){estadoTerminal.textContent="No se seleccionó una carpeta.";return;}
        carpetaProyecto=r.directory;proyecto.value=carpetaProyecto;estadoTerminal.textContent="Carpeta lista: "+carpetaProyecto;
      }catch(err){estadoTerminal.textContent="No se pudo elegir la carpeta: "+err.message;showMessage("Matick Code: "+err.message);}
      finally{elegirProyecto.disabled=abrirTerminal.disabled=false;}
    });
    ventanaAparte.addEventListener("click",async()=>{
      carpetaProyecto=proyecto.value.trim()||"C:\\IA\\Matick Studio LM";
      elegirProyecto.disabled=ventanaAparte.disabled=true;estadoTerminal.textContent="Iniciando Matick Code en ventana aparte.";
      try{
        const r=await api("/v1/matick-code",{accion:"cli_abrir_terminal",directory:carpetaProyecto,model:state.selected||""});
        estadoTerminal.textContent="Ventana de Matick Code abierta en "+r.directory+".";
      }catch(err){estadoTerminal.textContent="No se pudo abrir la ventana aparte: "+err.message;showMessage("Matick Code: "+err.message);}
      finally{elegirProyecto.disabled=ventanaAparte.disabled=false;}
    });
    accionesTerminal.append(elegirProyecto,ventanaAparte,abrirTerminal);terminal.append(accionesTerminal);
    // Apariencia y vista
    const ap=tarjeta("Apariencia del código y vista","Se aplica al instante en los bloques de código, la salida de comandos y los pasos de Trabajo.");
    selector("tema_codigo","Tema del código","Colores de los bloques de código y la salida de la terminal.",ap,[["oscuro","Matick oscuro"],["claro","Matick claro"]]);
    const fuente=el("input","mc-texto");fuente.type="text";fuente.maxLength=60;fuente.placeholder="p. ej. JetBrains Mono";fuente.value=datos.ajustes.fuente_codigo||"";fuente.setAttribute("aria-label","Fuente de código");
    fuente.addEventListener("change",()=>guardar({fuente_codigo:fuente.value},fuente.value?"Fuente de código: "+fuente.value+" (si está instalada en Windows).":"Fuente de código: la predeterminada (Consolas)."));
    fila(ap,"Fuente de código","Una fuente monoespaciada instalada en Windows. Vacío = Consolas.",fuente);
    const tam=el("div","mc-rango");const rango=el("input");rango.type="range";rango.min="10";rango.max="22";rango.step="1";rango.value=String(datos.ajustes.tamano_codigo);rango.setAttribute("aria-label","Tamaño de fuente del código");
    const salida=el("output","",rango.value+" px");tam.append(rango,salida);
    rango.addEventListener("input",()=>{salida.textContent=rango.value+" px";mcAplicarAspecto({...window.matickCode,tamano_codigo:Number(rango.value)});});
    rango.addEventListener("change",()=>guardar({tamano_codigo:Number(rango.value)},"Tamaño del código: "+rango.value+" px."));
    fila(ap,"Tamaño de fuente del código","Bloques de código, diffs, salida de comandos y terminal.",tam);
    const muestra=el("pre","md-code mc-muestra");muestra.dataset.lang="py";const cod=el("code","","def saludar(nombre):\n    return f\"Hola, {nombre}!\"");muestra.append(cod);
    const wrap=el("div","md mc-muestra-wrap");wrap.append(muestra);ap.append(wrap);
    selector("vista_pasos","Vista de pasos en Trabajo","Detallada deja abiertos los pasos y su salida; Compacta los muestra plegados.",ap,[["detallada","Detallada"],["compacta","Compacta"]]);
    selector("estilo_salida","Estilo de salida","Cómo estructura Matick sus respuestas en Chat y Trabajo.",ap,
      [["predeterminado","Predeterminado"],["explicativo","Explicativo (dice por qué)"],["breve","Breve"],["aprendizaje","Aprendizaje (te deja partes por hacer)"]]);
    // Sesiones
    const se=tarjeta("Sesiones");
    interruptor("mantener_activa","Mantener la PC activa mientras Matick trabaja","Windows no entra en reposo mientras Matick responde. La pantalla sí puede apagarse.",se);
    interruptor("activa_con_bateria","Mantener activa con batería","Si está apagado, en batería la PC puede dormir aunque Matick trabaje.",se);
    realNodos.despierta=el("p","hint mc-real");se.append(realNodos.despierta);
    interruptor("parpadear","Llamar la atención al terminar","Si Matick no está al frente, su botón parpadea en la barra de tareas cuando termina o necesita tu permiso.",se);
    interruptor("sugerencias","Sugerencias de prompts","Después de cada respuesta, el modelo cargado sugiere tu siguiente mensaje (tarda unos segundos y usa la GPU).",se);
    interruptor("resumen_pasos","Resumen y próximos pasos","Al terminar en Trabajo, Matick cierra con un resumen breve y los siguientes pasos.",se);
    // Navegador y control remoto
    const na=tarjeta("Navegador interno y Morlet Reloj");
    const sitios=el("textarea","mc-sitios");sitios.rows=3;sitios.placeholder="github.com\nyoutube.com";sitios.value=(datos.ajustes.sitios_permitidos||[]).join("\n");sitios.setAttribute("aria-label","Sitios permitidos");
    const gs=el("button","ghost","Guardar sitios");gs.type="button";
    gs.addEventListener("click",()=>guardar({sitios_permitidos:sitios.value},"Sitios permitidos guardados."));
    const caja=el("div","mc-sitios-caja");caja.append(sitios,gs);
    fila(na,"Sitios permitidos","Matick abre estos sitios en el navegador interno sin pedirte permiso, aun en «Pedir aprobación». Uno por línea.",caja);
    interruptor("reloj_conectar","Conectar Morlet Reloj","Enciende el enlace por la red de casa para que tu teléfono use Matick. Apagado, el teléfono no puede entrar.",na);
    interruptor("reloj_inicia_conversaciones","Permitir que el teléfono inicie conversaciones","Morlet Reloj puede escribirle a Matick y usar sus herramientas según tus permisos.",na);
    interruptor("reloj_mantener_activa","Mantener la PC activa para Morlet Reloj","Mientras un teléfono emparejado use el enlace (últimos 2 min), la PC no se duerme.",na);
    realNodos.reloj=el("p","hint mc-real");na.append(realNodos.reloj);
    const disp=el("button","ghost","Ver teléfonos conectados");disp.type="button";
    disp.addEventListener("click",()=>{document.querySelector(".rightbar")?.classList.remove("collapsed");document.getElementById("enlace-movil")?.scrollIntoView({behavior:"smooth",block:"center"});showMessage("Tus teléfonos están en la tarjeta «Morlet Reloj» del Panel de Matick.");});
    const acc=el("div","settings-actions");acc.append(disp);na.append(acc);
    // Flujos
    const fl=tarjeta("Flujos y permisos");
    interruptor("flujos_paralelos","Flujos con varios agentes","En Trabajo, Matick puede delegar partes de la tarea en sus Sub-Agentes. Usa más tiempo y memoria.",fl);
    interruptor("permitir_acceso_completo","Permitir «Acceso completo»","Si lo apagas, el modo Acceso completo deja de estar disponible y Matick pasa a «Ejecutar automáticamente».",fl,
      "Acceso completo permitido.","Acceso completo desactivado: Matick usa «Ejecutar automáticamente».");
    realNodos.modo=el("p","hint mc-real");fl.append(realNodos.modo);
    fl.append(el("p","hint","Matick no usa ramas de Git ni worktrees, así que «Prefijo de rama» y «Ubicación del worktree» no aplican aquí."));
    pintarReal();
  }
  mcLeer().then(r=>{if(!r){aviso.textContent=state.token?"No pude leer las opciones de Matick Code.":"Conecta Matick para ver estas opciones.";return;}
    datos=r;aviso.textContent="Los cambios se guardan solos y se aplican al momento.";dibujar();});
}

/* Sugerencia de prompt después de cada respuesta (si está activada en Matick Code). */
(()=>{
  const chip=document.createElement("button");chip.type="button";chip.className="mc-sugerencia";chip.hidden=true;
  chip.title="Usar esta sugerencia";
  chip.addEventListener("click",()=>{const p=$("prompt");p.value=chip.dataset.texto||"";p.focus();chip.hidden=true;});
  const colocar=()=>{const f=$("chat-form");if(f&&chip.nextElementSibling!==f)f.before(chip);};
  colocar();setTimeout(colocar,1500);
  window.addEventListener("matick:work-start",()=>{chip.hidden=true;});
  window.addEventListener("matick:assistant-message",async ev=>{
    chip.hidden=true;
    try{
      const r=await api("/v1/matick-code");if(!r.ajustes?.sugerencias)return;
      const usuario=[...state.chat].reverse().find(m=>m.role==="user")?.content||"";
      const s=await api("/v1/sugerencia",{usuario:String(usuario).slice(0,1500),respuesta:String(ev.detail?.text||"").slice(0,2500)});
      if(s.sugerencia&&!$("prompt").value.trim()){chip.dataset.texto=s.sugerencia;chip.textContent="💡 "+s.sugerencia;chip.hidden=false;colocar();bajarSiSigue($("conversation"));}
    }catch{}
  });
})();


/* Ubicación puntual de Windows: sin seguimiento ni envío a servicios externos. */
(()=>{
  const boton=$("ubicacion-btn"),panel=$("ubicacion-panel"),estado=$("ubicacion-estado"),datos=$("ubicacion-datos");
  if(!boton||!panel)return;
  const actualizar=$("ubicacion-actualizar"),borrar=$("ubicacion-borrar"),cerrar=$("ubicacion-cerrar");
  let ocupado=false;
  function abrir(si){panel.hidden=!si;boton.setAttribute("aria-expanded",String(si));if(!si)boton.focus();}
  async function consultar(){
    if(ocupado)return;
    if(!state.token){estado.textContent="Conecta Matick para consultar la ubicación de Windows.";return;}
    ocupado=true;actualizar.disabled=borrar.disabled=true;estado.textContent="Consultando ubicación en Windows…";datos.hidden=true;
    try{
      const r=await api("/v1/ubicacion",{accion:"obtener"});
      if(!Number.isFinite(r.latitud)||!Number.isFinite(r.longitud))throw new Error("Windows no devolvió coordenadas válidas.");
      $("ubicacion-coordenadas").textContent=r.latitud.toFixed(5)+", "+r.longitud.toFixed(5);
      $("ubicacion-precision").textContent=Number.isFinite(r.precision_m)?"Precisión aproximada: ±"+Math.round(r.precision_m).toLocaleString("es-MX")+" m":"Precisión no disponible";
      $("ubicacion-hora").textContent="Lectura de Windows · "+new Date(r.fecha).toLocaleTimeString("es-MX",{hour:"numeric",minute:"2-digit"});
      estado.textContent="Ubicación disponible";datos.hidden=false;
    }catch(e){estado.textContent=e.message||"No se pudo consultar la ubicación de Windows.";}
    finally{ocupado=false;actualizar.disabled=borrar.disabled=false;}
  }
  boton.addEventListener("click",()=>{const mostrar=panel.hidden;abrir(mostrar);if(mostrar)consultar();});
  actualizar.addEventListener("click",consultar);
  borrar.addEventListener("click",async()=>{
    if(ocupado)return;ocupado=true;borrar.disabled=true;
    try{await api("/v1/ubicacion",{accion:"borrar"});datos.hidden=true;estado.textContent="Lectura borrada de la memoria de Matick.";}
    catch(e){estado.textContent=e.message||"No se pudo borrar la lectura.";}
    finally{ocupado=false;borrar.disabled=false;}
  });
  cerrar.addEventListener("click",()=>abrir(false));
  document.addEventListener("keydown",e=>{if(e.key==="Escape"&&!panel.hidden){e.stopPropagation();abrir(false);}});
  document.addEventListener("click",e=>{if(!panel.hidden&&!e.target.closest(".ubicacion-control"))abrir(false);});
})();


/* Firma y tarjetas del panel: controles discretos, preferencias locales. */
(()=>{
  const firma=$("morlet-firma"),acerca=$("morlet-acerca"),cerrar=$("morlet-acerca-cerrar");
  function abrir(e){e.preventDefault();if(!acerca.open)acerca.showModal();}
  firma?.addEventListener("contextmenu",abrir);
  firma?.addEventListener("keydown",e=>{if(e.key==="ContextMenu"||(e.shiftKey&&e.key==="F10"))abrir(e);});
  cerrar?.addEventListener("click",()=>acerca.close());
  acerca?.addEventListener("click",e=>{if(e.target===acerca)acerca.close();});
  function preparar(id,cabeza,nombre){
    const card=$(id);if(!card||card.dataset.compactadoPreparado)return;
    const head=card.querySelector(cabeza);if(!head)return;
    card.dataset.compactadoPreparado="1";
    const boton=document.createElement("button");boton.type="button";boton.className="panel-compactar";
    let compacto=true;try{compacto=localStorage.getItem("matick-panel-compacto-"+id)!=="0";}catch{}
    function pintar(){card.classList.toggle("panel-compacto",compacto);boton.textContent=compacto?"⌄":"⌃";
      boton.title=(compacto?"Expandir ":"Compactar ")+nombre;boton.setAttribute("aria-label",boton.title);boton.setAttribute("aria-expanded",String(!compacto));}
    boton.addEventListener("click",()=>{compacto=!compacto;try{localStorage.setItem("matick-panel-compacto-"+id,compacto?"1":"0");}catch{}pintar();window.dispatchEvent(new Event("resize"));});
    head.append(boton);pintar();
  }
  function iniciar(){preparar("escritorio-local",".el-cabecera","Escritorio Local");preparar("enlace-movil",".em-cabeza","Morlet Reloj");}
  iniciar();const panel=document.querySelector(".rightbar");if(panel)new MutationObserver(iniciar).observe(panel,{childList:true,subtree:true});
})();

const talPanel = document.getElementById("tal-panel");
const TAL_CHAT_KEY = "matick-tal-ia-chat-v1";
let talCodeHistory = [];
const talHistorialPorModo = new Map();
let talUiMessages = [];
try {
  talUiMessages = JSON.parse(localStorage.getItem(TAL_CHAT_KEY) || "[]");
  if (!Array.isArray(talUiMessages)) talUiMessages = [];
} catch { talUiMessages = []; }

function guardarTalChat() {
  try {
    localStorage.setItem(TAL_CHAT_KEY, JSON.stringify(talUiMessages.slice(-120)));
  } catch {}
}

function pintarTalChat() {
  const feed = document.getElementById("tal-chat-feed");
  if (!feed) return;
  feed.replaceChildren();
  if (!talUiMessages.length) {
    const w = document.createElement("div");
    w.className = "tal-msg assistant";
    const h = document.createElement("div");
    h.className = "tal-msg-head";
    h.textContent = "TAL";
    const b = document.createElement("div");
    b.className = "tal-msg-body md chat-answer-body";
    b.innerHTML = markdownAHtml(
      "¡Qué onda, Morlet! Soy **Tal v3**, tu IA propia integrada en Matick Studio LM.\n\n" +
      "- Dime con pocas palabras qué necesitas (revisar tu PC/GPU, buscar en internet, crear un PDF, buscar archivos, ver objetivos, juegos o tu teléfono) y por dentro armo el plan completo.\n" +
      "- Por fuera te respondo claro y sencillo. Puedes correrme en **GPU RTX 5060**, **NPU Intel AI Boost (0 VRAM)** o **CPU**."
    );
    w.append(h, b);
    feed.append(w);
    return;
  }
  for (const m of talUiMessages) {
    const box = document.createElement("div");
    box.className = "tal-msg " + (m.role === "user" ? "user" : "assistant");
    const head = document.createElement("div");
    head.className = "tal-msg-head";
    head.textContent = m.role === "user" ? "MORLET" : (m.meta || "TAL");
    const body = document.createElement("div");
    body.className = "tal-msg-body md chat-answer-body";
    if (m.role === "assistant") {
      body.innerHTML = markdownAHtml(String(m.content || ""));
    } else {
      body.textContent = String(m.content || "");
    }
    box.append(head, body);
    if (m.role === "assistant" && m.plan && typeof m.plan === "object") {
      const det = document.createElement("details");
      det.className = "tal-plan-details";
      const sum = document.createElement("summary");
      sum.textContent = `⚙️ Plan interno de Tal · ${m.plan.modulo || "chat"} (${m.plan.origen_plan || "Tal.gguf"})`;
      const ul = document.createElement("ul");
      ul.className = "tal-plan-list";
      const pasos = Array.isArray(m.plan.pasos_internos) ? m.plan.pasos_internos : [];
      for (const paso of pasos) {
        const li = document.createElement("li");
        li.textContent = String(paso);
        ul.append(li);
      }
      det.append(sum, ul);
      box.append(det);
    }
    feed.append(box);
  }
  feed.scrollTop = feed.scrollHeight;
}

function agregarMensajeTal(role, content, meta = "", plan = null) {
  talUiMessages.push({ role, content: String(content || ""), meta, plan, t: Date.now() });
  guardarTalChat();
  pintarTalChat();
  const salidaSr = document.getElementById("tal-respuesta");
  if (salidaSr) salidaSr.textContent = (meta ? `${meta}\n\n` : "") + String(content || "");
}

function actualizarEncabezadoTal() {
  const profesor = (state.models || []).find(m => m.chat_supported !== false && Array.isArray(m.loaded_instances) && m.loaded_instances.length);
  const v5Tal = (state.models || []).find(m => String(m.relative_path || "").toLowerCase().includes("matick-gemma-4-e2b-mexicano-v5-tal") || String(m.name || "").toLowerCase().includes("v5-tal"));
  const btnCargar = document.getElementById("tal-cargar-it");
  if (btnCargar) {
    const yaCargado = profesor && v5Tal && profesor.key === v5Tal.key;
    btnCargar.textContent = yaCargado ? "● Motor de Tal Code listo" : "⚡ Preparar motor de Tal Code";
    btnCargar.disabled = Boolean(yaCargado);
  }
  const etiqueta = profesor
    ? "Tal · 14.57M params FP32 · Gemma reservado para Tal Code"
    : "Tal · 14.57M params FP32 · Conversación independiente";
  const info = document.getElementById("tal-profesor");
  if (info) info.textContent = etiqueta;
}

function fijarInertModalTal(activo) {
  for (const sel of [".shell", ".v-barra", ".v-tabs", ".v-hoja", ".v-cajon"]) {
    document.querySelectorAll(sel).forEach(el => {
      if (activo) el.setAttribute("inert", "");
      else el.removeAttribute("inert");
    });
  }
}

function abrirTalPanel() {
  actualizarEncabezadoTal();
  pintarTalChat();
  if (talPanel && !talPanel.open) {
    fijarInertModalTal(true);
    talPanel.showModal();
  }
  document.getElementById("tal-pregunta")?.focus();
}

function cerrarTalPanel() {
  fijarInertModalTal(false);
  if (talPanel?.open) talPanel.close();
}

talPanel?.addEventListener("close", () => {
  fijarInertModalTal(false);
});

document.getElementById("abrir-tal")?.addEventListener("click", abrirTalPanel);
document.getElementById("cerrar-tal")?.addEventListener("click", cerrarTalPanel);

document.querySelectorAll(".tal-mode-tab").forEach(tab => {
  tab.addEventListener("click", () => {
    const modo = tab.dataset.modo || "codigo";
    const sel = $("tal-modo");
    if (sel) sel.value = modo;
    document.querySelectorAll(".tal-mode-tab").forEach(t => {
      const activo = t === tab;
      t.classList.toggle("active", activo);
      t.setAttribute("aria-selected", String(activo));
    });
  });
});

document.querySelectorAll(".tal-quick-btn").forEach(btn => {
  btn.addEventListener("click", () => {
    const caja = document.getElementById("tal-pregunta");
    if (!caja) return;
    caja.value = btn.dataset.prompt || "";
    caja.focus();
  });
});

document.getElementById("tal-wav-btn")?.addEventListener("click", () => $("tal-wav").click());
document.getElementById("tal-wav")?.addEventListener("change", async event => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  try {
    if (file.size > 1950000) throw new Error("El WAV excede el límite de tamaño.");
    const url = await leerImagenTal(file);
    const datos = await api("/v1/tal/chat", {modo:"chat", audio_numeral:url.split(",")[1]});
    agregarMensajeTal("assistant", datos.respuesta, "Tal · Audio");
  } catch (error) {
    agregarMensajeTal("assistant", error.message, "Tal · Audio");
  }
});

document.getElementById("tal-adjuntar-btn")?.addEventListener("click", () => {
  document.getElementById("tal-imagenes")?.click();
});

document.getElementById("tal-limpiar-chat")?.addEventListener("click", () => {
  talUiMessages = [];
  talCodeHistory = [];
  talHistorialPorModo.clear();
  guardarTalChat();
  pintarTalChat();
});

document.getElementById("tal-autorreparar")?.addEventListener("click", async () => {
  const boton = document.getElementById("tal-autorreparar");
  const progBox = document.getElementById("tal-progress-box");
  const progTxt = document.getElementById("tal-progress-text");
  if (boton) boton.disabled = true;
  try {
    if (progBox) progBox.hidden = false;
    let trabajo = await api("/v1/tal/chat", { modo: "autorreparar", accion: "optimizar" });
    if (trabajo.ocupado) {
      agregarMensajeTal("assistant", `Ya hay un proceso de Tal en curso (${trabajo.profesor || "modelo profesor"}).`, "Tal · AUTORREPARACIÓN");
      return;
    }
    while (trabajo.estado === "ejecutando") {
      const progreso = {
        profesor: `El modelo profesor está creando y corrigiendo ejemplos: ${trabajo.completadas || 0} de ${trabajo.total || 103}.`,
        entrenamiento: `Tal está aprendiendo de ejemplos revisados en la RTX 5060 (${trabajo.ejemplos || 0} listos)…`,
        verificacion: "La IA compara a ciegas el significado, la ortografía y la gramática de Tal…",
        publicacion: "La mejora pasó la evaluación; actualizando los archivos activos de Tal…",
      };
      if (progTxt) progTxt.textContent = progreso[trabajo.fase] || "Autorreparación IA de Tal en curso…";
      await new Promise(resolve => setTimeout(resolve, 1500));
      trabajo = await api("/v1/tal/chat", { modo: "estado", job_id: trabajo.id });
    }
    agregarMensajeTal(
      "assistant",
      trabajo.respuesta || trabajo.error || "La autorreparación terminó sin un resultado final.",
      "Tal · AUTORREPARACIÓN"
    );
  } catch (error) {
    agregarMensajeTal("assistant", error.message, "Tal · AUTORREPARACIÓN");
  } finally {
    if (progBox) progBox.hidden = true;
    if (boton) boton.disabled = false;
  }
});

document.getElementById("tal-cargar-it")?.addEventListener("click", async () => {
  const btn = document.getElementById("tal-cargar-it");
  const v5Tal = (state.models || []).find(m => String(m.relative_path || "").toLowerCase().includes("matick-gemma-4-e2b-mexicano-v5-tal") || String(m.name || "").toLowerCase().includes("v5-tal"));
  if (!v5Tal) {
    agregarMensajeTal("assistant", "No encontré `Matick-Gemma-4-E2B-Mexicano-v5-Tal-Q5_K_M.gguf` en el catálogo; actualiza la lista de modelos.", "Tal · SISTEMA");
    return;
  }
  if (btn) btn.disabled = true;
  try {
    await cargarModeloDesdeMenu(v5Tal.key);
    actualizarEncabezadoTal();
    agregarMensajeTal("assistant", "Listo: cargué **`Matick-Gemma-4-E2B-Mexicano-v5-Tal-Q5_K_M.gguf`** (`Q5_K_M`, 3.37 GiB + proyector visual `mmproj-BF16`) como motor de Matick Studio LM. Cabe sobrado en los 8 GB de tu RTX 5060.", "MATICK GEMMA 4 E2B MEXICANO V5 - TAL (Q5)");
  } catch (err) {
    agregarMensajeTal("assistant", "No se pudo cargar `Matick-Gemma-4-E2B-Mexicano-v5-Tal-Q5_K_M`: " + err.message, "Tal · ERROR");
  } finally {
    actualizarEncabezadoTal();
  }
});

function validarImagenesTal(archivos) {
  if(archivos.length>4)return "Adjunta como máximo 4 imágenes.";
  if(archivos.some(file=>!["image/png","image/jpeg"].includes(file.type)))return "Solo se admiten imágenes PNG o JPEG.";
  if(archivos.reduce((total,file)=>total+file.size,0)>10*1024*1024)return "Las imágenes no pueden superar 10 MiB en total.";
  return "";
}
function leerImagenTal(archivo) {
  return new Promise((resolve,reject)=>{
    const lector=new FileReader();
    lector.onload=()=>typeof lector.result==="string"?resolve(lector.result):reject(new Error("No pude leer una imagen adjunta."));
    lector.onerror=()=>reject(lector.error||new Error("No pude leer una imagen adjunta."));
    lector.readAsDataURL(archivo);
  });
}
document.getElementById("tal-imagenes")?.addEventListener("change",event=>{
  const archivos=Array.from(event.currentTarget.files||[]);
  const estado=$("tal-imagenes-estado");
  if(!estado)return;
  const error=validarImagenesTal(archivos);
  estado.textContent=error|| (archivos.length?archivos.map(file=>file.name).join(" · "):"Sin imágenes adjuntas.");
});

document.getElementById("tal-pregunta")?.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    document.getElementById("tal-form")?.requestSubmit();
  }
});

document.getElementById("tal-form")?.addEventListener("submit", async event => {
  event.preventDefault();
  const boton = event.currentTarget.querySelector('button[type="submit"]');
  if (boton.disabled) return;
  const caja = document.getElementById("tal-pregunta");
  const pregunta = (caja?.value || "").trim();
  if (!pregunta) return;
  const progBox = document.getElementById("tal-progress-box");
  const progTxt = document.getElementById("tal-progress-text");
  boton.disabled = true;
  try {
    const modo = $("tal-modo")?.value || "neuronal";
    const archivos = Array.from($("tal-imagenes")?.files || []);
    const errorImagenes = validarImagenesTal(archivos);
    if (errorImagenes) throw new Error(errorImagenes);
    const imagenes = await Promise.all(archivos.map(leerImagenTal));
    const etiquetaImg = archivos.length ? ` [🖼 ${archivos.map(f => f.name).join(", ")}]` : "";
    agregarMensajeTal("user", pregunta + etiquetaImg);
    if (caja) caja.value = "";
    if ($("tal-imagenes")) $("tal-imagenes").value = "";
    if ($("tal-imagenes-estado")) $("tal-imagenes-estado").textContent = "Sin imágenes adjuntas.";
    const historialTal = talHistorialPorModo.get(modo) || [];
    const dispositivo = document.getElementById("tal-dispositivo")?.value || "auto";
    const solicitud = { pregunta, modo, imagenes, messages: historialTal, dispositivo };
    if (progBox && progTxt) {
      progBox.hidden = false;
      progTxt.textContent = modo === "codigo"
        ? "Tal Code está explorando la tarea con las herramientas de Trabajo…"
        : dispositivo === "npu"
          ? "Tal está pensando en la NPU Intel AI Boost (0 VRAM)…"
          : "Tal está interpretando tu petición y generando respuesta clara…";
    }
    if (modo === "codigo") {
      solicitud.messages = talCodeHistory;
    }
    const datos = await api("/v1/tal/chat", solicitud);
    const respuesta = typeof datos.content === "string" ? datos.content : datos.respuesta;
    if (typeof respuesta !== "string" || !respuesta.trim()) throw new Error("Tal no devolvió una respuesta de texto.");
    if (modo === "codigo") {
      talCodeHistory = [...talCodeHistory, { role: "user", content: pregunta }, { role: "assistant", content: respuesta }].slice(-64);
    }
    if (modo !== "codigo") {
      talHistorialPorModo.set(modo, [...historialTal, {role:"user",content:pregunta}, {role:"assistant",content:respuesta}].slice(-32));
    }
    const herramientas = Array.isArray(datos.herramientas_usadas) && datos.herramientas_usadas.length
      ? ` · 🛠 ${datos.herramientas_usadas.join(", ")}`
      : "";
    const meta = modo === "codigo"
      ? `TAL CODE · ${datos.profesor || "Trabajo"}${herramientas}`
      : `${datos.motor || "TAL"}${herramientas}`;
    agregarMensajeTal("assistant", respuesta, meta, datos.plan_interno || null);
  } catch (error) {
    agregarMensajeTal("assistant", "No se pudo consultar a Tal: " + error.message, "Tal · AVISO");
  } finally {
    if (progBox) progBox.hidden = true;
    boton.disabled = false;
  }
});

for (const [id, modo] of [["tal-carpeta","carpeta"],["tal-codigo-entrenar","entrenar"]]) {
  $(id)?.addEventListener("click", async () => {
    const btn = $(id);
    const progBox = document.getElementById("tal-progress-box");
    const progTxt = document.getElementById("tal-progress-text");
    btn.disabled = true;
    try {
      if (progBox && progTxt) {
        progBox.hidden = false;
        progTxt.textContent = modo === "entrenar" ? "Entrenando checkpoint FP32 en la RTX 5060…" : "Abriendo carpeta de Tal IA…";
      }
      const datos = await api("/v1/tal/chat", {modo});
      agregarMensajeTal("assistant", datos.respuesta || "Acción completada.", "Tal · ENTRENAMIENTO GPU");
    } catch (error) {
      agregarMensajeTal("assistant", error.message, "Tal · ERROR");
    } finally {
      if (progBox) progBox.hidden = true;
      btn.disabled = false;
    }
  });
}
document.getElementById("tal-entrenar-objetivo")?.addEventListener("click",async()=>{
  const cantidad=Number(document.getElementById("tal-ejemplos")?.value||103);
  try{
    await api("/v1/objetivo",{
      accion:"crear",
      objetivo:"Entrenar continuamente a Tal con datos reales en español mexicano, buscando fuentes actuales, verificando ortografía y semántica, y generando nuevos checkpoints.",
      tipo:"entrenamiento_tal",
      continuo:true,
      prioridad:20,
      metadata:{
        cantidad,
        investigacion:true,
        consulta:"entrenamiento de español mexicano, precisión factual, ortografía, semántica y seguridad para modelos locales",
        plataformas:["web","wikipedia","noticias"],
        region:"mx-es",
      },
    });
    agregarMensajeTal("assistant","Objetivo persistente iniciado: buscaré datos reales en español, guardaré fuentes verificadas y supervisaré el entrenamiento continuo de TAL sin reemplazar la semilla ni el modelo profesor.", "Tal · ENTRENAMIENTO CONTINUO");
  }catch(error){
    agregarMensajeTal("assistant","No pude iniciar el objetivo continuo de TAL: "+error.message,"Tal · ERROR");
  }
});
document.getElementById("tal-entrenar")?.addEventListener("click",async event=>{
  const boton=event.currentTarget;
  const progBox = document.getElementById("tal-progress-box");
  const progTxt = document.getElementById("tal-progress-text");
  if(boton.disabled)return;
  boton.disabled=true;
  try{
    if (progBox) progBox.hidden = false;
    const cantidad = Number(document.getElementById("tal-ejemplos")?.value || 103);
    const formato = new Intl.NumberFormat("es-MX");
    let trabajo=await api("/v1/tal/chat",{modo:"destilar",cantidad});
    if(trabajo.ocupado){
      agregarMensajeTal("assistant", `Ya hay un entrenamiento en curso (${trabajo.profesor||"modelo profesor"}). Actualiza el panel en unos segundos.`, "Tal · DESTILACIÓN");
      return;
    }
    while(trabajo.estado==="ejecutando"){
      const avance=trabajo.fase==="profesor"
        ?`Generando ejemplos con ${trabajo.profesor}: ${formato.format(trabajo.completadas||0)} / ${formato.format(trabajo.total||cantidad)}.`
        :`Ajustando el checkpoint español FP32 de TAL en RTX 5060 (${formato.format(trabajo.ejemplos||0)} ejemplos listos)…`;
      if (progTxt) progTxt.textContent = avance;
      await new Promise(resolve=>setTimeout(resolve,1500));
      trabajo=await api("/v1/tal/chat",{modo:"estado",job_id:trabajo.id});
    }
    agregarMensajeTal("assistant", trabajo.respuesta||trabajo.error||"El entrenamiento terminó sin un estado final.", "Tal · DESTILACIÓN CUDA FP32");
  }catch(error){
    agregarMensajeTal("assistant", "No se pudo entrenar TAL con el modelo cargado: "+error.message, "Tal · ERROR");
  }finally{
    if (progBox) progBox.hidden = true;
    boton.disabled=false;
  }
});
if(new URLSearchParams(location.search).get("tal")==="entrenar"&&state.token)abrirTalPanel();
