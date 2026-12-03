"""Votación por resultado equivalente para planes matemáticos (plan maestro, ítems 0112 y 0114).

Cada consulta candidata se resuelve con `motor.matematicas.resolver`. Dos consultas votan
juntas si dan el mismo resultado, aunque estén escritas distinto («158-20» y «-20+158»).

Límite honesto: que SymPy calcule una consulta prueba que es *ejecutable*, no que
responda lo que el usuario preguntó. Por eso el grupo ganador sale de los votos, y
`decidir()` puede abstenerse.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from motor.muestreo_lotes import Candidato

Resolutor = Callable[[str], "str | None"]


@dataclass
class Grupo:
    clave: str  # resultado normalizado que comparten todas sus consultas
    consultas: list[str] = field(default_factory=list)  # desenmascaradas, con repeticiones
    votos: int = 0
    logp_max: float = float("-inf")  # mejor log-prob media por byte dentro del grupo
    incluye_voraz: bool = False  # la rama de temperatura 0 votó por este grupo


@dataclass
class Votacion:
    grupos: list[Grupo]  # ordenados de más a menos votos
    n_total: int  # candidatos muestreados
    n_invalidos: int  # etiqueta inventada, sin cerrar o que SymPy no pudo resolver
    logp_cabecera: float


def nucleo_resultado(texto: str) -> str:
    """El resultado sin la línea que repite la entrada (mismo criterio que el entrenador v4)."""
    partes = re.split(r"=|→", texto, maxsplit=1)
    return (partes[1] if len(partes) > 1 else texto).strip()


def agrupar(
    candidatos: list[Candidato],
    mapa: dict[str, str],
    resolver: Resolutor,
    logp_cabecera: float = 0.0,
    desenmascarar: Callable[[str, dict[str, str]], "str | None"] | None = None,
) -> Votacion:
    """Agrupa los candidatos por resultado. `resolver(q)` devuelve el texto o None si falla."""
    if desenmascarar is None:
        from motor.matematicas import desenmascarar_consulta as desenmascarar

    cache: dict[str, str | None] = {}
    grupos: dict[str, Grupo] = {}
    invalidos = 0
    for c in candidatos:
        q = desenmascarar(c.consulta_enmascarada, mapa) if c.terminada and c.consulta_enmascarada else None
        if not q:
            invalidos += 1
            continue
        if q not in cache:
            cache[q] = resolver(q)
        texto = cache[q]
        if not texto:
            invalidos += 1
            continue
        clave = nucleo_resultado(texto)
        g = grupos.setdefault(clave, Grupo(clave=clave))
        g.consultas.append(q)
        g.votos += 1
        g.logp_max = max(g.logp_max, c.logp_media)
        g.incluye_voraz |= c.temperatura == 0.0
    orden = sorted(grupos.values(), key=lambda g: (g.votos, g.logp_max), reverse=True)
    return Votacion(grupos=orden, n_total=len(candidatos), n_invalidos=invalidos, logp_cabecera=logp_cabecera)


def consulta_representante(g: Grupo) -> str:
    """La forma más repetida dentro del grupo; empata a favor de la más corta."""
    return min(set(g.consultas), key=lambda q: (-g.consultas.count(q), len(q)))


def decidir(v: Votacion) -> Grupo | None:
    """Elige el grupo ganador o devuelve None para que Tal se abstenga."""
    # TODO(human)
    raise NotImplementedError
