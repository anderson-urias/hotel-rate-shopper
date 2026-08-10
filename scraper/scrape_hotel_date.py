from bs4 import BeautifulSoup # <-- NOVO
from rebrowser_playwright.async_api import async_playwright
#from scraper.extractor import localizar_tabela_de_quartos, tem_indicativo_sem_vaga, extrair_config_camas, extrair_max_pessoas, tem_desconto_genius, extrair_preco, extrair_texto_por_test_id, extrair_politica_imposto, extrair_preco_bruto
import scraper.extractor
import asyncio
import random
from urllib.parse import urlparse
from utils.logger import get_logger

logger = get_logger(__name__)

def build_hotel_url(hotel_slug, checkin_date, checkout_date, qtd_adults, qtd_children, qtd_rooms) -> str:
    """
    Constrói a URL do hotel com base no ID do hotel e nas datas de check-in e check-out.
    """
    base_url = "https://www.booking.com/hotel/br/"
    return (
        f"{base_url}{hotel_slug}.pt-br.html?"
        f"checkin={checkin_date}&checkout={checkout_date}"
        f"&group_adults={qtd_adults}&group_children={qtd_children}&no_rooms={qtd_rooms}"
    )

async def fechar_pagina_com_seguranca(page):
    try:
        await asyncio.wait_for(page.close(), timeout=10)
    except asyncio.TimeoutError:
        logger.warning("⚠️ page.close() não respondeu em 10s — seguindo mesmo assim.")
    except Exception as e:
        logger.error(f"⚠️ Erro ao fechar página: {e}")

async def scrape_hotel_date(context, hotel_url, hotel_id=None, target_date=None) -> dict:
    """
    Raspagem de dados do hotel para uma data específica.
    """
    await context.clear_cookies()
    page = await context.new_page()

    bytes_por_tipo = {}
    bytes_por_dominio = {}
    bytes_por_path = {}

    cdp = await context.new_cdp_session(page)
    await cdp.send("Network.enable")

    bytes_reais_por_request_id = {}
    url_por_request_id = {}

    def _on_response_received(event):
        try:
            url_por_request_id[event["requestId"]] = event["response"]["url"]
        except Exception:
            pass

    def _on_loading_finished(event):
        try:
            bytes_reais_por_request_id[event["requestId"]] = event.get("encodedDataLength", 0)
        except Exception:
            pass

    cdp.on("Network.responseReceived", _on_response_received)
    cdp.on("Network.loadingFinished", _on_loading_finished)

    async def track_response_size(response):
        try:
            tipo = response.request.resource_type
            content_length = response.headers.get("content-length")
            
            if content_length:
                tamanho = int(content_length)
            else:
                body = await response.body()
                tamanho = len(body)

            bytes_por_tipo[tipo] = bytes_por_tipo.get(tipo, 0) + tamanho

            parsed = urlparse(response.url)
            dominio = parsed.netloc
            bytes_por_dominio[dominio] = bytes_por_dominio.get(dominio, 0) + tamanho

            caminho_completo = f"{dominio}{parsed.path}"
            bytes_por_path[caminho_completo] = bytes_por_path.get(caminho_completo, 0) + tamanho
        except Exception:
            pass 

    page.on("response", track_response_size)
    page.on("framenavigated", lambda frame: logger.warning(f"🔀 Navegação detectada: {frame.url}") if frame == page.main_frame else None)
    page.on("error", lambda err: logger.error(f"❌ Erro na página: {err} - URL atual: {page.url}"))
    page.set_default_timeout(15000)
    page.set_default_navigation_timeout(60000)

    try:
        logger.info("🌐 Navegando até a página do hotel...")

        try:
            await page.goto(hotel_url, wait_until="domcontentloaded", timeout=60000)
            logger.info("✅ goto completou")
        except Exception as e:
            logger.error(f"❌ Falha de navegação: {e}, URL: {hotel_url}")
            return [{"erro": str(e)}]
        
        logger.info("⏳ Verificando se há redirecionamento de challenge (chal_t + force_referer)...")

        try:
            await page.wait_for_url(
                lambda url: "chal_t" in url and "force_referer" in url,
                wait_until="commit", 
                timeout=10000 
            )
            logger.info(f"🔀 Redirecionamento anti-bot 'chal_t' detectado e absorvido! URL: {page.url}")
        except Exception:
            logger.info(f"ℹ️ Seguiu sem aguardar novo challenge. URL atual: {page.url}")
        
        # Mantém-se assíncrono, interage com a página do Playwright para garantir que o elemento existe
        tabela = await scraper.extractor.localizar_tabela_de_quartos(page)

        if tabela is None:
            if await scraper.extractor.tem_indicativo_sem_vaga(page):
                logger.warning("🚫 Hotel sem disponibilidade para as datas pesquisadas.")
                return [{"sem_vaga": True}]
            titulo = await page.title()
            logger.error(f"❌ Nenhuma tabela de quartos encontrada. Título: {titulo!r}")
            return [{"erro": "Nenhuma tabela de quartos encontrada"}]

        try:
            await tabela.get_by_role("row").nth(1).wait_for(state="attached", timeout=10000)
        except Exception:
            titulo = await page.title()
            logger.error(f"❌ Tabela não apareceu em 10s. URL atual: {page.url!r} | Título: {titulo!r}")
            corpo = await page.locator("body").inner_text()
            if any(termo in corpo.lower() for termo in ["verify", "captcha", "unusual traffic", "robot"]):
                logger.warning("   -> Indício de bloqueio/verificação anti-bot.")
            elif "no rooms" in corpo.lower() or "sem disponibilidade" in corpo.lower():
                logger.warning("   -> Indício de falta de disponibilidade para as datas informadas.")
            return [{"erro": "Tabela não apareceu em 5s"}]
        
        logger.info("❄️ Congelando o DOM e abortando scripts pendentes...")
        try:
            async def _abort_tudo(route):
                await route.abort()
            await page.route("**/*", _abort_tudo)
            await page.evaluate("window.stop()")
            await page.evaluate("""
                window.onbeforeunload = function() { return "Bloqueado"; };
                window.location.replace = function() {};
                window.location.assign = function() {};
            """)
        except Exception as e:
            logger.warning(f"Aviso ao tentar congelar a página: {e}")

        # ======== NOVO: Captura o HTML para processar via BeautifulSoup ========
        html_tabela = await tabela.inner_html()
        soup = BeautifulSoup(f"<table>{html_tabela}</table>", "lxml") # ou "html.parser" se não tiver lxml no requirements
        linhas_tabela = soup.find_all("tr")[1:]  # Pula o cabeçalho

        dados_finais = []
        html_rows_debug = []

        quarto_atual = "Não identificado"
        tipo_cama_atual = "Não informado"
        qtd_camas_atual = 0
        opcoes_cama_atual = []

        logger.info("🔬 Processando dados com o motor de extração (BeautifulSoup)...")

        for i, linha in enumerate(linhas_tabela, 1):
            try:
                html_rows_debug.append(str(linha))

                # Busca pelo atributo de role ou pela tag the header (BeautifulSoup)
                rowheader = linha.find(attrs={"role": "rowheader"}) or linha.find("th")
                
                if rowheader:
                    max_pessoas_atual = 0

                    # 1. Nome do Quarto (Corrigido simulando get_by_role("link"))
                    nome_link = rowheader.find(
                        lambda tag: (tag.name == "a" and tag.has_attr("href")) or tag.get("role") == "link"
                    )
                    
                    if nome_link:
                        texto_extraido = nome_link.get_text(separator=" ", strip=True)
                        if texto_extraido:
                            quarto_atual = texto_extraido
                    
                    # Fallback de segurança caso a Booking mude o link para um span puro
                    if not nome_link or not quarto_atual:
                        fallback_nome = rowheader.select_one(".hprt-roomtype-icon-link")
                        if fallback_nome:
                            quarto_atual = fallback_nome.get_text(separator=" ", strip=True)
                    
                    # 2. Configuração de Camas (Chamadas agora síncronas)
                    tipo_cama_atual, qtd_camas_atual, opcoes_cama_atual = scraper.extractor.extrair_config_camas(rowheader)

                    # 3. Ocupação / Max Pessoas 
                    max_pessoas_extraido = scraper.extractor.extrair_max_pessoas(rowheader)

                    if max_pessoas_extraido == 0:
                        max_pessoas_extraido = scraper.extractor.extrair_max_pessoas(linha)

                    if max_pessoas_extraido > 0:
                        max_pessoas_atual = max_pessoas_extraido
                else:
                    max_pessoas_linha = scraper.extractor.extrair_max_pessoas(linha)
                    if max_pessoas_linha > 0:
                        max_pessoas_atual = max_pessoas_linha

                politica_imposto = scraper.extractor.extrair_politica_imposto(linha)
                genius = scraper.extractor.tem_desconto_genius(linha)
                preco_bruto = scraper.extractor.extrair_preco_bruto(linha, hotel_id, target_date, id=i)
                preco_inteiro = scraper.extractor.extrair_preco(linha, hotel_id, target_date, id=i)
                descricao_desconto = scraper.extractor.extrair_descricao_desconto(linha)
                valor_desconto = scraper.extractor.extrair_valor_desconto(linha)
                porcentagem_desconto = scraper.extractor.extrair_porcentagem_desconto(linha)
                politica_cancelamento = scraper.extractor.extrair_texto_por_test_id(linha, "cancellation-subtitle")
                cancelamento_gratis = any(
                    palavra in politica_cancelamento.lower()
                    for palavra in ["grátis", "sem taxas", "gratuito"]
                )

                politica_pagamento = scraper.extractor.extrair_texto_por_test_id(linha, "prepayment-subtitle")

                condicoes_pensao = scraper.extractor.extrair_condicoes_pensao(linha)

                opcao_quarto = {
                    "opcao_id": i,
                    "nome_quarto": quarto_atual,
                    "quantidade_pessoas": max_pessoas_atual,  
                    "quantidade_camas": qtd_camas_atual,
                    "tipo_cama": tipo_cama_atual,
                    "opcoes_cama_alternativas": opcoes_cama_atual,
                    "tem_desconto_genius": genius,
                    "preco_bruto_se_houver_desconto": preco_bruto,
                    "preco_noite_reais": preco_inteiro,
                    "descricao_desconto": descricao_desconto,
                    "valor_desconto": valor_desconto,
                    "porcentagem_desconto": porcentagem_desconto,
                    "tem_politica_cancelamento": politica_cancelamento,
                    "cancelamento_gratis": cancelamento_gratis,
                    "politica_pagamento": politica_pagamento,
                    "politica_imposto": politica_imposto,
                    "condicoes_pensao": condicoes_pensao
                }

                dados_finais.append(opcao_quarto)

            except Exception as e:
                # Retirado o erro 'context was destroyed', não acontece mais aqui!
                logger.error(f"⚠️ Falha ao processar linha {i}: {e}")
                dados_finais.append({"opcao_id": i, "erro": str(e), "nome_quarto_no_momento": quarto_atual})
                continue

        return dados_finais

    finally:
        total_kb = sum(bytes_por_tipo.values()) / 1024
        if bytes_por_tipo:
            breakdown = ", ".join(f"{tipo}: {v/1024:.0f}KB" for tipo, v in sorted(bytes_por_tipo.items(), key=lambda x: -x[1]))
            logger.info(f"📦 Total transferido: {total_kb:.0f}KB | {breakdown}")

            top_dominios = sorted(bytes_por_dominio.items(), key=lambda x: -x[1])[:8]
            breakdown_dominios = ", ".join(f"{dominio}: {v/1024:.0f}KB" for dominio, v in top_dominios)
            logger.info(f"🌐 Top domínios por bytes: {breakdown_dominios}")

            top_paths = sorted(bytes_por_path.items(), key=lambda x: -x[1])[:15]
            logger.info("🔍 Top requisições individuais por bytes:")
            for caminho, v in top_paths:
                logger.info(f"    {v/1024:.0f}KB | {caminho}")
        else:
            logger.info("📦 Nenhum dado de resposta capturado.")

        bytes_reais_por_dominio = {}
        for request_id, tamanho_real in bytes_reais_por_request_id.items():
            url = url_por_request_id.get(request_id)
            if not url:
                continue
            dominio_real = urlparse(url).netloc
            bytes_reais_por_dominio[dominio_real] = bytes_reais_por_dominio.get(dominio_real, 0) + tamanho_real

        total_real_kb = sum(bytes_reais_por_request_id.values()) / 1024
        if bytes_reais_por_request_id:
            razao = (total_kb / total_real_kb) if total_real_kb else 0
            logger.info(f"📡 Total real na rede (via CDP, comprimido): {total_real_kb:.0f}KB | razão vs descomprimido: {razao:.1f}x")
            top_dominios_reais = sorted(bytes_reais_por_dominio.items(), key=lambda x: -x[1])[:8]
            breakdown_reais = ", ".join(f"{d}: {v/1024:.0f}KB" for d, v in top_dominios_reais)
            logger.info(f"📡 Top domínios por bytes reais: {breakdown_reais}")
        else:
            logger.info("📡 Nenhum dado de encodedDataLength capturado via CDP.")

        try:
            await cdp.detach()
        except Exception:
            pass

        await fechar_pagina_com_seguranca(page)

if __name__ == "__main__":
    import asyncio
    from scraper.browser import create_browser_context
    import os
    from datetime import date, timedelta
    import dotenv
    dotenv.load_dotenv()
    PROXY_SERVER = os.getenv("PROXY_SERVER", "http://gw.dataimpulse.com:823") 
    PROXY_USER = os.getenv("PROXY_USER")
    PROXY_PASS = os.getenv("PROXY_PASS")

    async def main():
        hotel_slug = os.getenv("HOTEL_SLUG")
        checkin_date = os.getenv("CHECKIN_DATE", (date.today() + timedelta(days=30)).strftime("%Y-%m-%d"))
        checkout_date = os.getenv("CHECKOUT_DATE", (date.today() + timedelta(days=31)).strftime("%Y-%m-%d"))
        qtd_adults = int(os.getenv("QTD_ADULTS", 2))
        qtd_children = int(os.getenv("QTD_CHILDREN", 0))
        qtd_rooms = int(os.getenv("QTD_ROOMS", 1))

        hotel_url = build_hotel_url(hotel_slug, checkin_date, checkout_date, qtd_adults, qtd_children, qtd_rooms)
        logger.info(f"🔗 URL do hotel: {hotel_url}")
        async with async_playwright() as p:
            context, route_stats = await create_browser_context(
                p,
                proxy_server=PROXY_SERVER,
                proxy_user=PROXY_USER,
                proxy_pass=PROXY_PASS,
            )
            scraped_data = await scrape_hotel_date(context, hotel_url)
            logger.info(f"🧮 Route stats (bloqueados/permitidos): {route_stats}")
            logger.info("💾 Salvando dados estruturados em 'resultado_booking.json'...")
            try:
                with open(f"resultado_booking_{hotel_slug}.json", "w", encoding="utf-8") as f:
                    import json
                    f.write(json.dumps(scraped_data, ensure_ascii=False, indent=2))
                    logger.info("✅ Dados salvos com sucesso.")
            except Exception as e:
                logger.error(f"❌ Falha ao salvar o arquivo: {e}")
            await context.close()
            
    asyncio.run(main())