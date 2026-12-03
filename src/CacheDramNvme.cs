using System.Collections.Concurrent;
using System.Diagnostics;
using System.IO.MemoryMappedFiles;
using System.Security.Cryptography;
using System.Text;

namespace MatickApp;

/// <summary>
/// Caché residente en DRAM alimentada con lectura paralela multi-núcleo desde el NVMe (BIWIN X570H PRO).
/// Sirve archivos web en microsegundos directo de RAM, inspecciona encabezados GGUF v3 en modelo IA
/// y permite medición real opcional de lectura NVMe->DRAM.
/// </summary>
internal sealed class CacheDramNvme : IDisposable
{
    internal sealed record RecursoEnDram(byte[] Bytes, string ContentType, string ETag);
    internal sealed record InfoGgufLigera(bool existe, string nombre, string ruta, double mb, bool gguf_valido, uint version, ulong tensores);
    internal sealed record InventarioModeloIA(
        string carpeta,
        bool completo,
        double total_mb,
        InfoGgufLigera texto,
        InfoGgufLigera vision,
        InfoGgufLigera audio,
        bool motor_inferencia_conectado);

    private static readonly Dictionary<string, string> TiposMime = new(StringComparer.OrdinalIgnoreCase)
    {
        [".html"] = "text/html; charset=utf-8",
        [".css"] = "text/css; charset=utf-8",
        [".js"] = "application/javascript; charset=utf-8",
        [".mjs"] = "application/javascript; charset=utf-8",
        [".png"] = "image/png",
        [".ico"] = "image/x-icon",
        [".json"] = "application/json; charset=utf-8",
        [".svg"] = "image/svg+xml",
    };

    private readonly string _webDir;
    private readonly ConcurrentDictionary<string, RecursoEnDram> _cache = new(StringComparer.OrdinalIgnoreCase);
    private FileSystemWatcher? _watcher;

    public double TiempoPrecargaMs { get; private set; }
    public int CantidadRecursos => _cache.Count;
    public long BytesEnDram => _cache.Values.Sum(r => (long)r.Bytes.Length);

    public CacheDramNvme(string webDir)
    {
        _webDir = Path.GetFullPath(webDir);
    }

    public void PrecargarEnParalelo()
    {
        var sw = Stopwatch.StartNew();
        if (!Directory.Exists(_webDir)) return;

        string[] archivos = Directory.GetFiles(_webDir, "*", SearchOption.AllDirectories);
        Parallel.ForEach(
            archivos,
            new ParallelOptions { MaxDegreeOfParallelism = Environment.ProcessorCount },
            CargarArchivoIndividual
        );
        sw.Stop();
        TiempoPrecargaMs = sw.Elapsed.TotalMilliseconds;

        IniciarWatcher();
    }

    private void CargarArchivoIndividual(string ruta)
    {
        try
        {
            if (!File.Exists(ruta)) return;
            var fi = new FileInfo(ruta);
            byte[] data;
            if (fi.Length >= 65536)
            {
                // Mapeo directo de archivo NVMe a memoria virtual / DRAM con lectura secuencial
                using var fs = new FileStream(ruta, FileMode.Open, FileAccess.Read, FileShare.ReadWrite, 65536, FileOptions.SequentialScan);
                data = new byte[fi.Length];
                fs.ReadExactly(data);
            }
            else
            {
                using var fs = new FileStream(ruta, FileMode.Open, FileAccess.Read, FileShare.ReadWrite, 16384, FileOptions.SequentialScan);
                data = new byte[fi.Length];
                fs.ReadExactly(data);
            }

            string rel = "/" + Path.GetRelativePath(_webDir, ruta).Replace('\\', '/');
            string ext = Path.GetExtension(ruta);
            string mime = TiposMime.TryGetValue(ext, out string? t) ? t : "application/octet-stream";
            string etag = "\"" + Convert.ToHexString(SHA256.HashData(data))[..16] + "\"";

            _cache[rel] = new RecursoEnDram(data, mime, etag);
        }
        catch { }
    }

    private void IniciarWatcher()
    {
        if (_watcher != null || !Directory.Exists(_webDir)) return;
        _watcher = new FileSystemWatcher(_webDir)
        {
            IncludeSubdirectories = true,
            NotifyFilter = NotifyFilters.LastWrite | NotifyFilters.FileName | NotifyFilters.Size
        };
        _watcher.Changed += (_, e) => CargarArchivoIndividual(e.FullPath);
        _watcher.Created += (_, e) => CargarArchivoIndividual(e.FullPath);
        _watcher.Renamed += (_, e) => CargarArchivoIndividual(e.FullPath);
        _watcher.EnableRaisingEvents = true;
    }

    public bool TryObtener(string rutaHttp, out RecursoEnDram? recurso)
    {
        string clave = rutaHttp == "/" ? "/index.html" : rutaHttp;
        return _cache.TryGetValue(clave, out recurso);
    }

    /// <summary>Prueba controlada bajo demanda (solo si el usuario la pide) para medir rendimiento NVMe -> DRAM en todos los núcleos.</summary>
    public object MedirLecturaParalelaDram(string dataDir, int megabytes = 128)
    {
        Directory.CreateDirectory(dataDir);
        string probe = Path.Combine(dataDir, "nvme_dram_probe.tmp");
        long totalBytes = (long)megabytes * 1024L * 1024L;
        int chunk = 4 * 1024 * 1024;
        int bloques = (int)(totalBytes / chunk);

        try
        {
            var bufEsc = new byte[chunk];
            Array.Fill(bufEsc, (byte)0x5A);
            var swEsc = Stopwatch.StartNew();
            using (var fs = new FileStream(probe, FileMode.Create, FileAccess.Write, FileShare.None, chunk, FileOptions.WriteThrough))
            {
                for (int i = 0; i < bloques; i++)
                {
                    fs.Write(bufEsc, 0, chunk);
                }
                fs.Flush(true);
            }
            swEsc.Stop();

            // Lectura paralela multi-núcleo hacia buffers en DRAM
            long bytesLeidos = 0;
            var swLec = Stopwatch.StartNew();
            Parallel.For(0, bloques, new ParallelOptions { MaxDegreeOfParallelism = Environment.ProcessorCount }, i =>
            {
                using var mmf = MemoryMappedFile.CreateFromFile(probe, FileMode.Open, null, 0, MemoryMappedFileAccess.Read);
                using var acc = mmf.CreateViewAccessor((long)i * chunk, chunk, MemoryMappedFileAccess.Read);
                byte[] local = new byte[chunk];
                acc.ReadArray(0, local, 0, chunk);
                Interlocked.Add(ref bytesLeidos, local.Length);
            });
            swLec.Stop();

            double writeMbS = Math.Round(megabytes / Math.Max(0.0001, swEsc.Elapsed.TotalSeconds), 1);
            double readMbS = Math.Round((bytesLeidos / 1048576.0) / Math.Max(0.0001, swLec.Elapsed.TotalSeconds), 1);
            return new
            {
                ok = true,
                megabytes,
                nucleos = Environment.ProcessorCount,
                escritura_mbs = writeMbS,
                lectura_nvme_dram_mbs = readMbS,
                tiempo_lectura_ms = Math.Round(swLec.Elapsed.TotalMilliseconds, 2)
            };
        }
        finally
        {
            try { if (File.Exists(probe)) File.Delete(probe); } catch { }
        }
    }

    public static InventarioModeloIA InspeccionarCarpetaModeloIA(string modelDir)
    {
        string dir = Path.GetFullPath(modelDir);
        static InfoGgufLigera LeerUno(string carpetaModelo, string archivo)
        {
            string full = Path.Combine(carpetaModelo, archivo);
            if (!File.Exists(full))
            {
                return new InfoGgufLigera(false, archivo, full, 0.0, false, 0, 0);
            }
            var fi = new FileInfo(full);
            double mb = Math.Round(fi.Length / 1048576.0, 2);
            bool valido = false;
            uint ver = 0;
            ulong tensores = 0;
            try
            {
                Span<byte> hdr = stackalloc byte[24];
                using var fs = new FileStream(full, FileMode.Open, FileAccess.Read, FileShare.ReadWrite, 4096);
                if (fs.Read(hdr) == 24 && Encoding.ASCII.GetString(hdr[..4]) == "GGUF")
                {
                    ver = BitConverter.ToUInt32(hdr.Slice(4, 4));
                    tensores = BitConverter.ToUInt64(hdr.Slice(8, 8));
                    valido = ver == 3;
                }
            }
            catch { }
            return new InfoGgufLigera(true, archivo, full, mb, valido, ver, tensores);
        }

        var t = LeerUno(dir, "Tal.gguf");
        var v = LeerUno(dir, "mmproj-Tal-Vision.gguf");
        var a = LeerUno(dir, "mmproj-Tal-Audio.gguf");
        bool completo = t.gguf_valido && v.gguf_valido && a.gguf_valido;
        double totalMb = Math.Round(t.mb + v.mb + a.mb, 2);
        return new InventarioModeloIA(dir, completo, totalMb, t, v, a, false);
    }

    public void Dispose()
    {
        _watcher?.Dispose();
        _cache.Clear();
    }
}
