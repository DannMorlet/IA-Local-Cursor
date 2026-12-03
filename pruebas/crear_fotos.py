from PIL import Image, ImageDraw
import os
d = r"C:\IA\Matick\pruebas\pc_prueba\Fotos"; os.makedirs(d, exist_ok=True)
# img001: cielo azul con sol amarillo y pasto
im = Image.new("RGB", (800, 600), (110, 170, 240)); g = ImageDraw.Draw(im)
g.rectangle((0, 450, 800, 600), fill=(60, 160, 60)); g.ellipse((560, 60, 720, 220), fill=(255, 220, 40))
im.save(os.path.join(d, "img001.jpg"), quality=92)
# img002: manzana roja sobre fondo blanco
im = Image.new("RGB", (600, 600), (250, 250, 250)); g = ImageDraw.Draw(im)
g.ellipse((150, 170, 450, 470), fill=(200, 20, 30)); g.rectangle((292, 110, 308, 180), fill=(100, 60, 20)); g.ellipse((310, 110, 380, 150), fill=(40, 150, 40))
im.save(os.path.join(d, "img002.jpg"), quality=92)
# img003: tablero de ajedrez blanco y negro
im = Image.new("RGB", (640, 640), (255, 255, 255)); g = ImageDraw.Draw(im)
for i in range(8):
    for j in range(8):
        if (i + j) % 2: g.rectangle((i * 80, j * 80, i * 80 + 79, j * 80 + 79), fill=(0, 0, 0))
im.save(os.path.join(d, "img003.jpg"), quality=92)
# img004: texto escrito "FACTURA TOTAL $845"
im = Image.new("RGB", (900, 400), (255, 255, 255)); g = ImageDraw.Draw(im)
from PIL import ImageFont
try: f = ImageFont.truetype("arial.ttf", 64)
except Exception: f = ImageFont.load_default()
g.text((60, 80), "FACTURA", fill=(0, 0, 0), font=f); g.text((60, 200), "TOTAL $845.00", fill=(0, 0, 0), font=f)
im.save(os.path.join(d, "img004.jpg"), quality=92)
print("ok")
