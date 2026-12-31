@echo off
chcp 65001 >nul
cd /d "%~dp0"

py -3.12 --version >nul 2>nul
if not errorlevel 1 (
  py -3.12 -m app %*
  goto done
)

python3.12 --version >nul 2>nul
if not errorlevel 1 (
  python3.12 -m app %*
  goto done
)

if exist "%APPDATA%\uv\python\cpython-3.12-windows-x86_64-none\python.exe" (
  "%APPDATA%\uv\python\cpython-3.12-windows-x86_64-none\python.exe" -m app %*
  goto done
)

python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
if not errorlevel 1 (
  python -m app %*
  goto done
)

echo [FinanceX] 需要 Python 3.12 或以上版本，请先安装：https://www.python.org/downloads/

:done
pause
