/* Matick Studio LM · ventanas verticales (tipo app de teléfono) y medianas.
   Vertical: barra superior con Mini Clare, cajón de proyectos y chats, panel de Matick como hoja inferior,
   pestañas abajo, gestos (deslizar), indicador de tokens en vivo y sugerencias rápidas. */
(function(){
  const $=id=>document.getElementById(id);
  const body=document.body,shell=document.querySelector(".shell"),content=document.querySelector(".content");
  const sidebar=document.querySelector(".sidebar"),rightbar=document.querySelector(".rightbar");
  if(!shell||!content||!sidebar||!rightbar)return;
  const app=()=>window.matickApp;
  const nodo=(tag,cls,txt)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(txt!=null)e.textContent=txt;return e;};
  let cajonDesde="proyectos";   // de dónde se abrió el cajón: "proyectos" o "mas" (la pestaña Más)

  // ---------- piezas de la vista vertical ----------
  const top=nodo("header","v-top");top.setAttribute("aria-label","Barra de Matick");
  const bMenu=nodo("button","v-boton","☰");bMenu.type="button";bMenu.setAttribute("aria-label","Abrir proyectos y chats");
  const centro=nodo("button","v-centro");centro.type="button";centro.setAttribute("aria-label","Abrir proyectos y chats");
  const avatar=nodo("span","v-avatar");const img=nodo("img");img.src="/app/mini-clare-cara.png";img.alt="";avatar.append(img,nodo("i"));
  const textos=nodo("span","v-textos");const tTitulo=nodo("strong",null,"Mini Clare");const tSub=nodo("small",null,"Matick Studio LM");textos.append(tTitulo,tSub);
  centro.append(avatar,textos);
  const vivo=nodo("button","v-vivo");vivo.type="button";vivo.setAttribute("aria-label","Ver lo que Matick está haciendo");
  const bPanel=nodo("button","v-boton","◫");bPanel.type="button";bPanel.setAttribute("aria-label","Panel de Matick: en vivo, navegador y sistema");
  const bNuevo=nodo("button","v-boton","✎");bNuevo.type="button";bNuevo.setAttribute("aria-label","Nueva conversación");
  top.append(bMenu,centro,vivo,bPanel,bNuevo);content.prepend(top);

  const tabs=nodo("nav","v-tabs");tabs.setAttribute("aria-label","Secciones");
  const TABS=[["chat","💬","Chat"],["trabajo","⚡","Trabajo"],["proyectos","📁","Proyectos"],["vivo","◉","En vivo"],["mas","☷","Más"]];
  const tabBtn={};
  for(const [id,ico,txt] of TABS){const b=nodo("button","v-tab");b.type="button";b.dataset.tab=id;b.append(nodo("b",null,ico),nodo("span",null,txt));tabs.append(b);tabBtn[id]=b;}
  document.body.append(tabs);
  const velo=nodo("div","v-velo");velo.setAttribute("aria-hidden","true");document.body.append(velo);
  const asa=nodo("button","v-asa");asa.type="button";asa.setAttribute("aria-label","Cerrar el panel");rightbar.prepend(asa);

  const sugerencias=nodo("div","v-sugerencias");sugerencias.setAttribute("aria-label","Ideas rápidas");
  const IDEAS=[["📂 ¿Qué hay en mis Descargas?","trabajo"],["🎵 Pon música relajante en Spotify","trabajo"],["🧠 ¿Qué recuerdas de mí?","trabajo"],
               ["🖥️ Mira mi pantalla y dime qué ves","trabajo"],["🗂️ Organiza mi carpeta de Descargas","trabajo"],["💡 Dame una idea para hoy","chat"]];
  for(const [txt,modo] of IDEAS){const c=nodo("button","v-chip",txt);c.type="button";c.addEventListener("click",()=>enviar(txt.replace(/^\S+\s/,""),modo));sugerencias.append(c);}
  $("chat-form")?.before(sugerencias);

  function enviar(texto,modo){
    const a=app();if(!a)return;
    a.view("chat",modo==="trabajo");
    const p=$("prompt");p.value=texto;$("chat-form").requestSubmit();
  }

  // ---------- modo según el tamaño de la ventana ----------
  let modoActual="";
  function calcular(){
    const w=innerWidth,h=innerHeight;
    if(w<900||(h>w*1.15&&w<1400))return "vertical";
    if(w<=1230)return "compacto";   // 1230 px también: el CSS usa max-width:1230px para el mismo diseño
    return "escritorio";
  }
  function aplicar(){
    const m=calcular();if(m===modoActual)return;modoActual=m;
    body.classList.add("v-instante");   // al cambiar de diseño, los paneles se colocan sin animación
    body.classList.toggle("v-vertical",m==="vertical");body.classList.toggle("v-compacto",m==="compacto");
    void body.offsetWidth;setTimeout(()=>body.classList.remove("v-instante"),60);
    cerrarTodo();
    sidebar.inert=false;rightbar.inert=false;
    if(m==="vertical"){sidebar.inert=true;rightbar.inert=true;}
    if(m==="compacto")rightbar.inert=true;
  }
  addEventListener("resize",aplicar);aplicar();

  // ---------- abrir y cerrar ----------
  function abrirCajon(origen="proyectos"){if(modoActual!=="vertical")return;cerrarHoja();cajonDesde=origen;body.classList.add("v-cajon");sidebar.inert=false;if(origen==="proyectos")setTimeout(()=>sidebar.querySelector("#side-search")?.focus({preventScroll:true}),260);}
  function cerrarCajon(){body.classList.remove("v-cajon");if(modoActual==="vertical")sidebar.inert=true;}
  function abrirHoja(){if(modoActual==="vertical"){cerrarCajon();body.classList.add("v-hoja");rightbar.inert=false;}else if(modoActual==="compacto"){body.classList.add("v-panel");rightbar.inert=false;}}
  function cerrarHoja(){body.classList.remove("v-hoja","v-panel");if(modoActual!=="escritorio")rightbar.inert=true;}
  function cerrarTodo(){cerrarCajon();cerrarHoja();}
  addEventListener("matick:mostrar-panel",abrirHoja);
  bMenu.addEventListener("click",abrirCajon);
  centro.addEventListener("click",e=>{  // la cara de Mini Clare la muestra u oculta; el título abre el cajón
    if(e.target.closest(".v-avatar")){body.classList.toggle("v-clare");return;}
    abrirCajon();
  });
  bPanel.addEventListener("click",()=>body.classList.contains("v-hoja")?cerrarHoja():abrirHoja());
  vivo.addEventListener("click",abrirHoja);
  velo.addEventListener("click",cerrarTodo);asa.addEventListener("click",cerrarHoja);
  bNuevo.addEventListener("click",()=>{$("clear-chat")?.click();app()?.view("chat",!!app()?.state.workMode);});
  addEventListener("keydown",e=>{if(e.key==="Escape"&&(body.classList.contains("v-cajon")||body.classList.contains("v-hoja")||body.classList.contains("v-panel")))cerrarTodo();},true);
  // En ventana mediana, el botón del panel derecho lo abre flotando encima.
  for(const id of ["right-toggle","right-collapse"]){
    $(id)?.addEventListener("click",e=>{if(modoActual!=="compacto")return;e.stopImmediatePropagation();e.preventDefault();
      body.classList.contains("v-panel")?cerrarHoja():abrirHoja();},true);
  }
  // Al elegir algo del cajón, se cierra solo.
  sidebar.addEventListener("click",e=>{
    if(modoActual!=="vertical")return;
    const t=e.target.closest(".side-item:not(.proyecto), .nav, .side-nuevo-chat, .new-task, #clare-card");
    if(t&&!e.target.closest(".side-more, .side-rename"))setTimeout(cerrarCajon,120);
  });

  // ---------- pestañas ----------
  tabs.addEventListener("click",e=>{
    const b=e.target.closest(".v-tab");if(!b)return;const a=app();if(!a)return;
    const t=b.dataset.tab;
    if(t==="chat"){cerrarTodo();a.view("chat",false);}
    else if(t==="trabajo"){cerrarTodo();if(a.state.chat.length)a.view("chat",true);else a.view("workspace");}
    else if(t==="proyectos"){abrirCajon();setTimeout(()=>[...sidebar.querySelectorAll(".side-head")].find(h=>/Proyectos/.test(h.textContent))?.scrollIntoView({block:"start",behavior:"smooth"}),280);}
    else if(t==="vivo"){abrirHoja();[...rightbar.querySelectorAll('[role="tab"], button')].find(x=>x.textContent.trim()==="En vivo")?.click();}
    else if(t==="mas"){abrirCajon("mas");setTimeout(()=>{const h=$("side-tools-head");if(h&&h.getAttribute("aria-expanded")==="false")h.click();h?.scrollIntoView({block:"start",behavior:"smooth"});},280);}
  });
  function marcarTab(){
    aplicar();
    const a=app();if(!a)return;const s=a.state;
    let activo=body.classList.contains("v-hoja")?"vivo":body.classList.contains("v-cajon")?cajonDesde:
      (s.view==="chat"&&!s.workMode)?"chat":(s.view==="chat"||s.view==="workspace")?"trabajo":"mas";
    for(const [id,b] of Object.entries(tabBtn)){b.classList.toggle("activo",id===activo);b.setAttribute("aria-current",id===activo?"page":"false");}
    sugerencias.hidden=!(s.view==="chat"&&!s.chat.length);
    avatar.classList.toggle("listo",!!(s.token&&s.modeloVivo&&s.modeloVivo.cargado));
  }
  setInterval(marcarTab,350);

  // ---------- título: chat y proyecto actuales ----------
  let info={titulo:"",proyecto:""};
  function pintarTitulo(){
    const s=app()?.state;const trabajo=!!(s&&s.workMode&&(s.view==="chat"||s.view==="workspace"));
    tTitulo.textContent=info.titulo||(trabajo?"Trabajo nuevo":"Chat nuevo");
    tSub.textContent=info.proyecto?("📁 "+info.proyecto+" · "+(trabajo?"Trabajo":"Chat")):(trabajo?"Trabajo con herramientas":"Mini Clare · Matick Studio LM");
  }
  addEventListener("matick:conv-info",e=>{const d=e.detail||{};info={titulo:d.titulo||"",proyecto:d.proyecto||""};pintarTitulo();});
  setInterval(pintarTitulo,500);

  // ---------- tokens en vivo en la barra superior ----------
  let ocultar=0;
  addEventListener("matick:live-events",e=>{
    for(const ev of e.detail||[]){
      const m=ev.meta||{};
      if((ev.tipo==="respuesta"||ev.tipo==="razonamiento")&&Number.isFinite(m.tokens)){
        if(!m.fin){vivo.textContent=(ev.tipo==="razonamiento"?"🧠 ":"✍ ")+Number(m.tps||0).toFixed(0)+" tok/s · "+Number(m.tokens).toLocaleString("es-MX");vivo.classList.add("on");clearTimeout(ocultar);}
        else{vivo.textContent="✓ "+Number(m.tokens).toLocaleString("es-MX")+" tokens"+(m.prom?" · "+Number(m.prom).toFixed(0)+" tok/s":"");clearTimeout(ocultar);ocultar=setTimeout(()=>vivo.classList.remove("on"),4000);}
      }
    }
  });

  // ---------- gestos: deslizar desde la orilla abre el cajón; hacia abajo cierra la hoja ----------
  let ini=null;
  addEventListener("touchstart",e=>{if(modoActual!=="vertical")return;const t=e.touches[0];ini={x:t.clientX,y:t.clientY,en:e.target};},{passive:true});
  addEventListener("touchend",e=>{
    if(!ini)return;const t=e.changedTouches[0];const dx=t.clientX-ini.x,dy=t.clientY-ini.y;
    if(!body.classList.contains("v-cajon")&&ini.x<28&&dx>70&&Math.abs(dy)<60)abrirCajon();
    else if(body.classList.contains("v-cajon")&&dx<-70&&Math.abs(dy)<60)cerrarCajon();
    else if(body.classList.contains("v-hoja")&&dy>90&&(ini.en.closest(".v-asa")||ini.en.closest(".right-head")))cerrarHoja();
    ini=null;
  },{passive:true});
})();
