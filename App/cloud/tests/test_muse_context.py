import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from matick_cloud import contexto_equipo, decisiones, gemma_funciones


class FakeTokenizer:
    def __init__(self) -> None:
        self.last_count = 0
        self.peak_count = 0

    def contar_tokens(self, texto: str) -> int:
        self.last_count = max(1, len(texto) // 4)
        self.peak_count = max(self.peak_count, self.last_count)
        return self.last_count


class OverLimitTokenizer:
    def contar_tokens(self, texto: str) -> int:
        return 100000


def _tools(cantidad: int) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": f"tool_{idx}",
                "description": "descripción " * 90,
                "parameters": {
                    "type": "object",
                    "properties": {"arg": {"type": "string", "description": "detalle " * 50}},
                },
            },
        }
        for idx in range(cantidad)
    ]


class MuseContextTests(unittest.TestCase):
    def test_work_retry_fits_system_prompt_and_history_to_8k_budget(self) -> None:
        tokenizer = FakeTokenizer()
        system_prompt, _, _, _, tools, max_output, adjusted = contexto_equipo.ajustar_trabajo_contexto(
            tokenizer,
            "S" * 20000,
            "C" * 16000,
            "T" * 12000,
            [{"role": "user", "content": "Reconstruye la app. " + "U" * 16000}],
            _tools(20),
            8192,
            2048,
            nivel_recorte=2,
            reserva_salida_tokens=1024,
        )
        prompt_budget = int((8192 - 1024 - 384) * 0.65)

        self.assertTrue(adjusted)
        self.assertGreater(tokenizer.peak_count, 8192)
        self.assertLess(len(system_prompt), 20000)
        self.assertLessEqual(len(tools), 3)
        self.assertLessEqual(max_output, 1024)
        self.assertLessEqual(tokenizer.last_count, prompt_budget)

    def test_openai_context_retry_caps_output_and_disables_reasoning(self) -> None:
        tokenizer = FakeTokenizer()
        body = {
            "model": "muse",
            "messages": [
                {"role": "system", "content": "S" * 20000},
                {"role": "user", "content": "Reconstruye la app " + "U" * 16000},
            ],
            "tools": _tools(20),
            "max_tokens": -1,
            "reasoning_effort": "medium",
            "chat_template_kwargs": {"enable_thinking": True},
        }

        adjusted_body, adjusted = contexto_equipo.ajustar_payload_openai_contexto(
            tokenizer, body, 8192, nivel_recorte=2,
        )
        prompt_budget = int((8192 - 1024 - 384) * 0.65)

        self.assertTrue(adjusted)
        self.assertGreater(tokenizer.peak_count, 8192)
        self.assertLessEqual(adjusted_body["max_tokens"], 1024)
        self.assertEqual(adjusted_body["reasoning_effort"], "none")
        self.assertFalse(adjusted_body["chat_template_kwargs"]["enable_thinking"])
        self.assertLessEqual(tokenizer.last_count, prompt_budget)

    def test_decision_tool_explains_required_choice_options(self) -> None:
        tool = next(
            item for item in gemma_funciones.GEMMA_TOOLS
            if item["function"]["name"] == "matick_decisions"
        )
        question_schema = tool["function"]["parameters"]["properties"]["questions"]["additionalProperties"]
        self.assertEqual(question_schema["properties"]["criteria"]["minProperties"], 2)

        with self.assertRaisesRegex(ValueError, "type='noul'"):
            decisiones._normalizar_criterios({})

    def test_context_error_explains_that_compact_only_reduces_chat_history(self) -> None:
        message = contexto_equipo.error_openai_espanol(
            b'{"error":{"message":"request (8939 tokens) exceeds the available context size (8192 tokens)"}}',
        )
        self.assertIn("instrucciones y herramientas", message)
        self.assertIn("/compact no siempre", message)

    def test_unreducible_package_returns_a_context_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "no cabe en el contexto del modelo"):
            contexto_equipo.ajustar_trabajo_contexto(
                OverLimitTokenizer(), "sistema", "contexto", "turno",
                [{"role": "user", "content": "tarea"}], [], 8192,
                nivel_recorte=2, reserva_salida_tokens=1024,
            )


if __name__ == "__main__":
    unittest.main()
