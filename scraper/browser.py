from rebrowser_playwright.async_api import async_playwright
import os

# Retorna um contexto de navegador com ou sem proxy, dependendo dos parâmetros fornecidos.
async def create_browser_context(
    playwright,
    proxy_server=None,
    proxy_user=None,
    proxy_pass=None,
    headless=True,
):
    kwargs = {
        "user_data_dir": "/tmp/playwright",
        "headless": headless,
    }

    if proxy_server and proxy_user and proxy_pass:
        kwargs.update({
            "args": ["--disable-blink-features=AutomationControlled"],
            "locale": "pt-BR",
            "timezone_id": "America/Sao_Paulo",
            "viewport": {"width": 1366, "height": 768},
            "user_agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/138.0.0.0 Safari/537.36"
            ),
            "color_scheme": "light",
            "proxy": {
                "server": proxy_server,
                "username": proxy_user,
                "password": proxy_pass,
            },
        })

    return await playwright.chromium.launch_persistent_context(**kwargs)