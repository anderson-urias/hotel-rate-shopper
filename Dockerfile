# 1. Mantemos a imagem oficial apenas para herdar as dependências de sistema operacional (fontes, libs de vídeo, etc.)
FROM mcr.microsoft.com/playwright/python:v1.42.0-jammy

# 2. Define a pasta principal de trabalho dentro do container
WORKDIR /app

# 3. Copia a lista de dependências e instala (FastAPI, Uvicorn, rebrowser-playwright, etc.)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 4. AQUI ESTÁ A CORREÇÃO: Força o download do Chromium patcheado do rebrowser
RUN rebrowser-playwright install chromium

# 5. Copia todo o código do seu projeto para o container
COPY . .

# 6. Comando para iniciar o servidor, utilizando a porta dinâmica do Cloud Run
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080}"]