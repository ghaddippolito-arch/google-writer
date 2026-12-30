@echo off
cd /d "%~dp0"
echo ========================================================
echo   ACI Writer - Subir codigo a GitHub
echo ========================================================
echo.
echo Repositorio destino: https://github.com/ghaddippolito-arch/google-writer
echo.
set "TOKEN="
set /p "TOKEN=Pega tu token de GitHub aqui (ghp_...): "
if not defined TOKEN (
    echo [ERROR] No ingresaste ningun token.
    pause
    exit /b 1
)
echo.
echo Subiendo codigo a GitHub...
git -c credential.helper= push https://ghaddippolito-arch:%TOKEN%@github.com/ghaddippolito-arch/google-writer.git main
if errorlevel 1 (
    "%LOCALAPPDATA%\Programs\MinGit\cmd\git.exe" -c credential.helper= push https://ghaddippolito-arch:%TOKEN%@github.com/ghaddippolito-arch/google-writer.git main
)
echo.
if not errorlevel 1 (
    echo ========================================================
    echo   CODIGO SUBIDO EXITOSAMENTE A TU GITHUB!
    echo ========================================================
) else (
    echo [ERROR] Ocurrio un error al subir. Verifica que el token sea correcto.
)
set "TOKEN="
pause
