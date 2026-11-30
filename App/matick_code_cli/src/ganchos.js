"use strict";

const { spawnSync } = require("node:child_process");

class GestorGanchos {
  constructor(ganchos = {}, shell = "powershell.exe", depurar = () => {}) {
    this.ganchos = {
      antes_herramienta: Array.isArray(ganchos.antes_herramienta) ? ganchos.antes_herramienta : [],
      despues_herramienta: Array.isArray(ganchos.despues_herramienta) ? ganchos.despues_herramienta : [],
      al_enviar: Array.isArray(ganchos.al_enviar) ? ganchos.al_enviar : [],
      al_terminar: Array.isArray(ganchos.al_terminar) ? ganchos.al_terminar : [],
    };
    this.shell = shell;
    this.depurar = depurar;
  }

  listar() {
    const out = [];
    for (const [evento, lista] of Object.entries(this.ganchos)) {
      for (const item of lista) {
        const def = typeof item === "string" ? { comando: item, filtro: "*" } : item;
        out.push({ evento, filtro: def.filtro || "*", comando: def.comando || "" });
      }
    }
    return out;
  }

  ejecutar(evento, carga, cwd) {
    const lista = this.ganchos[evento] || [];
    if (!lista.length) return { bloqueado: false, eventos: [] };

    const eventos = [];
    for (const item of lista) {
      const def = typeof item === "string" ? { comando: item, filtro: "*" } : item;
      if (!def || !def.comando) continue;

      if (def.filtro && def.filtro !== "*" && carga.herramienta) {
        const rx = new RegExp("^" + String(def.filtro).replace(/\*/g, ".*") + "$", "i");
        if (!rx.test(carga.herramienta)) continue;
      }

      const esWin = process.platform === "win32";
      const esPwsh = /pwsh|powershell/i.test(this.shell);
      const cmdArgs = esWin && esPwsh
        ? ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", def.comando]
        : ["-c", def.comando];

      this.depurar("ganchos", `Ejecutando gancho ${evento}: ${def.comando}`);
      const res = spawnSync(this.shell, cmdArgs, {
        cwd,
        input: JSON.stringify({ evento, ...carga }),
        encoding: "utf8",
        timeout: Number(def.timeout_ms) || 15000,
        windowsHide: true,
      });

      const salida = String(res.stdout || "").trim();
      const errTxt = String(res.stderr || "").trim();
      const codigo = typeof res.status === "number" ? res.status : -1;
      eventos.push({ evento, comando: def.comando, codigo, salida: salida.slice(0, 500) });

      if (codigo === 2) {
        return {
          bloqueado: true,
          motivo: errTxt || salida || `Bloqueado por gancho ${evento} (código 2).`,
          eventos,
        };
      }
      if (salida.startsWith("{")) {
        try {
          const parsed = JSON.parse(salida);
          if (parsed.decision === "bloquear" || parsed.bloquear === true) {
            return {
              bloqueado: true,
              motivo: parsed.motivo || `Bloqueado por gancho ${evento}.`,
              eventos,
            };
          }
        } catch {
          // salida texto normal
        }
      }
    }
    return { bloqueado: false, eventos };
  }
}

module.exports = { GestorGanchos };
