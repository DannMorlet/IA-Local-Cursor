import sys, glob, numpy as np
sys.path.insert(0, r"C:\IA\Matick")
sys.stdout.reconfigure(encoding="utf-8")
from motor.buki_embedding import BukiEmbeddingGemma2, BukiAudioGemma4
m = BukiEmbeddingGemma2(); m.cargar()
qs = ["factura de luz", "receta de tamales", "fotos de mi perro", "contrato de arrendamiento", "tarea de matemáticas", "itinerario de viaje a Cancún",
      "presupuesto mensual", "currículum vitae", "código en python para ordenar", "reunión con el cliente", "tablero de ajedrez", "una manzana roja",
      "paisaje de montaña", "manual del refrigerador", "notas de la clase de historia", "lista del súper", "partido de fútbol", "carta de recomendación",
      "certificado médico", "planos de la casa"]
Q = np.stack([m.embed_texto(q) for q in qs])
docs = ["Recibo de agua del mes de marzo, total 230 pesos.", "Instrucciones para instalar la impresora HP.", "Lista de invitados para la boda de Ana.",
        "Apuntes de química: enlaces covalentes e iónicos.", "Contrato de compraventa de un automóvil usado.", "Diario personal: hoy fui al cine con mis amigos.",
        "Informe trimestral de ventas de la empresa.", "Receta de pozole rojo con maíz cacahuazintle.", "Programa en JavaScript que valida formularios.",
        "Horario de clases del segundo semestre.", "Poema sobre el mar y la nostalgia.", "Guía de mantenimiento de bicicletas."]
D = np.stack([m.embed_texto(d) for d in docs])
sonidos = sorted(glob.glob(r"C:\Windows\Media\*.wav"))[:40]
A = np.stack([m.embed_audio(open(f, "rb").read()) for f in sonidos])
A_ctx = np.stack([m.embed_audio(open(f, "rb").read(), "Audio: sonido.wav | Carpeta: Audio") for f in sonidos])
print(f"sonidos: {len(sonidos)}")
print(f"texto  : media {float((Q @ D.T).mean()):.4f}  p90 {float(np.percentile(Q @ D.T, 90)):.4f}")
print(f"audio  : media {float((Q @ A.T).mean()):.4f}  p90 {float(np.percentile(Q @ A.T, 90)):.4f}")
print(f"audio+c: media {float((Q @ A_ctx.T).mean()):.4f}  p90 {float(np.percentile(Q @ A_ctx.T, 90)):.4f}")
np.save(r"C:\IA\Matick\pruebas\centroide_audio.npy", A.mean(0))
