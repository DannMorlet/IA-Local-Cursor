using System.Diagnostics;
using System.Text;
using System.Text.Json;

namespace MatickApp;

/// <summary>
/// Administra el proceso trabajador de Tal (GPU RTX 5060 / NPU Intel AI Boost / CPU 10 núcleos)
/// mediante stdin/stdout JSON por líneas, sin bloquear el arranque ligero de Matick.exe.
/// </summary>
internal sealed class GestorMotorTal : IDisposable
{
    private readonly string _rootDir;
    private readonly ControlSistemaWin11 _control;
    private readonly SemaphoreSlim _opLock = new(1, 1);
    private readonly List<string> _ultimosStderr = new();
    private readonly object _stderrLock = new();

    private Process? _proc;
    private StreamWriter? _stdin;
    private StreamReader? _stdout;

    public bool Cargado { get; private set; }
    public string Dispositivo { get; private set; } = string.Empty;
    public string HardwareNombre { get; private set; } = string.Empty;
    public double CargaMs { get; private set; }
    public long Parametros { get; private set; }
    public int ContextoMaxTokens { get; private set; }
    public bool BukiActivo { get; private set; }
    public int WorkerPid { get; private set; }
    public string UltimoError { get; private set; } = string.Empty;

    public GestorMotorTal(string rootDir, ControlSistemaWin11 control)
    {
        _rootDir = Path.GetFullPath(rootDir);
        _control = control;
    }

    public object ObtenerEstado()
    {
        bool vivo = Cargado && _proc is { HasExited: false };
        if (!vivo && Cargado)
        {
            LimpiarEstadoInterno();
        }
        return new
        {
            cargado = vivo,
            dispositivo = vivo ? Dispositivo : string.Empty,
            hardware_nombre = vivo ? HardwareNombre : string.Empty,
            carga_ms = vivo ? Math.Round(CargaMs, 2) : 0,
            parametros = vivo ? Parametros : 0,
            contexto_max_tokens = vivo ? ContextoMaxTokens : 0,
            buki_activo = vivo && BukiActivo,
            pid = vivo ? WorkerPid : 0,
            ultimo_error = UltimoError
        };
    }

    private string? ResolverPythonRuntime()
    {
        string configurado = RutasMatick.Python(_rootDir);
        if (File.Exists(configurado)) return configurado;

        string venv = Path.Combine(_rootDir, "runtime", "venv", "Scripts", "python.exe");
        return File.Exists(venv) ? venv : null;
    }

    private string ResolverRaizEntrenamiento()
    {
        string configuracion = Environment.GetEnvironmentVariable("MATICK_LOCAL_CONFIG") ?? string.Empty;
        if (!File.Exists(configuracion)) configuracion = Path.Combine(_rootDir, "matick.local.json");
        if (File.Exists(configuracion))
        {
            string raizConfigurada = Path.GetDirectoryName(Path.GetFullPath(configuracion))!;
            if (File.Exists(Path.Combine(raizConfigurada, "motor", "entrenamiento_continuo.py"))) return raizConfigurada;
        }
        for (DirectoryInfo? actual = new(_rootDir); actual is not null; actual = actual.Parent)
        {
            if (File.Exists(Path.Combine(actual.FullName, "motor", "entrenamiento_continuo.py"))) return actual.FullName;
        }
        return _rootDir;
    }

    public async Task<(bool Ok, int StatusCode, object Payload)> CargarAsync(string dispositivoRaw, CancellationToken ct = default)
    {
        string dev = (dispositivoRaw ?? string.Empty).Trim().ToLowerInvariant();
        if (dev is not ("gpu" or "npu" or "cpu" or "pc" or "retro"))
        {
            return (false, 400, new { ok = false, error = "Dispositivo inválido. Usa pc, retro, gpu, npu o cpu." });
        }

        await _opLock.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            if (Cargado && _proc is { HasExited: false } && string.Equals(Dispositivo, dev, StringComparison.Ordinal))
            {
                return (true, 200, new
                {
                    ok = true,
                    ya_cargado = true,
                    motor = ObtenerEstado()
                });
            }

            await DescargarSinLockAsync().ConfigureAwait(false);

            string? pyExe = ResolverPythonRuntime();
            if (pyExe is null)
            {
                UltimoError = "No encontré python.exe con PyTorch/OpenVINO.";
                return (false, 500, new { ok = false, error = UltimoError });
            }

            string workerScript = Path.Combine(_rootDir, "motor_tal_worker.py");
            if (!File.Exists(workerScript))
            {
                UltimoError = $"Falta el script trabajador: {workerScript}";
                return (false, 500, new { ok = false, error = UltimoError });
            }

            lock (_stderrLock) _ultimosStderr.Clear();

            var psi = new ProcessStartInfo
            {
                FileName = pyExe,
                Arguments = $"-u \"{workerScript}\" --dispositivo {dev}",
                WorkingDirectory = _rootDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardInputEncoding = new UTF8Encoding(false),
                StandardOutputEncoding = new UTF8Encoding(false),
                StandardErrorEncoding = new UTF8Encoding(false),
            };
            psi.Environment["PYTHONIOENCODING"] = "utf-8";
            psi.Environment["MATICK_MODEL_DIR"] = RutasMatick.Modelos(_rootDir);
            psi.Environment["MATICK_DATA_DIR"] = RutasMatick.Datos(_rootDir);
            psi.Environment["MATICK_EMBEDDING_DIR"] = RutasMatick.Embeddings(_rootDir);

            string[] rutasPaquetes =
            {
                RutasMatick.PaquetesDirectML(_rootDir),
                RutasMatick.PaquetesPython(_rootDir)
            };
            var pythonPaths = rutasPaquetes.Where(Directory.Exists).ToList();
            if (psi.Environment.TryGetValue("PYTHONPATH", out var previo) && !string.IsNullOrWhiteSpace(previo))
            {
                pythonPaths.Add(previo);
            }
            if (pythonPaths.Count > 0) psi.Environment["PYTHONPATH"] = string.Join(Path.PathSeparator, pythonPaths);

            var proc = new Process { StartInfo = psi, EnableRaisingEvents = false };
            if (!proc.Start())
            {
                UltimoError = "Windows no pudo iniciar el proceso del motor Tal.";
                return (false, 500, new { ok = false, error = UltimoError });
            }

            _proc = proc;
            _stdin = proc.StandardInput;
            _stdout = proc.StandardOutput;
            _control.AsignarSubprocesoAlGrupo(proc.Id);

            _ = Task.Run(async () =>
            {
                try
                {
                    while (!proc.StandardError.EndOfStream)
                    {
                        string? line = await proc.StandardError.ReadLineAsync().ConfigureAwait(false);
                        if (line is null) break;
                        lock (_stderrLock)
                        {
                            _ultimosStderr.Add(line);
                            if (_ultimosStderr.Count > 20) _ultimosStderr.RemoveAt(0);
                        }
                    }
                }
                catch { }
            });

            using var ctsTimeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
            ctsTimeout.CancelAfter(TimeSpan.FromSeconds(60));

            string? readyLine;
            try
            {
                readyLine = await _stdout.ReadLineAsync(ctsTimeout.Token).ConfigureAwait(false);
            }
            catch (OperationCanceledException)
            {
                await MatarProcesoActualAsync().ConfigureAwait(false);
                UltimoError = $"Tiempo agotado (60 s) iniciando Tal en {dev.ToUpperInvariant()}.";
                return (false, 504, new { ok = false, error = UltimoError });
            }

            if (string.IsNullOrWhiteSpace(readyLine))
            {
                string errTail = LeerTailStderr();
                await MatarProcesoActualAsync().ConfigureAwait(false);
                UltimoError = string.IsNullOrWhiteSpace(errTail)
                    ? $"El trabajador de Tal en {dev.ToUpperInvariant()} terminó sin responder."
                    : errTail;
                return (false, 500, new { ok = false, error = UltimoError });
            }

            using var doc = JsonDocument.Parse(readyLine);
            var root = doc.RootElement;
            bool ready = root.TryGetProperty("ready", out var rProp) && rProp.GetBoolean();
            if (!ready)
            {
                string msg = root.TryGetProperty("error", out var eProp) ? (eProp.GetString() ?? "Error al iniciar Tal") : readyLine;
                await MatarProcesoActualAsync().ConfigureAwait(false);
                UltimoError = msg;
                return (false, 500, new { ok = false, error = msg });
            }

            Cargado = true;
            Dispositivo = root.TryGetProperty("dispositivo", out var dProp) ? (dProp.GetString() ?? dev) : dev;
            HardwareNombre = root.TryGetProperty("hardware_nombre", out var hProp) ? (hProp.GetString() ?? dev.ToUpperInvariant()) : dev.ToUpperInvariant();
            CargaMs = root.TryGetProperty("carga_ms", out var cProp) ? cProp.GetDouble() : 0;
            Parametros = root.TryGetProperty("parametros", out var pProp) ? pProp.GetInt64() : 0;
            ContextoMaxTokens = root.TryGetProperty("contexto_max_tokens", out var cmProp) ? cmProp.GetInt32() : 4096;
            BukiActivo = root.TryGetProperty("buki_activo", out var bkProp) && bkProp.ValueKind == JsonValueKind.True;
            WorkerPid = proc.Id;
            UltimoError = string.Empty;

            return (true, 200, new
            {
                ok = true,
                ya_cargado = false,
                motor = ObtenerEstado()
            });
        }
        finally
        {
            _opLock.Release();
        }
    }

    public async Task<object> DescargarAsync(CancellationToken ct = default)
    {
        await _opLock.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            await DescargarSinLockAsync().ConfigureAwait(false);
            return new { ok = true, motor = ObtenerEstado() };
        }
        finally
        {
            _opLock.Release();
        }
    }

    public Task<(int StatusCode, string RawJson)> ConsultarChatAsync(
        string modo,
        string mensaje,
        JsonElement? imagenes,
        string audioWav,
        CancellationToken ct = default,
        string? contexto = null,
        string? archivoContexto = null,
        int? maxTokens = null)
    {
        using var ms = new MemoryStream();
        using (var jw = new Utf8JsonWriter(ms))
        {
            jw.WriteStartObject();
            jw.WriteString("cmd", "chat");
            jw.WriteString("modo", string.IsNullOrWhiteSpace(modo) ? "neuronal" : modo);
            jw.WriteString("mensaje", mensaje ?? string.Empty);
            jw.WritePropertyName("imagenes");
            if (imagenes.HasValue && imagenes.Value.ValueKind == JsonValueKind.Array)
            {
                imagenes.Value.WriteTo(jw);
            }
            else
            {
                jw.WriteStartArray();
                jw.WriteEndArray();
            }
            jw.WriteString("audio_wav", audioWav ?? string.Empty);
            if (!string.IsNullOrWhiteSpace(contexto)) jw.WriteString("contexto", contexto);
            if (!string.IsNullOrWhiteSpace(archivoContexto)) jw.WriteString("archivo_contexto", archivoContexto);
            if (maxTokens is > 0) jw.WriteNumber("max_tokens", maxTokens.Value);
            jw.WriteEndObject();
        }

        string lineaReq = Encoding.UTF8.GetString(ms.ToArray());
        return EnviarAlMotorAsync(lineaReq, ct);
    }

    public Task<(int StatusCode, string RawJson)> ConsultarLeccionesAsync(
        string accion, string pregunta, string respuesta, CancellationToken ct, string ruta = "", string id = "")
    {
        var linea = JsonSerializer.Serialize(new { cmd = "lecciones", accion, pregunta, respuesta, ruta, id });
        return EnviarAlMotorAsync(linea, ct);
    }

    public Task<(int StatusCode, string RawJson)> EntrenarLeccionesLoteAsync(
        JsonElement ejemplos, CancellationToken ct)
    {
        var linea = JsonSerializer.Serialize(new { cmd = "lecciones", accion = "entrenar_lote", ejemplos });
        return EnviarAlMotorAsync(linea, ct);
    }

    public async Task<(int StatusCode, string RawJson)> ControlEntrenamientoContinuoAsync(
        string accion, int segundos, string idempotencia, string id, CancellationToken ct)
    {
        if (accion is not ("iniciar" or "estado" or "pausar" or "reanudar" or "recuperar" or "cancelar" or "evaluar"))
            return (400, JsonSerializer.Serialize(new { ok = false, estado = "error", error = "Acción de entrenamiento desconocida." }));

        string raizTrabajo = ResolverRaizEntrenamiento();
        string python = RutasMatick.Python(raizTrabajo);
        if (!File.Exists(python))
        {
            string venv = Path.Combine(raizTrabajo, "runtime", "venv", "Scripts", "python.exe");
            if (!File.Exists(venv))
                return (503, JsonSerializer.Serialize(new { ok = false, estado = "error", error = "No encontré el Python de Tal configurado." }));
            python = venv;
        }

        string modulo = Path.Combine(raizTrabajo, "motor", "entrenamiento_continuo.py");
        if (!File.Exists(modulo))
            return (503, JsonSerializer.Serialize(new { ok = false, estado = "error", error = "Falta el entrenador continuo de Tal." }));

        var psi = new ProcessStartInfo
        {
            FileName = python,
            WorkingDirectory = raizTrabajo,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = new UTF8Encoding(false),
            StandardErrorEncoding = new UTF8Encoding(false),
        };
        foreach (string argumento in new[] { "-X", "utf8", "-m", "motor.entrenamiento_continuo", accion })
            psi.ArgumentList.Add(argumento);
        if (accion == "iniciar")
        {
            psi.ArgumentList.Add("--segundos");
            psi.ArgumentList.Add(segundos.ToString(System.Globalization.CultureInfo.InvariantCulture));
            psi.ArgumentList.Add("--idempotencia");
            psi.ArgumentList.Add(idempotencia);
        }
        if (!string.IsNullOrWhiteSpace(id))
        {
            psi.ArgumentList.Add("--id");
            psi.ArgumentList.Add(id);
        }

        psi.Environment["PYTHONIOENCODING"] = "utf-8";
        psi.Environment["MATICK_LOCAL_CONFIG"] = Path.Combine(raizTrabajo, "matick.local.json");
        psi.Environment["MATICK_MODEL_DIR"] = RutasMatick.Modelos(raizTrabajo);
        psi.Environment["MATICK_DATA_DIR"] = RutasMatick.Datos(raizTrabajo);
        psi.Environment["MATICK_BITACORA"] = Path.Combine(raizTrabajo, "BITACORA.md");
        string[] rutasPaquetes = { RutasMatick.PaquetesDirectML(raizTrabajo), RutasMatick.PaquetesPython(raizTrabajo) };
        var pythonPaths = rutasPaquetes.Where(Directory.Exists).ToList();
        if (psi.Environment.TryGetValue("PYTHONPATH", out string? previo) && !string.IsNullOrWhiteSpace(previo))
            pythonPaths.Add(previo);
        if (pythonPaths.Count > 0) psi.Environment["PYTHONPATH"] = string.Join(Path.PathSeparator, pythonPaths);

        using var proceso = new Process { StartInfo = psi };
        try
        {
            if (!proceso.Start())
                return (500, JsonSerializer.Serialize(new { ok = false, estado = "error", error = "Windows no pudo iniciar el control del entrenamiento." }));

            using var limite = CancellationTokenSource.CreateLinkedTokenSource(ct);
            limite.CancelAfter(TimeSpan.FromSeconds(65));
            Task<string> salidaTarea = proceso.StandardOutput.ReadToEndAsync();
            Task<string> errorTarea = proceso.StandardError.ReadToEndAsync();
            await proceso.WaitForExitAsync(limite.Token).ConfigureAwait(false);
            string salida = await salidaTarea.ConfigureAwait(false);
            string error = await errorTarea.ConfigureAwait(false);
            string? json = salida.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).LastOrDefault();
            if (string.IsNullOrWhiteSpace(json))
            {
                string detalle = string.IsNullOrWhiteSpace(error) ? "El entrenador no devolvió estado." : error.Trim();
                return (500, JsonSerializer.Serialize(new { ok = false, estado = "error", error = detalle.Length > 500 ? detalle[^500..] : detalle }));
            }
            using var documento = JsonDocument.Parse(json);
            bool ok = documento.RootElement.TryGetProperty("ok", out var okJson) && okJson.ValueKind == JsonValueKind.True;
            return (ok ? 200 : (proceso.ExitCode == 0 ? 409 : 500), json);
        }
        catch (OperationCanceledException)
        {
            try { if (!proceso.HasExited) proceso.Kill(); } catch { }
            return (504, JsonSerializer.Serialize(new { ok = false, estado = "error", error = "El control tardó demasiado. Consulta el estado antes de intentar iniciar otra vez." }));
        }
        catch (Exception ex)
        {
            try { if (!proceso.HasExited) proceso.Kill(); } catch { }
            return (500, JsonSerializer.Serialize(new { ok = false, estado = "error", error = ex.Message }));
        }
    }

    private async Task<(int StatusCode, string RawJson)> EnviarAlMotorAsync(string lineaReq, CancellationToken ct)
    {
        await _opLock.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            if (!Cargado || _proc is null || _proc.HasExited || _stdin is null || _stdout is null)
            {
                LimpiarEstadoInterno();
                string jsonErr = JsonSerializer.Serialize(new
                {
                    ok = false,
                    requiere_carga = true,
                    error = "Motor Tal no está cargado. Pulsa GPU, NPU o CPU arriba para iniciarlo."
                });
                return (409, jsonErr);
            }

            await _stdin.WriteLineAsync(lineaReq).ConfigureAwait(false);
            await _stdin.FlushAsync().ConfigureAwait(false);

            using var ctsTimeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
            ctsTimeout.CancelAfter(TimeSpan.FromSeconds(120));

            string? lineaResp = await _stdout.ReadLineAsync(ctsTimeout.Token).ConfigureAwait(false);
            if (string.IsNullOrWhiteSpace(lineaResp))
            {
                string errTail = LeerTailStderr();
                await MatarProcesoActualAsync().ConfigureAwait(false);
                UltimoError = string.IsNullOrWhiteSpace(errTail) ? "El trabajador de Tal cerró la conexión." : errTail;
                return (500, JsonSerializer.Serialize(new { ok = false, error = UltimoError }));
            }

            return (200, lineaResp);
        }
        catch (OperationCanceledException)
        {
            await MatarProcesoActualAsync().ConfigureAwait(false);
            UltimoError = "Tal tardó más de dos minutos. Vuelve a abrir el motor y revisa el resultado antes de reintentar.";
            return (504, JsonSerializer.Serialize(new { ok = false, error = UltimoError }));
        }
        catch (Exception ex)
        {
            await MatarProcesoActualAsync().ConfigureAwait(false);
            UltimoError = ex.Message;
            return (500, JsonSerializer.Serialize(new { ok = false, error = ex.Message }));
        }
        finally
        {
            _opLock.Release();
        }
    }

    private async Task DescargarSinLockAsync()
    {
        var proc = _proc;
        if (proc is null)
        {
            LimpiarEstadoInterno();
            return;
        }

        try
        {
            if (!proc.HasExited && _stdin is not null)
            {
                await _stdin.WriteLineAsync("{\"cmd\":\"salir\"}").ConfigureAwait(false);
                await _stdin.FlushAsync().ConfigureAwait(false);
                using var ctsWait = new CancellationTokenSource(TimeSpan.FromMilliseconds(1500));
                try { await proc.WaitForExitAsync(ctsWait.Token).ConfigureAwait(false); } catch { }
            }
        }
        catch { }

        await MatarProcesoActualAsync().ConfigureAwait(false);
    }

    private Task MatarProcesoActualAsync()
    {
        var proc = _proc;
        LimpiarEstadoInterno();
        if (proc is not null)
        {
            try
            {
                if (!proc.HasExited)
                {
                    proc.Kill(entireProcessTree: true);
                }
            }
            catch { }
            try { proc.Dispose(); } catch { }
        }
        return Task.CompletedTask;
    }

    private void LimpiarEstadoInterno()
    {
        Cargado = false;
        Dispositivo = string.Empty;
        HardwareNombre = string.Empty;
        CargaMs = 0;
        Parametros = 0;
        ContextoMaxTokens = 0;
        BukiActivo = false;
        WorkerPid = 0;
        _stdin = null;
        _stdout = null;
        _proc = null;
    }

    private string LeerTailStderr()
    {
        lock (_stderrLock)
        {
            return _ultimosStderr.Count == 0 ? string.Empty : string.Join(" | ", _ultimosStderr);
        }
    }

    public void Dispose()
    {
        try
        {
            DescargarSinLockAsync().GetAwaiter().GetResult();
        }
        catch { }
        _opLock.Dispose();
    }
}
