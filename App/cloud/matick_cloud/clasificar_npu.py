"""Clasificador lineal de incidencias con vocabulario bilingüe y abstención."""
import json
import sys
import unicodedata
from pathlib import Path
import numpy as np
import openvino as ov
from openvino import opset13 as op

grupos = {
    "memoria": ["out of memory", "sin memoria", "vram", "memoryerror", "memoria insuficiente"],
    "dependencia": ["modulenotfounderror", "no module named", "dependencia", "falta el modulo", "modulo ausente"],
    "permisos": ["permissionerror", "acceso denegado", "permission denied", "sin permiso", "permisos insuficientes"],
    "conexion": ["connection refused", "conexion rechazada", "sin conexion", "timeout", "tiempo de espera"],
}
def ejecutar():
    texto = unicodedata.normalize("NFKD",sys.stdin.buffer.read().decode("utf8").casefold())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    vocabulario = [x for lista in grupos.values() for x in lista]
    pesos = np.array([[int(x in lista) for lista in grupos.values()] for x in vocabulario], dtype=np.float16)
    entrada = op.parameter([1,len(vocabulario)],np.float16)
    modelo = ov.Model([op.matmul(entrada,op.constant(pesos),False,False)],[entrada])
    compilado = ov.Core().compile_model(modelo,"NPU")
    dispositivos = compilado.get_property("EXECUTION_DEVICES")
    if isinstance(dispositivos,str):
        dispositivos=[dispositivos]
    if not dispositivos or any(d.split(".")[0]!="NPU" for d in dispositivos):
        raise RuntimeError("Dispositivo inesperado")
    vector = np.array([[x in texto for x in vocabulario]],dtype=np.float16)
    puntos = compilado([vector])[0][0]
    categoria = list(grupos)[int(np.argmax(puntos))] if puntos.max()>0 and sum(puntos==puntos.max())==1 else "requiere revisión"
    return {"categoria":categoria,"dispositivo":"NPU"}

if __name__=="__main__":
    print(json.dumps(ejecutar()))
