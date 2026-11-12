#define AppId "{{2A5F5744-164F-48D7-A73E-6C4BEA3D27E1}"

[Setup]
AppId={#AppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\The Entire World\Tech Connector
DisableDirPage=no
UsePreviousAppDir=no
DefaultGroupName=The Entire World\Tech Connector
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

[Messages]
SelectDirLabel3=Choose the application folder. TechConnector.exe, bin, and tools will be installed inside this folder.
SelectDirBrowseLabel=To install on your Desktop, choose the Desktop itself; Setup will create a Tech Connector folder there.

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked
#if PackageTier == "combined"
Name: "mergeproject"; Description: "Also copy editable tools into an existing project folder (optional; this does not move the application)"; GroupDescription: "Optional project tools copy:"; Flags: unchecked
#endif

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#ExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#ExeName}"; Tasks: desktopicon
#if PackageTier == "combined"
Name: "{code:GetProjectShortcutFolder}\Tech Connector"; Filename: "{app}\{#ExeName}"; WorkingDir: "{app}"; Tasks: mergeproject
#endif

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
    'Optional project tools copy - not the app install location',
    'Choose an existing project folder only if you want a second, editable copy of the tools there.',
    'The application itself is installed in the folder selected earlier. This optional step safely copies only packaged product files and refuses to overwrite different existing files.',
    False,
    ''
  );
  ProjectPage.Add('Existing project folder for the editable tools copy:');
  ProjectPage.Values[0] := ExpandConstant('{param:PROJECTDIR|}');
end;

function GetProjectShortcutFolder(Param: String): String;
begin
  Result := ProjectPage.Values[0];
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = ProjectPage.ID) and (not WizardIsTaskSelected('mergeproject'));
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = wpSelectDir then
  begin
    if CompareText(
      RemoveBackslashUnlessRoot(WizardDirValue),
      RemoveBackslashUnlessRoot(ExpandConstant('{userdesktop}'))
    ) = 0 then
    begin
      WizardForm.DirEdit.Text := AddBackslash(WizardDirValue) + 'Tech Connector';
    end;
  end;
  if (CurPageID = ProjectPage.ID) and
     (not DirExists(ProjectPage.Values[0])) then
  begin
    MsgBox('Choose an existing project folder for the optional tools copy, or go back and clear that option.', mbError, MB_OK);
    Result := False;
  end;
end;
#else
function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = wpSelectDir then
  begin
    if CompareText(
      RemoveBackslashUnlessRoot(WizardDirValue),
      RemoveBackslashUnlessRoot(ExpandConstant('{userdesktop}'))
    ) = 0 then
    begin
      WizardForm.DirEdit.Text := AddBackslash(WizardDirValue) + 'Tech Connector';
    end;
  end;
end;
#endif

procedure RemoveRecognizedLegacyCoreInstall;
var
  LegacyDir: String;
begin
  LegacyDir := ExpandConstant('{localappdata}\Programs\The Entire World\Tech Connector Core');
  if (CompareText(RemoveBackslashUnlessRoot(LegacyDir), RemoveBackslashUnlessRoot(ExpandConstant('{app}'))) <> 0) and
     FileExists(AddBackslash(LegacyDir) + '{#ExeName}') and
     DirExists(AddBackslash(LegacyDir) + '_internal\tech_connector') then
  begin
    DelTree(LegacyDir, True, True, True);
    DelTree(ExpandConstant('{userprograms}\The Entire World\Tech Connector Core'), True, True, True);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
#if PackageTier == "combined"
var
  ResultCode: Integer;
  Parameters: String;
#endif
begin
  if CurStep = ssPostInstall then
  begin
#if PackageTier == "combined"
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
          'Tech Connector was installed, but the curated product folders could not be copied into the project. No different existing files were overwritten. Choose another folder or copy from inside Tech Connector.',
          mbError,
          MB_OK
        );
      end;
    end;
#endif
    RemoveRecognizedLegacyCoreInstall;
  end;
end;
