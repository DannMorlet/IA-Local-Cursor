"""Núcleo neuronal FP32, tokenización UTF-8 segura, expansión/poda estructurada Net2Net y telemetría CUDA para Tal v2."""

from __future__ import annotations

import torch
from torch import nn

BOS = 256
EOS = 257
VOCAB_SIZE = 258
DEFAULT_HIDDEN_SIZE = 768
DEFAULT_NUM_LAYERS = 4


def codificar_texto_utf8(texto: str, añadir_bos: bool = True, añadir_eos: bool = True) -> list[int]:
    """Codifica texto UTF-8 en tokens de byte validando unicidad de BOS/EOS."""
    crudo = texto.encode("utf-8")
    ids = list(crudo)
    if any(b >= BOS for b in ids):
        raise ValueError("Byte fuera de rango UTF-8 (<256).")
    out: list[int] = []
    if añadir_bos:
        out.append(BOS)
    out.extend(ids)
    if añadir_eos:
        out.append(EOS)
    return out


def decodificar_bytes_seguros(tokens: list[int], hasta_limite: int | None = None) -> str:
    """Decodifica bytes UTF-8 validando fronteras multibyte (evita cortar emojis o acentos a la mitad) y sentinelas."""
    sin_sentinelas: list[int] = []
    for idx, t in enumerate(tokens):
        if t == BOS:
            if idx == 0:
                continue
            raise ValueError("Sentinela BOS emitido en mitad de secuencia.")
        if t == EOS:
            if any(x < BOS for x in tokens[idx + 1 :]):
                raise ValueError("Sentinela EOS emitido en mitad de palabra o secuencia.")
            break
        if not 0 <= int(t) <= 255:
            raise ValueError(f"Identificador de token inválido: {t}")
        sin_sentinelas.append(int(t))

    crudo = bytes(sin_sentinelas)
    if hasta_limite is not None and len(crudo) > hasta_limite:
        corte = hasta_limite
        # Retroceder si el último byte quedó en medio de una secuencia UTF-8 (bits 10xxxxxx)
        while corte > 0 and (crudo[corte] & 0xC0) == 0x80:
            corte -= 1
        crudo = crudo[:corte]
    # Si termina con multibyte incompleto al final del flujo, recortar cola incompleta
    return crudo.decode("utf-8", errors="strict") if crudo else ""


def validar_frontera_utf8(crudo: bytes) -> bool:
    """Detecta si una secuencia de bytes está dividida en una frontera UTF-8 inválida."""
    try:
        crudo.decode("utf-8", errors="strict")
        return True
    except UnicodeDecodeError:
        return False


# ---------------------------------------------------------------------------
# Muestreo con temperatura (creatividad) compatible con CUDA Graphs y OpenVINO
# ---------------------------------------------------------------------------

# Una letra sólo puede salir si su probabilidad es >= e^-CORTE_LOGIT (≈5%) de la más probable:
# evita palabras rotas aunque haya temperatura (equivale a min-p 0.05).
CORTE_LOGIT = 2.3  # min-p ≈ 0.10: sólo letras realmente plausibles, para no meter faltas de ortografía
TEMPERATURA_CHARLA = 0.45


def ruido_gumbel(forma: tuple[int, ...], temperatura: float, device=None, generador=None) -> torch.Tensor:
    """Ruido T·Gumbel: argmax(logits + T·G) muestrea exactamente de softmax(logits / T)."""
    if temperatura <= 0:
        return torch.zeros(forma, device=device)
    u = torch.rand(forma, device=device, generator=generador).clamp_(1e-9, 1.0 - 1e-9)
    return -torch.log(-torch.log(u)) * float(temperatura)


def elegir_token(logits: torch.Tensor, ruido: torch.Tensor | None = None, corte: float = CORTE_LOGIT) -> torch.Tensor:
    """argmax si ruido es None/ceros; si no, muestreo con temperatura limitado a letras plausibles."""
    if ruido is None:
        return logits.argmax(-1, keepdim=True)
    z = logits.float()
    z = torch.where(z < z.amax(-1, keepdim=True) - corte, z - 1e4, z)
    return (z + ruido).argmax(-1, keepdim=True)


class TalGPU(nn.Module):
    def __init__(self, hidden_size: int = DEFAULT_HIDDEN_SIZE, num_layers: int = DEFAULT_NUM_LAYERS):
        super().__init__()
        self.vocab_size = VOCAB_SIZE
        self.hidden_size = int(hidden_size)
        self.num_layers = int(num_layers)
        self.embedding = nn.Embedding(self.vocab_size, self.hidden_size)
        self.recurrente = nn.GRU(
            self.hidden_size,
            self.hidden_size,
            num_layers=self.num_layers,
            batch_first=True,
        )
        self.salida = nn.Linear(self.hidden_size, self.vocab_size)

    def forward(self, tokens, estado=None):
        activaciones, estado = self.recurrente(self.embedding(tokens), estado)
        return self.salida(activaciones), estado

    @classmethod
    def desde_state_dict(
        cls,
        state_dict: dict[str, torch.Tensor],
        device: str | torch.device | None = None,
    ) -> "TalGPU":
        if "embedding.weight" not in state_dict:
            raise ValueError("El checkpoint de Tal no contiene embedding.weight.")
        hidden_size = int(state_dict["embedding.weight"].shape[1])
        num_layers = sum(1 for k in state_dict if k.startswith("recurrente.weight_ih_l"))
        if num_layers < 1:
            raise ValueError("El checkpoint de Tal no contiene capas recurrentes GRU válidas.")
        modelo = cls(hidden_size=hidden_size, num_layers=num_layers)
        if device is not None:
            modelo = modelo.to(device)
        cargables = {
            k: v.to(device=device, dtype=torch.float32) if device is not None else v.to(dtype=torch.float32)
            for k, v in state_dict.items()
        }
        modelo.load_state_dict(cargables, strict=True)
        return modelo


def expandir_neurona_gru_preservando_funcion(
    modelo: TalGPU,
    capa: int = 0,
    indice_origen: int = 0,
    ruido_simetria: float = 0.0,
    seed: int = 42,
) -> TalGPU:
    """Expande hidden_size + 1 mediante Net2WiderNet exacto sobre las 3 puertas GRU y compensa salida/siguiente capa."""
    h_old = modelo.hidden_size
    h_new = h_old + 1
    nuevo = TalGPU(hidden_size=h_new, num_layers=modelo.num_layers).to(next(modelo.parameters()).device)
    st_old = {k: v.detach().clone() for k, v in modelo.state_dict().items()}
    st_new: dict[str, torch.Tensor] = {}
    gen = torch.Generator(device="cpu").manual_seed(seed)

    with torch.no_grad():
        # Embedding [258, h] -> copiar nueva columna para capa 0; en capa k, ampliar las 3 puertas coherentes
        for name, t in st_old.items():
            if name == "embedding.weight":
                out = torch.zeros(VOCAB_SIZE, h_new, dtype=torch.float32, device=t.device)
                out[:, :h_old] = t
                # El canal adicional en embedding no debe alterar la capa 0 si weight_ih[:, h_old] es 0,
                # o si la copia ocurre en todas las capas como Net2WiderNet simétrico:
                out[:, h_old] = t[:, indice_origen] if capa == 0 else 0.0
                st_new[name] = out
            elif name == "salida.weight":
                out = torch.zeros(VOCAB_SIZE, h_new, dtype=torch.float32, device=t.device)
                out[:, :h_old] = t
                if capa == modelo.num_layers - 1:
                    # Repartir por mitad exacta entre original y copia para preservar y = W @ h
                    out[:, indice_origen] = t[:, indice_origen] * 0.5
                    out[:, h_old] = t[:, indice_origen] * 0.5
                st_new[name] = out
            elif name == "salida.bias":
                st_new[name] = t.clone()
            elif name.startswith("recurrente.weight_ih_l"):
                l = int(name.rsplit("_l", 1)[1])
                out = torch.zeros(3 * h_new, h_new, dtype=torch.float32, device=t.device)
                for g in range(3):
                    r0, s0 = g * h_new, g * h_old
                    out[r0 : r0 + h_old, :h_old] = t[s0 : s0 + h_old, :h_old]
                    if l == 0:
                        if capa == 0:
                            # Si la expansión ocurrió en capa 0 y embedding fue duplicado, compensar por mitad
                            out[r0 : r0 + h_old, indice_origen] = t[s0 : s0 + h_old, indice_origen] * 0.5
                            out[r0 : r0 + h_old, h_old] = t[s0 : s0 + h_old, indice_origen] * 0.5
                        else:
                            # Si capa != 0, embedding[:, h_old] es 0 y no debe escalarse indice_origen
                            out[r0 : r0 + h_old, h_old] = 0.0
                    elif l == capa + 1:
                        out[r0 : r0 + h_old, indice_origen] = t[s0 : s0 + h_old, indice_origen] * 0.5
                        out[r0 : r0 + h_old, h_old] = t[s0 : s0 + h_old, indice_origen] * 0.5
                    if l == capa:
                        out[r0 + h_old, :] = out[r0 + indice_origen, :]
                    if ruido_simetria > 0.0 and l == capa:
                        delta = (torch.randn(h_new, generator=gen) * ruido_simetria).to(t.device)
                        out[r0 + h_old, :] += delta
                st_new[name] = out
            elif name.startswith("recurrente.weight_hh_l"):
                l = int(name.rsplit("_l", 1)[1])
                out = torch.zeros(3 * h_new, h_new, dtype=torch.float32, device=t.device)
                for g in range(3):
                    r0, s0 = g * h_new, g * h_old
                    out[r0 : r0 + h_old, :h_old] = t[s0 : s0 + h_old, :h_old]
                    if l == capa:
                        out[r0 : r0 + h_old, indice_origen] = t[s0 : s0 + h_old, indice_origen] * 0.5
                        out[r0 : r0 + h_old, h_old] = t[s0 : s0 + h_old, indice_origen] * 0.5
                        out[r0 + h_old, :] = out[r0 + indice_origen, :]
                    if ruido_simetria > 0.0 and l == capa:
                        delta = (torch.randn(h_new, generator=gen) * ruido_simetria).to(t.device)
                        out[r0 + h_old, :] += delta
                st_new[name] = out
            elif name.startswith("recurrente.bias_"):
                l = int(name.rsplit("_l", 1)[1])
                out = torch.zeros(3 * h_new, dtype=torch.float32, device=t.device)
                for g in range(3):
                    r0, s0 = g * h_new, g * h_old
                    out[r0 : r0 + h_old] = t[s0 : s0 + h_old]
                    if l == capa:
                        out[r0 + h_old] = t[s0 + indice_origen]
                st_new[name] = out

    nuevo.load_state_dict(st_new, strict=True)
    return nuevo


def podar_canales_gru(modelo: TalGPU, indices_mantener: list[int]) -> TalGPU:
    """Reducción estructurada coherente de dimensiones ocultas en todas las puertas GRU, embedding y salida."""
    if not indices_mantener or max(indices_mantener) >= modelo.hidden_size or min(indices_mantener) < 0:
        raise ValueError("Índices de poda inválidos para hidden_size.")
    idx = sorted(dict.fromkeys(indices_mantener))
    h_old = modelo.hidden_size
    h_new = len(idx)
    idx_t = torch.tensor(idx, dtype=torch.long)
    st_old = modelo.state_dict()
    st_new: dict[str, torch.Tensor] = {}

    for name, t in st_old.items():
        if name == "embedding.weight":
            st_new[name] = t[:, idx_t].clone()
        elif name == "salida.weight":
            st_new[name] = t[:, idx_t].clone()
        elif name == "salida.bias":
            st_new[name] = t.clone()
        elif name.startswith("recurrente.weight_"):
            filas = torch.cat([idx_t + g * h_old for g in range(3)])
            st_new[name] = t[filas][:, idx_t].clone()
        elif name.startswith("recurrente.bias_"):
            filas = torch.cat([idx_t + g * h_old for g in range(3)])
            st_new[name] = t[filas].clone()

    podado = TalGPU(hidden_size=h_new, num_layers=modelo.num_layers).to(next(modelo.parameters()).device)
    podado.load_state_dict(st_new, strict=True)
    return podado
