@echo off
chcp 65001 > nul
echo ======================================================
echo           LLCode 前端控制台启动工具
echo ======================================================
echo.

cd /d "%~dp0"

:: 1. Try Python http.server
where python >nul 2>nul
if %errorlevel% equ 0 (
    echo [INFO] 检测到 Python 安装，正在启动本地静态服务器，端口为 8088...
    echo [INFO] 请在浏览器中打开: http://127.0.0.1:8088
    echo.
    start http://127.0.0.1:8088
    python -m http.server 8088
    goto end
)

:: 2. Try Node/npx http-server
where npm >nul 2>nul
if %errorlevel% equ 0 (
    echo [INFO] 检测到 Node.js/NPM，正在通过 http-server 启动，端口为 8088...
    echo [INFO] 请在浏览器中打开: http://127.0.0.1:8088
    echo.
    start http://127.0.0.1:8088
    npx -y http-server -p 8088
    goto end
)

:: 3. Fallback direct browser open
echo [WARN] 未检测到 Python 或 Node.js 运行环境。
echo [WARN] 将尝试直接用浏览器打开 index.html。
echo [WARN] 注意：部分浏览器在 file 协议下可能会限制 CORS 请求。
echo.
pause
start index.html

:end
pause
