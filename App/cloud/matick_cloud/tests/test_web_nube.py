import unittest

from matick_cloud import web_nube


class WebNubeTest(unittest.TestCase):
    def test_consulta_se_envia_al_endpoint_de_nube_y_normaliza_sus_resultados(self):
        llamadas = []

        class Respuesta:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self, _limite):
                return b'{"resultados":[{"titulo":"Nube","resumen":"Fuente","url":"https://example.com"}]}'

        def abrir(peticion, timeout):
            llamadas.append((peticion.full_url, timeout))
            return Respuesta()

        resultado = web_nube.buscar(
            "  consulta actual  ",
            base_url="https://danymorlet-matick-nube.hf.space",
            urlopen=abrir,
        )

        self.assertEqual(resultado["origen"], "Nube IA")
        self.assertEqual(resultado["consulta"], "consulta actual")
        self.assertEqual(resultado["resultados"][0]["titulo"], "Nube")
        self.assertIn("q=consulta+actual", llamadas[0][0])
        self.assertLessEqual(llamadas[0][1], 10)

    def test_consulta_invalida_no_hace_solicitudes(self):
        llamadas = []
        for consulta in ("  ", "x" * 301):
            with self.assertRaises(ValueError):
                web_nube.buscar(consulta, urlopen=lambda *args, **kwargs: llamadas.append(args))
        self.assertEqual(llamadas, [])

    def test_nube_fuera_de_linea_usa_la_busqueda_local_de_matick(self):
        resultado = web_nube.buscar(
            "consulta",
            base_url="https://danymorlet-matick-nube.hf.space",
            urlopen=lambda *_args, **_kwargs: (_ for _ in ()).throw(TimeoutError("sin conexión")),
            fallback=lambda _q: ("Búsqueda local", [{"titulo": "Matick", "url": "https://example.org", "resumen": "Local"}]),
        )
        self.assertEqual(resultado["origen"], "Matick local")
        self.assertEqual(resultado["resultados"][0]["url"], "https://example.org")

    def test_base_de_nube_insegura_usa_el_respaldo_local_sin_conectar(self):
        llamadas = []
        resultado = web_nube.buscar(
            "consulta",
            base_url="http://127.0.0.1:8000",
            urlopen=lambda *args, **kwargs: llamadas.append((args, kwargs)),
            fallback=lambda _q: ("Búsqueda local", [{"titulo": "Matick", "url": "https://example.org"}]),
        )
        self.assertEqual(resultado["origen"], "Matick local")
        self.assertEqual(llamadas, [])

    def test_filtra_enlaces_peligrosos_de_nube(self):
        class Respuesta:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self, _limite):
                return b'{"resultados":[{"titulo":"Malo","url":"javascript:alert(1)"},{"titulo":"Bueno","url":"https://example.com"}]}'

        resultado = web_nube.buscar(
            "consulta",
            base_url="https://danymorlet-matick-nube.hf.space",
            urlopen=lambda *_args, **_kwargs: Respuesta(),
        )
        self.assertEqual([fila["titulo"] for fila in resultado["resultados"]], ["Bueno"])


if __name__ == "__main__":
    unittest.main()
