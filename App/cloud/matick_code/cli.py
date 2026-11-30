import argparse
import ctypes
import os
import subprocess
import sys
from pathlib import Path

from .compat import Console, FileHistory, Panel, PromptSession, Table

from .agent import MatickAgent
from .client import MatickLMClient
from .config import CONFIG_DIR, HISTORY_FILE, load_config, save_config

BANNER = """[bold cyan]
 ███╗   ███╗ █████╗ ████████╗██╗ ██████╗██╗  ██╗     ██████╗ ██████╗ ██████╗ ███████╗
 ████╗ ████║██╔══██╗╚══██╔══╝██║██╔════╝██║ ██╔╝    ██╔════╝██╔═══██╗██╔══██╗██╔════╝
 ██╔████╔██║███████║   ██║   ██║██║     █████╔╝     ██║     ██║   ██║██║  ██║█████╗
 ██║╚██╔╝██║██╔══██║   ██║   ██║██║     ██╔═██╗     ██║     ██║   ██║██║  ██║██╔══╝
 ██║ ╚═╝ ██║██║  ██║   ██║   ██║╚██████╗██║  ██╗    ╚██████╗╚██████╔╝██████╔╝███████╗
 ╚═╝     ╚═╝╚═╝  ╚═╝   ╚═╝   ╚═╝ ╚═════╝╚═╝  ╚═╝     ╚═════╝ ╚═════╝ ╚═════╝ ╚══════╝
[/bold cyan][dim]Agente de programacion en terminal para Matick Studio LM[/dim]"""


def resolve_model(client: MatickLMClient, cfg, console: Console) -> str:
    if cfg.model:
        return cfg.model
    try:
        models = client.list_models()
        if models:
            cfg.model = models[0]
            return cfg.model
    except Exception as exc:
        console.print(f"[yellow]No se pudo conectar a Matick Studio LM ({cfg.api_base}): {exc}[/yellow]")
    return "local-model"


def print_help(console: Console) -> None:
    table = Table(title="Comandos de Matick Code", show_header=True, header_style="bold cyan")
    table.add_column("Comando", style="bold green")
    table.add_column("Descripcion")
    rows = [
        ("/help", "Muestra esta ayuda"),
        ("/model [nombre]", "Lista los modelos en Matick Studio LM o cambia al indicado"),
        ("/url [url]", "Cambia la URL de la API (por defecto http://localhost:1234/v1)"),
        ("/auto", "Activa/desactiva aprobacion automatica de comandos y archivos"),
        ("/cd <ruta>", "Cambia el directorio de trabajo actual"),
        ("/init", "Genera un archivo MATICK.md analizando el proyecto"),
        ("/clear", "Reinicia la conversacion actual"),
        ("/status", "Muestra la configuracion y contexto actual"),
        ("!<comando>", "Ejecuta un comando directo en PowerShell/Bash"),
        ("/exit", "Sale de Matick Code"),
    ]
    for cmd, desc in rows:
        table.add_row(cmd, desc)
    console.print(table)


def run_direct_shell(cmd: str, cwd: Path, shell: str) -> None:
    if os.name == "nt" and ("powershell" in shell.lower() or "pwsh" in shell.lower()):
        proc_cmd = [shell, "-NoProfile", "-Command", cmd]
    else:
        proc_cmd = [shell, "-c", cmd]
    subprocess.run(proc_cmd, cwd=str(cwd))


def main() -> None:
    parser = argparse.ArgumentParser(prog="matick", description="Matick Code CLI para Matick Studio LM")
    parser.add_argument("-p", "--prompt", help="Ejecuta un unico prompt y termina (modo scripting)")
    parser.add_argument("-m", "--model", help="Nombre del modelo en Matick Studio LM")
    parser.add_argument("-u", "--url", help="URL base de la API OpenAI-compatible")
    parser.add_argument("--auto", action="store_true", help="Aprueba automaticamente ediciones y comandos")
    args = parser.parse_args()

    console = Console()
    cfg = load_config()
    if args.url:
        cfg.api_base = args.url
    if args.model:
        cfg.model = args.model
    if args.auto:
        cfg.auto_approve = True

    cwd = Path.cwd()
    if os.name == "nt":
        try:
            ctypes.windll.kernel32.SetConsoleTitleW(f"Matick Code | {cwd.name}")
        except Exception:
            pass
    client = MatickLMClient(cfg.api_base, cfg.api_key)
    cfg.model = resolve_model(client, cfg, console)
    agent = MatickAgent(cfg, client, console, cwd)

    piped_input = ""
    if not sys.stdin.isatty():
        piped_input = sys.stdin.read().strip()

    if args.prompt or piped_input:
        full_prompt = f"{piped_input}\n\n{args.prompt}".strip() if piped_input else args.prompt
        agent.run_turn(full_prompt)
        return

    console.print(BANNER)
    console.print(
        Panel(
            f"[bold]API:[/bold] {cfg.api_base}   [bold]Modelo:[/bold] {cfg.model}   "
            f"[bold]Shell:[/bold] {cfg.shell}\n[bold]Directorio:[/bold] {cwd}\n"
            "[dim]Escribe /help para ver comandos, !<cmd> para shell directa o /exit para salir.[/dim]",
            border_style="cyan",
        )
    )

    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    session = PromptSession(history=FileHistory(str(HISTORY_FILE)))

    while True:
        try:
            text = session.prompt(f"matick ({cwd.name}) > ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]Hasta luego![/dim]")
            break

        if not text:
            continue

        if text.startswith("!"):
            run_direct_shell(text[1:].strip(), agent.cwd, cfg.shell)
            continue

        if text.startswith("/"):
            parts = text.split(maxsplit=1)
            cmd = parts[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""

            if cmd in ("/exit", "/quit", "/q"):
                console.print("[dim]Hasta luego![/dim]")
                break
            elif cmd == "/help":
                print_help(console)
            elif cmd == "/clear":
                agent.reset_session()
                console.print("[green]Conversacion reiniciada.[/green]")
            elif cmd == "/auto":
                cfg.auto_approve = not cfg.auto_approve
                console.print(f"[cyan]Auto-aprobacion: {'ACTIVADA' if cfg.auto_approve else 'DESACTIVADA'}[/cyan]")
            elif cmd == "/url":
                if arg:
                    cfg.api_base = arg.rstrip("/")
                    client.api_base = cfg.api_base
                    save_config(cfg)
                    console.print(f"[green]URL actualizada a {cfg.api_base}[/green]")
                else:
                    console.print(f"URL actual: {cfg.api_base}")
            elif cmd == "/model":
                if arg:
                    cfg.model = arg
                    save_config(cfg)
                    console.print(f"[green]Modelo cambiado a {cfg.model}[/green]")
                else:
                    try:
                        models = client.list_models()
                        console.print("[cyan]Modelos disponibles en Matick Studio LM:[/cyan]")
                        for m in models:
                            mark = " (activo)" if m == cfg.model else ""
                            console.print(f"  * {m}{mark}")
                    except Exception as exc:
                        console.print(f"[red]Error listando modelos: {exc}[/red]")
            elif cmd == "/cd":
                if not arg:
                    console.print(f"Directorio actual: {agent.cwd}")
                else:
                    new_dir = (agent.cwd / arg).resolve() if not Path(arg).is_absolute() else Path(arg).resolve()
                    if new_dir.exists() and new_dir.is_dir():
                        agent.cwd = new_dir
                        cwd = new_dir
                        os.chdir(new_dir)
                        agent.refresh_system_prompt()
                        console.print(f"[green]Directorio cambiado a {new_dir}[/green]")
                    else:
                        console.print(f"[red]No existe el directorio: {new_dir}[/red]")
            elif cmd == "/status":
                console.print(
                    f"[bold]API:[/bold] {cfg.api_base}\n"
                    f"[bold]Modelo:[/bold] {cfg.model}\n"
                    f"[bold]Auto-aprobacion:[/bold] {cfg.auto_approve}\n"
                    f"[bold]Mensajes en contexto:[/bold] {len(agent.messages)}\n"
                    f"[bold]Directorio:[/bold] {agent.cwd}"
                )
            elif cmd == "/init":
                agent.run_turn(
                    "Analiza este proyecto usando list_dir y read_file (por ejemplo README, package.json, pyproject.toml) "
                    "y crea un archivo MATICK.md conciso con la arquitectura, comandos de build/test y convenciones del proyecto."
                )
            else:
                console.print(f"[yellow]Comando desconocido: {cmd}. Usa /help.[/yellow]")
            continue

        try:
            agent.run_turn(text)
        except KeyboardInterrupt:
            console.print("\n[yellow]Generacion interrumpida.[/yellow]")
        except Exception as exc:
            console.print(f"\n[bold red]Error:[/bold red] {exc}")