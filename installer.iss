[Setup]
AppName=Cinematic Comic Studio V2
AppVersion=0.1
DefaultDirName={autopf}\CinematicComicStudioV2
OutputDir=output
OutputBaseFilename=CinematicComicStudioV2_Setup
ArchitecturesInstallIn64BitMode=x64
[Files]
Source: "dist\ComicStudio\*"; DestDir: "{app}"; Flags: recursesubdirs
[Icons]
Name: "{autoprograms}\Cinematic Comic Studio V2"; Filename: "{app}\ComicStudio.exe"
Name: "{autodesktop}\Cinematic Comic Studio V2"; Filename: "{app}\ComicStudio.exe"
