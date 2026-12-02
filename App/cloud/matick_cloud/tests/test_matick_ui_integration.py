import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class MatickUiIntegrationTest(unittest.TestCase):
    def test_jarvis_webcam_controls_the_matick_permission_and_reports_stream_errors(self):
        html = (ROOT / "web" / "jarvis-3d.html").read_text(encoding="utf-8")
        js = (ROOT / "web" / "jarvis-3d.js").read_text(encoding="utf-8")

        self.assertTrue('id="btn-camara"' in html, "J.A.R.V.I.S. must expose its camera control")
        self.assertTrue("cambiarPermisoWebcam" in js, "the camera control must update Matick's permission")
        self.assertTrue("/v1/jarvis3d/estado" in js, "the page must read the real camera state on startup")
        self.assertTrue("error_vivo" in js, "the page must explain when the camera produces no video frames")
        self.assertTrue('arVideo.addEventListener("error"' in js, "a missing stream must be visible in the page")

    def test_webview_is_available_inside_matick_and_loads_its_controller(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        server = (ROOT / "server.py").read_text(encoding="utf-8")

        self.assertTrue('data-view="webview"' in html, "the preview needs an in-app navigation button")
        self.assertTrue('id="view-webview"' in html, "the preview needs its own in-app view")
        self.assertTrue('id="webview-frame"' in html, "the preview must render inside an iframe")
        self.assertTrue('sandbox="allow-scripts"' in html, "preview scripts must run in an isolated frame")
        self.assertFalse('sandbox="allow-scripts allow-same-origin' in html, "the preview must not share Matick's origin")
        self.assertTrue("/app/webview-preview.js" in html, "the preview controller must be loaded")
        self.assertTrue(
            '"/app/webview-preview.js": ("webview-preview.js", "text/javascript; charset=utf-8")' in server,
            "Matick must serve the preview controller",
        )

    def test_clare_bubbles_release_reserved_space_when_hidden_and_remeasure(self):
        scene = (ROOT / "web" / "sala_escena.js").read_text(encoding="utf-8")
        css = (ROOT / "web" / "sala_escena.css").read_text(encoding="utf-8")

        self.assertTrue("function areaVisible(" in scene)
        self.assertTrue("function reservarArriba(" in scene)
        self.assertTrue("function ocultarGlobo(" in scene)
        self.assertTrue("ocultarGlobo(b);" in scene)
        self.assertTrue("if(hablando!==quien)ocultarGlobo(a)" in scene)
        self.assertTrue(".actor-globo.arriba" in css)


if __name__ == "__main__":
    unittest.main()
