"""Operaciones locales de video para las herramientas de Trabajo."""
from __future__ import annotations

import json
import math
import subprocess
import uuid
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
FFMPEG = RAIZ / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
FFPROBE = FFMPEG.with_name("ffprobe.exe")
SALIDAS = RAIZ / "Descargas +" / "Videos Matick"
EXTENSIONES = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v"}


def ejecutar(accion: str, ruta: str, inicio: float = 0, fin: float | None = None) -> str:
    archivo = Path(str(ruta or "").strip()).expanduser().resolve()
    if not archivo.is_file() or archivo.suffix.lower() not in EXTENSIONES:
        raise ValueError("Indica la ruta de un video local existente (MP4, MKV, MOV, WEBM, AVI o M4V).")
    if not FFMPEG.is_file() or not FFPROBE.is_file():
        raise RuntimeError("Faltan FFmpeg o FFprobe en la instalación de Matick.")
    p = subprocess.run([str(FFPROBE), "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", str(archivo)], capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode:
        raise ValueError("No pude leer el video: " + p.stderr.decode("utf-8", "replace")[-400:])
    datos = json.loads(p.stdout.decode("utf-8"))
    streams = datos.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    duracion = float(datos.get("format", {}).get("duration") or 0)
    if not video or not math.isfinite(duracion) or duracion <= 0:
        raise ValueError("El archivo no contiene un video con duración válida.")
    if accion == "informacion":
        return f"Video: {archivo}\nDuración: {duracion:.2f} segundos. Resolución: {video.get('width', '?')} × {video.get('height', '?')}. Audio: {'sí' if any(s.get('codec_type') == 'audio' for s in streams) else 'no'}."
    if accion in ("subtitulos", "vertical", "quitar_silencios", "short"):
        return _editar(accion, archivo, duracion, any(s.get("codec_type") == "audio" for s in streams))
    if accion != "recortar":
        raise ValueError("Acciones: informacion, recortar, subtitulos, vertical, quitar_silencios o short.")
    inicio = float(inicio or 0)
    fin = float(fin) if fin is not None else duracion
    if not math.isfinite(inicio) or not math.isfinite(fin) or inicio < 0 or fin <= inicio or fin > duracion + 0.05:
        raise ValueError(f"Indica un inicio y fin válidos en segundos entre 0 y {duracion:.2f}.")
    SALIDAS.mkdir(parents=True, exist_ok=True)
    salida = SALIDAS / f"recorte-{uuid.uuid4().hex[:12]}.mp4"
    try:
        cmd = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-nostdin", "-n", "-ss", str(inicio), "-i", str(archivo), "-t", str(fin - inicio), "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-c:a", "aac", "-movflags", "+faststart", str(salida)]
        p = subprocess.run(cmd, capture_output=True, timeout=1800, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if p.returncode or not salida.is_file() or salida.stat().st_size == 0:
            raise RuntimeError("No pude crear el recorte: " + p.stderr.decode("utf-8", "replace")[-500:])
    except Exception:
        salida.unlink(missing_ok=True)
        raise
    return f"Recorte creado: {salida}\nTramo: {inicio:.2f} a {fin:.2f} segundos. El video original se conservó."


# ---------------------------------------------------------------- edición automática (2026-11-23)
# subtitulos: Whisper local → subtítulos grabados en el video (y .srt aparte)
# vertical: 9:16 (1080×1920) con fondo desenfocado, para TikTok / Reels / Shorts
# quitar_silencios: corta las pausas largas (silencedetect) sin desfasar audio y video
# short: vertical + subtítulos en un solo paso
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_VERTICAL = ("[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:5[fondo];"
             "[0:v]scale=1080:-2[frente];[fondo][frente]overlay=(W-w)/2:(H-h)/2")


def _ffmpeg(args: list[str], cwd: Path | None = None, limite: int = 3600) -> None:
    p = subprocess.run([str(FFMPEG), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args], capture_output=True,
                       timeout=limite, cwd=str(cwd) if cwd else None, creationflags=_SIN_VENTANA)
    if p.returncode:
        raise RuntimeError("FFmpeg falló: " + p.stderr.decode("utf-8", "replace")[-500:])


def _srt_tiempo(s: float) -> str:
    ms = int(round(max(0.0, s) * 1000))
    return "%02d:%02d:%02d,%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


def _subtitulos_srt(archivo: Path, duracion: float, carpeta: Path) -> Path:
    import re
    from . import audio_local
    wav = carpeta / "audio.wav"
    _ffmpeg(["-i", str(archivo), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
    res = audio_local.transcribir_archivo(wav, idioma="es", con_marcas=True, timeout=max(180.0, duracion * 1.5))
    lineas = []
    for m in re.finditer(r"^\[(?:(\d+):)?(\d+):(\d+(?:[.,]\d+)?)\]\s*(.+)$", str(res.get("texto_con_marcas") or ""), re.M):
        h, mi, se, texto = m.groups()
        lineas.append((int(h or 0) * 3600 + int(mi) * 60 + float(se.replace(",", ".")), texto.strip()))
    if not lineas:
        raise RuntimeError("No se escuchó voz para subtitular en este video.")
    srt = carpeta / "subs.srt"
    bloques = []
    for i, (ini, texto) in enumerate(lineas):
        fin = min(lineas[i + 1][0] if i + 1 < len(lineas) else duracion, ini + max(2.0, len(texto.split()) * 0.5))
        bloques.append("%d\n%s --> %s\n%s\n" % (i + 1, _srt_tiempo(ini), _srt_tiempo(max(fin, ini + 1.0)), texto))
    srt.write_text("\n".join(bloques), encoding="utf-8")
    return srt


def _tramos_con_voz(archivo: Path, duracion: float) -> list[tuple[float, float]]:
    import re
    p = subprocess.run([str(FFMPEG), "-hide_banner", "-nostdin", "-i", str(archivo), "-af", "silencedetect=noise=-35dB:d=0.7",
                        "-f", "null", "-"], capture_output=True, timeout=1800, creationflags=_SIN_VENTANA)
    log = p.stderr.decode("utf-8", "replace")
    inicios = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", log)]
    finales = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", log)]
    tramos, cursor = [], 0.0
    for i, s0 in enumerate(inicios):
        s1 = finales[i] if i < len(finales) else duracion
        if s0 - cursor > 0.15:
            tramos.append((cursor, min(duracion, s0 + 0.15)))   # deja un respiro de 0.15 s
        cursor = max(cursor, s1 - 0.15)
    if duracion - cursor > 0.15:
        tramos.append((cursor, duracion))
    return tramos


def _editar(accion: str, archivo: Path, duracion: float, con_audio: bool) -> str:
    import shutil
    import tempfile
    SALIDAS.mkdir(parents=True, exist_ok=True)
    salida = SALIDAS / ("%s-%s.mp4" % (accion.replace("_", "-"), uuid.uuid4().hex[:10]))
    trabajo = Path(tempfile.mkdtemp(prefix="matick-video-"))
    codec = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-c:a", "aac", "-movflags", "+faststart"]
    try:
        if accion == "quitar_silencios":
            if not con_audio:
                raise ValueError("El video no tiene audio: no hay silencios que quitar.")
            tramos = _tramos_con_voz(archivo, duracion)[:300]
            if not tramos:
                raise RuntimeError("No encontré partes con sonido.")
            partes = "".join("[0:v]trim=%.3f:%.3f,setpts=PTS-STARTPTS[v%d];[0:a]atrim=%.3f:%.3f,asetpts=PTS-STARTPTS[a%d];"
                             % (a, b, i, a, b, i) for i, (a, b) in enumerate(tramos))
            union = "".join("[v%d][a%d]" % (i, i) for i in range(len(tramos))) + "concat=n=%d:v=1:a=1[v][a]" % len(tramos)
            (trabajo / "filtro.txt").write_text(partes + union, encoding="utf-8")
            _ffmpeg(["-i", str(archivo), "-/filter_complex", "filtro.txt", "-map", "[v]", "-map", "[a]", *codec, str(salida)], cwd=trabajo)
            nuevo = sum(b - a for a, b in tramos)
            return ("Quité los silencios: %s\nDuración: %.1f s → %.1f s (%d tramos con voz). El original se conservó."
                    % (salida, duracion, nuevo, len(tramos)))
        filtros = []
        srt = None
        if accion in ("subtitulos", "short"):
            if not con_audio:
                raise ValueError("El video no tiene audio: no hay nada que subtitular.")
            srt = _subtitulos_srt(archivo, duracion, trabajo)
        if accion in ("vertical", "short"):
            filtros.append(_VERTICAL)
        if srt is not None:
            estilo = "FontName=Arial,FontSize=%d,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=0,MarginV=%d" % (
                (16, 70) if accion == "short" else (20, 30))
            filtros.append("subtitles=subs.srt:force_style='%s'" % estilo)   # ruta relativa: evita escapar «C:\…» en el filtro
        filtro = ",".join(filtros) if accion != "short" else filtros[0] + "[vert];[vert]" + filtros[1]
        mapa = ["-map", "0:a:0?"] if con_audio else []
        _ffmpeg(["-i", str(archivo), "-filter_complex", filtro, *mapa, *codec, str(salida)], cwd=trabajo)
        extra = ""
        if srt is not None:
            srt_final = salida.with_suffix(".srt")
            shutil.copyfile(srt, srt_final)
            extra = "\nSubtítulos también en: %s" % srt_final
        nombre = {"subtitulos": "Video con subtítulos", "vertical": "Video vertical 9:16", "short": "Short vertical con subtítulos"}[accion]
        return "%s listo: %s%s\nEl video original se conservó." % (nombre, salida, extra)
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)
