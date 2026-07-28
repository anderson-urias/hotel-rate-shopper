import re
import uuid

# Domínios de terceiros (analytics, ads, trackers) que não afetam a
# geração de preço nem a avaliação de integridade do site — só inflam
# banda. Compilado uma vez, no nível do módulo, para não recompilar a
# regex a cada requisição interceptada.
BLOCKED_URL_PATTERN = re.compile(
    r"("
    # 1. Trackers de terceiros
    r"google-analytics\.com|connect\.facebook\.net|criteo\.com|hotjar\.com|"
    r"googletagmanager\.com|adsystem\.com|doubleclick\.net|ads\.linkedin\.com|"
    r"sentry\.io|clarity\.ms|datadoghq\.com|"
    # 1b. Confirmados via log de bytes por path como irrelevantes para
    # preço/disponibilidade: banner de consentimento de cookies (OneTrust)
    # e SDK de login do Google, presentes na página mas sem relação com
    # a tabela de quartos.
    r"cookielaw\.org|accounts\.google\.com|"
    # 2. Mapas e Geolocalização
    r"maps\.googleapis\.com|mapbox\.com|leaflet|"
    # 3. Pacotes pesados de JS da CDN do Booking (Capla Chunks não-essenciais)
    r"capla/static/js/async/hotel-review|"
    r"capla/static/js/async/recommended|"
    r"capla/static/js/async/map|"
    r"/static/js/ec_|/analytics|/tracking|client_events|b_stats|rum_beacon"
    r")",
    re.IGNORECASE,
)

# Apenas tipos de recurso puramente visuais/multimídia. CSS, fontes e
# scripts NUNCA entram aqui — bloqueá-los quebra a renderização e pode
# aumentar a chance de challenge, não reduzir.
BLOCKED_RESOURCE_TYPES = {"image", "media"}


def _make_route_handler(stats):
    """
    Fábrica que devolve um handler de rota com 1 parâmetro só (route) —
    o Playwright decide se chama o handler com (route) ou (route, request)
    baseado na aridade da função, então o handler não pode ganhar um
    segundo parâmetro "stats" diretamente (colide com esse mecanismo).
    Em vez disso, `stats` é capturado por closure aqui.

    `stats` é um dict compartilhado (criado em create_browser_context)
    usado só para contar quantas requisições foram bloqueadas vs
    permitidas — não dá pra saber o tamanho do que foi bloqueado
    (requisição abortada nunca gera response), só a contagem.
    """
    async def _route_handler(route):
        """
        Aborta recursos visuais (imagem/mídia) e chamadas a domínios de
        terceiros conhecidos por telemetria/publicidade, deixando passar
        tudo o mais (CSS, fontes, scripts próprios do Booking) intacto.
        """
        request = route.request

        if request.resource_type in BLOCKED_RESOURCE_TYPES:
            stats["blocked"] += 1
            await route.abort()
            return

        if request.resource_type in {"script", "fetch", "xhr", "ping"}:
            if BLOCKED_URL_PATTERN.search(request.url):
                stats["blocked"] += 1
                await route.abort()
                return

        stats["allowed"] += 1
        await route.continue_()

    return _route_handler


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
    optimize_bandwidth=None,  # ← novo: liga/desliga o bloqueio de recursos, para permitir teste A/B antes de assumir como padrão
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

    # Contador de requisições bloqueadas/permitidas pelo _route_handler,
    # exposto no retorno da função para quem chamou poder logar depois
    # (ex: scrape_hotel_date.py ou scan_runner.py). Fica com valor
    # {"blocked": 0, "allowed": 0} se optimize_bandwidth=False, já que
    # nesse caso o handler nunca é registrado.
    route_stats = {"blocked": 0, "allowed": 0}

    # Novo: bloqueio de recursos visuais e trackers de terceiros, para
    # reduzir consumo de banda do proxy. Registrado no CONTEXT (não na
    # page), para que qualquer aba nova aberta dentro dele (inclusive
    # as que scrape_hotel_date() cria) já nasça com a política ativa.
    # Fica atrás de uma flag porque ainda não foi validado se isso
    # aumenta ou não a taxa de challenge/bloqueio no seu caso — teste
    # em A/B antes de deixar True como padrão.
    if optimize_bandwidth:
        await context.route("**/*", _make_route_handler(route_stats))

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

    return context, route_stats