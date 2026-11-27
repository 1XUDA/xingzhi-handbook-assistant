@echo off
REM 打包：PyInstaller --onefile --noconsole，产物 dist_ui\ExamAuto.exe
REM 必须用装了 PySide6 / av / numpy 的 Python 3.12；本机 PATH 上的 python 是 3.13（没有 PySide6），
REM 所以这里优先 py -3.12，找不到才退回 python。
REM 需要 OCR 补行能力时：set EXAMAUTO_WITH_OCR=1 再跑本脚本（体积 +200MB 左右）。
cd /d "%~dp0"

set PY=python
py -3.12 -V >nul 2>&1 && set PY=py -3.12

echo [1/2] PyInstaller onefile 打包中（约 2 分钟）...
%PY% -m PyInstaller ExamAuto.spec --noconfirm --distpath dist_ui --workpath work\pi_ui
if errorlevel 1 goto failed

echo.
echo BUILD OK: dist_ui\ExamAuto.exe
dir /b dist_ui\ExamAuto.exe
goto end

:failed
echo.
echo BUILD FAILED - 看上面的报错

:end
pause
