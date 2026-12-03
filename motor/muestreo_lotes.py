"""Muestreo por lotes de planes matemáticos de Tal (plan maestro, ítems 0101–0103, 0107 y 0124).

La GRU procesa el prompt una sola vez. Después clona su estado oculto en N ramas y
genera N consultas en paralelo. Cada rama tiene su propia temperatura y la rama 0 es
voraz, igual que `planificar_mate()`.

Gramática ligera: la cabecera `{"m":"mate","q":"` se escribe forzada y su probabilidad
se mide aparte (`logp_cabecera`); así decidir «¿es mate?» queda separado de escribir la
consulta. Dentro de `q` solo se permiten bytes ASCII imprimibles sin diagonal invertida.
La comilla `"` termina la consulta. Las 362 consultas de validación de v4 cumplen esa regla.
"""
from __future__ import annotations

from dataclasses import dataclass

import torch

from motor.red import BOS, CORTE_LOGIT, VOCAB_SIZE

CABECERA_MATE = b'{"m":"mate","q":"'
COMILLA = ord('"')
TEMPERATURAS_DEFECTO = (0.0, 0.4, 0.7, 1.0)


@dataclass
class Candidato:
    consulta_enmascarada: str
    logp_media: float  # log-probabilidad media por byte de la consulta
    temperatura: float
    terminada: bool  # False si alcanzó el límite sin cerrar la comilla


@dataclass
class Muestreo:
    logp_cabecera: float  # log P('{"m":"mate","q":"' | intención)
    candidatos: list[Candidato]


def _mascara_consulta(device: torch.device) -> torch.Tensor:
    """True en los bytes permitidos dentro de q."""
    permitidos = torch.zeros(VOCAB_SIZE, dtype=torch.bool, device=device)
    permitidos[0x20:0x7F] = True
    permitidos[0x5C] = False  # diagonal invertida: rompería el JSON
    return permitidos


def _temperaturas_por_rama(n: int, temperaturas: tuple[float, ...]) -> list[float]:
    """Reparte las temperaturas en bloques; la rama 0 siempre usa la primera (voraz)."""
    return [temperaturas[(i * len(temperaturas)) // n] for i in range(n)]


@dataclass
class Salida:
    texto: str  # cabecera forzada + lo que generó la rama
    logp_media: float
    temperatura: float
    terminada: bool  # llegó a EOS antes del límite


@torch.inference_mode()
def muestrear_lotes(
    modelo: torch.nn.Module,
    prompt: str,
    cabecera: str = "",
    n: int = 16,
    temperaturas: tuple[float, ...] = TEMPERATURAS_DEFECTO,
    limite: int = 200,
    semilla: int = 0,
) -> list[Salida]:
    """Versión general: N continuaciones de `prompt + cabecera` que terminan en EOS (bytes 0x20–0xFF)."""
    from motor.red import EOS

    dev = next(modelo.parameters()).device
    cab = list(cabecera.encode("utf-8"))
    logits, h = modelo(torch.tensor([[BOS, *prompt.encode("utf-8"), *cab]], dtype=torch.long, device=dev))
    h = h.expand(-1, n, -1).contiguous()
    ultimo = logits[:, -1].float().expand(n, -1).clone()
    temps = torch.tensor(_temperaturas_por_rama(n, temperaturas), device=dev).unsqueeze(1)
    permitidos = torch.zeros(VOCAB_SIZE, dtype=torch.bool, device=dev)
    permitidos[0x20:0x100] = True
    permitidos[EOS] = True
    gen = torch.Generator(device=dev).manual_seed(semilla)
    salida = torch.zeros((n, limite), dtype=torch.long, device=dev)
    suma = torch.zeros(n, device=dev)
    largo = torch.zeros(n, dtype=torch.long, device=dev)
    viva = torch.ones(n, dtype=torch.bool, device=dev)
    for paso in range(limite):
        z = ultimo.masked_fill(~permitidos, float("-inf"))
        lp = torch.log_softmax(z, -1)
        rec = torch.where(z < z.amax(-1, keepdim=True) - CORTE_LOGIT, z - 1e4, z)
        u = torch.rand(rec.shape, device=dev, generator=gen).clamp_(1e-9, 1 - 1e-9)
        tok = torch.where(temps > 0, (rec - torch.log(-torch.log(u)) * temps).argmax(-1, keepdim=True),
                          z.argmax(-1, keepdim=True)).squeeze(1)
        fin = tok == EOS
        suma += torch.where(viva, lp.gather(1, tok.unsqueeze(1)).squeeze(1), torch.zeros_like(suma))
        escribe = viva & ~fin
        salida[escribe, paso] = tok[escribe]
        largo += escribe.long()
        viva &= ~fin
        if not bool(viva.any()):
            break
        sig, h = modelo(tok.unsqueeze(1), h)
        ultimo = sig[:, -1].float()
    s_cpu, l_cpu = salida.cpu(), largo.cpu()
    return [
        Salida(
            texto=cabecera + bytes(s_cpu[i, : int(l_cpu[i])].tolist()).decode("utf-8", errors="replace"),
            logp_media=float(suma[i]) / max(int(l_cpu[i]) + 1, 1),
            temperatura=float(temps[i, 0]),
            terminada=not bool(viva[i]),
        )
        for i in range(n)
    ]


@torch.inference_mode()
def muestrear_planes_mate(
    modelo: torch.nn.Module,
    intencion_enmascarada: str,
    n: int = 32,
    temperaturas: tuple[float, ...] = TEMPERATURAS_DEFECTO,
    limite: int = 160,
    semilla: int = 0,
) -> Muestreo:
    dev = next(modelo.parameters()).device
    prompt = [BOS, *("Intencion: " + intencion_enmascarada + "\nPlan: ").encode("utf-8")]
    cabecera = list(CABECERA_MATE)

    # Prefill único (prompt + cabecera forzada) y probabilidad exacta de la cabecera.
    ids = torch.tensor([prompt + cabecera], dtype=torch.long, device=dev)
    logits, h = modelo(ids)
    logp = torch.log_softmax(logits[0].float(), -1)
    inicio = len(prompt) - 1  # el logit en la posición t predice el byte t+1
    logp_cabecera = float(sum(logp[inicio + j, b] for j, b in enumerate(cabecera)))

    # Clonar el estado en N ramas.
    h = h.expand(-1, n, -1).contiguous()
    ultimo = logits[:, -1].float().expand(n, -1).clone()
    temps = torch.tensor(_temperaturas_por_rama(n, temperaturas), device=dev).unsqueeze(1)
    muestrea = temps > 0
    permitidos = _mascara_consulta(dev)
    gen = torch.Generator(device=dev).manual_seed(semilla)

    salida = torch.zeros((n, limite), dtype=torch.long, device=dev)
    suma_logp = torch.zeros(n, device=dev)
    largo = torch.zeros(n, dtype=torch.long, device=dev)
    viva = torch.ones(n, dtype=torch.bool, device=dev)

    for paso in range(limite):
        z = ultimo.masked_fill(~permitidos, float("-inf"))
        lp = torch.log_softmax(z, -1)
        # Igual que motor.red.elegir_token: solo bytes plausibles (min-p) al muestrear.
        recortado = torch.where(z < z.amax(-1, keepdim=True) - CORTE_LOGIT, z - 1e4, z)
        u = torch.rand(recortado.shape, device=dev, generator=gen).clamp_(1e-9, 1 - 1e-9)
        ruido = -torch.log(-torch.log(u)) * temps
        tok = torch.where(muestrea, (recortado + ruido).argmax(-1, keepdim=True), z.argmax(-1, keepdim=True)).squeeze(1)

        cierra = tok == COMILLA
        suma_logp += torch.where(viva, lp.gather(1, tok.unsqueeze(1)).squeeze(1), torch.zeros_like(suma_logp))
        escribe = viva & ~cierra
        salida[escribe, paso] = tok[escribe]
        largo += escribe.long()
        viva &= ~cierra
        if not bool(viva.any()):
            break
        ultimo_l, h = modelo(tok.unsqueeze(1), h)
        ultimo = ultimo_l[:, -1].float()

    candidatos = []
    salida_cpu, largo_cpu = salida.cpu(), largo.cpu()
    for i in range(n):
        crudo = bytes(salida_cpu[i, : int(largo_cpu[i])].tolist())
        candidatos.append(
            Candidato(
                consulta_enmascarada=crudo.decode("ascii").strip(),
                logp_media=float(suma_logp[i]) / max(int(largo_cpu[i]) + 1, 1),
                temperatura=float(temps[i, 0]),
                terminada=not bool(viva[i]),
            )
        )
    return Muestreo(logp_cabecera=logp_cabecera, candidatos=candidatos)
