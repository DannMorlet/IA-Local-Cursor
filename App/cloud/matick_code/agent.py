import json
import platform
from pathlib import Path
from typing import Any, Dict, List

from .compat import Console, Panel, Syntax

from .client import MatickLMClient
from .config import MatickConfig
from .tools import (
    SAFE_TOOLS,
    TOOL_SCHEMAS,
    execute_tool,
    get_project_tree,
    preview_tool_action,
)


def build_system_prompt(cwd: Path, shell: str) -> str:
    os_name = f"{platform.system()} {platform.release()}"
    tree = get_project_tree(cwd, max_depth=2, max_entries=80)

    project_instructions = ""
    for doc_name in ("MATICK.md", "CLAUDE.md"):
        doc_path = cwd / doc_name
        if doc_path.exists() and doc_path.is_file():
            try:
                content = doc_path.read_text(encoding="utf-8", errors="replace")[:4000]
                project_instructions = f"\nInstrucciones del proyecto ({doc_name}):\n{content}\n"
                break
            except Exception:
                pass

    return (
        "Eres Matick Code, un agente de ingenieria de software en terminal conectado a Matick Studio LM.\n"
        f"Sistema operativo: {os_name} | Shell: {shell}\n"
        f"Directorio de trabajo: {cwd}\n\n"
        "Reglas de operacion:\n"
        "1. Antes de modificar codigo, inspecciona los archivos relevantes usando read_file, list_dir o search_text.\n"
        "2. Prefiere edit_file para cambios puntuales y write_file para archivos nuevos.\n"
        "3. Usa run_shell para ejecutar pruebas, compilaciones, git o comandos PowerShell/Bash y verifica los resultados.\n"
        "4. Se conciso, tecnico y directo. Responde en el idioma del usuario.\n"
        "5. Si no estas seguro de algo en el repositorio, verificalo con las herramientas en lugar de adivinar.\n"
        "Usa llamadas nativas de herramientas cuando esten disponibles. Si el servidor las rechaza o el modelo solo puede responder con texto, emite una llamada exacta como <tool_call>{\"name\":\"read_file\",\"arguments\":{\"path\":\"README.md\"}}</tool_call>, sin Markdown, con JSON valido y un bloque por herramienta.\n"
        f"Esquemas disponibles: {json.dumps(TOOL_SCHEMAS, ensure_ascii=False, separators=(',', ':'))}\n"
        f"{project_instructions}\n"
        f"Estructura inicial del proyecto:\n{tree}"
    )


class MatickAgent:
    def __init__(self, config: MatickConfig, client: MatickLMClient, console: Console, cwd: Path):
        self.config = config
        self.client = client
        self.console = console
        self.cwd = cwd
        self.messages: List[Dict[str, Any]] = []
        self.reset_session()

    def reset_session(self) -> None:
        self.messages = [{"role": "system", "content": build_system_prompt(self.cwd, self.config.shell)}]

    def refresh_system_prompt(self) -> None:
        if self.messages and self.messages[0]["role"] == "system":
            self.messages[0]["content"] = build_system_prompt(self.cwd, self.config.shell)

    def _ask_confirmation(self, name: str, args: Dict[str, Any]) -> bool:
        if self.config.auto_approve or name in SAFE_TOOLS:
            return True

        title, preview = preview_tool_action(name, args, self.cwd)
        lexer = "powershell" if name == "run_shell" else "diff"
        self.console.print(
            Panel(
                Syntax(preview or "(vacio)", lexer, theme="monokai", word_wrap=True),
                title=f"[bold yellow]! Confirmar: {title}[/bold yellow]",
                border_style="yellow",
            )
        )
        while True:
            ans = self.console.input("[bold yellow]Permitir? [y] Si / [n] No / [a] Siempre en sesion: [/bold yellow]").strip().lower()
            if ans in ("y", "s", "si", "yes"):
                return True
            if ans in ("a", "always", "siempre"):
                self.config.auto_approve = True
                self.console.print("[dim]Modo auto-aprobacion activado para esta sesion.[/dim]")
                return True
            if ans in ("n", "no", ""):
                return False

    def run_turn(self, user_input: str) -> None:
        self.messages.append({"role": "user", "content": user_input})

        for _ in range(self.config.max_steps):
            in_reasoning = False
            printed_header = False

            def on_token(token: str, is_reasoning: bool):
                nonlocal in_reasoning, printed_header
                if is_reasoning:
                    if not in_reasoning:
                        self.console.print("[dim italic]Pensando: ", end="")
                        in_reasoning = True
                    self.console.print(token, style="dim italic", end="", markup=False, highlight=False)
                else:
                    if in_reasoning:
                        self.console.print("")
                        in_reasoning = False
                    if not printed_header:
                        self.console.print("\n[bold cyan]Matick Code[/bold cyan] > ", end="")
                        printed_header = True
                    self.console.print(token, end="", markup=False, highlight=False)

            text, tool_calls = self.client.chat_stream(
                model=self.config.model,
                messages=self.messages,
                tools=TOOL_SCHEMAS,
                temperature=self.config.temperature,
                max_tokens=self.config.max_tokens,
                on_token=on_token,
            )
            if in_reasoning or printed_header:
                self.console.print("")

            assistant_msg: Dict[str, Any] = {"role": "assistant", "content": text or ""}
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
            self.messages.append(assistant_msg)

            if not tool_calls:
                return

            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                raw_args = tc["function"].get("arguments", "{}")
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                except json.JSONDecodeError as e:
                    result = f"Error: Argumentos JSON invalidos para {fn_name}: {e}"
                    self.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result})
                    continue

                arg_summary = ", ".join(f"{k}={repr(v)[:45]}" for k, v in args.items())
                self.console.print(f"[dim]* {fn_name}({arg_summary})[/dim]")

                if self._ask_confirmation(fn_name, args):
                    result = execute_tool(fn_name, args, self.cwd, self.config.shell)
                    first_line = result.splitlines()[0] if result else "OK"
                    self.console.print(f"[green]  -> {first_line[:110]}[/green]")
                else:
                    result = "Accion cancelada por el usuario."
                    self.console.print("[red]  -> Cancelado por el usuario.[/red]")

                self.messages.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": result,
                })

        self.console.print(f"[yellow]Se alcanzo el limite de {self.config.max_steps} pasos de agente.[/yellow]")