import asyncio
from rebrowser_playwright.async_api import async_playwright
from scraper.browser import create_browser_context
from scraper.scrape_hotel_date import scrape_hotel_date
from scraper.scrape_hotel_date import build_hotel_url
import logging
import os
import dotenv
from datetime import timedelta

logger = logging.getLogger(__name__)
dotenv.load_dotenv()
PROXY_SERVER = os.getenv("PROXY_SERVER", "http://gw.dataimpulse.com:823")  # Ajuste o host e a porta de acordo com o seu painel
PROXY_USER = os.getenv("PROXY_USER")
PROXY_PASS = os.getenv("PROXY_PASS")

def build_job_list(request_scan_json):
    """
    Constrói uma lista de trabalhos a partir do JSON de solicitação.
    Cada trabalho é um dicionário contendo hotel_id, target_date e checkout_date.
    """
    hotel_ids = request_scan_json.get("hotel_ids")
    target_dates = request_scan_json.get("target_date")
    qtd_adults = request_scan_json.get("qtd_adults", 2)
    qtd_children = request_scan_json.get("qtd_children", 0)
    qtd_rooms = request_scan_json.get("qtd_rooms", 1)
    jobs = []
    for hotel_id in hotel_ids:
        for target_date in target_dates:
            checkout_date = target_date + timedelta(days=1)
            jobs.append({
                "hotel_id": hotel_id,
                "target_date": target_date,
                "checkout_date": checkout_date,
                "qtd_adults": qtd_adults,
                "qtd_children": qtd_children,
                "qtd_rooms": qtd_rooms,
            })
    return jobs

async def run_with_concurrency_limit(jobs, context, max_concurrent_jobs=3):
    """
    Executa os jobs de scraping (hotel, data) com concorrência limitada,
    reaproveitando o MESMO context (e portanto o mesmo browser) recebido
    de fora. Não abre nem fecha browser aqui — isso é responsabilidade
    de process_scan().

    Cada job roda isolado: se scrape_hotel_date() levantar exceção, essa
    função captura e devolve um resultado com status "failed", sem
    derrubar o restante do gather.
    """
    semaphore = asyncio.Semaphore(max_concurrent_jobs)

    async def run_job(job):
        hotel_id = job["hotel_id"]
        target_date = job["target_date"]
        checkout_date = job["checkout_date"]
        qtd_adults = job.get("qtd_adults", 2)
        qtd_children = job.get("qtd_children", 0)
        qtd_rooms = job.get("qtd_rooms", 1)
        async with semaphore:
            try:
                hotel_url = build_hotel_url(hotel_id, target_date, checkout_date, qtd_adults, qtd_children, qtd_rooms)
                offers = await scrape_hotel_date(context, hotel_url)
                return {
                    "hotel_slug": hotel_id,
                    "target_date": target_date,
                    "status": "completed",
                    "json": offers,
                }
            except Exception as e:
                logger.warning(f"Falha ao processar {hotel_id} / {target_date}: {e}")
                return {
                    "hotel_slug": hotel_id,
                    "target_date": target_date,
                    "status": "failed",
                    "json": None,
                    "error": str(e),
                }

    tasks = [run_job(job) for job in jobs]
    return await asyncio.gather(*tasks)


async def process_scan(scan_request):
    """
    Orquestra o ciclo de vida completo de um scan: monta a lista de jobs,
    abre o browser UMA vez, delega a execução para run_with_concurrency_limit,
    garante o fechamento do browser, e envia o resultado final via callback.
    """
    jobs = build_job_list(scan_request.model_dump())

    async with async_playwright() as p:
        context = await create_browser_context(
                p,
                proxy_server=PROXY_SERVER,
                proxy_user=PROXY_USER,
                proxy_pass=PROXY_PASS,
            )
        try:
            results = await run_with_concurrency_limit(jobs, context, max_concurrent_jobs=3)
        finally:
            await context.close()

    #await send_scan_results(scan_request.scan_id, results)
    return scan_request.scan_id, results

# Funçao de teste para rodar o scan_runner.py de forma independente
if __name__ == "__main__":
    import json
    from pydantic import BaseModel
    from datetime import date

    class ScanRequest(BaseModel):
        scan_id: str
        hotel_ids: list[str]
        target_date: list[date]

    # Exemplo de JSON de solicitação
    example_json = {
        "scan_id": "test_scan_001",
        "hotel_ids": ["fenice-foz-do-iguacu", "dom-pedro-palace"],
        "target_date": ["2026-09-01", "2026-09-02"],
        "qtd_adults": 2,
        "qtd_children": 0,
        "qtd_rooms": 1,
    }

    scan_request = ScanRequest(**example_json)
    # Executa o processo de scan
    scan_id, results = asyncio.run(process_scan(scan_request))
    print(f"Scan ID: {scan_id}")
    resultado_formatado = json.dumps(results, indent=2, default=str)

    with open(f"scan_results_{scan_id}.json", "w") as f:
        f.write(resultado_formatado)