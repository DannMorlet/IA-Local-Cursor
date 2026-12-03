using System.Diagnostics;
using System.Drawing;
using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace MatickApp;

internal static class Program
{
    private const string MutexNombre = @"Local\Morlet.Matick.ProcesoPrincipal.v1";
    private const string EventoActivarNombre = @"Local\Morlet.Matick.ActivarVentana.v1";

    [STAThread]
    private static int Main(string[] args)
    {
        var swTotal = Stopwatch.StartNew();

        string baseDir = AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
        string dataDir = RutasMatick.Datos(baseDir);
        string modelDir = RutasMatick.Modelos(baseDir);
        string webDir = Path.Combine(baseDir, "web");
        if (!Directory.Exists(webDir))
        {
            string parentWeb = Path.GetFullPath(Path.Combine(baseDir, "..", "web"));
            if (Directory.Exists(parentWeb))
            {
                webDir = parentWeb;
            }
        }

        bool esSmoke = args.Any(a => string.Equals(a, "--smoke-test", StringComparison.OrdinalIgnoreCase));
        bool esSmokeMotor = args.Any(a => string.Equals(a, "--smoke-motor", StringComparison.OrdinalIgnoreCase));
        bool esSmokeEntrenamiento = args.Any(a => string.Equals(a, "--smoke-entrenamiento", StringComparison.OrdinalIgnoreCase));
        bool esWindowSmoke = args.Any(a => string.Equals(a, "--window-smoke", StringComparison.OrdinalIgnoreCase));

        if (esSmokeEntrenamiento)
        {
            return EjecutarSmokeEntrenamiento(baseDir, webDir, swTotal);
        }
        if (esSmoke || esSmokeMotor)
        {
            return EjecutarSmokeTest(baseDir, webDir, swTotal, probarMotorReal: esSmokeMotor);
        }

        // Instancia única como proceso principal (salvo pruebas aisladas)
        Mutex? mutex = null;
        EventWaitHandle? eventoActivar = null;
        if (!esWindowSmoke)
        {
            bool esPrincipal;
            mutex = new Mutex(true, MutexNombre, out esPrincipal);
            if (!esPrincipal)
            {
                try
                {
                    using var evExistente = EventWaitHandle.OpenExisting(EventoActivarNombre);
                    evExistente.Set();
                }
                catch { }
                mutex.Dispose();
                return 0;
            }
            eventoActivar = new EventWaitHandle(false, EventResetMode.AutoReset, EventoActivarNombre);
        }

        try
        {
            using var control = new ControlSistemaWin11();
            control.InicializarProcesoPrincipal();

            using var cache = new CacheDramNvme(webDir);
            cache.PrecargarEnParalelo();

            using var motor = new GestorMotorTal(baseDir, control);
            using var servidor = new ServidorLocalInterfaz(baseDir, webDir, dataDir, modelDir, cache, control, motor, swTotal);
            servidor.Iniciar();

            ApplicationConfiguration.Initialize();
            using var ventana = new VentanaMatick(baseDir, dataDir, servidor.UrlBase, control, cache, eventoActivar, esWindowSmoke, swTotal);
            Application.Run(ventana);
            return 0;
        }
        finally
        {
            eventoActivar?.Dispose();
            if (mutex != null)
            {
                try { mutex.ReleaseMutex(); } catch { }
                mutex.Dispose();
            }
        }
    }

    private static int EjecutarSmokeTest(string baseDir, string webDir, Stopwatch swTotal, bool probarMotorReal)
    {
        try { Console.OutputEncoding = new UTF8Encoding(false); } catch { }

        static int Fallo(int code, string mensaje)
        {
            Console.Error.WriteLine(mensaje);
            Environment.ExitCode = code;
            return code;
        }

        if (!Directory.Exists(webDir) || !File.Exists(Path.Combine(webDir, "index.html")))
        {
            return Fallo(2, $"No se encontró la carpeta web en {webDir}");
        }

        string exePath = Environment.ProcessPath ?? Path.Combine(baseDir, "Matick.exe");
        using Icon? ico = File.Exists(exePath) ? Icon.ExtractAssociatedIcon(exePath) : null;
        if (ico is null || ico.Width <= 0)
        {
            return Fallo(3, "Matick.exe no tiene ícono asociado legible.");
        }

        using var control = new ControlSistemaWin11();
        control.InicializarProcesoPrincipal();
        bool ecoOffOk = !control.EcoQoSActivo && control.UltimoCambioOk;

        bool cambioEco = control.AplicarModo("eficiencia");
        bool ecoOnOk = control.EcoQoSActivo && cambioEco;

        bool cambioRend = control.AplicarModo("rendimiento");
        bool vueltaRendOk = !control.EcoQoSActivo && cambioRend;

        using var cache = new CacheDramNvme(webDir);
        cache.PrecargarEnParalelo();
        var invModelo = CacheDramNvme.InspeccionarCarpetaModeloIA(RutasMatick.Modelos(baseDir));

        using var motor = new GestorMotorTal(baseDir, control);
        using var servidor = new ServidorLocalInterfaz(baseDir, webDir, RutasMatick.Datos(baseDir), RutasMatick.Modelos(baseDir), cache, control, motor, swTotal);
        servidor.Iniciar();

        using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(probarMotorReal ? 90 : 10) };
        string html = http.GetStringAsync(servidor.UrlBase).GetAwaiter().GetResult();
        string estado = http.GetStringAsync(servidor.UrlBase + "api/estado").GetAwaiter().GetResult();
        string sysEstado = http.GetStringAsync(servidor.UrlBase + "api/sistema/estado").GetAwaiter().GetResult();

        using var docEstado = JsonDocument.Parse(estado);
        bool estadoMotorInicial = docEstado.RootElement.GetProperty("motor_conectado").GetBoolean();

        if (!html.Contains("Matick", StringComparison.Ordinal)
            || estadoMotorInicial
            || cache.CantidadRecursos < 4
            || !ecoOffOk || !ecoOnOk || !vueltaRendOk
            || !invModelo.completo)
        {
            return Fallo(4, $"Falló verificación: ecoOff={ecoOffOk}, ecoOn={ecoOnOk}, vueltaRend={vueltaRendOk}, recursos={cache.CantidadRecursos}, modeloCompleto={invModelo.completo}");
        }

        if (probarMotorReal)
        {
            using var cBench = new StringContent("{}", Encoding.UTF8, "application/json");
            using var rBench = http.PostAsync(servidor.UrlBase + "api/sistema/benchmark-nvme", cBench).GetAwaiter().GetResult();
            string jBench = rBench.Content.ReadAsStringAsync().GetAwaiter().GetResult();
            using var dBench = JsonDocument.Parse(jBench);
            if (!rBench.IsSuccessStatusCode || !dBench.RootElement.GetProperty("ok").GetBoolean())
            {
                return Fallo(5, $"Falló benchmark NVMe->DRAM: {jBench}");
            }
            Console.WriteLine($"NVME_BENCH_OK|{jBench}");

            foreach (string dev in new[] { "pc", "retro", "gpu", "npu", "cpu" })
            {
                using var cLoad = new StringContent($"{{\"dispositivo\":\"{dev}\"}}", Encoding.UTF8, "application/json");
                using var rLoad = http.PostAsync(servidor.UrlBase + "api/motor/cargar", cLoad).GetAwaiter().GetResult();
                string jLoad = rLoad.Content.ReadAsStringAsync().GetAwaiter().GetResult();
                using var dLoad = JsonDocument.Parse(jLoad);
                bool loadOk = rLoad.IsSuccessStatusCode
                    && dLoad.RootElement.TryGetProperty("ok", out var lOk) && lOk.GetBoolean()
                    && dLoad.RootElement.TryGetProperty("motor", out var lMot) && lMot.GetProperty("cargado").GetBoolean();
                if (!loadOk)
                {
                    return Fallo(6, $"Falló carga {dev}: {jLoad}");
                }

                using var cChat = new StringContent("{\"modo\":\"neuronal\",\"mensaje\":\"Hola Tal\"}", Encoding.UTF8, "application/json");
                using var rChat = http.PostAsync(servidor.UrlBase + "api/motor/chat", cChat).GetAwaiter().GetResult();
                string jChat = rChat.Content.ReadAsStringAsync().GetAwaiter().GetResult();
                using var dChat = JsonDocument.Parse(jChat);
                bool chatOk = rChat.IsSuccessStatusCode && dChat.RootElement.TryGetProperty("ok", out var cOk) && cOk.GetBoolean();
                if (!chatOk)
                {
                    return Fallo(7, $"Falló chat {dev}: {jChat}");
                }
                Console.WriteLine($"MOTOR_OK|{dev}|load={jLoad}|chat={jChat}");
            }

            using var cUn = new StringContent("{}", Encoding.UTF8, "application/json");
            using var rUn = http.PostAsync(servidor.UrlBase + "api/motor/descargar", cUn).GetAwaiter().GetResult();
            string jUn = rUn.Content.ReadAsStringAsync().GetAwaiter().GetResult();
            using var dUn = JsonDocument.Parse(jUn);
            bool unOk = rUn.IsSuccessStatusCode
                && dUn.RootElement.TryGetProperty("ok", out var uOk) && uOk.GetBoolean()
                && dUn.RootElement.TryGetProperty("motor", out var uMot) && !uMot.GetProperty("cargado").GetBoolean();
            if (!unOk)
            {
                return Fallo(8, $"Falló descarga motor: {jUn}");
            }
        }

        Console.WriteLine(
            $"SMOKE_OK|icono={ico.Width}x{ico.Height}|nucleos={control.NucleosLogicos}|recursos_dram={cache.CantidadRecursos}|" +
            $"kb_dram={Math.Round(cache.BytesEnDram / 1024.0, 1)}|precarga_ms={Math.Round(cache.TiempoPrecargaMs, 2)}|" +
            $"modelo_gguf_total_mb={invModelo.total_mb}|win11_eco={ecoOnOk}|sys={sysEstado}"
        );
        return 0;
    }

    private static int EjecutarSmokeEntrenamiento(string baseDir, string webDir, Stopwatch swTotal)
    {
        try
        {
            using var control = new ControlSistemaWin11();
            using var cache = new CacheDramNvme(webDir);
            cache.PrecargarEnParalelo();
            var invModelo = CacheDramNvme.InspeccionarCarpetaModeloIA(RutasMatick.Modelos(baseDir));
            string modeloBase = Path.Combine(RutasMatick.Modelos(baseDir), "Tal.gguf");
            if (!File.Exists(modeloBase)) throw new FileNotFoundException("Falta el modelo base de Tal.", modeloBase);
            string hashInicial = Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(modeloBase)));

            using var motor = new GestorMotorTal(baseDir, control);
            using var servidor = new ServidorLocalInterfaz(baseDir, webDir, RutasMatick.Datos(baseDir), RutasMatick.Modelos(baseDir), cache, control, motor, swTotal);
            servidor.Iniciar();
            using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(70) };
            string solicitudId = "smoke-matick-ui-" + Guid.NewGuid().ToString("N");
            (HttpStatusCode Status, string Json) Post(string json)
            {
                using var body = new StringContent(json, Encoding.UTF8, "application/json");
                using var resp = http.PostAsync(servidor.UrlBase + "api/motor/entrenamiento", body).GetAwaiter().GetResult();
                return (resp.StatusCode, resp.Content.ReadAsStringAsync().GetAwaiter().GetResult());
            }
            string IniciarUnaVez()
            {
                var resp = Post(JsonSerializer.Serialize(new
                {
                    version_contrato = ServidorLocalInterfaz.VersionContratoEntrenamiento,
                    accion = "iniciar", segundos = 5, idempotencia = solicitudId, confirmado = false
                }));
                if (resp.Status != HttpStatusCode.OK) throw new InvalidOperationException($"Inicio HTTP {(int)resp.Status}: {resp.Json}");
                return resp.Json;
            }

            var versionIncompatible = Post("{\"version_contrato\":99,\"accion\":\"iniciar\",\"segundos\":5,\"idempotencia\":\"smoke-version-incompatible\"}");
            if (versionIncompatible.Status != HttpStatusCode.BadRequest)
                throw new InvalidOperationException("La interfaz aceptó una versión de contrato incompatible.");
            using (var versionDoc = JsonDocument.Parse(versionIncompatible.Json))
            {
                if (versionDoc.RootElement.GetProperty("version_contrato").GetInt32() != ServidorLocalInterfaz.VersionContratoEntrenamiento)
                    throw new InvalidOperationException("El error no anunció la versión de contrato admitida.");
            }
            string ordenPath = Path.Combine(RutasMatick.Datos(baseDir), "entrenamiento_continuo", "orden.json");
            if (File.Exists(ordenPath))
                throw new InvalidOperationException("Una versión incompatible reservó un trabajo antes de rechazarse.");

            var duracionSinConfirmar = Post(JsonSerializer.Serialize(new
            {
                accion = "iniciar", segundos = 86400, idempotencia = "smoke-sin-confirmar"
            }));
            if (duracionSinConfirmar.Status != HttpStatusCode.BadRequest)
                throw new InvalidOperationException("La interfaz permitió solicitar 24 horas sin confirmación explícita.");

            using var inicio = JsonDocument.Parse(IniciarUnaVez());
            string id = inicio.RootElement.GetProperty("id").GetString() ?? "";
            if (!inicio.RootElement.GetProperty("ok").GetBoolean() || string.IsNullOrWhiteSpace(id))
                throw new InvalidOperationException("El taller no recibió un identificador durable de trabajo.");
            if (inicio.RootElement.GetProperty("version_contrato").GetInt32() != ServidorLocalInterfaz.VersionContratoEntrenamiento)
                throw new InvalidOperationException("La respuesta de inicio no incluye su versión de contrato.");
            using var reintento = JsonDocument.Parse(IniciarUnaVez());
            if (reintento.RootElement.GetProperty("id").GetString() != id)
                throw new InvalidOperationException("Un reintento duplicado inició un segundo trabajo.");

            string estadoFinal = "";
            string checkpoint = "";
            int pasos = 0;
            bool pausaSolicitada = false, reanudacionConfirmada = false;
            for (int intento = 0; intento < 240; intento++)
            {
                var consulta = Post(JsonSerializer.Serialize(new
                {
                    version_contrato = ServidorLocalInterfaz.VersionContratoEntrenamiento, accion = "estado", id
                }));
                if (consulta.Status != HttpStatusCode.OK) throw new InvalidOperationException($"Consulta HTTP {(int)consulta.Status}: {consulta.Json}");
                using var doc = JsonDocument.Parse(consulta.Json);
                if (doc.RootElement.GetProperty("version_contrato").GetInt32() != ServidorLocalInterfaz.VersionContratoEntrenamiento)
                    throw new InvalidOperationException("La respuesta de estado no incluye su versión de contrato.");
                estadoFinal = doc.RootElement.GetProperty("estado").GetString() ?? "";
                pasos = doc.RootElement.TryGetProperty("pasos", out var p) ? p.GetInt32() : 0;
                checkpoint = doc.RootElement.TryGetProperty("checkpoint", out var cp) && cp.ValueKind == JsonValueKind.String ? cp.GetString() ?? "" : "";
                if (!pausaSolicitada && estadoFinal == "ejecutando" && pasos > 0)
                {
                    var pausa = Post(JsonSerializer.Serialize(new
                    {
                        version_contrato = ServidorLocalInterfaz.VersionContratoEntrenamiento, accion = "pausar", id
                    }));
                    if (pausa.Status != HttpStatusCode.OK) throw new InvalidOperationException($"Pausa HTTP {(int)pausa.Status}: {pausa.Json}");
                    pausaSolicitada = true;
                }
                if (pausaSolicitada && !reanudacionConfirmada && estadoFinal == "pausado")
                {
                    if (!File.Exists(checkpoint)) throw new InvalidOperationException("La pausa no conservó su checkpoint.");
                    var reanudacion = Post(JsonSerializer.Serialize(new
                    {
                        version_contrato = ServidorLocalInterfaz.VersionContratoEntrenamiento, accion = "reanudar", id
                    }));
                    if (reanudacion.Status != HttpStatusCode.OK) throw new InvalidOperationException($"Reanudación HTTP {(int)reanudacion.Status}: {reanudacion.Json}");
                    reanudacionConfirmada = true;
                }
                if (estadoFinal == "completado") break;
                if (estadoFinal == "error") throw new InvalidOperationException("El entrenamiento de prueba terminó con error: " + consulta.Json);
                Thread.Sleep(500);
            }
            if (!pausaSolicitada || !reanudacionConfirmada)
                throw new InvalidOperationException("La práctica terminó sin poder comprobar pausa y reanudación por la API.");
            if (estadoFinal != "completado" || !File.Exists(checkpoint))
                throw new TimeoutException($"No se cerró el trabajo de prueba con checkpoint. Estado: {estadoFinal}; pasos: {pasos}.");
            string hashFinal = Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(modeloBase)));
            if (!string.Equals(hashInicial, hashFinal, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("La práctica alteró la huella del modelo base Tal.gguf.");

            Console.WriteLine($"TRAINING_API_OK|id={id}|pasos={pasos}|pausa_reanudacion=si|checkpoint=si|base_sha256={hashFinal}|modelos_locales={invModelo.total_mb}MB");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine("TRAINING_API_ERROR|" + ex.Message);
            return 1;
        }
    }
}

internal sealed class VentanaMatick : Form
{
    private readonly WebView2 _webView;
    private readonly string _baseDir;
    private readonly string _dataDir;
    private readonly string _url;
    private readonly ControlSistemaWin11 _control;
    private readonly CacheDramNvme _cache;
    private readonly EventWaitHandle? _eventoActivar;
    private readonly bool _cerrarTrasCarga;
    private readonly Stopwatch _swTotal;
    private CancellationTokenSource? _ctsActivar;

    public VentanaMatick(
        string baseDir,
        string dataDir,
        string url,
        ControlSistemaWin11 control,
        CacheDramNvme cache,
        EventWaitHandle? eventoActivar,
        bool cerrarTrasCarga,
        Stopwatch swTotal)
    {
        _baseDir = baseDir;
        _dataDir = dataDir;
        _url = url;
        _control = control;
        _cache = cache;
        _eventoActivar = eventoActivar;
        _cerrarTrasCarga = cerrarTrasCarga;
        _swTotal = swTotal;

        Text = "Matick";
        Width = 1260;
        Height = 840;
        MinimumSize = new Size(420, 600);
        StartPosition = FormStartPosition.CenterScreen;

        string icoPath = Path.Combine(baseDir, "matick.ico");
        if (File.Exists(icoPath))
        {
            Icon = new Icon(icoPath);
        }
        else
        {
            string? exe = Environment.ProcessPath;
            if (!string.IsNullOrWhiteSpace(exe) && File.Exists(exe))
            {
                Icon = Icon.ExtractAssociatedIcon(exe);
            }
        }

        _webView = new WebView2
        {
            Dock = DockStyle.Fill,
            DefaultBackgroundColor = Color.FromArgb(250, 249, 245)
        };
        Controls.Add(_webView);

        Resize += OnWindowResize;
        Activated += OnWindowActivated;
        Shown += async (_, _) => await InicializarWebViewAsync();

        if (_eventoActivar != null)
        {
            _ctsActivar = new CancellationTokenSource();
            Task.Run(() => EsperarActivacionOtroProceso(_ctsActivar.Token));
        }
    }

    private void EsperarActivacionOtroProceso(CancellationToken ct)
    {
        while (!ct.IsCancellationRequested && _eventoActivar != null)
        {
            if (_eventoActivar.WaitOne(250))
            {
                try
                {
                    BeginInvoke(() =>
                    {
                        if (WindowState == FormWindowState.Minimized)
                        {
                            WindowState = FormWindowState.Normal;
                        }
                        _ = AplicarEstadoWebViewAsync("rendimiento");
                        ControlSistemaWin11.TraerVentanaAlFrente(Handle);
                    });
                }
                catch { }
            }
        }
    }

    private void OnWindowResize(object? sender, EventArgs e)
    {
        if (_cerrarTrasCarga) return;
        if (WindowState == FormWindowState.Minimized && _control.AutoEficienciaAlMinimizar)
        {
            _control.AplicarModo("eficiencia");
        }
        else if (WindowState != FormWindowState.Minimized && _control.AutoEficienciaAlMinimizar && _control.ModoActual == "eficiencia")
        {
            _control.AplicarModo("rendimiento");
        }
    }

    private void OnWindowActivated(object? sender, EventArgs e)
    {
        if (_control.AutoEficienciaAlMinimizar && _control.ModoActual == "eficiencia")
        {
            _control.AplicarModo("rendimiento");
        }
    }

    public async Task AplicarEstadoWebViewAsync(string modo)
    {
        _control.AplicarModo(modo);
        var core = _webView.CoreWebView2;
        if (core == null) return;

        if (string.Equals(modo, "pausado", StringComparison.OrdinalIgnoreCase))
        {
            try
            {
                bool susp = await core.TrySuspendAsync();
                _control.WebViewSuspendido = susp;
            }
            catch { }
        }
        else if (_control.WebViewSuspendido)
        {
            try
            {
                core.Resume();
                _control.WebViewSuspendido = false;
            }
            catch { }
        }
    }

    private async Task InicializarWebViewAsync()
    {
        try
        {
            string userDataDir = Path.Combine(_dataDir, "webview2");
            Directory.CreateDirectory(userDataDir);
            var opts = new CoreWebView2EnvironmentOptions("--disable-background-timer-throttling");
            var env = await CoreWebView2Environment.CreateAsync(null, userDataDir, opts);
            await _webView.EnsureCoreWebView2Async(env);
            _webView.CoreWebView2.Settings.AreDevToolsEnabled = true;
            _webView.CoreWebView2.Settings.AreDefaultContextMenusEnabled = true;
            _webView.CoreWebView2.NewWindowRequested += (_, e) => { e.Handled = true; };

            // Asociar el proceso renderizador WebView2 al Job Object de Matick.exe
            try { _control.AsignarSubprocesoAlGrupo((int)_webView.CoreWebView2.BrowserProcessId); } catch { }

            // Registrar instancia de ventana para cambios de modo desde HTTP
            ServidorLocalInterfaz.VentanaActiva = this;

            _webView.NavigationCompleted += (_, navArgs) =>
            {
                if (_cerrarTrasCarga)
                {
                    if (!navArgs.IsSuccess) Environment.ExitCode = 5;
                    Console.WriteLine($"WINDOW_SMOKE_OK|ms={Math.Round(_swTotal.Elapsed.TotalMilliseconds, 1)}|ok={navArgs.IsSuccess}");
                    BeginInvoke(() => Close());
                }
            };

            _webView.Source = new Uri(_url);
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                this,
                "No pude iniciar WebView2 para mostrar la interfaz de Matick:\n\n" + ex.Message,
                "Matick",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
        }
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        _ctsActivar?.Cancel();
        base.OnFormClosing(e);
    }
}

internal sealed class ServidorLocalInterfaz : IDisposable
{
    internal const int VersionContratoEntrenamiento = 1;
    internal static VentanaMatick? VentanaActiva;

    private readonly string _rootDir;
    private readonly string _webDir;
    private readonly string _dataDir;
    private readonly string _modelDir;
    private readonly CacheDramNvme _cache;
    private readonly ControlSistemaWin11 _control;
    private readonly GestorMotorTal _motor;
    private readonly Stopwatch _swTotal;
    private readonly HttpListener _listener = new();
    private CancellationTokenSource? _cts;
    private Task? _loop;

    public string UrlBase { get; private set; } = string.Empty;

    public ServidorLocalInterfaz(
        string rootDir,
        string webDir,
        string dataDir,
        string modelDir,
        CacheDramNvme cache,
        ControlSistemaWin11 control,
        GestorMotorTal motor,
        Stopwatch swTotal)
    {
        _rootDir = Path.GetFullPath(rootDir);
        _webDir = Path.GetFullPath(webDir);
        _dataDir = Path.GetFullPath(dataDir);
        _modelDir = Path.GetFullPath(modelDir);
        _cache = cache;
        _control = control;
        _motor = motor;
        _swTotal = swTotal;
    }

    public void Iniciar()
    {
        int puerto = ObtenerPuertoLibre();
        UrlBase = $"http://127.0.0.1:{puerto}/";
        _listener.Prefixes.Add(UrlBase);
        _listener.Start();
        _cts = new CancellationTokenSource();
        _loop = Task.Run(() => AtenderBucleAsync(_cts.Token));
    }

    private static int ObtenerPuertoLibre()
    {
        using var tcp = new TcpListener(IPAddress.Loopback, 0);
        tcp.Start();
        return ((IPEndPoint)tcp.LocalEndpoint).Port;
    }

    private async Task AtenderBucleAsync(CancellationToken ct)
    {
        while (!ct.IsCancellationRequested && _listener.IsListening)
        {
            HttpListenerContext ctx;
            try
            {
                ctx = await _listener.GetContextAsync().ConfigureAwait(false);
            }
            catch
            {
                break;
            }
            _ = Task.Run(() => ProcesarAsync(ctx), ct);
        }
    }

    private async Task ProcesarAsync(HttpListenerContext ctx)
    {
        try
        {
            string ruta = ctx.Request.Url?.AbsolutePath ?? "/";
            string metodo = ctx.Request.HttpMethod;

            ctx.Response.Headers["Content-Security-Policy"] =
                "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; connect-src 'self'";
            ctx.Response.Headers["Cache-Control"] = "no-store";

            if (ruta == "/api/estado" && metodo == "GET")
            {
                EnviarJson(ctx, 200, new
                {
                    programa = "Matick",
                    modo = _motor.Cargado ? "tal_activo" : "esperando_acelerador",
                    motor_conectado = _motor.Cargado,
                    motor_activo = _motor.ObtenerEstado(),
                    modelo_asignado = "Tal",
                    carpeta = _rootDir,
                    modelo_ia = CacheDramNvme.InspeccionarCarpetaModeloIA(_modelDir)
                });
                return;
            }

            if (ruta == "/api/sistema/estado" && metodo == "GET")
            {
                EnviarJson(ctx, 200, _control.ObtenerTelemetria(
                    _cache,
                    _modelDir,
                    _swTotal.Elapsed.TotalMilliseconds,
                    _motor.Cargado,
                    _motor.ObtenerEstado()
                ));
                return;
            }

            if (ruta == "/api/sistema/modo" && metodo == "POST")
            {
                using var reader = new StreamReader(ctx.Request.InputStream, ctx.Request.ContentEncoding);
                string cuerpo = await reader.ReadToEndAsync().ConfigureAwait(false);
                using var doc = JsonDocument.Parse(string.IsNullOrWhiteSpace(cuerpo) ? "{}" : cuerpo);
                string? modo = doc.RootElement.TryGetProperty("modo", out var mProp) ? mProp.GetString() : null;
                if (doc.RootElement.TryGetProperty("auto_eficiencia_minimizar", out var aProp) && aProp.ValueKind is JsonValueKind.True or JsonValueKind.False)
                {
                    _control.AutoEficienciaAlMinimizar = aProp.GetBoolean();
                }

                if (!string.IsNullOrWhiteSpace(modo))
                {
                    var win = VentanaActiva;
                    if (win != null && !win.IsDisposed)
                    {
                        var tcs = new TaskCompletionSource();
                        win.BeginInvoke(async () =>
                        {
                            try { await win.AplicarEstadoWebViewAsync(modo); }
                            finally { tcs.TrySetResult(); }
                        });
                        await tcs.Task.ConfigureAwait(false);
                    }
                    else
                    {
                        _control.AplicarModo(modo);
                    }
                }
                EnviarJson(ctx, 200, _control.ObtenerTelemetria(
                    _cache,
                    _modelDir,
                    _swTotal.Elapsed.TotalMilliseconds,
                    _motor.Cargado,
                    _motor.ObtenerEstado()
                ));
                return;
            }

            if (ruta == "/api/motor/cargar" && metodo == "POST")
            {
                using var reader = new StreamReader(ctx.Request.InputStream, ctx.Request.ContentEncoding);
                string cuerpo = await reader.ReadToEndAsync().ConfigureAwait(false);
                using var doc = JsonDocument.Parse(string.IsNullOrWhiteSpace(cuerpo) ? "{}" : cuerpo);
                string disp = doc.RootElement.TryGetProperty("dispositivo", out var dProp) ? (dProp.GetString() ?? "") : "";
                var ctReq = _cts?.Token ?? CancellationToken.None;
                var (_, code, payload) = await _motor.CargarAsync(disp, ctReq).ConfigureAwait(false);
                EnviarJson(ctx, code, payload);
                return;
            }

            if (ruta == "/api/motor/descargar" && metodo == "POST")
            {
                var ctReq = _cts?.Token ?? CancellationToken.None;
                var payload = await _motor.DescargarAsync(ctReq).ConfigureAwait(false);
                EnviarJson(ctx, 200, payload);
                return;
            }

            if (ruta == "/api/motor/entrenamiento" && metodo == "POST")
            {
                if (ctx.Request.ContentType?.Split(';')[0].Trim() != "application/json"
                    || ctx.Request.ContentLength64 is < 0 or > 8192)
                {
                    EnviarJson(ctx, 400, new { ok = false, error = "Envía una acción de entrenamiento válida." });
                    return;
                }
                string? origen = ctx.Request.Headers["Origin"];
                if (origen != null && origen != UrlBase.TrimEnd('/'))
                {
                    EnviarJson(ctx, 403, new { ok = false, error = "Abre el taller desde Matick." });
                    return;
                }
                using var doc = await JsonDocument.ParseAsync(ctx.Request.InputStream).ConfigureAwait(false);
                var root = doc.RootElement;
                if (root.ValueKind != JsonValueKind.Object)
                {
                    EnviarJson(ctx, 400, new { ok = false, error = "La solicitud debe ser un objeto JSON.", version_contrato = VersionContratoEntrenamiento });
                    return;
                }
                if (root.TryGetProperty("version_contrato", out var versionJson)
                    && (!versionJson.TryGetInt32(out int versionContrato) || versionContrato != VersionContratoEntrenamiento))
                {
                    EnviarJson(ctx, 400, new
                    {
                        ok = false,
                        error = $"La versión de solicitud no es compatible. Usa la versión {VersionContratoEntrenamiento}.",
                        version_contrato = VersionContratoEntrenamiento
                    });
                    return;
                }
                string accion = root.TryGetProperty("accion", out var accionJson) && accionJson.ValueKind == JsonValueKind.String
                    ? accionJson.GetString() ?? "" : "";
                if (accion is not ("iniciar" or "estado" or "pausar" or "reanudar" or "recuperar" or "cancelar" or "evaluar"))
                {
                    EnviarJson(ctx, 400, new { ok = false, error = "Elige una acción del entrenamiento.", version_contrato = VersionContratoEntrenamiento });
                    return;
                }
                int segundos = 0;
                if (accion == "iniciar")
                {
                    if (!root.TryGetProperty("segundos", out var segundosJson)
                        || !segundosJson.TryGetInt32(out segundos) || segundos is < 1 or > 604800)
                    {
                        EnviarJson(ctx, 400, new { ok = false, error = "Elige una duración entre 1 segundo y 7 días.", version_contrato = VersionContratoEntrenamiento });
                        return;
                    }
                    bool confirmado = root.TryGetProperty("confirmado", out var confirmadoJson)
                        && confirmadoJson.ValueKind == JsonValueKind.True;
                    if (segundos >= 3600 && !confirmado)
                    {
                        EnviarJson(ctx, 400, new { ok = false, error = "Confirma la duración antes de iniciar este trabajo.", version_contrato = VersionContratoEntrenamiento });
                        return;
                    }
                }
                string idempotencia = root.TryGetProperty("idempotencia", out var idemJson)
                    && idemJson.ValueKind == JsonValueKind.String ? idemJson.GetString() ?? "" : "";
                string id = root.TryGetProperty("id", out var idJson)
                    && idJson.ValueKind == JsonValueKind.String ? idJson.GetString() ?? "" : "";
                if (accion == "iniciar" && string.IsNullOrWhiteSpace(idempotencia))
                {
                    EnviarJson(ctx, 400, new { ok = false, error = "No pude asignar una clave segura al trabajo. Vuelve a intentarlo.", version_contrato = VersionContratoEntrenamiento });
                    return;
                }
                var (codigo, json) = await _motor.ControlEntrenamientoContinuoAsync(
                    accion, segundos, idempotencia, id, _cts?.Token ?? CancellationToken.None).ConfigureAwait(false);
                EnviarJsonRaw(ctx, codigo, VersionarRespuestaContratoEntrenamiento(json));
                return;
            }

            if (ruta == "/api/motor/lecciones/respaldo/crear" && metodo == "POST")
            {
                string? origen = ctx.Request.Headers["Origin"];
                if (origen != null && origen != UrlBase.TrimEnd('/'))
                {
                    EnviarJson(ctx, 403, new { ok = false, error = "Abre el taller desde Matick." });
                    return;
                }
                if (ctx.Request.ContentLength64 != 0)
                {
                    EnviarJson(ctx, 400, new { ok = false, error = "La solicitud de respaldo debe estar vacía." });
                    return;
                }

                string respaldoTemporal = Path.Combine(Path.GetTempPath(), $"matick-lecciones-{Guid.NewGuid():N}.talbackup");
                try
                {
                    var (codigo, json) = await _motor.ConsultarLeccionesAsync(
                        "exportar_respaldo", "", "", _cts?.Token ?? CancellationToken.None, respaldoTemporal).ConfigureAwait(false);
                    if (codigo != 200)
                    {
                        EnviarJsonRaw(ctx, codigo, json);
                        return;
                    }
                    if (!File.Exists(respaldoTemporal))
                    {
                        EnviarJson(ctx, 500, new { ok = false, error = "Tal no produjo el archivo de respaldo." });
                        return;
                    }
                    var info = new FileInfo(respaldoTemporal);
                    if (info.Length > 512L * 1024 * 1024)
                    {
                        EnviarJson(ctx, 413, new { ok = false, error = "El respaldo supera el tamaño permitido de 512 MB." });
                        return;
                    }

                    ctx.Response.StatusCode = 200;
                    ctx.Response.ContentType = "application/vnd.matick.talbackup";
                    ctx.Response.Headers["Content-Disposition"] = $"attachment; filename=\"Tal-lecciones-{DateTime.UtcNow:yyyyMMdd-HHmmss}.talbackup\"";
                    ctx.Response.Headers["Cache-Control"] = "no-store";
                    ctx.Response.ContentLength64 = info.Length;
                    await using (var archivo = new FileStream(respaldoTemporal, FileMode.Open, FileAccess.Read, FileShare.Read, 1024 * 1024, useAsync: true))
                    {
                        await archivo.CopyToAsync(ctx.Response.OutputStream).ConfigureAwait(false);
                    }
                    ctx.Response.Close();
                }
                finally
                {
                    try { File.Delete(respaldoTemporal); } catch (IOException) { }
                }
                return;
            }

            if (ruta == "/api/motor/lecciones/respaldo/restaurar" && metodo == "POST")
            {
                string? origen = ctx.Request.Headers["Origin"];
                if (origen != null && origen != UrlBase.TrimEnd('/'))
                {
                    EnviarJson(ctx, 403, new { ok = false, error = "Abre el taller desde Matick." });
                    return;
                }
                if (ctx.Request.ContentType?.Split(';')[0].Trim() != "application/vnd.matick.talbackup"
                    || ctx.Request.ContentLength64 is <= 0 or > 512L * 1024 * 1024)
                {
                    EnviarJson(ctx, 400, new { ok = false, error = "Selecciona un respaldo .talbackup de hasta 512 MB." });
                    return;
                }

                string respaldoTemporal = Path.Combine(Path.GetTempPath(), $"matick-lecciones-{Guid.NewGuid():N}.talbackup");
                try
                {
                    await using (var archivo = new FileStream(respaldoTemporal, FileMode.CreateNew, FileAccess.Write, FileShare.None, 1024 * 1024, useAsync: true))
                    {
                        await ctx.Request.InputStream.CopyToAsync(archivo).ConfigureAwait(false);
                        await archivo.FlushAsync().ConfigureAwait(false);
                    }
                    var (codigo, json) = await _motor.ConsultarLeccionesAsync(
                        "restaurar_respaldo", "", "", _cts?.Token ?? CancellationToken.None, respaldoTemporal).ConfigureAwait(false);
                    EnviarJsonRaw(ctx, codigo, json);
                }
                finally
                {
                    try { File.Delete(respaldoTemporal); } catch (IOException) { }
                }
                return;
            }

            if (ruta == "/api/motor/lecciones" && metodo == "POST")
            {
                if (ctx.Request.ContentType?.Split(';')[0].Trim() != "application/json"
                    || ctx.Request.ContentLength64 is < 0 or > 65536)
                {
                    EnviarJson(ctx, 400, new { ok = false, error = "Envía ejemplos cortos en formato JSON (máximo 64 KB)." });
                    return;
                }
                string? origen = ctx.Request.Headers["Origin"];
                if (origen != null && origen != UrlBase.TrimEnd('/'))
                {
                    EnviarJson(ctx, 403, new { ok = false, error = "Abre el taller desde Matick." });
                    return;
                }
                using var doc = await JsonDocument.ParseAsync(ctx.Request.InputStream).ConfigureAwait(false);
                var root = doc.RootElement;
                string Campo(string nombre) => root.ValueKind == JsonValueKind.Object &&
                    root.TryGetProperty(nombre, out var campo) && campo.ValueKind == JsonValueKind.String
                    ? campo.GetString() ?? "" : "";
                string accion = Campo("accion");
                if (accion is not ("listar" or "entrenar" or "entrenar_lote" or "retirar" or "reactivar"))
                {
                    EnviarJson(ctx, 400, new { ok = false, error = "Elige una acción del taller." });
                    return;
                }
                if (accion == "entrenar_lote")
                {
                    if (!root.TryGetProperty("ejemplos", out var ejemplos)
                        || ejemplos.ValueKind != JsonValueKind.Array
                        || ejemplos.GetArrayLength() is < 1 or > 100)
                    {
                        EnviarJson(ctx, 400, new { ok = false, error = "El archivo debe contener entre 1 y 100 ejemplos." });
                        return;
                    }
                    var (codeLote, jsonLote) = await _motor.EntrenarLeccionesLoteAsync(ejemplos,
                        _cts?.Token ?? CancellationToken.None).ConfigureAwait(false);
                    EnviarJsonRaw(ctx, codeLote, jsonLote);
                    return;
                }
                var (code, json) = await _motor.ConsultarLeccionesAsync(accion, Campo("pregunta"), Campo("respuesta"),
                    _cts?.Token ?? CancellationToken.None, id: Campo("id")).ConfigureAwait(false);
                EnviarJsonRaw(ctx, code, json);
                return;
            }

            if (ruta == "/api/motor/chat" && metodo == "POST")
            {
                using var reader = new StreamReader(ctx.Request.InputStream, ctx.Request.ContentEncoding);
                string cuerpo = await reader.ReadToEndAsync().ConfigureAwait(false);
                using var doc = JsonDocument.Parse(string.IsNullOrWhiteSpace(cuerpo) ? "{}" : cuerpo);
                var root = doc.RootElement;

                var ctReq = _cts?.Token ?? CancellationToken.None;
                string disp = root.TryGetProperty("dispositivo", out var dispProp) ? (dispProp.GetString() ?? "") : "";
                if (!_motor.Cargado && !string.IsNullOrWhiteSpace(disp))
                {
                    var (okLoad, codeLoad, payloadLoad) = await _motor.CargarAsync(disp, ctReq).ConfigureAwait(false);
                    if (!okLoad)
                    {
                        EnviarJson(ctx, codeLoad, payloadLoad);
                        return;
                    }
                }

                string modoChat = root.TryGetProperty("modo", out var mcProp) ? (mcProp.GetString() ?? "neuronal") : "neuronal";
                string msg = root.TryGetProperty("mensaje", out var msgProp) ? (msgProp.GetString() ?? string.Empty) : string.Empty;
                JsonElement? imgs = root.TryGetProperty("imagenes", out var imgsProp) ? imgsProp : null;
                string audioWav = root.TryGetProperty("audio_wav", out var audProp) ? (audProp.GetString() ?? string.Empty) : string.Empty;
                string? ctxLargo = root.TryGetProperty("contexto", out var ctxProp) ? ctxProp.GetString() : null;
                string? archCtx = root.TryGetProperty("archivo_contexto", out var acProp) ? acProp.GetString() : null;
                int? maxToks = root.TryGetProperty("max_tokens", out var mtProp) && mtProp.TryGetInt32(out int mtv) ? mtv : null;

                var (codeChat, rawJson) = await _motor.ConsultarChatAsync(modoChat, msg, imgs, audioWav, ctReq, ctxLargo, archCtx, maxToks).ConfigureAwait(false);
                EnviarJsonRaw(ctx, codeChat, rawJson);
                return;
            }

            if (ruta == "/api/sistema/benchmark-nvme" && metodo == "POST")
            {
                var res = _cache.MedirLecturaParalelaDram(_dataDir, 128);
                EnviarJson(ctx, 200, res);
                return;
            }

            if (ruta == "/api/abrir-carpeta" && metodo == "POST")
            {
                using var reader = new StreamReader(ctx.Request.InputStream, ctx.Request.ContentEncoding);
                string cuerpo = await reader.ReadToEndAsync().ConfigureAwait(false);
                string objetivo = cuerpo.Contains("modelo", StringComparison.OrdinalIgnoreCase) && Directory.Exists(_modelDir)
                    ? _modelDir
                    : _rootDir;
                Process.Start(new ProcessStartInfo("explorer.exe", $"\"{objetivo}\"") { UseShellExecute = true });
                EnviarJson(ctx, 200, new { ok = true, mensaje = $"Carpeta abierta: {objetivo}" });
                return;
            }

            // Servir primero directo desde caché en DRAM (cero lectura a disco durante la sesión)
            if (_cache.TryObtener(ruta, out var recurso) && recurso != null)
            {
                ctx.Response.StatusCode = 200;
                ctx.Response.ContentType = recurso.ContentType;
                ctx.Response.Headers["ETag"] = recurso.ETag;
                ctx.Response.Headers["X-Matick-Origen"] = "DRAM";
                ctx.Response.ContentLength64 = recurso.Bytes.Length;
                await ctx.Response.OutputStream.WriteAsync(recurso.Bytes, 0, recurso.Bytes.Length).ConfigureAwait(false);
                ctx.Response.Close();
                return;
            }

            string relativa = ruta == "/" ? "index.html" : ruta.TrimStart('/').Replace('/', Path.DirectorySeparatorChar);
            string candidato = Path.GetFullPath(Path.Combine(_webDir, relativa));
            if (!candidato.StartsWith(_webDir, StringComparison.OrdinalIgnoreCase) || !File.Exists(candidato))
            {
                ctx.Response.StatusCode = 404;
                ctx.Response.Close();
                return;
            }

            byte[] bytes = await File.ReadAllBytesAsync(candidato).ConfigureAwait(false);
            ctx.Response.StatusCode = 200;
            ctx.Response.ContentType = "application/octet-stream";
            ctx.Response.ContentLength64 = bytes.Length;
            await ctx.Response.OutputStream.WriteAsync(bytes, 0, bytes.Length).ConfigureAwait(false);
            ctx.Response.Close();
        }
        catch
        {
            try { ctx.Response.Abort(); } catch { }
        }
    }

    private static void EnviarJson(HttpListenerContext ctx, int status, object payload)
    {
        EnviarJsonRaw(ctx, status, JsonSerializer.Serialize(payload));
    }

    private static string VersionarRespuestaContratoEntrenamiento(string jsonRaw)
    {
        using var documento = JsonDocument.Parse(jsonRaw);
        if (documento.RootElement.ValueKind != JsonValueKind.Object)
            throw new InvalidOperationException("Tal devolvió una respuesta de entrenamiento que no es un objeto JSON.");

        using var salida = new MemoryStream();
        using (var escritor = new Utf8JsonWriter(salida))
        {
            escritor.WriteStartObject();
            foreach (var propiedad in documento.RootElement.EnumerateObject())
            {
                if (!propiedad.NameEquals("version_contrato"))
                    propiedad.WriteTo(escritor);
            }
            escritor.WriteNumber("version_contrato", VersionContratoEntrenamiento);
            escritor.WriteEndObject();
        }
        return Encoding.UTF8.GetString(salida.ToArray());
    }

    private static void EnviarJsonRaw(HttpListenerContext ctx, int status, string jsonRaw)
    {
        byte[] raw = Encoding.UTF8.GetBytes(jsonRaw);
        ctx.Response.StatusCode = status;
        ctx.Response.ContentType = "application/json; charset=utf-8";
        ctx.Response.ContentLength64 = raw.Length;
        ctx.Response.OutputStream.Write(raw, 0, raw.Length);
        ctx.Response.Close();
    }

    public void Dispose()
    {
        try { _cts?.Cancel(); } catch { }
        try { _listener.Stop(); _listener.Close(); } catch { }
        try { _loop?.Wait(400); } catch { }
    }
}
