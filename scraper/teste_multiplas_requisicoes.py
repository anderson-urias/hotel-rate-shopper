from scrape_hotel_date import scrape_hotel_date, build_hotel_url
from browser import create_browser_context
from rebrowser_playwright.async_api import async_playwright
import asyncio
import dotenv
import os

dotenv.load_dotenv()

async def main():
    # Configurações do proxy
    PROXY_SERVER = "http://gw.dataimpulse.com:823"
    PROXY_USER = os.getenv("PROXY_USER")
    PROXY_PASS = os.getenv("PROXY_PASS")

    # Cria o contexto do navegador com proxy
    async with async_playwright() as p:
        context = await create_browser_context(
            p,
            proxy_server=PROXY_SERVER,
            proxy_user=PROXY_USER,
            proxy_pass=PROXY_PASS,
        )

        # Lista de buscas para diferentes hotéis e datas
        buscas = [
            {
                "hotel_slug": "bella-italia-centro",
                "checkin_date": "2026-12-01",
                "checkout_date": "2026-12-02",
                "qtd_adults": 2,
                "qtd_children": 0,
                "qtd_rooms": 1,
            },
            {
                "hotel_slug": "dann-inn-iguacu",
                "checkin_date": "2026-12-05",
                "checkout_date": "2026-12-06",
                "qtd_adults": 1,
                "qtd_children": 1,
                "qtd_rooms": 1,
            }
        ]

        for busca in buscas:
            hotel_url = build_hotel_url(
                busca["hotel_slug"],
                busca["checkin_date"],
                busca["checkout_date"],
                busca["qtd_adults"],
                busca["qtd_children"],
                busca["qtd_rooms"]
            )
            print(f"🔗 URL do hotel: {hotel_url}")
            
            scraped_data, html_rows_debug = await scrape_hotel_date(context, hotel_url)

            # Salva os dados raspados em um arquivo JSON
            with open(f"resultado_{busca['hotel_slug']}.json", "w", encoding="utf-8") as f:
                f.write(scraped_data)
                print(f"💾 Dados salvos em 'resultado_{busca['hotel_slug']}.json'.")

            # Salva o HTML das linhas da tabela em um arquivo separado
            with open(f"debug_linhas_tabela_{busca['hotel_slug']}.html", "w", encoding="utf-8") as f:
                f.write("\n".join(html_rows_debug))
                print(f"💾 HTML das linhas da tabela salvo em 'debug_linhas_tabela_{busca['hotel_slug']}.html'.")
        await context.close()

if __name__ == "__main__":
    asyncio.run(main())