# 1. Imagem oficial baseada em Ubuntu
FROM mcr.microsoft.com/playwright/python:v1.42.0-jammy

# 2. Pasta de trabalho
WORKDIR /app

# 3. Instala dependências do Python
COPY requirements.txt .
RUN pip install --no-cache-dir --timeout 120 --retries 10 -r requirements.txt

# 4. CORREÇÃO AQUI: Executa a instalação do Chromium usando o módulo do Python
RUN python -m rebrowser_playwright install chromium

# 5. Copia o código
COPY . .

# 6. Inicialização do servidor
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080}"]