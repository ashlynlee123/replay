@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   Replay 启动中...
echo ============================================

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 没找到 Python。
    echo 请先到 https://www.python.org/downloads/ 下载安装 Python，
    echo 安装时勾选 "Add Python to PATH"，然后重新双击本文件。
    pause
    exit /b 1
)

if not exist "%~dp0.venv\Scripts\python.exe" (
    echo [1/3] 首次运行，正在创建虚拟环境...
    python -m venv "%~dp0.venv"
    if errorlevel 1 (
        echo [错误] 创建虚拟环境失败。
        pause
        exit /b 1
    )
)

echo [2/3] 检查依赖...
"%~dp0.venv\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt" -q

echo [3/3] 启动...
echo.
"%~dp0.venv\Scripts\python.exe" "%~dp0app.py"
pause
