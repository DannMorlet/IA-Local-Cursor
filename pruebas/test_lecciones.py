"""Prueba directa opcional del adaptador con el Tal GGUF local."""
import hashlib
import os
import sqlite3
from contextlib import closing
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from types import MethodType

from motor.lecciones import (
    Lecciones,
    _clave,
    _validar,
    contar_tokens_entrada_entrenamiento,
    validar_contexto_entrenamiento,
)


class LeccionesContextoValidacion(unittest.TestCase):
    def test_cuenta_bos_plantilla_y_bytes_utf8(self):
        pregunta, respuesta = "¿Qué?", "Sí 🦉"
        esperado = 1 + len(f"Pregunta: {pregunta}\nTal: ".encode("utf-8")) + len(respuesta.encode("utf-8"))
        self.assertEqual(contar_tokens_entrada_entrenamiento(pregunta, respuesta), esperado)
        self.assertEqual(validar_contexto_entrenamiento(pregunta, respuesta, esperado), esperado)

    def test_rechaza_exceso_de_contexto_con_motivo_claro(self):
        pregunta, respuesta = "¿Qué?", "Sí 🦉"
        total = contar_tokens_entrada_entrenamiento(pregunta, respuesta)
        with self.assertRaisesRegex(ValueError, "Acorta la pregunta o la respuesta"):
            validar_contexto_entrenamiento(pregunta, respuesta, total - 1)


class LeccionesEntradaNormalizacion(unittest.TestCase):
    def test_recorta_exteriores_y_conserva_acentos_signos_y_saltos_internos(self):
        original = "  ¿QUÉ   tal?\n¡SÍ, Morlet!  "
        guardado = _validar(original, "pregunta")

        self.assertEqual(guardado, "¿QUÉ   tal?\n¡SÍ, Morlet!")
        self.assertEqual(_clave(guardado), _clave("¿qué tal?\t¡sí, Morlet!"))

    def test_clave_normaliza_unicode_sin_borrar_acentos_distintivos(self):
        self.assertEqual(_clave("cafe\u0301"), _clave("CAFÉ"))
        self.assertNotEqual(_clave("si"), _clave("sí"))


@unittest.skipUnless(os.environ.get("TAL_GGUF"), "Define TAL_GGUF para probar con el GGUF real.")
class LeccionesGGUF(unittest.TestCase):
    def test_dos_lecciones_persistencia_aislamiento_y_normalizacion(self):
        ruta = Path(os.environ["TAL_GGUF"])
        sha = hashlib.sha256(ruta.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory(prefix="tal-lecciones-") as datos:
            l = Lecciones(ruta, datos, sha)
            a = l.entrenar("¿Capital de Francia?", "París.")
            b = l.entrenar("¿Cuánto es dos más dos?", "Cuatro.")
            self.assertEqual(a["generada"], "París.")
            self.assertTrue(a["eos"])
            self.assertNotEqual(a["antes"], a["generada"])
            self.assertEqual(b["generada"], "Cuatro.")
            self.assertTrue(b["eos"])
            self.assertEqual(l.responder(" capital DE francia!!! "), "París.")
            self.assertEqual(l.responder("¿CUÁNTO es dos más dos?"), "Cuatro.")
            self.assertIsNone(l.responder("¿Capital de Japón?"))
            self.assertIsNone(l.responder("x" * 241))
            l2 = Lecciones(ruta, datos, sha)
            self.assertEqual(l2.responder("CAPITAL de francia???"), "París.")
            self.assertEqual(l2.responder("cuánto es dos más dos"), "Cuatro.")
            correccion = l2.entrenar("Capital de Francia!!!", "París es la capital francesa.")
            self.assertEqual(correccion["antes"], "París.")
            self.assertEqual(correccion["generada"], "París es la capital francesa.")
            with patch.object(l2, "_generar", side_effect=[("París es la capital francesa.", True), ("Otro texto", False)]):
                with self.assertRaisesRegex(ValueError, "versión anterior"):
                    l2.entrenar("Capital de Francia", "Una corrección que no se pudo verificar.")
            self.assertEqual(l2.responder("Capital de Francia"), "París es la capital francesa.")
            with closing(sqlite3.connect(Path(datos) / "lecciones.sqlite3")) as db:
                self.assertEqual(db.execute("SELECT tipo FROM actividad_lecciones ORDER BY id").fetchall(),
                                 [("alta",), ("alta",), ("correccion",)])

    def test_lote_guarda_y_verifica_ejemplos_sin_publicar_su_contenido(self):
        ruta = Path(os.environ["TAL_GGUF"])
        sha = hashlib.sha256(ruta.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory(prefix="tal-lecciones-lote-") as datos:
            l = Lecciones(ruta, datos, sha)
            resultado = l.entrenar_lote([
                {"pregunta": "¿Cómo se llama el cuaderno de prueba?", "respuesta": "Se llama Nopal Azul."},
                {"pregunta": "¿Cuál es la palabra de prueba?", "respuesta": "Nopal celeste."},
            ])
            self.assertTrue(resultado["ok"], resultado)
            self.assertEqual((resultado["procesados"], resultado["total"]), (2, 2))
            self.assertEqual(l.responder("¿Cómo se llama el cuaderno de prueba?"), "Se llama Nopal Azul.")
            self.assertEqual(l.responder("¿Cuál es la palabra de prueba?"), "Nopal celeste.")
            from motor.bitacora import registrar_lecciones
            diario = Path(datos) / "bitacora.md"
            registrar_lecciones(l.db, diario)
            texto = diario.read_text(encoding="utf-8")
            self.assertIn("guardó 2 lecciones confirmadas", texto)
            self.assertNotIn("Nopal Azul", texto)


class LeccionesLoteValidacion(unittest.TestCase):
    def _lecciones_falsas(self):
        obj = Lecciones.__new__(Lecciones)
        obj._en_entrenamiento_lote = False
        return obj

    def test_rechaza_duplicados_y_conflictos_antes_de_empezar(self):
        for ejemplos, mensaje in (
            ([{"pregunta": "¿Capital?", "respuesta": "París"},
              {"pregunta": " capital!!! ", "respuesta": "París"}], "duplicado"),
            ([{"pregunta": "¿Capital?", "respuesta": "París"},
              {"pregunta": " capital!!! ", "respuesta": "Londres"}], "respuesta distinta"),
        ):
            obj = self._lecciones_falsas()
            obj.entrenar = MethodType(lambda self, *_: self.fail("No debe entrenar con archivo inválido."), obj)
            with self.assertRaisesRegex(ValueError, mensaje):
                obj.entrenar_lote(ejemplos)

    def test_lote_entrena_cada_fila_y_reporta_avance_parcial(self):
        obj = self._lecciones_falsas()
        recibidos = []

        def entrenar(self, pregunta, respuesta):
            recibidos.append((pregunta, respuesta, self._en_entrenamiento_lote))
            if pregunta == "Pregunta que falla":
                raise ValueError("Tal no pudo repetir la respuesta.")
            return {"eos": True}

        obj.entrenar = MethodType(entrenar, obj)
        result = obj.entrenar_lote([
            {"pregunta": "Primera pregunta", "respuesta": "Primera respuesta"},
            {"pregunta": "Pregunta que falla", "respuesta": "Segunda respuesta"},
            {"pregunta": "No debe ejecutarse", "respuesta": "Respuesta"},
        ])
        self.assertFalse(result["ok"])
        self.assertEqual((result["procesados"], result["total"]), (1, 3))
        self.assertTrue(result["persistido"])
        self.assertEqual(result["errores"][0]["fila"], 2)
        self.assertTrue(all(flag for _, _, flag in recibidos))
        self.assertFalse(obj._en_entrenamiento_lote)

    def test_reimportar_mismo_ejemplo_conserva_una_ficha_y_su_id(self):
        with tempfile.TemporaryDirectory(prefix="tal-reimportacion-") as temporal:
            raiz = Path(temporal)
            gguf = raiz / "base-sintetica.gguf"
            gguf.write_bytes("base sintética para probar solo el guardado".encode("utf-8"))
            sha = hashlib.sha256(gguf.read_bytes()).hexdigest()
            obj = Lecciones(gguf, raiz / "datos", sha)
            obj._cargar = MethodType(lambda self: None, obj)
            obj._generar = MethodType(
                lambda self, prompt, adapter=None, limite=260: (
                    "Ciudad de México." if adapter is not None else "Respuesta anterior",
                    adapter is not None,
                ),
                obj,
            )
            obj._ajustar = MethodType(lambda self, *_: object(), obj)
            obj._serializar = MethodType(lambda self, _: b"ajuste-sintetico", obj)
            obj._deserializar = MethodType(lambda self, _: object(), obj)
            archivo = [{"pregunta": "¿Capital de México?", "respuesta": "Ciudad de México."}]

            primero = obj.entrenar_lote(archivo)
            antes = obj.listar()
            segundo = obj.entrenar_lote(archivo)
            despues = obj.listar()

            self.assertTrue(primero["ok"])
            self.assertTrue(segundo["ok"])
            self.assertEqual(len(antes), 1)
            self.assertEqual(len(despues), 1)
            self.assertEqual(antes[0]["id"], despues[0]["id"])
            with closing(sqlite3.connect(obj.db)) as con, con:
                cantidad = con.execute("SELECT COUNT(*) FROM lecciones WHERE sha=?", (sha,)).fetchone()[0]
            self.assertEqual(cantidad, 1)

    def test_limita_cien_ejemplos(self):
        obj = self._lecciones_falsas()
        with self.assertRaisesRegex(ValueError, "entre 1 y 100"):
            obj.entrenar_lote([{"pregunta": f"Pregunta {i}", "respuesta": "Respuesta"} for i in range(101)])


if __name__ == "__main__":
    unittest.main()
