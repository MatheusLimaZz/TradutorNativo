@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

echo ==============================================================
echo   TradutorNativo — llama-server (llama.cpp CUDA / RTX 3050 6GB)
echo ==============================================================
echo.

set "SERVER_BIN="
if exist "%~dp0llama_bin\llama-server.exe" (
    set "SERVER_BIN=%~dp0llama_bin\llama-server.exe"
) else (
    for /f "delims=" %%I in ('where llama-server.exe 2^>nul') do (
        if not defined SERVER_BIN set "SERVER_BIN=%%I"
    )
)

if not defined SERVER_BIN (
    echo [AVISO] llama-server.exe nao encontrado!
    echo.
    echo Como instalar em 1 minuto:
    echo   1. Acesse: https://github.com/ggml-org/llama.cpp/releases
    echo   2. Baixe o arquivo Windows CUDA ^(ex.: llama-...-bin-win-cuda-12.4-x64.zip^)
    echo   3. Extraia o conteudo na pasta:
    echo      %~dp0llama_bin\
    echo   4. Execute este script novamente.
    echo.
    pause
    exit /b 1
)

echo [OK] Binario: %SERVER_BIN%

set "MODEL_ARG="
set "MODEL_PATH=%~1"

if defined MODEL_PATH (
    if exist "%MODEL_PATH%" (
        set "MODEL_ARG=-m "%MODEL_PATH%""
        echo [OK] Modelo recebido: %MODEL_PATH%
    )
)

if not defined MODEL_ARG (
    set "COUNT=0"
    if exist "%~dp0models" (
        for /r "%~dp0models" %%F in (*.gguf) do (
            set /a COUNT+=1
            set "M_!COUNT!=%%F"
        )
    )
    if !COUNT! EQU 0 if exist "%USERPROFILE%\.lmstudio\models" (
        for /r "%USERPROFILE%\.lmstudio\models" %%F in (*.gguf) do (
            if !COUNT! LSS 9 (
                set /a COUNT+=1
                set "M_!COUNT!=%%F"
            )
        )
    )

    if !COUNT! GTR 0 (
        echo.
        echo Modelos .gguf encontrados localmente:
        for /l %%N in (1,1,!COUNT!) do (
            echo   [%%N] !M_%%N!
        )
        echo   [0] Baixar/rodar modelo recomendado do Hugging Face ^(-hf^)
        echo.
        set /p "PICK=Escolha o numero do modelo [1]: "
        if "!PICK!"=="" set "PICK=1"
        if not "!PICK!"=="0" (
            call set "CHOSEN=%%M_!PICK!%%"
            if defined CHOSEN (
                set "MODEL_ARG=-m "!CHOSEN!""
            )
        )
    )
)

if not defined MODEL_ARG (
    echo.
    echo Escolha um modelo otimizado para RTX 3050 6 GB VRAM:
    echo   [1] Gemma 3 4B Q4_K_M       ^(~2.5 GB — Ultra rapido em 6 GB^)
    echo   [2] Qwen 2.5 7B Q4_K_M      ^(~4.7 GB — Otima qualidade literaria^)
    echo   [3] Informar caminho manual de um arquivo .gguf
    echo.
    set /p "HF_PICK=Opcao [1]: "
    if "!HF_PICK!"=="" set "HF_PICK=1"
    if "!HF_PICK!"=="1" (
        set "MODEL_ARG=-hf ggml-org/gemma-3-4b-it-GGUF:Q4_K_M"
    ) else if "!HF_PICK!"=="2" (
        set "MODEL_ARG=-hf Qwen/Qwen2.5-7B-Instruct-GGUF:Q4_K_M"
    ) else (
        set /p "MANUAL_PATH=Cole o caminho completo do arquivo .gguf: "
        set "MANUAL_PATH=!MANUAL_PATH:"=!"
        if not exist "!MANUAL_PATH!" (
            echo [ERRO] Arquivo nao encontrado: !MANUAL_PATH!
            pause
            exit /b 1
        )
        set "MODEL_ARG=-m "!MANUAL_PATH!""
    )
)

echo.
echo Iniciando llama-server em http://127.0.0.1:8080/v1
echo Flags RTX 3050 6GB: -ngl 999 --ctx-size 8192 --parallel 2 --flash-attn on -ctk q8_0 -ctv q8_0 --jinja
echo No TradutorNativo, escolha: 100%% Local ^(Offline^) ^> llama.cpp / llama-server ^(:8080^)
echo Pressione Ctrl+C para encerrar o servidor.
echo.

"%SERVER_BIN%" %MODEL_ARG% --host 127.0.0.1 --port 8080 -ngl 999 --ctx-size 8192 --parallel 2 --flash-attn on --cache-type-k q8_0 --cache-type-v q8_0 --jinja

echo.
echo Servidor encerrado.
pause
