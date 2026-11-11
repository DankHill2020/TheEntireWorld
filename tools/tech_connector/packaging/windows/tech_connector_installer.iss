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
#if PackageTier == "combined"
Name: "mergeproject"; Description: "Merge Tech Connector and Official Tools into an existing project/tools folder"; GroupDescription: "Project setup:"; Flags: unchecked
#endif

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
#if PackageTier == "combined"
var
  ProjectPage: TInputDirWizardPage;

procedure InitializeWizard;
begin
  ProjectPage := CreateInputDirPage(
    wpSelectTasks,
    'Merge into an existing project/tools folder',
    'Choose where the curated Tech Connector product folders should be copied.',
    'The installer copies only packaged product files and refuses to overwrite different existing files. Development caches, tests, build output, and private files are not included.',
    False,
    ''
  );
  ProjectPage.Add('Existing project folder:');
  ProjectPage.Values[0] := ExpandConstant('{param:PROJECTDIR|}');
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = ProjectPage.ID) and (not WizardIsTaskSelected('mergeproject'));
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
#endif

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  Parameters: String;
begin
  if (CurStep = ssPostInstall) then
  begin
    Parameters := '--register-bundled-tools "' + ExpandConstant('{app}\tools') + '"';
    if (not Exec(ExpandConstant('{app}\{#ExeName}'), Parameters, '', SW_HIDE,
      ewWaitUntilTerminated, ResultCode)) or (ResultCode <> 0) then
    begin
      MsgBox(
        'Tech Connector was installed, but its bundled tools could not be registered. You can add the installation tools folder from inside the application.',
        mbError,
        MB_OK
      );
    end;
    if WizardIsTaskSelected('mergeproject') then
    begin
      Parameters := '--merge-project-tools "' + ProjectPage.Values[0] + '" "' + ExpandConstant('{app}\tools') + '"';
      if (not Exec(ExpandConstant('{app}\{#ExeName}'), Parameters, '', SW_HIDE,
        ewWaitUntilTerminated, ResultCode)) or (ResultCode <> 0) then
      begin
        MsgBox(
          'Tech Connector was installed, but the curated product folders could not be merged. No different existing files were overwritten. Choose another folder or merge from inside Tech Connector.',
          mbError,
          MB_OK
        );
      end;
    end;
  end;
end;
