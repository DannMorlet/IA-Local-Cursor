import json
import os
import platform
import shutil
from dataclasses import dataclass, asdict
from pathlib import Path


def _config_directory() -> Path:
    override = os.environ.get("MATICK_CODE_HOME")
    if override:
        return Path(override)
    try:
        return Path.home() / ".matick_code"
    except RuntimeError:
        fallback = os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP") or str(Path.cwd())
        return Path(fallback) / "matick_code"


CONFIG_DIR = _config_directory()
CONFIG_FILE = CONFIG_DIR / "config.json"
HISTORY_FILE = CONFIG_DIR / "history"


def detect_default_shell() -> str:
    if platform.system().lower() == "windows":
        local = os.environ.get("LOCALAPPDATA")
        for c in ([Path(local) / "Microsoft" / "WindowsApps" / "pwsh.exe"] if local else []) + [
                Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "PowerShell" / "7" / "pwsh.exe",
                Path(r"C:\IA\Matick Studio LM\runtime\powershell\pwsh.exe")]:
            if c.exists():
                return str(c)   # PowerShell 7.7 con ruta completa
        if shutil.which("pwsh"):
            return "pwsh"
        return "powershell"
    return os.environ.get("SHELL", "/bin/bash")


@dataclass
class MatickConfig:
    api_base: str = "http://127.0.0.1:8787/v1"
    api_key: str = "matick-local"
    model: str = ""
    temperature: float = 0.2
    max_tokens: int = 4096
    auto_approve: bool = False
    max_steps: int = 20
    shell: str = ""

    def __post_init__(self):
        if not self.shell:
            self.shell = detect_default_shell()


def load_config() -> MatickConfig:
    data = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}

    cfg = MatickConfig(**{k: v for k, v in data.items() if k in MatickConfig.__dataclass_fields__})

    if env_base := os.environ.get("MATICK_API_BASE"):
        cfg.api_base = env_base
    if env_key := os.environ.get("MATICK_API_KEY"):
        cfg.api_key = env_key
    if env_model := os.environ.get("MATICK_MODEL"):
        cfg.model = env_model
    return cfg


def save_config(cfg: MatickConfig) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    data = asdict(cfg)
    if os.environ.get("MATICK_API_KEY"):
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8")) if CONFIG_FILE.exists() else {}
        except Exception:
            saved = {}
        data["api_key"] = saved.get("api_key", "matick-local")
    CONFIG_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
