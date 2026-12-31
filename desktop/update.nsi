Unicode true
RequestExecutionLevel user
ManifestDPIAware true

!include "MUI2.nsh"
!include "LogicLib.nsh"

!define PRODUCT "小雨论文翻译"
!define APP_KEY "Software\XiaoyuPaperTranslate"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\XiaoyuPaperTranslate"
!define INSTALLED_ICON "$INSTDIR\resources\app\xiaoyu.ico"
Name "${PRODUCT} ${VERSION} 更新"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\XiaoyuPaperTranslate"
SetCompressor /SOLID zlib

!define MUI_ICON "${APP_ICON}"
!define MUI_UNICON "${APP_ICON}"
!define MUI_FINISHPAGE_RUN "$INSTDIR\${PRODUCT}.exe"
!define MUI_FINISHPAGE_RUN_TEXT "打开小雨论文翻译"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=${LANG_SIMPCHINESE} "ProductName" "${PRODUCT}"
VIAddVersionKey /LANG=${LANG_SIMPCHINESE} "FileDescription" "${PRODUCT}工作台更新"
VIAddVersionKey /LANG=${LANG_SIMPCHINESE} "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=${LANG_SIMPCHINESE} "LegalCopyright" "${PRODUCT}"

Function .onInit
  ReadRegStr $INSTDIR HKCU "${APP_KEY}" "InstallPath"
  IfFileExists "$INSTDIR\${PRODUCT}.exe" 0 missing
  IfFileExists "$INSTDIR\resources\workbench\app.py" 0 missing
  IfFileExists "$INSTDIR\resources\offline\model\model.bin" 0 missing
  ReadRegStr $0 HKCU "${UNINSTALL_KEY}" "DisplayVersion"
  ${If} $0 != "1.1.0"
  ${AndIf} $0 != "1.1.1"
  ${AndIf} $0 != "1.2.0"
  ${AndIf} $0 != "${VERSION}"
    MessageBox MB_ICONSTOP "此更新适用于小雨论文翻译 1.1.0、1.1.1、1.2.0 或 ${VERSION}。其他版本请使用完整安装程序。" /SD IDOK
    Abort
  ${EndIf}
  FindWindow $0 "Chrome_WidgetWin_1" "${PRODUCT}"
  ${If} $0 != 0
    MessageBox MB_ICONSTOP "请先关闭小雨论文翻译，然后重新运行更新程序。" /SD IDOK
    Abort
  ${EndIf}
  Return
  missing:
  MessageBox MB_ICONSTOP "没有找到支持更新的小雨论文翻译，请使用 ${VERSION} 完整安装程序。" /SD IDOK
  Abort
FunctionEnd

Section
  SetShellVarContext current
  SetOutPath "$INSTDIR"
  ClearErrors
  File "${PAYLOAD}\${PRODUCT}.exe"
  ${If} ${Errors}
    MessageBox MB_ICONSTOP "程序文件更新失败。请关闭软件后重试。" /SD IDOK
    Abort
  ${EndIf}
  SetOutPath "$INSTDIR\resources\workbench"
  File /r "${PAYLOAD}\resources\workbench\*.*"
  SetOutPath "$INSTDIR\resources\app"
  File /r "${PAYLOAD}\resources\app\*.*"
  SetOutPath "$INSTDIR\source"
  File "${PAYLOAD}\source\xiaoyu-workbench-source.zip"
  SetOutPath "$INSTDIR"
  File "${PAYLOAD}\开源组件与源码.txt"
  WriteUninstaller "$INSTDIR\卸载${PRODUCT}.exe"
  CreateDirectory "$SMPROGRAMS\${PRODUCT}"
  CreateShortcut "$SMPROGRAMS\${PRODUCT}\${PRODUCT}.lnk" "$INSTDIR\${PRODUCT}.exe" "" "${INSTALLED_ICON}"
  CreateShortcut "$SMPROGRAMS\${PRODUCT}\开源组件与源码.lnk" "$INSTDIR\开源组件与源码.txt"
  CreateShortcut "$DESKTOP\${PRODUCT}.lnk" "$INSTDIR\${PRODUCT}.exe" "" "${INSTALLED_ICON}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "${INSTALLED_ICON}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${VERSION}"
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  Delete "$DESKTOP\${PRODUCT}.lnk"
  Delete "$SMPROGRAMS\${PRODUCT}\${PRODUCT}.lnk"
  Delete "$SMPROGRAMS\${PRODUCT}\开源组件与源码.lnk"
  RMDir "$SMPROGRAMS\${PRODUCT}"
  DeleteRegKey HKCU "${UNINSTALL_KEY}"
  DeleteRegKey HKCU "${APP_KEY}"
  !include "${UNINSTALL_MANIFEST}"
  Delete "$INSTDIR\卸载${PRODUCT}.exe"
  RMDir "$INSTDIR"
SectionEnd
