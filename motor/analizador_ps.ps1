# Analizador de seguridad de comandos para Tal (persistente).
# Lee una línea por comando, codificada en Base64 UTF-8, y responde una línea JSON:
#   {"parse":bool, "seguro":bool, "motivo":str, "canon":str}
# "seguro" exige que TODO el árbol sintáctico use solo cmdlets de solo lectura de la lista blanca
# que envía Python en la primera línea (JSON con la lista), sin llamadas a métodos .NET,
# asignaciones, redirecciones, operadores & o . ni bloques que invoquen otros comandos.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$lista = (ConvertFrom-Json ([Console]::In.ReadLine()))
$permitidos = @{}
foreach ($c in $lista) { $permitidos[$c.ToLowerInvariant()] = $true }
$alias = @{}
foreach ($a in Get-Alias) { $alias[$a.Name.ToLowerInvariant()] = $a.Definition.ToLowerInvariant() }

function Resolver([string]$n) {
    $k = $n.ToLowerInvariant()
    if ($alias.ContainsKey($k)) { return $alias[$k] }
    return $k
}

while ($true) {
    $linea = [Console]::In.ReadLine()
    if ($null -eq $linea) { break }
    $r = @{ parse = $false; seguro = $false; motivo = ''; canon = '' }
    try {
        $cmd = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($linea))
        $tokens = $null; $errores = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseInput($cmd, [ref]$tokens, [ref]$errores)
        if ($errores.Count -gt 0) { $r.motivo = 'sintaxis: ' + $errores[0].Message }
        else {
            $r.parse = $true
            $buscar = { param($t) $true }
            $todos = $ast.FindAll($buscar, $true)
            $motivo = ''
            foreach ($n in $todos) {
                $tipo = $n.GetType().Name
                if ($tipo -in @('InvokeMemberExpressionAst', 'AssignmentStatementAst', 'FileRedirectionAst',
                                'MergingRedirectionAst', 'FunctionDefinitionAst', 'UsingStatementAst')) {
                    $motivo = "no permitido: $tipo"; break
                }
                if ($tipo -eq 'CommandAst') {
                    if ($n.InvocationOperator -ne 'Unknown') { $motivo = 'no permitido: operador & o .'; break }
                    $nombre = $n.GetCommandName()
                    if (-not $nombre) { $motivo = 'comando sin nombre literal'; break }
                    if (-not $permitidos.ContainsKey((Resolver $nombre))) { $motivo = "cmdlet fuera de la lista: $nombre"; break }
                }
            }
            $sentencias = $ast.EndBlock.Statements
            if (-not $motivo -and $sentencias.Count -ne 1) { $motivo = 'debe ser una sola instrucción' }
            if (-not $motivo -and $sentencias[0].GetType().Name -ne 'PipelineAst') { $motivo = 'debe ser una tubería de comandos' }
            if (-not $motivo) {
                $partes = foreach ($el in $sentencias[0].PipelineElements) {
                    if ($el.GetType().Name -ne 'CommandAst') { $motivo = 'elemento que no es comando'; break }
                    $nom = Resolver $el.GetCommandName()
                    # El enlazador de PowerShell resuelve abreviaturas (-desc), alias de parámetros y posición.
                    $enlace = [System.Management.Automation.Language.StaticParameterBinder]::BindCommand($el, $true)
                    $params = foreach ($k in $enlace.BoundParameters.Keys) {
                        $v = $enlace.BoundParameters[$k]
                        $txt = if ($v.ConstantValue -is [bool] -or $null -eq $v.Value) { 'true' } else { $v.Value.Extent.Text }
                        '-' + $k.ToLowerInvariant() + '=' + ($txt -replace '\s+', ' ').Trim('"', "'").ToLowerInvariant()
                    }
                    if ($enlace.BindingExceptions.Count -gt 0) { $params += '!sin-enlazar' }
                    (@($nom) + @($params | Sort-Object)) -join ' '
                }
                if (-not $motivo) { $r.seguro = $true; $r.canon = ($partes -join ' | ') }
            }
            $r.motivo = $motivo
        }
    } catch { $r.motivo = 'error: ' + $_.Exception.Message }
    [Console]::Out.WriteLine(($r | ConvertTo-Json -Compress))
    [Console]::Out.Flush()
}
