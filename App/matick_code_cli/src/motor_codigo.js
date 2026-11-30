"use strict";

const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const { COMANDOS_PROHIBIDOS, existeArchivo } = require("./constantes");

const LENGUAJES = ["powershell", "cmd", "python", "javascript", "typescript", "sql", "csharp", "java"];

const ALIAS_LENGUAJE = {
  ps: "powershell", pwsh: "powershell", shell: "powershell", consola: "powershell",
  bat: "cmd", batch: "cmd",
  py: "python", python3: "python",
  js: "javascript", node: "javascript",
  ts: "typescript", tsx: "typescript",
  sqlite: "sql",
  "c#": "csharp", cs: "csharp", dotnet: "csharp", ".net": "csharp",
};

const EXT_LENGUAJE = {
  ".ps1": "powershell", ".psm1": "powershell",
  ".bat": "cmd", ".cmd": "cmd",
  ".py": "python", ".pyw": "python",
  ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
  ".ts": "typescript", ".mts": "typescript", ".cts": "typescript",
  ".sql": "sql",
  ".cs": "csharp", ".csproj": "csharp", ".sln": "csharp",
  ".java": "java",
};

const CSPROJ_BASE = `<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net8.0</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>disable</Nullable>
    <AllowUnsafeBlocks>true</AllowUnsafeBlocks>
    <AssemblyName>MatickCodeRun</AssemblyName>
    <EnableDefaultCompileItems>false</EnableDefaultCompileItems>
    <NuGetAudit>false</NuGetAudit>
  </PropertyGroup>
  <ItemGroup>
    <Compile Include="Program.cs" />
  </ItemGroup>
</Project>
`;

function resolverLenguaje(pedido, rutaArchivo = "", codigo = "") {
  const norm = String(pedido || "").trim().toLowerCase();
  const mapped = ALIAS_LENGUAJE[norm] || norm;
  if (LENGUAJES.includes(mapped)) return mapped;
  if (rutaArchivo) {
    const ext = path.extname(rutaArchivo).toLowerCase();
    if (EXT_LENGUAJE[ext]) return EXT_LENGUAJE[ext];
  }
  const c = String(codigo || "");
  if (/\$(?:env:|PSVersionTable)|\b(?:Get|Set|Write|Select|New|Invoke)-[A-Za-z]+\b/.test(c)) return "powershell";
  if (/^\s*using\s+System\b|\bConsole\.Write/m.test(c)) return "csharp";
  if (/^\s*public\s+class\s+\w+|\bSystem\.out\.print/m.test(c)) return "java";
  if (/^\s*(?:interface|type)\s+\w+|:\s*(?:string|number|boolean)\b/m.test(c)) return "typescript";
  if (/^\s*(?:CREATE\s+TABLE|SELECT\b[\s\S]+\bFROM\b|INSERT\s+INTO)/im.test(c)) return "sql";
  if (/^\s*(?:import|from|def)\s+\w+|print\s*\(/m.test(c)) return "python";
  if (/\bconsole\.log\s*\(|^\s*(?:const|let|function)\s+\w+/m.test(c)) return "javascript";
  return "powershell";
}

function construirEntornoMotor(runtimes) {
  const env = {
    ...process.env,
    POWERSHELL_TELEMETRY_OPTOUT: "1",
    PYTHONUTF8: "1",
    PYTHONIOENCODING: "utf-8",
    DOTNET_ROOT: path.dirname(runtimes.dotnet),
    DOTNET_CLI_HOME: path.join(runtimes.raizMatick, "tools", "dotnet-home"),
    DOTNET_SKIP_FIRST_TIME_EXPERIENCE: "1",
    DOTNET_CLI_TELEMETRY_OPTOUT: "1",
    DOTNET_NOLOGO: "1",
    MSBUILDDISABLENODEREUSE: "1",
    MATICK_CODE_HOME: runtimes.raizMatick,
    MATICK_CODE_LIB: runtimes.bibliotecaPython,
  };
  if (existeArchivo(runtimes.java)) {
    env.JAVA_HOME = path.resolve(path.dirname(runtimes.java), "..");
  }
  const rutasExtra = [
    path.dirname(runtimes.pwsh),
    path.dirname(runtimes.python),
    path.dirname(runtimes.node),
    path.dirname(runtimes.dotnet),
    path.dirname(runtimes.java),
  ].filter((d) => d && d !== "." && fs.existsSync(d));
  env.PATH = [...rutasExtra, env.PATH || ""].join(path.delimiter);
  if (fs.existsSync(runtimes.bibliotecaPython)) {
    env.PYTHONPATH = [runtimes.bibliotecaPython, env.PYTHONPATH || ""].filter(Boolean).join(path.delimiter);
  }
  return env;
}

function ejecutarCodigoMatick({
  lenguaje = "",
  comando = "",
  archivo = "",
  accion = "ejecutar",
  carpeta = process.cwd(),
  segundos = 0,
  runtimes,
}) {
  const rutaAbs = archivo
    ? (path.isAbsolute(archivo) ? path.resolve(archivo) : path.resolve(carpeta, archivo))
    : "";
  const codigo = String(comando || "");
  if (!codigo.trim() && !rutaAbs) {
    return { ok: false, codigoSalida: 1, texto: "Falta el código en «comando» o la ruta en «archivo»." };
  }
  if (rutaAbs && !codigo.trim() && !fs.existsSync(rutaAbs)) {
    return { ok: false, codigoSalida: 1, texto: `El archivo no existe: ${rutaAbs}` };
  }

  const lang = resolverLenguaje(lenguaje, rutaAbs, codigo);
  const revisar = ["revisar", "compilar", "check"].includes(String(accion || "").toLowerCase());

  if ((lang === "powershell" || lang === "cmd") && COMANDOS_PROHIBIDOS.test(codigo)) {
    return { ok: false, codigoSalida: 1, texto: "Comando bloqueado por seguridad dura de Matick Code." };
  }

  const tempDir = runtimes.temporales || path.join(runtimes.raizMatick, "datos", "temporales", "matick-code");
  fs.mkdirSync(tempDir, { recursive: true });
  const marca = Date.now();
  const lento = lang === "csharp" || lang === "java";
  const timeoutMs = Math.max(5, Math.min(600, Number(segundos) || (lento ? 180 : 60))) * 1000;
  const cwdReal = carpeta && fs.existsSync(carpeta) ? carpeta : process.cwd();
  const env = construirEntornoMotor(runtimes);

  let ejecutable = "";
  let args = [];

  if (lang === "powershell") {
    ejecutable = runtimes.pwsh;
    let destino = rutaAbs;
    if (!destino && revisar) {
      destino = path.join(tempDir, `mc_${marca}.ps1`);
      fs.writeFileSync(destino, codigo, "utf8");
    }
    if (revisar) {
      const rutaEsc = destino.replace(/'/g, "''");
      args = [
        "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
        `$t=$null;$e=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('${rutaEsc}',[ref]$t,[ref]$e);` +
        "if($e){$e|ForEach-Object{'Línea '+$_.Extent.StartLineNumber+': '+$_.Message};exit 1}",
      ];
    } else if (destino) {
      args = ["-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", destino];
    } else {
      args = ["-NoLogo", "-NoProfile", "-NonInteractive", "-OutputFormat", "Text", "-Command",
        "$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; " + codigo];
    }
  } else if (lang === "cmd") {
    if (revisar) {
      return { ok: false, codigoSalida: 1, texto: "CMD no tiene modo «revisar»; ejecútalo o usa PowerShell." };
    }
    ejecutable = runtimes.cmd;
    if (rutaAbs) {
      args = ["/d", "/c", "call", rutaAbs];
    } else if (codigo.includes("\n")) {
      const bat = path.join(tempDir, `mc_${marca}.bat`);
      const cuerpo = `@echo off\r\nchcp 65001>nul\r\n${codigo.replace(/\r?\n/g, "\r\n")}\r\nexit /b %ERRORLEVEL%\r\n`;
      fs.writeFileSync(bat, cuerpo, "utf8");
      args = ["/d", "/c", bat];
    } else {
      args = ["/d", "/s", "/c", `chcp 65001>nul & ${codigo}`];
    }
  } else if (lang === "python") {
    ejecutable = runtimes.python;
    const script = rutaAbs || path.join(tempDir, `mc_${marca}.py`);
    if (!rutaAbs) fs.writeFileSync(script, codigo, "utf8");
    args = revisar
      ? ["-X", "utf8", "-m", "py_compile", script]
      : ["-X", "utf8", "-u", script];
  } else if (lang === "javascript") {
    ejecutable = runtimes.node;
    const script = rutaAbs || path.join(tempDir, `mc_${marca}.js`);
    if (!rutaAbs) fs.writeFileSync(script, codigo, "utf8");
    args = revisar ? ["--check", script] : [script];
  } else if (lang === "typescript") {
    ejecutable = runtimes.node;
    const script = rutaAbs || path.join(tempDir, `mc_${marca}.ts`);
    if (!rutaAbs) fs.writeFileSync(script, codigo, "utf8");
    args = revisar
      ? ["--no-warnings", "-e",
        "const m=require('node:module'),vm=require('node:vm'),f=require('node:fs');" +
        "try{const js=m.stripTypeScriptTypes(f.readFileSync(process.argv[1],'utf8'));" +
        "new vm.Script(js,{filename:process.argv[1]});console.log('Sintaxis TypeScript válida.');}" +
        "catch(e){console.error(e.message);process.exit(1)}", script]
      : ["--no-warnings", script];
  } else if (lang === "sql") {
    if (revisar) {
      return { ok: false, codigoSalida: 1, texto: "SQL corre directo en SQLite en memoria; usa accion=ejecutar." };
    }
    ejecutable = runtimes.node;
    const sqlPath = rutaAbs || path.join(tempDir, `mc_${marca}.sql`);
    if (!rutaAbs) fs.writeFileSync(sqlPath, codigo, "utf8");
    const runner = `
const fs=require('node:fs'),{DatabaseSync}=require('node:sqlite');
const db=new DatabaseSync(':memory:');
const sql=fs.readFileSync(process.argv[1],'utf8');
function partirSentencias(s){
  const out=[];let cur='',q=null;
  for(let i=0;i<s.length;i++){
    const c=s[i];
    if(q){cur+=c;if(c===q){if(s[i+1]===q){cur+=s[++i];}else q=null;}}
    else if(c==="'"||c==='"'){q=c;cur+=c;}
    else if(c==='-'&&s[i+1]==='-'){const j=s.indexOf('\\n',i);i=j<0?s.length:j;}
    else if(c===';'){if(cur.trim())out.push(cur.trim());cur='';}
    else{cur+=c;}
  }
  if(cur.trim())out.push(cur.trim());
  return out;
}
for(const p of partirSentencias(sql)){
  if(/^\\s*(select|pragma|with|explain)\\b/i.test(p)){
    const filas=db.prepare(p).all();
    if(!filas.length){console.log('(0 filas)');continue;}
    const cols=Object.keys(filas[0]);
    console.log(cols.join(' | '));
    console.log(cols.map(c=>'-'.repeat(Math.max(3,c.length))).join('-+-'));
    for(const f of filas.slice(0,200)) console.log(cols.map(c=>f[c]??'').join(' | '));
    console.log('('+filas.length+' filas)');
  }else{
    db.exec(p);
  }
}`;
    args = ["--no-warnings", "-e", runner, sqlPath];
  } else if (lang === "java") {
    const mPub = !rutaAbs ? codigo.match(/\bpublic\s+(?:class|interface|enum|record)\s+([A-Za-z_]\w*)/) : null;
    const jDir = path.join(tempDir, `java_${marca}`);
    const fuente = rutaAbs || path.join(jDir, `${mPub ? mPub[1] : "Main"}.java`);
    if (!rutaAbs) {
      fs.mkdirSync(jDir, { recursive: true });
      fs.writeFileSync(fuente, codigo, "utf8");
    }
    if (revisar) {
      ejecutable = runtimes.javac;
      args = ["-encoding", "UTF-8", "-Xlint:all", "-d", path.join(tempDir, `java_clases_${marca}`), fuente];
    } else {
      ejecutable = runtimes.java;
      args = ["-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-Dstderr.encoding=UTF-8", fuente];
    }
  } else if (lang === "csharp") {
    ejecutable = runtimes.dotnet;
    let proyecto = rutaAbs;
    if (!proyecto || ![".csproj", ".sln"].includes(path.extname(proyecto).toLowerCase())) {
      const csDir = path.join(tempDir, "csharp-cli");
      fs.mkdirSync(csDir, { recursive: true });
      proyecto = path.join(csDir, "MatickCodeRun.csproj");
      fs.writeFileSync(proyecto, CSPROJ_BASE, "utf8");
      const fuenteCs = rutaAbs ? fs.readFileSync(rutaAbs, "utf8") : codigo;
      fs.writeFileSync(path.join(csDir, "Program.cs"), fuenteCs, "utf8");
    }
    args = revisar || proyecto.toLowerCase().endsWith(".sln")
      ? ["build", proyecto, "-nologo", "-v", "q", "-clp:NoSummary", "--property:NuGetAudit=false"]
      : ["run", "--project", proyecto, "-v", "q", "--property:NuGetAudit=false"];
  }

  const inicio = Date.now();
  const res = spawnSync(ejecutable, args, {
    cwd: cwdReal,
    env,
    encoding: "utf8",
    timeout: timeoutMs,
    maxBuffer: 10 * 1024 * 1024,
    windowsHide: true,
  });
  const seg = ((Date.now() - inicio) / 1000).toFixed(2);
  const vencido = Boolean(res.error && res.error.code === "ETIMEDOUT");
  const codigoSalida = vencido ? -1 : (typeof res.status === "number" ? res.status : -1);
  const out = String(res.stdout || "").trim();
  const err = String(res.stderr || "").trim();

  let cuerpo = [out, err ? `STDERR:\n${err}` : ""].filter(Boolean).join("\n");
  if (revisar && codigoSalida === 0 && !vencido && !cuerpo) {
    cuerpo = `Sin errores: la sintaxis / compilación de ${lang} es correcta.`;
  }
  const pie = vencido
    ? `\n[detenido: se superó el límite de ${timeoutMs / 1000}s]`
    : `\n[${lang} · ${revisar ? "revisión" : "ejecución"} · código ${codigoSalida} · ${seg}s]`;

  return {
    ok: !vencido && codigoSalida === 0,
    lenguaje: lang,
    codigoSalida,
    vencido,
    segundos: Number(seg),
    texto: (cuerpo.slice(0, 14000) || "(sin salida)") + pie,
  };
}

module.exports = {
  LENGUAJES,
  resolverLenguaje,
  ejecutarCodigoMatick,
  construirEntornoMotor,
};
