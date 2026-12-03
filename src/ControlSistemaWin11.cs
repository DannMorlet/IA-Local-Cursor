using System.Diagnostics;
using System.Runtime;
using System.Runtime.InteropServices;

namespace MatickApp;

/// <summary>
/// Orquestación nativa Win32 para Windows 11 26H2 (Build 26300):
/// - Proceso principal único (Mutex + EventWaitHandle + Job Object KILL_ON_JOB_CLOSE)
/// - EcoQoS oficial (ProcessPowerThrottling) para Modo Rendimiento / Eficiencia / Pausado
/// - Uso de los 10 núcleos lógicos, recorte de Working Set en DRAM y lectura de RAM física
/// </summary>
internal sealed class ControlSistemaWin11 : IDisposable
{
    private const int ProcessPowerThrottling = 4;
    private const uint PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1;
    private const uint PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1;
    private const int JobObjectExtendedLimitInformation = 9;
    private const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000;

    [StructLayout(LayoutKind.Sequential)]
    private struct PROCESS_POWER_THROTTLING_STATE
    {
        public uint Version;
        public uint ControlMask;
        public uint StateMask;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Auto)]
    private struct MEMORYSTATUSEX
    {
        public uint dwLength;
        public uint dwMemoryLoad;
        public ulong ullTotalPhys;
        public ulong ullAvailPhys;
        public ulong ullTotalPageFile;
        public ulong ullAvailPageFile;
        public ulong ullTotalVirtual;
        public ulong ullAvailVirtual;
        public ulong ullAvailExtendedVirtual;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct JOBOBJECT_BASIC_LIMIT_INFORMATION
    {
        public long PerProcessUserTimeLimit;
        public long PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize;
        public UIntPtr MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass;
        public uint SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct IO_COUNTERS
    {
        public ulong ReadOperationCount;
        public ulong WriteOperationCount;
        public ulong OtherOperationCount;
        public ulong ReadTransferCount;
        public ulong WriteTransferCount;
        public ulong OtherTransferCount;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    {
        public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
        public IO_COUNTERS IoInfo;
        public UIntPtr ProcessMemoryLimit;
        public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed;
        public UIntPtr PeakJobMemoryUsed;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetProcessInformation(
        IntPtr hProcess,
        int processInformationClass,
        ref PROCESS_POWER_THROTTLING_STATE processInformation,
        int processInformationSize);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetProcessWorkingSetSizeEx(
        IntPtr hProcess,
        IntPtr dwMinimumWorkingSetSize,
        IntPtr dwMaximumWorkingSetSize,
        uint flags);

    [DllImport("kernel32.dll", CharSet = CharSet.Auto, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GlobalMemoryStatusEx(ref MEMORYSTATUSEX lpBuffer);

    [DllImport("shell32.dll", SetLastError = true)]
    private static extern int SetCurrentProcessExplicitAppUserModelID([MarshalAs(UnmanagedType.LPWStr)] string appId);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateJobObject(IntPtr lpJobAttributes, string? lpName);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetInformationJobObject(
        IntPtr hJob,
        int infoType,
        ref JOBOBJECT_EXTENDED_LIMIT_INFORMATION lpJobObjectInfo,
        uint cbJobObjectInfoLength);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CloseHandle(IntPtr hObject);

    [DllImport("user32.dll")]
    private static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    private IntPtr _jobHandle = IntPtr.Zero;
    private readonly object _sync = new();

    public string ModoActual { get; private set; } = "rendimiento";
    public bool EcoQoSActivo { get; private set; }
    public bool AutoEficienciaAlMinimizar { get; set; } = true;
    public bool WebViewSuspendido { get; set; }
    public bool UltimoCambioOk { get; private set; } = true;
    public int NucleosLogicos => Environment.ProcessorCount;
    public int Pid => Environment.ProcessId;

    public void InicializarProcesoPrincipal()
    {
        try { SetCurrentProcessExplicitAppUserModelID("Morlet.Matick.Desktop.1"); } catch { }

        // Preparar ThreadPool usando todos los núcleos físicos/lógicos del Core Ultra 5 225F
        int hilos = Math.Max(4, Environment.ProcessorCount * 2);
        ThreadPool.SetMinThreads(hilos, hilos);

        // Job Object para agrupar a Matick.exe y subprocesos futuros bajo su ciclo de vida
        try
        {
            _jobHandle = CreateJobObject(IntPtr.Zero, null);
            if (_jobHandle != IntPtr.Zero)
            {
                var info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION
                {
                    BasicLimitInformation = new JOBOBJECT_BASIC_LIMIT_INFORMATION
                    {
                        LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                    }
                };
                SetInformationJobObject(_jobHandle, JobObjectExtendedLimitInformation, ref info,
                    (uint)Marshal.SizeOf<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>());
                AssignProcessToJobObject(_jobHandle, Process.GetCurrentProcess().Handle);
            }
        }
        catch { }

        AplicarModo("rendimiento");
    }

    public bool AsignarSubprocesoAlGrupo(int childPid)
    {
        if (_jobHandle == IntPtr.Zero || childPid <= 0) return false;
        try
        {
            using var p = Process.GetProcessById(childPid);
            return AssignProcessToJobObject(_jobHandle, p.Handle);
        }
        catch
        {
            return false;
        }
    }

    public bool AplicarModo(string modo)
    {
        lock (_sync)
        {
            string m = (modo ?? "rendimiento").Trim().ToLowerInvariant();
            if (m != "rendimiento" && m != "eficiencia" && m != "pausado")
            {
                m = "rendimiento";
            }

            var proc = Process.GetCurrentProcess();
            IntPtr hProc = proc.Handle;

            // Usar todos los núcleos lógicos disponibles
            try
            {
                long maskAll = NucleosLogicos >= 64 ? -1L : ((1L << NucleosLogicos) - 1L);
                proc.ProcessorAffinity = (IntPtr)maskAll;
            }
            catch { }

            bool activarEco = m is "eficiencia" or "pausado";
            var state = new PROCESS_POWER_THROTTLING_STATE
            {
                Version = PROCESS_POWER_THROTTLING_CURRENT_VERSION,
                ControlMask = PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
                StateMask = activarEco ? PROCESS_POWER_THROTTLING_EXECUTION_SPEED : 0u
            };
            bool ecoOk = SetProcessInformation(
                hProc,
                ProcessPowerThrottling,
                ref state,
                Marshal.SizeOf<PROCESS_POWER_THROTTLING_STATE>()
            );

            try
            {
                proc.PriorityClass = m switch
                {
                    "rendimiento" => ProcessPriorityClass.AboveNormal,
                    "eficiencia" => ProcessPriorityClass.BelowNormal,
                    _ => ProcessPriorityClass.Idle
                };
            }
            catch { }

            try
            {
                GCSettings.LatencyMode = m == "rendimiento"
                    ? GCLatencyMode.SustainedLowLatency
                    : GCLatencyMode.Interactive;
            }
            catch { }

            if (activarEco)
            {
                try
                {
                    GCSettings.LargeObjectHeapCompactionMode = GCLargeObjectHeapCompactionMode.CompactOnce;
                    GC.Collect(2, GCCollectionMode.Optimized, blocking: false);
                    SetProcessWorkingSetSizeEx(hProc, (IntPtr)(-1), (IntPtr)(-1), 0);
                }
                catch { }
            }

            ModoActual = m;
            EcoQoSActivo = activarEco;
            UltimoCambioOk = ecoOk;
            return ecoOk;
        }
    }

    public static void TraerVentanaAlFrente(IntPtr hwnd)
    {
        if (hwnd == IntPtr.Zero) return;
        ShowWindow(hwnd, 9); // SW_RESTORE
        SetForegroundWindow(hwnd);
    }

    public object ObtenerTelemetria(
        CacheDramNvme cache,
        string modelDir,
        double arranqueMs,
        bool motorConectado = false,
        object? motorActivo = null)
    {
        var proc = Process.GetCurrentProcess();
        proc.Refresh();

        var mem = new MEMORYSTATUSEX { dwLength = (uint)Marshal.SizeOf<MEMORYSTATUSEX>() };
        bool okMem = GlobalMemoryStatusEx(ref mem);

        double ramTotalGb = okMem ? Math.Round(mem.ullTotalPhys / 1073741824.0, 2) : 0;
        double ramDispGb = okMem ? Math.Round(mem.ullAvailPhys / 1073741824.0, 2) : 0;
        double procDramMb = Math.Round(proc.WorkingSet64 / 1048576.0, 1);
        var invModelo = CacheDramNvme.InspeccionarCarpetaModeloIA(modelDir);

        return new
        {
            programa = "Matick",
            version_windows = Environment.OSVersion.VersionString,
            pid = Pid,
            proceso_principal = true,
            motor_conectado = motorConectado,
            motor_activo = motorActivo,
            modo_ia = motorConectado ? "tal_activo" : "esperando_acelerador",
            modelo_asignado = "Tal",
            modelo_ia = invModelo,
            nucleos_logicos = NucleosLogicos,
            modo_energia_win11 = ModoActual,
            eco_qos_activo = EcoQoSActivo,
            ultimo_cambio_win32_ok = UltimoCambioOk,
            prioridad = proc.PriorityClass.ToString(),
            webview_suspendido = WebViewSuspendido,
            auto_eficiencia_minimizar = AutoEficienciaAlMinimizar,
            dram_proceso_mb = procDramMb,
            dram_total_gb = ramTotalGb,
            dram_disponible_gb = ramDispGb,
            dram_cache_recursos = cache.CantidadRecursos,
            dram_cache_kb = Math.Round(cache.BytesEnDram / 1024.0, 1),
            precarga_nvme_ms = Math.Round(cache.TiempoPrecargaMs, 2),
            arranque_ms = Math.Round(arranqueMs, 1)
        };
    }

    public void Dispose()
    {
        if (_jobHandle != IntPtr.Zero)
        {
            CloseHandle(_jobHandle);
            _jobHandle = IntPtr.Zero;
        }
    }
}
