import asyncio
from fastapi import FastAPI, Request, Depends, HTTPException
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

# Controla se o scan roda no mesmo processo (DEV, comportamento atual — útil
# pros scripts que simulam as Edge Functions 1 e 2 localmente) ou se é
# delegado a um Cloud Run Job separado (PROD — necessário porque o Service
# pode reciclar o container assim que a resposta HTTP é enviada, matando um
# scan grande no meio do processamento em background).
ENVIRONMENT = os.getenv("ENVIRONMENT", "DEV").upper()
GCP_PROJECT_ID = os.getenv("GCP_PROJECT_ID")
GCP_REGION = os.getenv("GCP_REGION", "southamerica-east1")
SCAN_JOB_NAME = os.getenv("SCAN_JOB_NAME", "rate-shopper-scan-job")

logger.info(f"⚙️  ENVIRONMENT={ENVIRONMENT} — scans serão processados {'via Cloud Run Job' if ENVIRONMENT == 'PROD' else 'no mesmo processo (asyncio.create_task)'}")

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


async def trigger_scan_job(payload: ScanRequestPayload):
    """
    Dispara uma execução do Cloud Run Job responsável pelo scan pesado,
    passando o payload inteiro via override de variável de ambiente
    (SCAN_PAYLOAD_JSON) no container da execução — o job lê essa env var
    no próprio jobs/scan_runner.py (bloco __main__).

    Import de google.cloud.run_v2 é local (não no topo do arquivo) de
    propósito: só é necessário em PROD, então rodar localmente (DEV) não
    exige a lib instalada nem credenciais do GCP configuradas.
    """
    from google.cloud import run_v2

    if not GCP_PROJECT_ID:
        raise RuntimeError("GCP_PROJECT_ID não configurado — obrigatório em ENVIRONMENT=PROD")

    client = run_v2.JobsAsyncClient()
    job_path = client.job_path(GCP_PROJECT_ID, GCP_REGION, SCAN_JOB_NAME)
    payload_json = payload.model_dump_json()

    request = run_v2.RunJobRequest(
        name=job_path,
        overrides=run_v2.RunJobRequest.Overrides(
            container_overrides=[
                run_v2.RunJobRequest.Overrides.ContainerOverride(
                    env=[run_v2.EnvVar(name="SCAN_PAYLOAD_JSON", value=payload_json)]
                )
            ]
        ),
    )

    # Fire-and-forget: só dispara a execução, não espera o job terminar
    # (await aqui é só pra concluir a chamada de rede que inicia o job,
    # não a execução do job em si — ela roda de forma assíncrona no GCP).
    await client.run_job(request=request)
    logger.info(f"🚀 Job de scan disparado para scan_id={payload.scan_id} (job: {SCAN_JOB_NAME})")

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
    if ENVIRONMENT == "PROD":
        # Produção: delega o trabalho pesado pro Cloud Run Job. O Service
        # fica livre pra ser reciclado/escalado a qualquer momento depois
        # da resposta, porque não é mais ele quem processa o scan.
        try:
            await trigger_scan_job(payload)
        except Exception as e:
            logger.error(f"❌ Falha ao disparar o Job de scan para {payload.scan_id}: {e}")
            raise HTTPException(status_code=500, detail=f"Falha ao disparar o job de scan: {e}")
    else:
        # Dev/local: mantém o comportamento atual, processando no mesmo
        # processo — sem depender de infra do GCP, pra continuar funcionando
        # com os scripts que simulam as Edge Functions 1 e 2.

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