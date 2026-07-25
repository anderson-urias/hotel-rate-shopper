import asyncio
from fastapi import FastAPI, Request, Depends
import os
import uvicorn
from utils.models import ScanRequestPayload
from jobs.scan_runner import process_scan
from slowapi import Limiter
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi import _rate_limit_exceeded_handler
from utils.logger import setup_logging, get_logger

# Importando a função de segurança que criamos
from utils.auth import verify_api_key

setup_logging()
logger = get_logger(__name__)

app = FastAPI(
    title="Hotel Scan API",
    version="1.0.0",
    description="API que permite iniciar um job de scan de hotéis e receber os resultados via callback.",
    contact={
        "name": "Predicta Consultoria em Dados",
        "url": "https://www.predicta.net.br",
        "email": "contato@predicta.net.br"
    }
)

# Rate Limiting Configuration
limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_exception_handler(
    RateLimitExceeded,
    _rate_limit_exceeded_handler
)
app.add_middleware(SlowAPIMiddleware)

# 🛡️ Variável global para segurar as referências das tasks e evitar que o Garbage Collector as mate
background_tasks_set = set()

@app.get("/health")
@limiter.limit("10/minute")
async def health(request: Request):
    return {"status": "ok"}

@app.post("/scan", dependencies=[Depends(verify_api_key)])
@limiter.limit("10/minute")
async def scan(request: Request, payload: ScanRequestPayload):
    """
    Endpoint to initiate a scan job.
    """
    # 1. Cria a task totalmente separada do ciclo de vida da requisição HTTP
    task = asyncio.create_task(process_scan(payload))
    
    # 2. Adiciona a task no set para criar uma "referência forte"
    background_tasks_set.add(task)
    
    # 3. Remove do set automaticamente quando terminar (sucesso ou erro) para liberar memória
    task.add_done_callback(background_tasks_set.discard)
    
    return {
        "message": "Scan job initiated successfully in background.", 
        "scan_id": payload.scan_id
    }

if __name__ == "__main__":
    porta = int(os.getenv("PORT", 8000))
    # Mantivemos a diretiva loop="asyncio" exata como na sua configuração anterior
    uvicorn.run("main:app", host="0.0.0.0", port=porta, reload=False, loop="asyncio")