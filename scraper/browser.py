import uuid

# Retorna um contexto de navegador persistente, com camadas de stealth
# sempre aplicadas — com ou sem proxy — e configuração isolada por sessão
# para permitir scans concorrentes sem conflito de perfil.
async def create_browser_context(
    playwright,
    proxy_server=None,
    proxy_user=None,
    proxy_pass=None,
    headless=True,
    session_id=None,
):
    # Antes: "/tmp/playwright" fixo para todas as chamadas. Isso trava a
    # mesma pasta de perfil se dois scans rodarem ao mesmo tempo (o
    # launch_persistent_context usa essa pasta como lock). Agora, cada
    # chamada usa um diretório isolado — via session_id (ex: scan_id),
    # ou um UUID gerado automaticamente se nada for passado.
    profile_dir = f"/tmp/playwright/{session_id or uuid.uuid4().hex}"

    kwargs = {
        "user_data_dir": profile_dir,
        "headless": headless,

        # Antes: só existia --disable-blink-features=AutomationControlled,
        # e só quando havia proxy. Isso deixava o navegador com o
        # infobar "Chrome is being controlled by automated software" e
        # outras flags padrão de automação visíveis para o site.
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
        ],
        # Remove a flag interna que o Chromium usa para sinalizar
        # automação (--enable-automation), que por padrão o Playwright
        # injeta sozinho e gera o infobar mencionado acima.
        "ignore_default_args": ["--enable-automation"],

        # Antes: locale, timezone, viewport, user_agent e color_scheme só
        # eram aplicados DENTRO do if de proxy — ou seja, sem proxy, o
        # contexto subia com fingerprint default do Chromium (sem
        # pt-BR, sem viewport definido). Isso é inconsistente: o
        # fingerprint deveria ser sempre coerente, com ou sem proxy.
        "locale": "pt-BR",
        "timezone_id": "America/Sao_Paulo",
        "viewport": {"width": 1366, "height": 768},
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/138.0.0.0 Safari/537.36"
        ),
        "color_scheme": "light",

        # Novo: cabeçalho Accept-Language coerente com o locale/user-agent
        # configurados acima. Sites de detecção comparam esse header com
        # o locale do navegador — divergência entre os dois é um sinal
        # clássico de automação.
        "extra_http_headers": {
            "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
        },
    }

    if proxy_server and proxy_user and proxy_pass:
        kwargs["proxy"] = {
            "server": proxy_server,
            "username": proxy_user,
            "password": proxy_pass,
        }

    context = await playwright.chromium.launch_persistent_context(**kwargs)

    # Novo: sobrescreve navigator.webdriver antes de qualquer script da
    # página rodar. add_init_script no CONTEXT (não na page) garante que
    # isso se aplique a toda page criada dentro dele, incluindo as que
    # scrape_hotel_date() abre depois.
    await context.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', {
            get: () => undefined
        });

        // Mascarar o plugins array vazio, comum em navegadores headless
        Object.defineProperty(navigator, 'plugins', {
            get: () => [1, 2, 3, 4, 5]
        });

        // Corrigir navigator.languages para bater com o locale configurado
        Object.defineProperty(navigator, 'languages', {
            get: () => ['pt-BR', 'pt', 'en-US', 'en']
        });
    """)

    return context