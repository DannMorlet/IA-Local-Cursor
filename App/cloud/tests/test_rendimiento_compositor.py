import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CLOUD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLOUD))
from matick_cloud import local_engine, server


class RendimientoCompositor(unittest.TestCase):
    def test_catalogo_reutiliza_capacidad_de_la_gpu(self):
        with tempfile.TemporaryDirectory() as tmp:
            motor = local_engine.LocalLlamaEngine(Path(tmp))
            with patch.object(local_engine.gpu_ram_tuner, "vram_libre_mib", return_value=(8151, 1800)) as medir:
                motor.models()
                motor.models()
                self.assertEqual(medir.call_count, 1)

    def test_nivel_sin_asignacion_reutiliza_modelo_cargado(self):
        modelos = [{"key":"q4","name":"Qwen 4B","loaded_instances":[{}],"_mtime":0}]
        with patch.object(server, "_esf_modelos_chat", return_value=modelos), patch.object(server, "_esfuerzo_leer", return_value={"nivel":"experto","modelos":{}}):
            self.assertEqual(server._esfuerzo_estado(None)["modelos"]["experto"], "q4")

    def test_selectores_visibles_y_sincronizados(self):
        chrome = shutil.which("google-chrome") or shutil.which("chromium") or str(Path(os.getenv("PROGRAMFILES","")) / "Google/Chrome/Application/chrome.exe")
        if not Path(chrome).is_file():
            self.skipTest("Se requiere Chromium")
        web = CLOUD / "matick_cloud/web"
        html = """<!doctype html><meta charset=utf-8><link rel=stylesheet href="CSS">
        <form id=home-form><div class=home-compose-actions><button id=home-send></button></div></form>
        <form id=chat-form><div class=composer-bottom><button id=send-chat></button></div></form>
        <script>let nivel='media';window.matickEsfuerzo={opciones:()=>({est:{nivel},niveles:['media','alta'],nombres:{media:'Media',alta:'Alto',auto:'Automático'},fijar:n=>{nivel=n;window.dispatchEvent(new Event('matick:esfuerzo'));}})};</script>
        <script src="JS"></script><script>setTimeout(()=>{
          const controles=[...document.querySelectorAll('.pro-right select[aria-label="Esfuerzo"]')];
          if(controles.length!==2||controles.some(s=>!s.getBoundingClientRect().width||!s.nextElementSibling.matches('.pro-perm-btn')))return;
          const [uno,dos]=controles;uno.value='alta';uno.dispatchEvent(new Event('change'));
          if(nivel==='alta' && dos.value==='alta' && uno.querySelector('option[value=auto]'))document.body.dataset.resultado='correcto';
        },500)</script>""".replace("CSS",(web/"compositor_pro.css").as_uri()).replace("JS",(web/"compositor_pro.js").as_uri())
        with tempfile.TemporaryDirectory() as tmp:
            pagina=Path(tmp)/"prueba.html"
            pagina.write_text(html,encoding="utf-8")
            salida=subprocess.run([chrome,"--headless","--disable-gpu","--disable-extensions","--no-first-run","--window-size=767,600","--user-data-dir="+str(Path(tmp)/"perfil"),"--virtual-time-budget=1000","--dump-dom",pagina.as_uri()],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=30)
            self.assertIn(b'data-resultado="correcto"',salida.stdout.split(b"<script>setTimeout")[0])
