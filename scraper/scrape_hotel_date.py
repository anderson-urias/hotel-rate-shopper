from rebrowser_playwright.async_api import async_playwright
import extractor as extractor
import asyncio
import random
import json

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

async def scrape_hotel_date(context, hotel_url) -> dict:
    """
    Raspagem de dados do hotel para uma data específica.

    Args:
        context: O contexto do navegador.
        hotel_url (str): A URL do hotel.
        target_date (str): A data alvo no formato 'YYYY-MM-DD'.
    Returns:
        dict: Um dicionário contendo os dados raspados do hotel.
    """
    page = await context.new_page()
    page.on("framenavigated", lambda frame: print(f"🔀 Navegação detectada: {frame.url}") if frame == page.main_frame else None)
    page.on("error", lambda err: print(f"❌ Erro na página: {err}"))
    page.set_default_timeout(15000)
    page.set_default_navigation_timeout(20000)

    print("🌐 Navegando até a página do hotel...")

    try:
        await page.goto(hotel_url, wait_until="domcontentloaded", timeout=20000)
        print("✅ goto completou")
        await page.wait_for_load_state("load", timeout=10000)
        print("✅ load state completou")
    except Exception as e:
        print(f"❌ Falha de navegação: {e}")
        await page.close()
        erro_json = json.dumps([{"erro": str(e)}], ensure_ascii=False, indent=2)
        await page.close()
        return erro_json, []
    
    print("⏳ Aguardando a tabela de quartos carregar...")

    # ✅ Seguro - só dorme, sem executar JS
    await asyncio.sleep(random.uniform(3, 5))
    
    tabela = await extractor.localizar_tabela_de_quartos(page)

    if tabela is None:
            if await extractor.tem_indicativo_sem_vaga(page):
                print("🚫 Hotel sem disponibilidade para as datas pesquisadas.")
                await page.close()
                sem_vaga_json = json.dumps([{"sem_vaga": True}], ensure_ascii=False, indent=2)
                return sem_vaga_json, []
            titulo = await page.title()
            print(f"❌ Nenhuma tabela de quartos encontrada. Título: {titulo!r}")
            await page.close()
            erro_json = json.dumps([{"erro": "Nenhuma tabela de quartos encontrada"}], ensure_ascii=False, indent=2)
            await page.close()
            return erro_json, []
    try:
        # a 1ª role="row" é o cabeçalho (thead); esperamos a 2ª existir,
        # ou seja, pelo menos uma linha de dados já renderizada
        await tabela.get_by_role("row").nth(1).wait_for(state="attached", timeout=15000)
    except Exception:
        # Diagnóstico: a tabela pode não aparecer por 3 motivos comuns:
        # (a) bloqueio/challenge anti-bot, (b) hotel sem disponibilidade
        # nas datas informadas, (c) layout totalmente diferente do
        # esperado. Isso evita um traceback genérico e ajuda a
        # diferenciar as causas rapidamente.
        titulo = await page.title()
        print(f"❌ Tabela não apareceu em 15s. Título da página no momento: {titulo!r}")
        corpo = await page.locator("body").inner_text()
        if any(termo in corpo.lower() for termo in ["verify", "captcha", "unusual traffic", "robot"]):
            print("   -> Indício de bloqueio/verificação anti-bot.")
        elif "no rooms" in corpo.lower() or "sem disponibilidade" in corpo.lower():
            print("   -> Indício de falta de disponibilidade para as datas informadas.")
        await page.close()
        erro_json = json.dumps([{"erro": "Tabela não apareceu em 15s"}], ensure_ascii=False, indent=2)
        await page.close()
        return erro_json, []
    
    # primeira linha (índice 0) é o cabeçalho da <thead>; o resto são
    # as linhas de dados de cada opção de quarto/tarifa
    linhas_tabela = (await tabela.get_by_role("row").all())[1:]

    dados_finais = []
    html_rows_debug = []

    quarto_atual = "Não identificado"
    tipo_cama_atual = "Não informado"
    qtd_camas_atual = 0
    opcoes_cama_atual = []
    print("🔬 Processando dados com o motor de extração baseado em locators acessíveis...")
    for i, linha in enumerate(linhas_tabela, 1):
        try:
            html_rows_debug.append(await linha.inner_html())

            # 🏨 1. Nome do Quarto e Camas — via role="rowheader"
            # (o <th scope="row"> só existe fisicamente na primeira
            # linha de cada grupo de rowspan; nas demais linhas do
            # mesmo grupo, mantemos os valores já capturados)
            rowheader = linha.get_by_role("rowheader")
            if await rowheader.count() > 0:
                nome_link = rowheader.get_by_role("link").first
                if await nome_link.count() > 0:
                    quarto_atual = (await nome_link.inner_text()).strip()
                tipo_cama_atual, qtd_camas_atual, opcoes_cama_atual = await extractor.extrair_config_camas(rowheader)

            # 👥 2. Quantidade de pessoas
            max_pessoas = await extractor.extrair_max_pessoas(linha)

            # 🥷 3. Desconto Genius
            genius = await extractor.tem_desconto_genius(linha)

            # 💰 4. Preço
            preco_inteiro = await extractor.extrair_preco(linha)

            # 🔄 5. Política de cancelamento
            politica_cancelamento = await extractor.extrair_texto_por_test_id(linha, "cancellation-subtitle")
            cancelamento_gratis = any(
                palavra in politica_cancelamento.lower()
                for palavra in ["grátis", "sem taxas", "gratuito"]
            )

            # 💳 6. Política de pagamento
            politica_pagamento = await extractor.extrair_texto_por_test_id(linha, "prepayment-subtitle")

            # 🏗️ 7. Dicionário Unificado
            opcao_quarto = {
                "opcao_id": i,
                "nome_quarto": quarto_atual,
                "quantidade_pessoas": max_pessoas,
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
            # Uma linha com estrutura inesperada não deve derrubar o
            # scrape inteiro: registramos o erro e seguimos para a próxima.
            print(f"⚠️ Falha ao processar linha {i}: {e}")
            dados_finais.append({"opcao_id": i, "erro": str(e), "nome_quarto_no_momento": quarto_atual})
            continue

    await page.close()
    dados_finais_json = json.dumps(dados_finais, ensure_ascii=False, indent=2)
    return dados_finais_json, html_rows_debug

if __name__ == "__main__":
    import asyncio
    from browser import create_browser_context
    import os
    from datetime import date, timedelta
    import dotenv
    dotenv.load_dotenv()
    PROXY_SERVER = os.getenv("PROXY_SERVER", "http://gw.dataimpulse.com:823")  # Ajuste o host e a porta de acordo com o seu painel
    PROXY_USER = os.getenv("PROXY_USER")
    PROXY_PASS = os.getenv("PROXY_PASS")

    async def main():
        hotel_slug = os.getenv("HOTEL_SLUG")  # Substitua pelo slug real do hotel
        # Para teste manual, sempre use datas futuras para evitar que o
        # Booking ignore os parâmetros por serem datas passadas.
        checkin_date = os.getenv("CHECKIN_DATE", (date.today() + timedelta(days=30)).strftime("%Y-%m-%d"))
        checkout_date = os.getenv("CHECKOUT_DATE", (date.today() + timedelta(days=31)).strftime("%Y-%m-%d"))
        qtd_adults = int(os.getenv("QTD_ADULTS", 2))
        qtd_children = int(os.getenv("QTD_CHILDREN", 0))
        qtd_rooms = int(os.getenv("QTD_ROOMS", 1))

        hotel_url = build_hotel_url(hotel_slug, checkin_date, checkout_date, qtd_adults, qtd_children, qtd_rooms)
        print(f"🔗 URL do hotel: {hotel_url}")
        async with async_playwright() as p:
            context = await create_browser_context(
                p,
                proxy_server=PROXY_SERVER,
                proxy_user=PROXY_USER,
                proxy_pass=PROXY_PASS,
            )
            scraped_data = await scrape_hotel_date(context, hotel_url, checkin_date)
            print("💾 Salvando dados estruturados em 'resultado_booking.json'...")
            try:
                with open("resultado_booking.json", "w", encoding="utf-8") as f:
                    f.write(scraped_data[0])  # Salva apenas os dados estruturados, não o debug HTML
                    print("✅ Dados salvos com sucesso.")
            except Exception as e:
                print(f"❌ Falha ao salvar o arquivo: {e}")
            await context.close()

            print("💾 Salvando HTML das linhas da tabela em 'debug_linhas_tabela.html'...")
            try:
                with open("debug_linhas_tabela.html", "w", encoding="utf-8") as f:
                    f.write("\n".join(scraped_data[1]))  # Salva o debug HTML das linhas da tabela
                    print("✅ HTML salvo com sucesso.")
            except Exception as e:
                print(f"❌ Falha ao salvar o HTML: {e}")
    asyncio.run(main())