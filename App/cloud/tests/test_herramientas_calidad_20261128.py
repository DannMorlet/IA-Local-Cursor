"""Pruebas de registro, límites y resultados de las herramientas de calidad."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "App" / "cloud"))

from matick_cloud import contexto_equipo, equipo, herramientas_calidad as qc, habilidades  # noqa: E402


class HerramientasCalidadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="matick_qc_")
        self.base = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def archivo(self, nombre: str, contenido: str | bytes) -> Path:
        p = self.base / nombre
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(contenido if isinstance(contenido, bytes) else contenido.encode("utf-8"))
        return p

    def texto(self, nombre: str, **args) -> str:
        res = qc.llamar(nombre, args)
        self.assertFalse(res["isError"], res)
        return res["content"][0]["text"]

    def test_01_hay_20_herramientas_distintas(self):
        self.assertEqual(len(qc.TOOLS), 20)
        self.assertEqual(len(qc.NOMBRES), 20)

    def test_02_todas_estan_registradas_en_equipo(self):
        self.assertTrue(qc.NOMBRES.issubset(equipo.EQUIPO_NAMES))

    def test_03_grupo_calidad_se_puede_activar(self):
        self.assertIn("calidad", contexto_equipo.GRUPOS_CATALOGO)
        self.assertTrue(contexto_equipo.pertenece_a_grupos("calidad_validar_json", ["calidad"]))

    def test_04_auditoria_de_habilidades_sin_desfase(self):
        salida = self.texto("calidad_auditar_habilidades")
        self.assertIn("Faltan en manifiesto: ninguna", salida)
        self.assertIn("Ya no existen en disco: ninguna", salida)
        self.assertIn("Duplicadas: ninguna", salida)

    def test_04b_auditoria_detecta_nombres_repetidos_en_carpetas(self):
        base = self.base / "Skills" / "Activas"
        contenido = "---\nname: demo-skill\ndescription: habilidad de prueba\n---\n"
        for carpeta in ("primera", "segunda"):
            ruta = base / carpeta / "SKILL.md"
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_text(contenido, encoding="utf-8")
        manifiesto = self.base / "Skills" / "manifest.json"
        manifiesto.write_text(json.dumps({"active_skills": [{"name": "demo-skill"}]}), encoding="utf-8")
        with patch.object(qc, "RAIZ", self.base):
            salida = qc._auditar_habilidades()
        self.assertIn("Duplicadas: demo-skill (carpetas:", salida)
        self.assertIn("primera", salida)
        self.assertIn("segunda", salida)

    def test_05_resumen_de_proyecto_acotado(self):
        self.archivo("src/a.py", "x=1\n")
        self.archivo("readme.md", "# demo\n")
        salida = self.texto("calidad_resumir_proyecto", ruta=str(self.base))
        self.assertIn("2 archivos inspeccionados", salida)

    def test_06_busqueda_de_nombres(self):
        self.archivo("src/servidor.py", "# x\n")
        self.assertIn("servidor.py", self.texto("calidad_buscar_archivos", ruta=str(self.base), consulta="servidor"))

    def test_07_busqueda_de_definiciones(self):
        self.archivo("src/mod.py", "class MiClase:\n    pass\n")
        self.assertIn("mod.py:1", self.texto("calidad_buscar_definiciones", ruta=str(self.base), simbolo="MiClase"))

    def test_08_busqueda_de_referencias(self):
        self.archivo("src/mod.py", "def contar():\n    return contar()\n")
        salida = self.texto("calidad_buscar_referencias", ruta=str(self.base), simbolo="contar")
        self.assertEqual(salida.count("mod.py:"), 2)

    def test_09_json_valido(self):
        p = self.archivo("config.json", '{"ok": true}\n')
        self.assertIn("JSON válido", self.texto("calidad_validar_json", ruta=str(p)))

    def test_10_json_invalido_indica_linea(self):
        p = self.archivo("mal.json", '{\n "x": }')
        res = qc.llamar("calidad_validar_json", {"ruta": str(p)})
        self.assertTrue(res["isError"])
        self.assertIn("línea 2", res["content"][0]["text"])

    def test_11_toml_valido(self):
        p = self.archivo("pyproject.toml", '[tool.demo]\nname = "x"\n')
        self.assertIn("TOML válido", self.texto("calidad_validar_toml", ruta=str(p)))

    def test_12_python_se_analiza_sin_ejecutarse(self):
        marca = self.base / "se-ejecuto.txt"
        p = self.archivo("seguro.py", f"from pathlib import Path\nPath({str(marca)!r}).write_text('no')\n")
        self.assertIn("no se ejecutó", self.texto("calidad_validar_python", ruta=str(p)))
        self.assertFalse(marca.exists())

    def test_13_python_invalido_detectado(self):
        p = self.archivo("mal.py", "def x(:\n pass\n")
        res = qc.llamar("calidad_validar_python", {"ruta": str(p)})
        self.assertTrue(res["isError"])
        self.assertIn("línea 1", res["content"][0]["text"])

    def test_14_javascript_sin_node_da_mensaje_claro(self):
        p = self.archivo("app.js", "const x = 1;\n")
        with patch.object(qc.shutil, "which", return_value=None):
            res = qc.llamar("calidad_validar_javascript", {"ruta": str(p)})
        self.assertTrue(res["isError"])
        self.assertIn("Node.js no está instalado", res["content"][0]["text"])

    def test_15_enlaces_markdown_detecta_destino_faltante(self):
        p = self.archivo("docs.md", "[bien](existe.md) [mal](falta.md)\n")
        self.archivo("existe.md", "# sí\n")
        salida = self.texto("calidad_validar_enlaces_markdown", ruta=str(p))
        self.assertIn("1 faltantes", salida)
        self.assertIn("falta.md", salida)

    def test_16_resumen_markdown_extrae_titulos(self):
        p = self.archivo("docs.md", "# Inicio\n## Ajustes\n[web](https://example.com)\n")
        salida = self.texto("calidad_resumir_markdown", ruta=str(p))
        self.assertIn("2 títulos, 1 enlaces", salida)
        self.assertIn("L2: Ajustes", salida)

    def test_17_csv_perfila_columnas_y_filas(self):
        p = self.archivo("tabla.csv", "nombre,valor\na,1\nb,2\n")
        datos = json.loads(self.texto("calidad_analizar_csv", ruta=str(p)))
        self.assertEqual(datos["filas_datos"], 2)
        self.assertEqual(datos["columnas"], ["nombre", "valor"])

    def test_18_sqlite_muestra_esquema(self):
        p = self.base / "base.sqlite"
        with closing(sqlite3.connect(p)) as con:
            con.execute("CREATE TABLE notas (id INTEGER PRIMARY KEY, titulo TEXT)")
            con.commit()
        self.assertIn("notas", self.texto("calidad_sqlite_esquema", ruta=str(p)))

    def test_19_sqlite_solo_lectura(self):
        p = self.base / "base.sqlite"
        with closing(sqlite3.connect(p)) as con:
            con.execute("CREATE TABLE notas (titulo TEXT)")
            con.execute("INSERT INTO notas VALUES ('hola')")
            con.commit()
        salida = self.texto("calidad_sqlite_consulta", ruta=str(p), consulta="SELECT titulo FROM notas")
        self.assertIn("hola", salida)
        res = qc.llamar("calidad_sqlite_consulta", {"ruta": str(p), "consulta": "DELETE FROM notas"})
        self.assertTrue(res["isError"])
        with closing(sqlite3.connect(p)) as con:
            self.assertEqual(con.execute("SELECT count(*) FROM notas").fetchone()[0], 1)

    def test_20_log_redacta_token(self):
        p = self.archivo("app.log", "ERROR falló API_KEY=mi-clave-privada\n")
        salida = self.texto("calidad_resumir_log", ruta=str(p))
        self.assertNotIn("mi-clave-privada", salida)
        self.assertIn("[OCULTO]", salida)

    def test_20b_log_redacta_token_bearer_de_autorizacion(self):
        token = "eyJhbGciOiJIUzI1NiJ9.secreto123"
        p = self.archivo("auth.log", f"ERROR solicitud Authorization: Bearer {token}\n")
        salida = self.texto("calidad_resumir_log", ruta=str(p))
        self.assertNotIn(token, salida)
        self.assertIn("Authorization:[OCULTO]", salida)

    def test_21_diff_no_escribe_archivos(self):
        salida = self.texto("calidad_diff_texto", antes="a\n", despues="b\n")
        self.assertIn("-a", salida)
        self.assertIn("+b", salida)
        self.assertEqual(list(self.base.iterdir()), [])

    def test_22_sha256_correcto(self):
        p = self.archivo("dato.bin", b"abc")
        self.assertIn("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", self.texto("calidad_sha256", ruta=str(p)))

    def test_23_duplicados_por_hash(self):
        self.archivo("a.bin", b"mismo")
        self.archivo("b.bin", b"mismo")
        self.assertIn("Duplicado exacto", self.texto("calidad_buscar_duplicados", ruta=str(self.base)))

    def test_23b_detecta_archivos_vacios_duplicados(self):
        self.archivo("a-vacio.bin", b"")
        self.archivo("b-vacio.bin", b"")
        salida = self.texto("calidad_buscar_duplicados", ruta=str(self.base))
        self.assertIn("Duplicado exacto (0 bytes)", salida)
        self.assertIn("a-vacio.bin", salida)
        self.assertIn("b-vacio.bin", salida)

    def test_24_metadatos_imagen(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow no instalado")
        p = self.base / "imagen.png"
        Image.new("RGB", (5, 4), "red").save(p)
        self.assertIn("5×4", self.texto("calidad_metadatos_imagen", ruta=str(p)))

    def test_25_metadatos_video_sin_ffprobe_es_explicito(self):
        p = self.archivo("clip.mp4", b"x")
        with patch.object(qc.shutil, "which", return_value=None):
            res = qc.llamar("calidad_metadatos_video", {"ruta": str(p)})
        self.assertTrue(res["isError"])
        self.assertIn("ffprobe no está instalado", res["content"][0]["text"])

    def test_26_rechaza_ruta_unc(self):
        res = qc.llamar("calidad_sha256", {"ruta": r"\\servidor\carpeta\archivo.txt"})
        self.assertTrue(res["isError"])
        self.assertIn("rutas UNC", res["content"][0]["text"])

    def test_27_no_lee_archivo_de_clave(self):
        p = self.archivo("api_token.json", '{"token":"privado"}')
        res = qc.llamar("calidad_validar_json", {"ruta": str(p)})
        self.assertTrue(res["isError"])
        self.assertIn("credenciales", res["content"][0]["text"])

    def test_28_dispatch_de_equipo_entrega_la_herramienta(self):
        p = self.archivo("desde_equipo.json", '{"activo": true}')
        instancia = object.__new__(equipo.Equipo)
        res = instancia.llamar("calidad_validar_json", {"ruta": str(p)})
        self.assertFalse(res["isError"], res)
        self.assertIn("JSON válido", res["content"][0]["text"])

    def test_29_cargador_marca_activas_las_20_habilidades_nuevas(self):
        esperadas = {
            "medir-latencia-pipeline", "diagnosticar-wifi-tailscale", "adaptar-streaming-video",
            "comparar-modelos-locales", "dimensionar-vram-modelos", "evaluar-prompts-regresion",
            "evaluar-calidad-rag", "operar-android-inalambrico", "voz-tiempo-real", "observabilidad-logs",
            "sql-seguro-readonly", "migraciones-sqlite-seguras", "restauracion-copias",
            "empaquetado-windows-portable", "validar-integridad-dependencias", "optimizar-accesibilidad-ui",
            "blender-parametrico", "intercambio-cad-step", "fuentes-web-primarias", "administrar-cola-cancelacion",
        }
        catalogo = habilidades.Habilidades(ROOT).catalogo()["habilidades"]
        encontradas = {f["nombre"] for f in catalogo if f.get("activa") and f.get("origen") == "Matick"}
        self.assertTrue(esperadas.issubset(encontradas), sorted(esperadas - encontradas))


if __name__ == "__main__":
    unittest.main()
