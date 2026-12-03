using System.Text.Json;

namespace MatickApp;

/// <summary>Ubicaciones locales configurables para que los modelos y entornos no vivan en el proyecto compartible.</summary>
internal static class RutasMatick
{
    private static string? LeerConfiguracion(string rootDir, string clave)
    {
        string archivo = Path.Combine(Path.GetFullPath(rootDir), "matick.local.json");
        try
        {
            if (!File.Exists(archivo)) return null;
            using var doc = JsonDocument.Parse(File.ReadAllText(archivo));
            return doc.RootElement.TryGetProperty(clave, out var valor) && valor.ValueKind == JsonValueKind.String
                ? valor.GetString()
                : null;
        }
        catch
        {
            return null;
        }
    }

    private static string Resolver(string rootDir, string variable, string clave, string predeterminado)
    {
        string? ruta = Environment.GetEnvironmentVariable(variable);
        if (string.IsNullOrWhiteSpace(ruta)) ruta = LeerConfiguracion(rootDir, clave);
        ruta = string.IsNullOrWhiteSpace(ruta) ? predeterminado : ruta.Trim();
        return Path.GetFullPath(Path.IsPathRooted(ruta) ? ruta : Path.Combine(rootDir, ruta));
    }

    public static string Python(string rootDir) =>
        Resolver(rootDir, "MATICK_PYTHON", "python", Path.Combine(rootDir, "runtime", "python.exe"));

    public static string PaquetesPython(string rootDir) =>
        Resolver(rootDir, "MATICK_PYTHON_SITE_PACKAGES", "pythonSitePackages",
            Path.Combine(Path.GetDirectoryName(Python(rootDir)) ?? rootDir, "Lib", "site-packages"));

    public static string PaquetesDirectML(string rootDir) =>
        Resolver(rootDir, "MATICK_DIRECTML_SITE_PACKAGES", "directMLSitePackages",
            Path.Combine(rootDir, "directml", "Lib", "site-packages"));

    public static string Modelos(string rootDir) =>
        Resolver(rootDir, "MATICK_MODEL_DIR", "modelDir", Path.Combine(rootDir, "modelo IA"));

    public static string Datos(string rootDir) =>
        Resolver(rootDir, "MATICK_DATA_DIR", "dataDir", Path.Combine(rootDir, "datos"));

    public static string Embeddings(string rootDir) =>
        Resolver(rootDir, "MATICK_EMBEDDING_DIR", "embeddingDir", Path.Combine(rootDir, "Embedding Gemma 2"));
}
