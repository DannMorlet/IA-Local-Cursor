import ast
from html.parser import HTMLParser
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class _JarvisLinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        attrs = dict(attrs)
        if attrs.get("href") == "/app/jarvis-3d":
            self.links.append(attrs)


class Jarvis3DUiRoutesTest(unittest.TestCase):
    def test_jarvis_get_routes_are_not_rejected_by_the_get_allowlist(self):
        tree = ast.parse((ROOT / "server.py").read_text(encoding="utf-8"))
        routes = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.If) or not isinstance(node.test, ast.Compare):
                continue
            test = node.test
            if not (isinstance(test.left, ast.Attribute)
                    and isinstance(test.left.value, ast.Name)
                    and test.left.value.id == "route"
                    and test.left.attr == "path"
                    and any(isinstance(op, ast.NotIn) for op in test.ops)):
                continue
            for comp in test.comparators:
                if isinstance(comp, (ast.Set, ast.Tuple, ast.List)):
                    routes.update(item.value for item in comp.elts if isinstance(item, ast.Constant))

        for route in ("/v1/jarvis3d/estado", "/v1/jarvis3d/modelos", "/v1/jarvis3d/track"):
            with self.subTest(route=route):
                self.assertIn(route, routes)

    def test_every_jarvis_link_opens_a_separate_tab_safely(self):
        parser = _JarvisLinkParser()
        parser.feed((ROOT / "web" / "index.html").read_text(encoding="utf-8"))

        self.assertGreaterEqual(len(parser.links), 2)
        for attrs in parser.links:
            with self.subTest(link=attrs):
                self.assertEqual(attrs.get("target"), "_blank")
                self.assertIn("noopener", attrs.get("rel", "").split())

    def test_jarvis_has_a_chat_composer_using_matick_work_and_agent_tools(self):
        html = (ROOT / "web" / "jarvis-3d.html").read_text(encoding="utf-8")
        js = (ROOT / "web" / "jarvis-3d.js").read_text(encoding="utf-8")

        self.assertIn('id="jarvis-chat-form"', html)
        self.assertIn('id="jarvis-chat-input"', html)
        self.assertIn('id="jarvis-chat-messages"', html)
        self.assertIn('api("/v1/chat"', js)
        self.assertIn("work_mode: true", js)
        self.assertIn("auto_agent: true", js)

    def test_hologram_overlay_hides_after_geometry_load(self):
        css = (ROOT / "web" / "jarvis-3d.css").read_text(encoding="utf-8")
        html = (ROOT / "web" / "jarvis-3d.html").read_text(encoding="utf-8")

        self.assertRegex(css, r"\.holo-empty\[hidden\]\s*\{\s*display:\s*none;?\s*\}")
        self.assertIn("jarvis-3d.css?v=20261201-holo-hidden1", html)

    def test_hologram_loads_the_updated_app_module_and_final_project_glb(self):
        html = (ROOT / "web" / "jarvis-3d.html").read_text(encoding="utf-8")
        server = (ROOT / "server.py").read_text(encoding="utf-8")
        js = (ROOT / "web" / "jarvis-3d.js").read_text(encoding="utf-8")

        app_module = '<script type="module" src="/app/jarvis-3d.js?v=20261201-node-transforms1"></script>'
        self.assertIn(app_module, html)
        self.assertIn('"/app/jarvis-3d.js": ("jarvis-3d.js", "text/javascript; charset=utf-8")', server)
        self.assertIn("async function urlGlbFinalDelProyecto", js)
        self.assertIn("meta.json?inline=1", js)


if __name__ == "__main__":
    unittest.main()
