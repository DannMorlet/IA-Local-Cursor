"""Reconoce un dígito manuscrito aislado en la región solicitada."""
import base64
import json
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps


def leer_red(path):
    with path.open("rb") as f:
        magic, version, _, cantidad = struct.unpack("<4sIQQ", f.read(24))
        if magic != b"GGUF" or version != 3:
            raise ValueError("Formato visual incompatible")
        for _ in range(cantidad):
            clave = f.read(struct.unpack("<Q",f.read(8))[0]).decode()
            tipo, = struct.unpack("<I",f.read(4))
            if tipo == 8:
                valor = f.read(struct.unpack("<Q",f.read(8))[0])
                if clave == "tal.vision.digitos.v1":
                    return [np.frombuffer(base64.b64decode(p),dtype="<f4").reshape(s) for s,p in json.loads(valor)]
            elif tipo in (4,10):
                f.read(4 if tipo==4 else 8)
            else:
                raise ValueError("Metadatos incompatibles")
    raise ValueError("Faltan pesos de reconocimiento")


def reconocer(im, pregunta, red):
    im = ImageOps.exif_transpose(im).convert("L")
    w,h=im.size
    if "izquierd" in pregunta:
        im=im.crop((0,0,w//2,h))
    elif "derech" in pregunta:
        im=im.crop((w//2,0,w,h))
    im.thumbnail((768,768))
    a=np.asarray(im,dtype=np.float32)
    fondo=np.median(np.concatenate([a[0],a[-1],a[:,0],a[:,-1]]))
    tinta=np.abs(a-fondo)
    ys,xs=np.where(tinta>max(32,tinta.max()*0.22))
    if not len(xs): return None
    recorte=tinta[ys.min():ys.max()+1,xs.min():xs.max()+1]
    rh,rw=recorte.shape
    if rw/rh>1.45: return None
    img=Image.fromarray(recorte.astype("uint8")).resize((min(8,max(2,round(8*rw/rh))),8),Image.Resampling.BOX)
    lienzo=Image.new("L",(8,8))
    lienzo.paste(img,((8-img.width)//2,0))
    x=np.asarray(lienzo,dtype=np.float32).reshape(64)/255
    a,b,c,d=red
    logits=np.maximum(x@a.T+b,0)@c.T+d
    prob=np.exp(logits-logits.max()); prob/=prob.sum()
    return int(prob.argmax()) if prob.max()>=0.90 else None

if __name__ == "__main__":
    import io
    from PIL import UnidentifiedImageError
    try:
        raw = base64.b64decode(sys.stdin.read(), validate=True)
        with Image.open(io.BytesIO(raw)) as imagen:
            if imagen.width * imagen.height > 20_000_000:
                raise ValueError("La imagen supera 20 megapíxeles.")
            resultado = reconocer(imagen, sys.argv[2].casefold(), leer_red(Path(sys.argv[1])))
        print("No distingo un dígito aislado con suficiente claridad." if resultado is None else f"Identifico el dígito {resultado}.")
    except (ValueError, UnidentifiedImageError, OSError) as exc:
        sys.exit(str(exc))
