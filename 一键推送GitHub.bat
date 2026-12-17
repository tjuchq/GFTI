@echo off
chcp 936 >nul
setlocal enabledelayedexpansion
set "GIT_PAGER=cat"
set "PAGER=cat"
title 推送到 GitHub - GFTI
cd /d "%~dp0"

set "API_PUSH=%~dp0scripts\push_api.py"

echo ==========================================
echo    推送到 GitHub   tjuchq/GFTI
echo    线上地址 https://tjuchq.github.io/GFTI/
echo ==========================================
echo.

rem ---------- 0. 找 git（只用它的凭据管理器读 GitHub 登录信息）----------
git --version >nul 2>nul
if errorlevel 1 (
  set "GITDIR="
  if exist "C:/Program Files/Git/cmd/git.exe" set "GITDIR=C:/Program Files/Git/cmd"
  if not defined GITDIR if exist "C:/Program Files (x86)/Git/cmd/git.exe" set "GITDIR=C:/Program Files (x86)/Git/cmd"
  if not defined GITDIR if exist "%LOCALAPPDATA%\Programs\Git\cmd\git.exe" set "GITDIR=%LOCALAPPDATA%\Programs\Git\cmd"
  if not defined GITDIR if exist "%LOCALAPPDATA%\Programs\Git\bin\git.exe" set "GITDIR=%LOCALAPPDATA%\Programs\Git\bin"
  if not defined GITDIR if exist "D:/workbuddy/resources/vendor/PortableGit/cmd/git.exe" set "GITDIR=D:/workbuddy/resources/vendor/PortableGit/cmd"
  if not defined GITDIR if exist "D:/workbuddy/resources/vendor/PortableGit/mingw64/bin/git.exe" set "GITDIR=D:/workbuddy/resources/vendor/PortableGit/mingw64/bin"
  if not defined GITDIR if exist "%USERPROFILE%\.qoder-cn\bin\git\cmd\git.exe" set "GITDIR=%USERPROFILE%\.qoder-cn\bin\git\cmd"
  if not defined GITDIR if exist "%USERPROFILE%\.qoder-cn\bin\git\mingw64\bin\git.exe" set "GITDIR=%USERPROFILE%\.qoder-cn\bin\git\mingw64\bin"
  if not defined GITDIR (
    echo [FAIL] 找不到 git.exe（推送只需用它读取 GitHub 凭据），请先装 Git for Windows。
    goto fail
  )
  set "PATH=!GITDIR!;!PATH!"
)

rem ---------- 0b. 找 python ----------
set "PY="
python -c "import sys" >nul 2>nul
if not errorlevel 1 set "PY=python"
if not defined PY if exist "D:/python38/python/python.exe" set "PY=D:/python38/python/python.exe"
if not defined PY (
  echo [FAIL] 找不到 python。
  goto fail
)

rem ---------- 1. 找推送脚本 ----------
if not exist "%API_PUSH%" (
  echo [FAIL] 找不到推送脚本：
  echo        %API_PUSH%
  goto fail
)

rem ---------- 2. 查状态：以 GitHub API 的线上 tree 为准 ----------
"%PY%" "%API_PUSH%" "%CD%" --status
set "ST=%ERRORLEVEL%"
if "%ST%"=="0" (
  echo.
  echo [OK] 线上已是最新，无需推送。
  goto done
)
if not "%ST%"=="2" (
  echo.
  echo [FAIL] 查询线上状态失败，请看上面的报错。
  goto fail
)

if /i "%~1"=="--check" (
  echo.
  echo [CHECK] 只检查不推送。去掉 --check 双击即可推送。
  goto done
)

rem ---------- 3. 确认并推送 ----------
set "MSG=%~1"
if /i "%MSG%"=="--check" set "MSG="
if /i "%MSG%"=="--yes" set "MSG="
if "%MSG%"=="" set "MSG=一键同步"
set "PUSH_MSG=%MSG%"
if /i not "%~1"=="--yes" if /i not "%~2"=="--yes" (
  echo.
  echo 按任意键开始推送到 GitHub，要取消请直接关窗口 ...
  pause >nul
)

rem ---------- 4. 推送并复核（GitHub Git Data API；本机 git 直连 GitHub 不通）----------
echo.
"%PY%" "%API_PUSH%" "%CD%" --align
if errorlevel 1 (
  echo.
  echo [FAIL] 推送失败，请看上面的报错。
  goto fail
)

echo.
echo GitHub Pages 约 60-90 秒后生效：https://tjuchq.github.io/GFTI/
echo 页面没变化请按 Ctrl+Shift+R 强刷。
goto done

:fail
echo.
pause
exit /b 1

:done
echo.
pause
exit /b 0
