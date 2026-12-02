from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]

class WebViewNubeIntegrationTest(unittest.TestCase):
    def test_busqueda_nube_esta_en_la_vista_web_y_el_servidor_la_expone(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        script = (ROOT / "web" / "webview-preview.js").read_text(encoding="utf-8")
        server = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn('data-view="webview"', html)
        self.assertIn('id="webview-search-form"', html)
        self.assertIn('id="webview-search-results"', html)
        self.assertIn("/v1/web/nube/buscar", script)
        self.assertIn('route.path == "/v1/web/nube/buscar"', server)
        self.assertIn('"/app/webview-preview.js"', server)

if __name__ == "__main__":
    unittest.main()