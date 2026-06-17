@echo off
REM LLCode 桌面打包脚本 — Windows
REM 用法: build.bat
REM 产出: dist\llcode.exe

echo ========================================
echo  LLCode Build Script
echo ========================================
echo.

cd /d "%~dp0.."

REM 1. 跑测试
echo [1/4] Running tests...
call python -m pytest tests/ -q --tb=short
if %ERRORLEVEL% neq 0 (
    echo [ERROR] Tests failed!
    exit /b 1
)
echo [OK] Tests passed
echo.

REM 2. 清空之前的构建
echo [2/4] Cleaning old builds...
if exist dist\llcode.exe del dist\llcode.exe 2>nul
if exist build rmdir /s /q build 2>nul
echo [OK] Cleaned
echo.

REM 3. 打包
echo [3/4] Building with PyInstaller...
call pyinstaller llcode.spec --noconfirm --log-level WARN
if %ERRORLEVEL% neq 0 (
    echo [ERROR] PyInstaller build failed!
    exit /b 1
)
echo [OK] Build complete
echo.

REM 4. 验证
echo [4/4] Verifying...
if exist dist\llcode.exe (
    for %%f in (dist\llcode.exe) do echo [OK] dist\llcode.exe (%%~zf bytes)
) else (
    echo [ERROR] dist\llcode.exe not found!
    exit /b 1
)
echo.
echo ========================================
echo  Build success!
echo  Run: dist\llcode.exe
echo ========================================