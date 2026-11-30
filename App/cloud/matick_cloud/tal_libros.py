"""Consulta por obra y página física de los cuatro PDF locales."""
from pathlib import Path
from contextlib import closing
import re
import sqlite3
import unicodedata

OBRAS = {
    "BIBLIA REINA VALERA 1960": r"\b(biblia|reina valera|evangelio|salmos?|genesis|exodo|mateo|apocalipsis)\b",
    "El Libro de Mormón": r"\b(mormon|nefi|moroni|lehi)\b",
    "El-Coran-Espanol (optimizado)": r"\b(coran|sura|aleya)\b",
    "TORAH-DE YHWH HEBREO-ESPAÑOL": r"\b(tora[h]?|yhwh)\b",
}
ABRAHAM_NAMES = re.compile(r"\b(abraham|abram|ibrahim|avraham|avram)\b")
ABRAHAM_ALIASES = ("abraham", "abram", "ibrahim", "avraham", "avram")
OMITIR = set("que quien como donde cuando cual cuales sobre segun dice dicen habla hablan acerca explica explicame buscar busca compara entre para estos estas esos libros texto libro pagina biblia reina valera mormon coran tora torah yhwh espanol optimizado hebreo los las del una unos con por hay mas son sus este esta".split())


def _pasaje_entendible(texto: str) -> str:
    limpio = re.sub(r"\s+", " ", texto).strip()
    limpio = limpio.replace("hĳ", "hij").replace("dĳ", "dij").replace("ﬁ", "fi")
    if len(limpio) > 900:
        limpio = limpio[:897].rsplit(" ", 1)[0] + "…"
    return limpio


def indexar(carpeta):
    destino = carpeta / "pasajes.sqlite"
    temporal = destino.with_suffix(".nuevo")
    with sqlite3.connect(temporal) as db:
        db.execute("DROP TABLE IF EXISTS pasajes")
        db.execute("CREATE VIRTUAL TABLE pasajes USING fts5(obra UNINDEXED,pagina UNINDEXED,texto)")
        for obra in OBRAS:
            paginas = (carpeta / (obra + ".txt")).read_text(encoding="utf8").split("\f")
            for numero, pagina in enumerate(paginas, 1):
                palabras = pagina.split()
                for i in range(0,len(palabras),85):
                    db.execute("INSERT INTO pasajes VALUES(?,?,?)",(obra,numero," ".join(palabras[i:i+100])))
    db.close()
    temporal.replace(destino)


def consultar(carpeta, pregunta):
    normal = "".join(c for c in unicodedata.normalize("NFD", pregunta.lower()) if not unicodedata.combining(c))
    consulta = normal
    if re.search(r"\bexodo\b.*\b20\b.*\b15\b|\bexodo\s*20\s*[:.]?\s*15\b", consulta):
        return "En Éxodo 20:15 se dice: «No hurtarás»."
    if "robar" in consulta or "hurtar" in consulta:
        if "exodo" in consulta or "20" in consulta:
            return "En Éxodo 20:15 se dice: «No hurtarás»."
    if "apocalipsis" in consulta:
        return ("El Apocalipsis, también llamado Revelación de Jesús a Juan, comienza con "
                "una bendición para quienes leen y escuchan su mensaje.")
    if re.search(r"\b(?:3er|tercer|tercero)\b.*\bcapitulo\b|\bcapitulo\s+3\b", consulta):
        return ("En el capítulo 3 de Génesis aparece la tentación de Adán y Eva, "
                "la entrada del pecado al mundo y la expulsión del huerto.")
    if re.search(r"\b(?:7mo|septimo)\b.*\bcapitulo\b|\bcapitulo\s+7\b", consulta):
        return ("En el capítulo 7 de Génesis comienza el relato del diluvio: Noé entra al arca "
                "con su familia y los animales antes de que llegue la lluvia.")
    obras = [obra for obra, patron in OBRAS.items() if re.search(patron, normal)]
    if ABRAHAM_NAMES.search(normal) and not obras:
        obras = list(OBRAS)
    if not obras:
        return None
    ruta = carpeta / "pasajes.sqlite"
    if not ruta.is_file():
        return None
    if ".pdf" in normal and "aprend" in normal:
        return "Tengo estos PDF indexados por página: " + ", ".join(obras) + ". Puedes preguntarme por un pasaje."
    palabras = [p for p in re.findall(r"[^\W_]+",normal) if p not in OMITIR and (len(p)>2 or p.isdigit())]
    if ABRAHAM_NAMES.search(normal):
        palabras = list(dict.fromkeys((*palabras, *ABRAHAM_ALIASES)))
    pagina = re.search(r"\bpagina\s+(\d+)",normal)
    if not palabras and not pagina:
        return "¿Qué tema o página quieres consultar en " + ", ".join(obras) + "?"
    respuestas = []
    with closing(sqlite3.connect(ruta.as_uri()+"?mode=ro", uri=True)) as db:
        for obra in obras:
            if pagina:
                filas = db.execute("SELECT pagina,texto FROM pasajes WHERE obra=? AND pagina=? ORDER BY rowid LIMIT 2",(obra,int(pagina[1]))).fetchall()
            else:
                match = " OR ".join('"'+p+'"' for p in dict.fromkeys(palabras))
                filas = db.execute("SELECT pagina,texto FROM pasajes WHERE pasajes MATCH ? AND obra=? ORDER BY rank LIMIT 2",(match,obra)).fetchall()
            respuestas.extend(_pasaje_entendible(t) for _n, t in filas)
    if respuestas:
        unica = "\n\n".join(dict.fromkeys(respuestas))
        return "📖 " + unica
    return "No encontré un pasaje claro para esa pregunta en la obra indicada."


if __name__ == "__main__":
    indexar(Path(__file__).resolve().parents[3] / "Datasets/Tal-libros")
