"""Funciones de Excel que pycel no trae, para que la vista previa de Matick calcule lo mismo que Excel/Google Sheets.
Solo se usan para CALCULAR la vista previa: el .xlsx guarda las fórmulas originales."""
from __future__ import annotations

import datetime as _dt
import math
import statistics


def _plano(*args):
    for a in args:
        if isinstance(a, (tuple, list)):
            for b in a:
                yield from _plano(b)
        else:
            yield a


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def counta(*args):
    return sum(1 for v in _plano(*args) if v is not None and v != "")


def countblank(*args):
    return sum(1 for v in _plano(*args) if v is None or v == "")


def median(*args):
    xs = [v for v in _plano(*args) if _num(v)]
    return statistics.median(xs) if xs else 0


def stdev(*args):
    xs = [v for v in _plano(*args) if _num(v)]
    return statistics.stdev(xs) if len(xs) > 1 else 0


def proper(texto):
    return str(texto or "").title()


def textjoin(sep, ignorar, *args):
    return str(sep).join(str(v) for v in _plano(*args) if not (ignorar and (v is None or v == "")))


def pmt(tasa, nper, va, vf=0, tipo=0):
    tasa, nper, va, vf = float(tasa), float(nper), float(va), float(vf or 0)
    if tasa == 0:
        return -(va + vf) / nper
    f = (1 + tasa) ** nper
    return -(tasa * (va * f + vf)) / ((1 + tasa * (1 if tipo else 0)) * (f - 1))


def rank(valor, rango, orden=0):
    xs = sorted((v for v in _plano(rango) if _num(v)), reverse=not orden)
    return xs.index(valor) + 1 if valor in xs else "#N/A"


def xlookup(buscar, en, devolver, si_no=None, *_):
    a, b = list(_plano(en)), list(_plano(devolver))
    for i, v in enumerate(a):
        if v == buscar or (isinstance(v, str) and isinstance(buscar, str) and v.lower() == buscar.lower()):
            return b[i] if i < len(b) else "#N/A"
    return si_no if si_no is not None else "#N/A"


def _fecha(v):
    if isinstance(v, (_dt.date, _dt.datetime)):
        return v if isinstance(v, _dt.date) else v.date()
    if _num(v):
        return (_dt.datetime(1899, 12, 30) + _dt.timedelta(days=float(v))).date()
    return _dt.date.fromisoformat(str(v)[:10])


def datedif(inicio, fin, unidad):
    a, b, u = _fecha(inicio), _fecha(fin), str(unidad).upper()
    if u == "D":
        return (b - a).days
    meses = (b.year - a.year) * 12 + b.month - a.month - (1 if b.day < a.day else 0)
    return meses if u == "M" else meses // 12 if u == "Y" else (b - a).days


def networkdays(inicio, fin, *_):
    a, b = _fecha(inicio), _fecha(fin)
    paso = 1 if b >= a else -1
    n, d = 0, a
    while (d <= b) if paso > 0 else (d >= b):
        n += d.weekday() < 5
        d += _dt.timedelta(days=paso)
    return n * paso


def irr(*args):
    flujos = [v for v in _plano(*args) if _num(v)]
    tasa = 0.1
    for _ in range(100):
        f = sum(c / (1 + tasa) ** i for i, c in enumerate(flujos))
        df = sum(-i * c / (1 + tasa) ** (i + 1) for i, c in enumerate(flujos))
        if df == 0:
            break
        nueva = tasa - f / df
        if abs(nueva - tasa) < 1e-10:
            return nueva
        tasa = nueva
    return tasa if math.isfinite(tasa) else "#NUM!"
