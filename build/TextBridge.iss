; TextBridge installer for Inno Setup 6.
;
; Build with the verified payload from build.ps1:
;     ISCC.exe /DMyAppVersion=2.0.0 TextBridge.iss
;
; Express and Custom are the standard Inno Setup choices: Express installs every component,
; Custom lets the customer choose the Paddle OCR runtime, recognition models and ImageMagick.
; The wizard uses only standard Windows controls, so NVDA, JAWS and Narrator can read every page.
; No file associations, services, drivers or Windows restarts are used. User settings, recognized
; files and the saved license live in %APPDATA% and %LOCALAPPDATA% and are never removed here.

#ifndef MyAppVersion
  #define MyAppVersion "2.0.0"
#endif
#ifndef MyAppVersionNumeric
  #define MyAppVersionNumeric "2.0.0.0"
#endif
#ifndef ArabicMessagesFile
  #define ArabicMessagesFile ""
#endif

#define MyAppName "TextBridge"
#define MyAppPublisher "Iman Rammal"
#define MyAppExeName "TextBridge.exe"
#define MyAppId "{{B7E0C0D4-6F2B-4A51-9F3E-7D2F1A8C6E21}"
; TextBridge 1.1 (the C# edition) was installed for all users under this other AppId.
#define OldAppUninstallKey "Software\Microsoft\Windows\CurrentVersion\Uninstall\{9A9C570A-BA44-49B6-95E4-73B724DD0A60}_is1"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL=https://github.com/ihrammal/textbridge
AppSupportURL=https://github.com/ihrammal/textbridge
AppUpdatesURL=https://github.com/ihrammal/textbridge/releases
DefaultDirName={autopf}\TextBridge
DefaultGroupName=TextBridge
DisableProgramGroupPage=yes
UsePreviousAppDir=yes
UsePreviousTasks=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline
OutputDir=..\artifacts\build
OutputBaseFilename=TextBridge-Setup-{#MyAppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
CloseApplications=yes
RestartApplications=no
RestartIfNeededByRun=no
ChangesAssociations=no
AllowNoIcons=yes
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
VersionInfoVersion={#MyAppVersionNumeric}
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersionNumeric}
VersionInfoDescription={#MyAppName} installer
VersionInfoCompany={#MyAppPublisher}
VersionInfoCopyright=Copyright (C) Iman Rammal. See LICENSE.

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
#if Len(ArabicMessagesFile) > 0
Name: "arabic"; MessagesFile: "{#ArabicMessagesFile}"
#endif

[CustomMessages]
english.CompCore=TextBridge application, help and bundled Poppler PDF support (required)
english.CompPaddle=Paddle OCR engine (recommended; about 830 MB)
english.CompArabic=Arabic recognition model
english.CompEnglish=English recognition model
english.CompFrench=French (Latin script) recognition model
english.CompImage=Image cleanup for deskew and contrast (ImageMagick, about 32 MB)
english.HelpIconName=TextBridge Help
english.HelpIconFile=help\index.html
english.Needs64Bit=TextBridge requires 64-bit Windows 10 or later. Setup will now close.
english.RemoveOld=TextBridge 1.1 is still installed on this computer. TextBridge 2.0 replaces it.%n%nRemove TextBridge 1.1 now? Your settings are kept and TextBridge 2.0 uses them. Windows may ask for permission.
#if Len(ArabicMessagesFile) > 0
arabic.CompCore=تطبيق TextBridge والمساعدة ودعم ملفات PDF المضمّن من Poppler (مطلوب)
arabic.CompPaddle=محرك Paddle لاستخراج النص (موصى به؛ نحو 830 ميغابايت)
arabic.CompArabic=نموذج التعرف على العربية
arabic.CompEnglish=نموذج التعرف على الإنجليزية
arabic.CompFrench=نموذج التعرف على الفرنسية (الحروف اللاتينية)
arabic.CompImage=تنظيف الصور لتصحيح الميلان والتباين (ImageMagick، نحو 32 ميغابايت)
arabic.HelpIconName=مساعدة TextBridge
arabic.HelpIconFile=help\ar\index.html
arabic.Needs64Bit=يتطلب TextBridge نظام Windows 10 أو أحدث بإصدار 64 بت. سيُغلق برنامج الإعداد الآن.
arabic.RemoveOld=ما زال TextBridge 1.1 مثبتًا على هذا الحاسوب، وTextBridge 2.0 يحل محله.%n%nهل تريد إزالة TextBridge 1.1 الآن؟ تبقى إعداداتك ويستخدمها TextBridge 2.0. قد يطلب Windows الإذن.
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Components]
Name: "core"; Description: "{cm:CompCore}"; Types: full custom; Flags: fixed
Name: "paddle"; Description: "{cm:CompPaddle}"; Types: full
Name: "model_arabic"; Description: "{cm:CompArabic}"; Types: full
Name: "model_english"; Description: "{cm:CompEnglish}"; Types: full
Name: "model_french"; Description: "{cm:CompFrench}"; Types: full
Name: "image"; Description: "{cm:CompImage}"; Types: full

[Files]
; The frozen application, help, sounds, fonts and notices. Paddle and ImageMagick are installed
; by their own components below.
Source: "..\artifacts\build\payload\*"; DestDir: "{app}"; Components: core; Excludes: "paddle\*,image\*,BUILD-INFO.txt"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\artifacts\build\payload\BUILD-INFO.txt"; DestDir: "{app}"; Components: core; Flags: ignoreversion

; Paddle runtime, worker, detector and page-orientation model. The optional recognition models
; are excluded here and installed only when their component is selected.
Source: "..\artifacts\build\payload\paddle\*"; DestDir: "{app}\paddle"; Components: paddle; Excludes: "models\arabic_PP-OCRv5_mobile_rec\*,models\en_PP-OCRv5_mobile_rec\*,models\latin_PP-OCRv5_mobile_rec\*"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\artifacts\build\payload\paddle\models\arabic_PP-OCRv5_mobile_rec\*"; DestDir: "{app}\paddle\models\arabic_PP-OCRv5_mobile_rec"; Components: paddle and model_arabic; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\artifacts\build\payload\paddle\models\en_PP-OCRv5_mobile_rec\*"; DestDir: "{app}\paddle\models\en_PP-OCRv5_mobile_rec"; Components: paddle and model_english; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\artifacts\build\payload\paddle\models\latin_PP-OCRv5_mobile_rec\*"; DestDir: "{app}\paddle\models\latin_PP-OCRv5_mobile_rec"; Components: paddle and model_french; Flags: ignoreversion recursesubdirs createallsubdirs

; Optional ImageMagick runtime used only for deskew and image cleanup.
Source: "..\artifacts\build\payload\image\*"; DestDir: "{app}\image"; Components: image; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\TextBridge"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:HelpIconName}"; Filename: "{app}\{cm:HelpIconFile}"
Name: "{group}\{cm:UninstallProgram,TextBridge}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\TextBridge"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,TextBridge}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#MyAppExeName}"; Flags: nowait; Check: ShouldRelaunch

[UninstallDelete]
; Only generated files inside the program folder. Customer settings, recognized documents and the
; saved license are outside {app} and are deliberately left in place.
Type: files; Name: "{app}\BUILD-INFO.txt"
Type: files; Name: "{app}\INSTALLED-COMPONENTS.txt"
; Paddle creates this cache while running; Inno cannot track files created after installation.
Type: filesandordirs; Name: "{app}\paddle\python\Lib\site-packages\PIL\__pycache__"

[Code]
function ShouldRelaunch: Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

function YesNoText(Value: Boolean): String;
begin
  if Value then Result := 'Yes' else Result := 'No';
end;

function OldUninstaller(var Command: String): Boolean;
begin
  Result := RegQueryStringValue(HKLM64, '{#OldAppUninstallKey}', 'UninstallString', Command) or
            RegQueryStringValue(HKLM32, '{#OldAppUninstallKey}', 'UninstallString', Command) or
            RegQueryStringValue(HKCU, '{#OldAppUninstallKey}', 'UninstallString', Command);
  Command := RemoveQuotes(Command);
  Result := Result and (Command <> '') and FileExists(Command);
end;

{ After 2.0 is installed, offer to remove TextBridge 1.1 so there is one TextBridge.
  Its uninstaller asks Windows for permission itself; settings in %APPDATA% are not touched. }
procedure RemoveOldTextBridge();
var
  Command: String;
  ResultCode: Integer;
begin
  if WizardSilent or not OldUninstaller(Command) then
    Exit;
  if MsgBox(CustomMessage('RemoveOld'), mbConfirmation, MB_YESNO) = IDYES then
    ShellExec('', Command, '/SILENT /NORESTART', '', SW_SHOWNORMAL, ewWaitUntilTerminated, ResultCode);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Lines: TStringList;
  SetupKind: String;
begin
  if CurStep = ssPostInstall then
  begin
    if WizardSetupType(False) = 'full' then
      SetupKind := 'Express (all components)'
    else
      SetupKind := 'Custom';

    Lines := TStringList.Create;
    try
      Lines.Add('TextBridge installed components');
      Lines.Add('Setup type: ' + SetupKind);
      Lines.Add('Paddle OCR runtime: ' + YesNoText(WizardIsComponentSelected('paddle')));
      Lines.Add('Arabic recognition model: ' +
        YesNoText(WizardIsComponentSelected('paddle') and WizardIsComponentSelected('model_arabic')));
      Lines.Add('English recognition model: ' +
        YesNoText(WizardIsComponentSelected('paddle') and WizardIsComponentSelected('model_english')));
      Lines.Add('French recognition model: ' +
        YesNoText(WizardIsComponentSelected('paddle') and WizardIsComponentSelected('model_french')));
      Lines.Add('ImageMagick image cleanup: ' + YesNoText(WizardIsComponentSelected('image')));
      Lines.SaveToFile(ExpandConstant('{app}\INSTALLED-COMPONENTS.txt'));
    finally
      Lines.Free;
    end;
    RemoveOldTextBridge();
  end;
end;

function InitializeSetup(): Boolean;
begin
  Result := True;
  if not IsWin64 then
  begin
    MsgBox(CustomMessage('Needs64Bit'), mbError, MB_OK);
    Result := False;
  end;
end;
