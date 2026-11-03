#define AppId "{{2A5F5744-164F-48D7-A73E-6C4BEA3D27E1}"

[Setup]
AppId={#AppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\The Entire World\{#AppName}
DisableDirPage=no
UsePreviousAppDir=yes
DefaultGroupName=The Entire World\{#AppName}
DisableProgramGroupPage=yes
OutputDir={#OutputDir}
OutputBaseFilename={#OutputBaseFilename}
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
WizardStyle=modern
UninstallDisplayIcon={app}\{#ExeName}
LicenseFile={#LicenseFile}
InfoBeforeFile={#InfoBeforeFile}
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked
Name: "connectproject"; Description: "Connect an existing project after installation"; GroupDescription: "Project setup:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#ExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#ExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#ExeName}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\TheEntireWorld\TechConnector\Temp"

[Code]
var
  ProjectPage: TInputDirWizardPage;

procedure InitializeWizard;
begin
  ProjectPage := CreateInputDirPage(
    wpSelectTasks,
    'Connect an existing project',
    'Choose a project Tech Connector should open first.',
    'This records the folder in your local Tech Connector settings. The installer will not copy files into or modify the project.',
    False,
    ''
  );
  ProjectPage.Add('Existing project folder:');
  ProjectPage.Values[0] := ExpandConstant('{param:PROJECTDIR|}');
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = ProjectPage.ID) and (not WizardIsTaskSelected('connectproject'));
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = ProjectPage.ID) and
     (not DirExists(ProjectPage.Values[0])) then
  begin
    MsgBox('Choose an existing project folder, or go back and clear the project connection option.', mbError, MB_OK);
    Result := False;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  Parameters: String;
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('connectproject') then
  begin
    Parameters := '--register-project "' + ProjectPage.Values[0] + '"';
    if (not Exec(ExpandConstant('{app}\{#ExeName}'), Parameters, '', SW_HIDE,
      ewWaitUntilTerminated, ResultCode)) or (ResultCode <> 0) then
    begin
      MsgBox(
        'Tech Connector was installed, but the selected project could not be connected. You can select it from inside the application.',
        mbError,
        MB_OK
      );
    end;
  end;
end;
