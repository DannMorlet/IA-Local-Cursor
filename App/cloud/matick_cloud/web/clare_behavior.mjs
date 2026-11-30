/** Mini-Clare: lógica de animación sin dependencias, apta para tests Node. */
export const CLAIRE_ATLAS={width:1536,height:2288,columns:8,rows:11,frameWidth:192,frameHeight:208};
export const CLAIRE_STATES=Object.freeze({
  idle:{row:0,frames:6},
  "running-right":{row:1,frames:8},
  "running-left":{row:2,frames:8},
  waving:{row:3,frames:4},
  jumping:{row:4,frames:5},
  failed:{row:5,frames:8},
  waiting:{row:6,frames:6},
  running:{row:7,frames:6},
  review:{row:8,frames:6},
});
export function frameCoordinates(state="idle",step=0,displayWidth=112){
  const s=CLAIRE_STATES[state]||CLAIRE_STATES.idle;
  const n=Number.isFinite(step)?Math.abs(Math.trunc(step)):0;
  const frame=n%s.frames;
  const size=Math.max(24,Math.min(192,Number(displayWidth)||112));
  const ratio=size/CLAIRE_ATLAS.frameWidth;
  return {
    state:CLAIRE_STATES[state]?state:"idle",
    frame,
    backgroundSize:(CLAIRE_ATLAS.width*ratio)+"px "+(CLAIRE_ATLAS.height*ratio)+"px",
    backgroundPosition:(-frame*size)+"px "+(-s.row*CLAIRE_ATLAS.frameHeight*ratio)+"px",
    width:size+"px",
    height:(CLAIRE_ATLAS.frameHeight*ratio)+"px"
  };
}
export function normalizeSpeechText(input,maxLength=500){
  if(typeof input!=="string") return "";
  const clean=input
    .replace(/```[\s\S]*?```/g," ")
    .replace(/^\s*[-=_*~+#/:|.─━═┄┅┈┉·•\s]{3,}\s*$/gm," ")
    .replace(/[─━│┃┌┐└┘├┤┬┴┼═║╔╗╚╝╠╣╦╩╬▀▄█▌▐░▒▓■□▪▫◆◇●○•]+/g," ")
    .replace(/\[([^\]]+)\]\([^)]*\)/g,"$1")
    .replace(/https?:\/\/\S+/gi,"enlace")
    .replace(/([=_~*+|/\\^<>#@$%`\-:])\1+/g," ")
    .replace(/(\d)\s*=\s*(\d)/g,"$1 igual a $2")
    .replace(/[`*_#<>~|\\=^\[\]]+/g," ")
    .replace(/\.{3,}/g,"…")
    .replace(/\s+/g," ").trim();
  return clean.slice(0,Math.max(1,Math.min(2000,maxLength)));
}
export function clamp(value,lo,hi){
  const x=Number.isFinite(value)?value:lo;
  return Math.min(Math.max(x,lo),Math.max(lo,hi));
}
const MALE_VOICE=/\b(raul|raúl|jorge|pablo|david|diego|carlos|juan|miguel|male|hombre)\b/i;
export function chooseSpanishVoice(voices,preferred=""){
  if(!Array.isArray(voices)||!voices.length) return null;
  const want=String(preferred||"").trim();
  if(want){
    const saved=voices.find(v=>v.voiceURI===want||v.name===want);
    if(saved) return saved;
  }
  // La voz de siempre de Mini-Clare es Sabina (es-MX). Nunca caer en la voz por defecto del sistema (masculina).
  return voices.find(v=>/sabina/i.test(v.name||""))||
         voices.find(v=>/^es[-_]mx$/i.test(v.lang)&&!MALE_VOICE.test(v.name||""))||
         voices.find(v=>/^es[-_]mx$/i.test(v.lang))||
         voices.find(v=>/^es[-_]/i.test(v.lang))||null;
}
