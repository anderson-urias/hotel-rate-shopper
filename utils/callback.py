import os
import asyncio
from httpx import AsyncClient
from utils.logger import get_logger

logger = get_logger(__name__)

MAX_RETRIES = 3

async def send_scan_results(scan_callback_payload):
    """
    Envia os resultados do scan para o endpoint de callback.
    """
    callback_url = os.getenv("CALLBACK_URL")
    if not callback_url:
        logger.error("CALLBACK_URL não está definido no arquivo .env")
        raise ValueError("CALLBACK_URL não está definido no .env")

    async with AsyncClient() as client:
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                response = await client.post(callback_url, json=scan_callback_payload.model_dump(mode="json"))
                response.raise_for_status()
                logger.info(f"Resultados do scan enviados com sucesso para {callback_url}")
                return
            except Exception as e:
                logger.error(f"Tentativa {attempt} falhou ao enviar resultados do scan para {callback_url}: {e}")
                if attempt == MAX_RETRIES:
                    logger.error("Número máximo de tentativas atingido. Falha ao enviar resultados do scan.")
                    raise
                else:
                    await asyncio.sleep(2 ** attempt)