"""Mando virtual de Xbox 360 para jugar en la PC con el control conectado al teléfono (Morlet Reloj → Matick Link).

Corre con el Python de runtime\\aprendizaje-local (tiene vgamepad + driver ViGEmBus). Lee por stdin una línea JSON
por estado: {"b": botones XUSB (bits), "lx","ly","rx","ry": -32768..32767, "lt","rt": 0..255}. "fin" lo cierra.
Responde por stdout {"listo": true} o {"error": "..."}.
"""
import json
import sys

try:
    import vgamepad as vg
    mando = vg.VX360Gamepad()
except Exception as exc:  # noqa: BLE001
    print(json.dumps({"error": "No pude crear el mando virtual (¿falta ViGEmBus?): %s" % str(exc)[:200]}), flush=True)
    sys.exit(1)

print(json.dumps({"listo": True}), flush=True)


def eje(v):
    try:
        return max(-32768, min(32767, int(v)))
    except (TypeError, ValueError):
        return 0


def gatillo(v):
    try:
        return max(0, min(255, int(v)))
    except (TypeError, ValueError):
        return 0


for linea in sys.stdin:
    linea = linea.strip()
    if linea == "fin":
        break
    try:
        e = json.loads(linea)
    except ValueError:
        continue
    try:
        mando.report.wButtons = int(e.get("b", 0)) & 0xF7FF
    except (TypeError, ValueError):
        mando.report.wButtons = 0
    mando.left_joystick(x_value=eje(e.get("lx")), y_value=eje(e.get("ly")))
    mando.right_joystick(x_value=eje(e.get("rx")), y_value=eje(e.get("ry")))
    mando.left_trigger(value=gatillo(e.get("lt")))
    mando.right_trigger(value=gatillo(e.get("rt")))
    mando.update()

mando.reset()
mando.update()
