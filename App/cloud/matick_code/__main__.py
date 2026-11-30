from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def _exe_nativo() -> Path | None:
    raiz = Path(__file__).resolve().parents[3]
    candidato = raiz / "Matick Code.exe"
    return candidato if candidato.is_file() else None


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--legado-python" in args:
        sys.argv = [sys.argv[0], *[a for a in args if a != "--legado-python"]]
        from .cli import main

        main()
    else:
        exe = _exe_nativo()
        if exe is not None:
            raise SystemExit(subprocess.call([str(exe), *args]))
        from .cli import main

        main()
