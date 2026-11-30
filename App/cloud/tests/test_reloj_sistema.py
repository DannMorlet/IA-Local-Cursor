import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from matick_cloud import reloj_sistema


class SystemClockContextTests(unittest.TestCase):
    def test_includes_spanish_date_seconds_and_utc_offset(self):
        now = datetime(2026, 11, 18, 15, 55, 17, tzinfo=timezone.utc)
        context = reloj_sistema.contexto_actual(now)

        self.assertIn("miércoles 18 de noviembre de 2026", context)
        self.assertIn("09:55:17", context)
        self.assertIn("America/Mexico_City", context)
        self.assertIn("UTC-06:00", context)
        self.assertIn("2026-11-18T09:55:17-06:00", context)
        self.assertIn("sin pedir una búsqueda web", context)

    def test_appends_clock_after_other_context_without_exceeding_limit(self):
        context = reloj_sistema.agregar_contexto("memoria", limite=500)

        self.assertTrue(context.startswith("memoria\n\n[RELOJ DEL SISTEMA"))
        self.assertLessEqual(len(context), 500)


if __name__ == "__main__":
    unittest.main()
