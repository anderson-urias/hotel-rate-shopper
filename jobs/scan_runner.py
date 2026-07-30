import asyncio
from rebrowser_playwright.async_api import async_playwright
from scraper.browser import create_browser_context
from scraper.scrape_hotel_date import scrape_hotel_date
from scraper.scrape_hotel_date import build_hotel_url
from utils.logger import get_logger, setup_logging
import os
import dotenv
from datetime import timedelta
from utils.callback import send_scan_results
from utils.models import ScanCallbackPayload
import time

logger = get_logger(__name__)

dotenv.load_dotenv()

PROXY_SERVER = os.getenv("PROXY_SERVER", "http://gw.dataimpulse.com:823")
PROXY_USER = os.getenv("PROXY_USER")
PROXY_PASS = os.getenv("PROXY_PASS")
MAX_CONCURRENT_JOBS = int(os.getenv("MAX_CONCURRENT_JOBS", 3))
OPTIMIZE_BANDWIDTH = os.getenv("OPTIMIZE_BANDWIDTH", "false").lower() == "true"

def build_job_list(request_scan_json):
    """Constrói a lista de trabalhos."""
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

# Modificado: Adicionado scan_id nos parâmetros para envio do Callback
async def run_with_concurrency_limit(scan_id, jobs, context, max_concurrent_jobs=3):
    semaphore = asyncio.Semaphore(max_concurrent_jobs)
    
    # Adicionado: Controle de estado para o front-end
    total_jobs = len(jobs)
    completed_jobs = 0 

    async def run_job(job):
        nonlocal completed_jobs # Permite alterar a variável do escopo acima
        
        hotel_id = job["hotel_id"]
        target_date = job["target_date"]
        checkout_date = job["checkout_date"]
        qtd_adults = job.get("qtd_adults", 2)
        qtd_children = job.get("qtd_children", 0)
        qtd_rooms = job.get("qtd_rooms", 1)
        
        result_item = None

        async with semaphore:
            try:
                hotel_url = build_hotel_url(hotel_id, target_date, checkout_date, qtd_adults, qtd_children, qtd_rooms)
                offers = await asyncio.wait_for(
                    scrape_hotel_date(context, hotel_url, hotel_id, target_date),
                    timeout=90
                )
                result_item = {
                    "hotel_slug": hotel_id,
                    "target_date": target_date,
                    "status": "completed",
                    "data": offers,
                }
            except asyncio.TimeoutError:
                logger.warning(f"Timeout ao processar {hotel_id} / {target_date} (job travado)")
                result_item = {
                    "hotel_slug": hotel_id,
                    "target_date": target_date,
                    "status": "failed",
                    "data": None,
                    "error": "timeout: operação excedeu o tempo limite",
                }
            except Exception as e:
                logger.warning(f"Falha ao processar {hotel_id} / {target_date}: {e}")
                result_item = {
                    "hotel_slug": hotel_id,
                    "target_date": target_date,
                    "status": "failed",
                    "data": None,
                    "error": str(e),
                }

        # STREAMING: Atualiza os contadores e notifica imediatamente o callback
        completed_jobs += 1
        is_completed = (completed_jobs == total_jobs)

        payload = ScanCallbackPayload(
            scan_id=scan_id,
            result=[result_item],
            progress_current=completed_jobs,
            progress_total=total_jobs,
            is_completed=is_completed
        )

        # Dispara o dado no momento exato em que finaliza essa combinação
        await send_scan_results(payload)

        return result_item

    tasks = [run_job(job) for job in jobs]
    return await asyncio.gather(*tasks)


async def process_scan(scan_request):
    inicio = time.time()
    logger.info(f"🚀 Scan {scan_request.scan_id} iniciado")

    jobs = build_job_list(scan_request.model_dump())

    async with async_playwright() as p:
        context, route_stats = await create_browser_context(
                p,
                proxy_server=PROXY_SERVER,
                proxy_user=PROXY_USER,
                proxy_pass=PROXY_PASS,
                optimize_bandwidth=OPTIMIZE_BANDWIDTH,
            )
        
        # Modificado: Passando o scan_id como primeiro parâmetro
        results = await run_with_concurrency_limit(scan_request.scan_id, jobs, context, MAX_CONCURRENT_JOBS)

        # route_stats é acumulado no context inteiro (todos os jobs do scan
        # compartilham o mesmo context/handler), então esse log reflete o
        # scan como um todo, não um job isolado.
        logger.info(f"🧮 Route stats do scan {scan_request.scan_id} (bloqueados/permitidos): {route_stats}")
        
        try:
            await asyncio.wait_for(context.close(), timeout=15)
        except asyncio.TimeoutError:
            logger.warning("context.close() não respondeu em 15s — seguindo mesmo assim.")
        except Exception as e:
            logger.warning(f"Erro ao fechar o contexto: {e}")
    
    duracao = time.time() - inicio
    logger.info(f"✅ Scan {scan_request.scan_id} concluído em {duracao:.1f}s")


# Ponto de entrada quando este arquivo roda como processo principal — tanto
# faz local (teste manual) quanto como Cloud Run Job em produção. A diferença
# entre os dois é só a origem do payload:
#   - PROD (Cloud Run Job): main.py dispara a execução do job com um override
#     de env var SCAN_PAYLOAD_JSON contendo o payload real do scan.
#   - Local/dev: sem essa env var, cai num payload de exemplo fixo, do jeito
#     que já funcionava antes — útil pra testar sem precisar da Edge Function 1.
if __name__ == "__main__":
    # Sem main.py no caminho de execução (é o caso do Cloud Run Job, que roda
    # este arquivo direto via `python -m jobs.scan_runner`), ninguém mais
    # configura o logging — precisa ser a primeira coisa a rodar aqui,
    # antes de qualquer logger.info() abaixo.
    setup_logging()

    from utils.models import ScanRequestPayload

    scan_payload_json = os.getenv("SCAN_PAYLOAD_JSON")

    if scan_payload_json:
        logger.info("📥 Payload recebido via SCAN_PAYLOAD_JSON (execução como Cloud Run Job)")
        scan_request = ScanRequestPayload.model_validate_json(scan_payload_json)
    else:
        logger.info("📥 SCAN_PAYLOAD_JSON não definido — usando payload de exemplo fixo (execução local)")
        example_json = {
            "scan_id": "test_scan_001",
            "hotel_ids": ["vista-do-vale", "dom-pedro-palace"],
            "target_date": ["2026-10-03", "2026-10-04"],
            "qtd_adults": 2,
            "qtd_children": 0,
        }
        scan_request = ScanRequestPayload(**example_json)

    # Executa o processo de scan
    asyncio.run(process_scan(scan_request))