"""Reconocimiento local por turnos para Mini Clare. JSONL por stdout, control por stdin.

Sin micrófono elegido escucha TODOS los micrófonos de Windows a la vez (Realtek, audífonos Bluetooth,
el micrófono de Steam Link del teléfono…) y usa el que de verdad oye tu voz. Con --dispositivo-nombre usa solo ese.
"""
import json
import queue
import sys
import threading
import time
from array import array
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "runtime" / "voz-live"
sys.path.insert(0, str(BASE / "lib"))
sys.stdout.reconfigure(encoding="utf-8")

UMBRAL_VOZ = 700      # pico (int16) a partir del cual consideramos que alguien habla en ese micrófono
UMBRAL_SENAL = 120    # por debajo, el micrófono está mudo o desconectado


def emit(tipo, **data):
    print(json.dumps({"tipo": tipo, **data}, ensure_ascii=False), flush=True)


def _entradas(sd):
    salida = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] and sd.query_hostapis(d["hostapi"])["name"] == "Windows WASAPI":
            salida.append((i, d))
    return salida


class Microfono:
    def __init__(self, sd, model, KaldiRecognizer, indice, info, cola):
        self.nombre = info["name"]
        self.rate = int(info["default_samplerate"])
        self.canales = 1
        try:
            sd.check_input_settings(device=indice, channels=1, dtype="int16", samplerate=self.rate)
        except sd.PortAudioError:
            self.canales = min(2, int(info["max_input_channels"]))
            sd.check_input_settings(device=indice, channels=self.canales, dtype="int16", samplerate=self.rate)
        self.rec = KaldiRecognizer(model, self.rate)
        self.pico = 0
        self.ultimo_voz = 0.0
        self.parcial = ""

        def callback(data, frames, timing, status):
            try:
                cola.put_nowait((self, bytes(data)))
            except queue.Full:
                pass

        self.stream = sd.RawInputStream(device=indice, samplerate=self.rate, blocksize=4000, dtype="int16",
                                        channels=self.canales, callback=callback)

    def mono(self, chunk):
        if self.canales == 1:
            return chunk
        v = array("h", chunk)
        c = self.canales
        return array("h", (sum(v[i:i + c]) // c for i in range(0, len(v), c))).tobytes()


CAMARA_NOMBRE = "Cámara Steren (micrófono)"


def _camara_url():
    """Dirección RTSP de la cámara (micrófono G.711) si ya está configurada; None si no."""
    import ipaddress
    from urllib.parse import quote
    try:
        try:   # botón «Cámara» apagado: el micrófono de la cámara tampoco se escucha
            if not json.loads((ROOT / "datos" / "configuracion" / "camara-permiso.json").read_text(encoding="utf-8")).get("activa", True):
                return None
        except (OSError, ValueError):
            pass
        conf = json.loads((ROOT / "datos" / "configuracion" / "camara-steren.json").read_text(encoding="utf-8-sig"))
        if conf.get("microfono_live") is False:   # Configuración → Cámara: micrófono en Live apagado
            return None
        ip = str(conf.get("ip", "")).strip()
        if not conf.get("contrasena") or not ipaddress.ip_address(ip).is_private:
            return None
        if not (ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe").exists():
            return None
        return "rtsp://%s:%s@%s:%d%s" % (quote(str(conf.get("usuario", "admin")), safe=""), quote(str(conf["contrasena"]), safe=""),
                                         ip, int(conf.get("puerto_rtsp") or 554), conf.get("ruta_ligera") or "/V_ENC_001")
    except (OSError, ValueError):
        return None


class _FlujoCamara:
    """Lee el micrófono de la cámara con ffmpeg (16 kHz mono) y lo mete a la misma cola que los micrófonos de Windows."""

    def __init__(self, dueno, url, cola):
        self.dueno, self.url, self.cola = dueno, url, cola
        self.proc = None
        self.alto = threading.Event()

    def _bucle(self):
        import subprocess
        exe = str(ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe")
        while not self.alto.is_set():
            try:
                self.proc = subprocess.Popen(
                    [exe, "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp", "-fflags", "nobuffer",
                     "-flags", "low_delay", "-timeout", "8000000", "-i", self.url, "-vn", "-ac", "1", "-ar", "16000",
                     "-f", "s16le", "pipe:1"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                revisado = 0
                while not self.alto.is_set():
                    datos = self.proc.stdout.read(8000)   # 0.25 s de audio
                    if not datos:
                        break
                    revisado += 1
                    if revisado % 8 == 0 and _camara_url() is None:   # apagaron la cámara (botón «Cámara»): se deja de escuchar
                        self.alto.set()
                        break
                    try:
                        self.cola.put_nowait((self.dueno, datos))
                    except queue.Full:
                        pass
            except OSError:
                pass
            finally:
                if self.proc and self.proc.poll() is None:
                    self.proc.kill()
            self.alto.wait(3)  # la cámara se desconectó: reintenta

    def start(self):
        threading.Thread(target=self._bucle, daemon=True).start()

    def stop(self):
        self.alto.set()
        if self.proc and self.proc.poll() is None:
            self.proc.kill()

    def close(self):
        self.stop()


class MicrofonoCamara:
    """El micrófono de la cámara de seguridad, como si fuera uno más de Windows."""

    def __init__(self, model, KaldiRecognizer, url, cola):
        self.nombre = CAMARA_NOMBRE
        self.rate = 16000
        self.canales = 1
        self.rec = KaldiRecognizer(model, self.rate)
        self.pico = 0
        self.ultimo_voz = 0.0
        self.parcial = ""
        self.stream = _FlujoCamara(self, url, cola)

    def mono(self, chunk):
        return chunk


def main():
    try:
        import sounddevice as sd
        from vosk import Model, KaldiRecognizer, SetLogLevel
        SetLogLevel(-1)
        entradas = _entradas(sd)
        camara = _camara_url()
        if "--dispositivos" in sys.argv:
            lista = [{"id": i, "nombre": d["name"]} for i, d in entradas]
            if camara:
                lista.append({"id": -1, "nombre": CAMARA_NOMBRE})
            emit("dispositivos", entradas=lista)
            return
        if "--dispositivo-nombre" in sys.argv:
            nombre = sys.argv[sys.argv.index("--dispositivo-nombre") + 1]
            if nombre == CAMARA_NOMBRE:
                entradas = []
                if not camara:
                    raise RuntimeError("La cámara no está configurada (falta la contraseña o ffmpeg).")
            else:
                camara = None  # micrófono elegido a mano: solo ese
                entradas = [(i, d) for i, d in entradas if d["name"] == nombre]
                if not entradas:
                    raise RuntimeError("El micrófono seleccionado ya no está disponible; elige otro con clic derecho en Live.")
        if not entradas and not camara:
            raise RuntimeError("Windows no tiene ningún micrófono activo. Conecta uno o abre Steam Link con el micrófono activado.")

        model = Model(str(BASE / "vosk-model-small-es-0.42"))
        cola = queue.Queue(maxsize=200)
        mics = []
        for i, d in entradas:
            try:
                mics.append(Microfono(sd, model, KaldiRecognizer, i, d, cola))
            except Exception:  # noqa: BLE001 - un micrófono roto no debe tumbar a los demás
                pass
        if camara:
            mics.append(MicrofonoCamara(model, KaldiRecognizer, camara, cola))
        if not mics:
            raise RuntimeError("No pude abrir ningún micrófono de Windows.")

        paused = threading.Event()
        stopped = threading.Event()

        def reiniciar():
            for m in mics:
                m.rec.Reset()
                m.parcial = ""
            while not cola.empty():
                try:
                    cola.get_nowait()
                except queue.Empty:
                    break

        def command():
            for line in sys.stdin:
                if line.strip() == "continuar":
                    reiniciar()
                    paused.clear()
                    emit("escuchando")
                elif line.strip() == "detener":
                    stopped.set()
                    return
            stopped.set()

        for m in mics:
            m.stream.start()
        threading.Thread(target=command, daemon=True).start()
        emit("escuchando", dispositivo=", ".join(m.nombre for m in mics))
        revisado = time.monotonic()
        activo = None  # el micrófono que está oyendo una frase

        while not stopped.is_set():
            try:
                mic, chunk = cola.get(timeout=0.2)
            except queue.Empty:
                continue
            if paused.is_set():
                continue
            chunk = mic.mono(chunk)
            pico = max((abs(x) for x in array("h", chunk)), default=0)
            mic.pico = max(mic.pico, pico)
            ahora = time.monotonic()
            if pico >= UMBRAL_VOZ:
                mic.ultimo_voz = ahora
            if ahora - revisado >= 8:
                if all(m.pico < UMBRAL_SENAL for m in mics):
                    emit("sin_senal")
                for m in mics:
                    m.pico = 0
                revisado = ahora
            # Con varios micrófonos, solo reconoce el que oyó voz más recientemente (evita duplicados y eco)
            if len(mics) > 1:
                if activo is None or ahora - activo.ultimo_voz > 2.5:
                    candidato = max(mics, key=lambda m: m.ultimo_voz)
                    activo = candidato if ahora - candidato.ultimo_voz < 1.5 else None
                if mic is not activo:
                    continue
            if mic.rec.AcceptWaveform(chunk):
                text = json.loads(mic.rec.Result()).get("text", "").strip()
                if text:
                    paused.set()
                    activo = None
                    emit("frase", texto=text, dispositivo=mic.nombre)
            else:
                partial = json.loads(mic.rec.PartialResult()).get("partial", "").strip()
                if partial and partial != mic.parcial:
                    mic.parcial = partial
                    emit("parcial", texto=partial)
        for m in mics:
            try:
                m.stream.stop(); m.stream.close()
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        emit("error", mensaje="No se pudo iniciar Live: " + str(exc)[:300])


if __name__ == "__main__":
    main()
