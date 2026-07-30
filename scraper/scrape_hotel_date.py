from rebrowser_playwright.async_api import async_playwright
from scraper.extractor import localizar_tabela_de_quartos, tem_indicativo_sem_vaga, extrair_config_camas, extrair_max_pessoas, tem_desconto_genius, extrair_preco, extrair_texto_por_test_id
import asyncio
import random
from urllib.parse import urlparse
from utils.logger import get_logger

logger = get_logger(__name__)

def build_hotel_url(hotel_slug, checkin_date, checkout_date, qtd_adults, qtd_children, qtd_rooms) -> str:
    """
    Constrói a URL do hotel com base no ID do hotel e nas datas de check-in e check-out.

    Args:
        hotel_slug (str): O slug do hotel.
        checkin_date (str): A data de check-in no formato 'YYYY-MM-DD'.
        checkout_date (str): A data de check-out no formato 'YYYY-MM-DD'.
        qtd_adults (int): A quantidade de adultos.
        qtd_children (int): A quantidade de crianças.
        qtd_rooms (int): A quantidade de quartos.
    Returns:
        str: A URL completa do hotel.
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

async def scrape_hotel_date(context, hotel_url, hotel_id, target_date) -> dict:
    """
    Raspagem de dados do hotel para uma data específica.
    """
    await context.clear_cookies()
    page = await context.new_page()

    bytes_por_tipo = {}
    bytes_por_dominio = {}
    bytes_por_path = {}

    # Sessão CDP só pra capturar o tamanho REAL trafegado na rede
    # (encodedDataLength = bytes comprimidos, o que o proxy de fato cobra).
    # É paralelo ao page.on("response") abaixo, que mede o corpo já
    # descomprimido (útil pra saber o "peso lógico", mas não o custo real).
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

    # ✅ CORREÇÃO 1: Tornamos a função assíncrona para ler o body caso o content-length não exista
    async def track_response_size(response):
        try:
            tipo = response.request.resource_type
            content_length = response.headers.get("content-length")
            
            if content_length:
                tamanho = int(content_length)
            else:
                # Se não houver header content-length (comum em HTTP/2), lê o tamanho do buffer
                body = await response.body()
                tamanho = len(body)

            bytes_por_tipo[tipo] = bytes_por_tipo.get(tipo, 0) + tamanho

            parsed = urlparse(response.url)
            dominio = parsed.netloc
            bytes_por_dominio[dominio] = bytes_por_dominio.get(dominio, 0) + tamanho

            caminho_completo = f"{dominio}{parsed.path}"
            bytes_por_path[caminho_completo] = bytes_por_path.get(caminho_completo, 0) + tamanho
        except Exception:
            pass  # evita que erros no cálculo interrompam a navegação

    page.on("response", track_response_size)
    page.on("framenavigated", lambda frame: logger.warning(f"🔀 Navegação detectada: {frame.url}") if frame == page.main_frame else None)
    page.on("error", lambda err: logger.error(f"❌ Erro na página: {err} - URL atual: {page.url}"))
    page.set_default_timeout(15000)
    page.set_default_navigation_timeout(60000)

    # ✅ CORREÇÃO 2: Todo o fluxo roda dentro do 'try' para o 'finally' GARANTIR a exibição do log
    try:
        logger.info("🌐 Navegando até a página do hotel...")

        try:
            await page.goto(hotel_url, wait_until="domcontentloaded", timeout=60000)
            logger.info("✅ goto completou")
            #await page.wait_for_load_state("load", timeout=60000)
            #logger.info("✅ load state completou")
        except Exception as e:
            logger.error(f"❌ Falha de navegação: {e}, URL: {hotel_url}")
            return [{"erro": str(e)}]
        
        logger.info("⏳ Verificando se há redirecionamento de challenge (chal_t + force_referer)...")

        try:
            # wait_until="commit" -> Resolve INSTANTANEAMENTE no momento em que a URL muda!
            await page.wait_for_url(
                lambda url: "chal_t" in url and "force_referer" in url,
                wait_until="commit", 
                timeout=10000  # Aumentamos para 10s para dar margem
            )
            logger.info(f"🔀 Redirecionamento anti-bot 'chal_t' detectado e absorvido! URL: {page.url}")
        except Exception:
            # Captura qualquer timeout sem quebrar ou pular para o finally
            logger.info(f"ℹ️ Seguiu sem aguardar novo challenge. URL atual: {page.url}")
        
        tabela = await localizar_tabela_de_quartos(page)

        if tabela is None:
            if await tem_indicativo_sem_vaga(page):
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
        
        linhas_tabela = (await tabela.get_by_role("row").all())[1:]

        dados_finais = []
        html_rows_debug = []

        # Estado mantido entre linhas com rowspan
        quarto_atual = "Não identificado"
        tipo_cama_atual = "Não informado"
        qtd_camas_atual = 0
        opcoes_cama_atual = []

        logger.info("🔬 Processando dados com o motor de extração...")

        # Lógica para congelar a extração e impedir destruição de contexto

        try:
            logger.info("❄️ Congelando o DOM e abortando scripts pendentes...")

            # 1. Para de baixar qualquer nova requisição (corta o peso da rede)
            # Precisa ser uma função async (não lambda) — o Playwright só dá
            # await no retorno do handler quando ele é reconhecido como
            # async def; uma lambda que chama route.abort() sem await deixa
            # a corotina pendurada e o abort nunca executa de fato (mesmo
            # padrão async já usado em browser.py, _make_route_handler).
            async def _abort_tudo(route):
                await route.abort()

            await page.route("**/*", _abort_tudo)

            # 2. Executa 'window.stop()' no navegador para cancelar o carregamento do React
            await page.evaluate("window.stop()")

            # 3. Trava qualquer script de tentar redirecionar a URL
            await page.evaluate("""
                window.onbeforeunload = function() { return "Bloqueado"; };
                window.location.replace = function() {};
                window.location.assign = function() {};
            """)
        except Exception as e:
            logger.warning(f"Aviso ao tentar congelar a página: {e}")

        for i, linha in enumerate(linhas_tabela, 1):
            try:
                html_rows_debug.append(await linha.inner_html())

                rowheader = linha.get_by_role("rowheader")
                if await rowheader.count() > 0:

                    # Zera a ocupação ao entrar em um quarto NOVO
                    max_pessoas_atual = 0

                    # 1. Nome do Quarto
                    nome_link = rowheader.get_by_role("link").first
                    if await nome_link.count() > 0:
                        quarto_atual = (await nome_link.inner_text()).strip()
                    
                    # 2. Configuração de Camas
                    tipo_cama_atual, qtd_camas_atual, opcoes_cama_atual = await extrair_config_camas(rowheader)

                    # 3. Ocupação / Max Pessoas (Extraído do ROWHEADER quando presente)
                    max_pessoas_extraido = await extrair_max_pessoas(rowheader)

                    if max_pessoas_extraido == 0:
                        max_pessoas_extraido = await extrair_max_pessoas(linha)

                    if max_pessoas_extraido > 0:
                        max_pessoas_atual = max_pessoas_extraido
                else:
                    # Se a linha não tem rowheader, verifica se há ocupação solta na linha (fallback)
                    max_pessoas_linha = await extrair_max_pessoas(linha)
                    if max_pessoas_linha > 0:
                        max_pessoas_atual = max_pessoas_linha

                genius = await tem_desconto_genius(linha)
                preco_inteiro = await extrair_preco(linha, hotel_id, target_date, id=i)

                politica_cancelamento = await extrair_texto_por_test_id(linha, "cancellation-subtitle")
                cancelamento_gratis = any(
                    palavra in politica_cancelamento.lower()
                    for palavra in ["grátis", "sem taxas", "gratuito"]
                )

                politica_pagamento = await extrair_texto_por_test_id(linha, "prepayment-subtitle")

                opcao_quarto = {
                    "opcao_id": i,
                    "nome_quarto": quarto_atual,
                    "quantidade_pessoas": max_pessoas_atual,  
                    "quantidade_camas": qtd_camas_atual,
                    "tipo_cama": tipo_cama_atual,
                    "opcoes_cama_alternativas": opcoes_cama_atual,
                    "tem_desconto_genius": genius,
                    "preco_noite_reais": preco_inteiro,
                    "tem_politica_cancelamento": politica_cancelamento,
                    "cancelamento_gratis": cancelamento_gratis,
                    "politica_pagamento": politica_pagamento,
                }

                dados_finais.append(opcao_quarto)

            except Exception as e:
                if "context was destroyed" in str(e).lower() or "execution context" in str(e).lower():
                    raise e
                
                logger.error(f"⚠️ Falha ao processar linha {i}: {e}")
                dados_finais.append({"opcao_id": i, "erro": str(e), "nome_quarto_no_momento": quarto_atual})
                continue

        return dados_finais

    finally:
        # ✅ GARANTIA: Este bloco SEMPRE será executado e fechará a página com segurança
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

        # Total real (comprimido) via CDP — o número que de fato bate com o
        # que o proxy cobra, diferente do total acima (que descomprime tudo
        # que cai no fallback response.body()).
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
    PROXY_SERVER = os.getenv("PROXY_SERVER", "http://gw.dataimpulse.com:823")  # Ajuste o host e a porta de acordo com o seu painel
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
            
            logger.info("💾 Salvando HTML das linhas da tabela em 'debug_linhas_tabela.html'...")
            try:
                with open(f"debug_linhas_tabela_{hotel_slug}.html", "w", encoding="utf-8") as f:
                    f.write("\n".join(scraped_data[1]))
                    logger.info("✅ HTML salvo com sucesso.")
            except Exception as e:
                logger.error(f"❌ Falha ao salvar o HTML: {e}")
            
    asyncio.run(main())