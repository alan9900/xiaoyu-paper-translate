@echo off
setlocal DisableDelayedExpansion
set "XIAOYU_APP="
for /f "tokens=2,*" %%A in ('reg query "HKCU\Software\XiaoyuPaperTranslate" /v InstallPath 2^>nul') do if /i "%%A"=="REG_SZ" set "XIAOYU_APP=%%B"
if not defined XIAOYU_APP goto missing
if not exist "%XIAOYU_APP%\resources\python\python.exe" goto missing
"%XIAOYU_APP%\resources\python\python.exe" -I -S -B -X utf8 "%~dp0apply_update.py"
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
:missing
echo Xiaoyu Paper Translate was not found. Please install the full Windows version first.
pause
exit /b 1
