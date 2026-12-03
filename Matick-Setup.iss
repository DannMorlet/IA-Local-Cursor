#ifndef AppVersion
  #define AppVersion "0.2.9"
#endif
#ifndef PayloadDir
  #error Define PayloadDir with the staged Matick application files.
#endif
#ifndef OutputDir
  #define OutputDir "release"
#endif

[Setup]
AppId={{29AA9DC4-EC94-4E3D-9A27-174B4F70E705}
AppName=Matick
AppVersion={#AppVersion}
AppPublisher=Matick
DefaultDirName=C:\IA\Matick
DefaultGroupName=Matick
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=Matick-Setup-{#AppVersion}
SetupIconFile={#PayloadDir}\assets\matick.ico
UninstallDisplayIcon={app}\Matick.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
Uninstallable=yes
ChangesEnvironment=no

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el escritorio"; GroupDescription: "Accesos directos:"; Flags: unchecked

[Dirs]
Name: "{app}\..\Matick-Local"; Permissions: users-modify
Name: "{app}\..\Matick-Local\data"; Permissions: users-modify
Name: "{app}\..\Matick-Local\models"; Permissions: users-modify
Name: "{app}\..\Matick-Local\runtime"; Permissions: users-modify

[Files]
Source: "{#PayloadDir}\*"; Excludes: "AGENTS.md,BITACORA.md,CLAUDE.md,docs\COMPATIBILIDAD-PC-MORLET.md,docs\ESTIMACION-ENTRENAMIENTO-24H.md,docs\MATRIZ-ACEPTACION-PLAN-100.md,docs\PLAN-100-TAL.md,docs\PLAN-1001-TAL.md,docs\UMBRAL-CANDIDATO-TAL.json,docs\revision-claude-sobre-auditoria-codex-2026-11-29.md"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#PayloadDir}\matick.local.example.json"; DestDir: "{app}"; DestName: "matick.local.json"; Flags: onlyifdoesntexist

[Icons]
Name: "{autoprograms}\Matick"; Filename: "{app}\Matick.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\Matick"; Filename: "{app}\Matick.exe"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{autoprograms}\Preparar Matick (Retrocompatibilidad)"; Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\Instalar-Dependencias.ps1"" -Perfil retro"; WorkingDir: "{app}"
Name: "{autoprograms}\Preparar Matick (PC de Morlet)"; Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\Instalar-Dependencias.ps1"" -Perfil morlet"; WorkingDir: "{app}"

[Run]
Filename: "{app}\Matick.exe"; Description: "Abrir Matick"; Flags: postinstall nowait skipifsilent unchecked
