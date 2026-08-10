import re
from utils.logger import get_logger
import json

logger = get_logger(__name__)


# ----------------------------------------------------------------------
# FUNÇÕES ASSÍNCRONAS (Ainda dependem do Playwright para navegação/espera)
# ----------------------------------------------------------------------

async def localizar_tabela_de_quartos(page):
    candidatos_por_nome = [
        "Selecione uma categoria de quarto",
        "Tipo de quarto",
        re.compile(r"Selecione.*quarto", re.IGNORECASE),
        re.compile(r"Choose.*room", re.IGNORECASE),
    ]

    for nome in candidatos_por_nome:
        tabela = page.get_by_role("table", name=nome)
        try:
            await tabela.wait_for(state="attached", timeout=8000)
            return tabela
        except Exception:
            pass
    logger.warning("Tabela de quartos não encontrada por role+nome acessível; tentando fallback por #hprt-table")
    tabela_legada = page.locator("#hprt-table")
    try:
        await tabela_legada.wait_for(state="attached", timeout=6000)
        return tabela_legada
    except Exception:
        return None


async def tem_indicativo_sem_vaga(page):
    """
    Quando o hotel não tem NENHUM quarto disponível para as datas
    pesquisadas, o Booking nem chega a renderizar a tabela de quartos
    (nem role="table" acessível, nem #hprt-table existem no DOM).
    """
    aviso = page.get_by_text(re.compile(r"Não dispon[ií]vel.*suas datas", re.IGNORECASE))
    return await aviso.count() > 0


# ----------------------------------------------------------------------
# FUNÇÕES SÍNCRONAS (Processam tags HTML em memória via BeautifulSoup)
# ----------------------------------------------------------------------

def extrair_config_camas(rowheader):
    """
    Retorna (tipo_cama, qtd_camas, opcoes_alternativas) usando métodos do BeautifulSoup.
    """
    if not rowheader:
        return "Não informado", 0, []

    # --- Formato 3: apartamento / multi-quarto ---
    bedrooms = rowheader.select("li.bedroom_bed_type")
    if bedrooms:
        partes = []
        total_camas = 0
        for bedroom in bedrooms:
            texto = bedroom.get_text(separator=" ", strip=True)
            partes.append(texto)
            resto = texto.split(":", 1)[-1]
            total_camas += sum(int(n) for n in re.findall(r"\d+", resto))
        return "; ".join(partes), total_camas, []

    # --- Formatos 1 e 2: agrupar por <ul class="rt-bed-types"> ---
    uls = rowheader.select("ul.rt-bed-types")
    opcoes = []
    for ul in uls:
        itens = ul.select("li.rt-bed-type")
        # Pega o texto de cada <li> e junta com vírgula
        opcao = ", ".join(item.get_text(strip=True) for item in itens if item.get_text(strip=True))
        if opcao:
            opcoes.append(opcao)

    if opcoes:
        tipo_cama = opcoes[0]
        qtd_camas = sum(int(n) for n in re.findall(r"\d+", tipo_cama))
        return tipo_cama, qtd_camas, opcoes[1:]

    # --- Último fallback: texto bruto do bloco (rede de segurança) ---
    bloco_bruto = rowheader.select_one(".hprt-roomtype-bed, .bed-types-wrapper")
    if bloco_bruto:
        texto = bloco_bruto.get_text(separator=" ", strip=True)
        match = re.search(r"(\d+)", texto)
        return texto, (int(match.group(1)) if match else 1), []

    return "Não informado", 0, []


def extrair_max_pessoas(elemento):
    """
    Extrai a quantidade máxima de pessoas lendo todo o texto do nó via BeautifulSoup.
    Cobre: "Máx. pessoas: X", "Acomoda: X", "X adultos" ou ícones.
    """
    if not elemento:
        return 0

    try:
        texto = elemento.get_text(separator=" ", strip=True)
        if texto:
            # 1. Regex à prova de falhas
            match = re.search(r"(?:Máx\.\s*pessoas|Acomoda)[\s:]*(\d+)", texto, re.IGNORECASE)
            if match:
                return int(match.group(1))

        # 2. Leitura direcionada: Busca APENAS nos nós de ocupação ocultos/visíveis 
        node_isolado = elemento.select_one(".hprt-roomtype-occupancy-text, .hprt-table-cell-occupancy .bui-u-sr-only")
        if node_isolado:
            texto_node = node_isolado.get_text(separator=" ", strip=True)
            match = re.search(r"\d+", texto_node)
            if match:
                return int(match.group())

        # 3. Fallback visual: Contagem de ícones de pessoas
        icones = elemento.select(".hprt-table-cell-occupancy i.bicon-occupancy, .hprt-roomtype-occupancy-info svg, [data-testid='occupancy-icon']")
        if icones:
            return len(icones)

    except Exception as e:
        logger.warning(f"⚠️ Erro ao extrair pessoas (BeautifulSoup): {e}")
        
    return 0


def extrair_preco(linha, hotel_id, target_date, id):
    """
    Preço por noite. Fonte primária: o atributo `data-hotel-rounded-price`.
    A remoção do loop de `retry` foi feita pois no BeautifulSoup
    a destruição de contexto não ocorre (está em memória).
    """
    try:
        preco_bruto = linha.get("data-hotel-rounded-price")
        if preco_bruto:
            logger.info(f"💰 Id:{id} Preço extraído: {preco_bruto} - Hotel: {hotel_id} - Checkin: {target_date}")
            return int(preco_bruto)
        return None
    except Exception as e:
        logger.warning(f"⚠️ Erro ao extrair preco (BeautifulSoup): {e}")
        return None

def extrair_preco_bruto(linha, hotel_id, target_date, id):
    """
    Preço original (antes do desconto) — a div com classe
    .bui-price-display__original, exibida riscada quando há desconto
    aplicado (Genius ou promocional). Quando NÃO há desconto, essa div
    simplesmente não existe na linha — não é erro, é o estado normal de
    uma linha sem desconto, então o retorno é None nesse caso.

    Fonte primária: o atributo `data-strikethrough-value` (ex:
    "578.12"), valor exato calculado pelo Booking — ao contrário de
    `data-hotel-rounded-price` (usado em extrair_preco), este NÃO vem
    arredondado. Arredondamos aqui para manter o mesmo formato inteiro
    de preco_noite_reais no dict final; se precisão de centavos for
    necessária no futuro, troque round(...) por manter o float.

    Fallback: texto visível da div (ex: "R$ 1,014"), usado só se o
    atributo estiver ausente/vazio. Nesse texto a vírgula é separador
    de milhar (não decimal) — "1,014" representa 1014, não 1.014 — por
    isso removida antes do parse.
    """
    elemento = linha.select_one(".bui-price-display__original")
    if not elemento:
        logger.debug(f"ℹ️ Id:{id} Sem preço bruto (sem desconto nesta linha) - Hotel: {hotel_id} - Checkin: {target_date}")
        return None

    try:
        valor_bruto = elemento.get("data-strikethrough-value")
        if valor_bruto:
            preco_bruto = round(float(valor_bruto))
            logger.info(f"💰 Id:{id} Preço BRUTO extraído: {preco_bruto} - Hotel: {hotel_id} - Checkin: {target_date}")
            return preco_bruto

        # Fallback: parse do texto visível
        texto = " ".join(elemento.get_text(separator=" ", strip=True).split())
        texto_numerico = re.sub(r"[^\d]", "", texto.replace(",", ""))
        if texto_numerico:
            preco_bruto = int(texto_numerico)
            logger.info(f"💰 Id:{id} Preço BRUTO extraído (fallback texto): {preco_bruto} - Hotel: {hotel_id} - Checkin: {target_date}")
            return preco_bruto

        return None
    except Exception as e:
        logger.warning(f"⚠️ Id:{id} Erro ao extrair preço bruto: {e}")
        return None

def extrair_descricao_desconto(linha):
    """
    Descrição do(s) desconto(s) aplicados à linha (ex: "Early Booker
    Deal"), lida do atributo `data-deals` do elemento
    [data-component="deals-container"].

    `data-deals` é uma lista JSON (o Booking pode aplicar mais de um
    desconto simultâneo à mesma linha) — cada item tem um campo
    `b_copy` com o nome exibido do desconto. Quando há mais de um,
    concatena com "; ".

    BeautifulSoup já desfaz o escape HTML (&quot; -> ") ao ler o
    atributo via .get(...), então o valor já é JSON válido sem
    unescape manual.
    """
    container = linha.select_one('[data-component="deals-container"]')
    if not container:
        return "Não informado"

    raw = container.get("data-deals")
    if not raw:
        return "Não informado"

    try:
        deals = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("⚠️ Falha ao parsear data-deals como JSON (descrição)")
        return "Não informado"

    nomes = [d.get("b_copy") for d in deals if d.get("b_copy")]
    return "; ".join(nomes) if nomes else "Não informado"


def extrair_valor_desconto(linha):
    """
    Valor total do(s) desconto(s) em reais (soma, se houver mais de um
    na lista data-deals), a partir de `b_raw_value_user_currency` —
    valor exato, não arredondado. Existe também
    `b_raw_value_user_currency_rounded` no mesmo JSON, mas foi
    deliberadamente ignorado aqui pelo mesmo motivo de
    extrair_preco_bruto: preferir o valor exato quando disponível.

    Retorna None se não houver desconto nessa linha — mesmo padrão das
    outras funções para "não se aplica aqui" não virar erro.
    """
    container = linha.select_one('[data-component="deals-container"]')
    if not container:
        return None

    raw = container.get("data-deals")
    if not raw:
        return None

    try:
        deals = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("⚠️ Falha ao parsear data-deals como JSON (valor)")
        return None

    valores = [
        d.get("b_raw_value_user_currency")
        for d in deals
        if d.get("b_raw_value_user_currency") is not None
    ]
    if not valores:
        return None

    return round(sum(valores), 2)


def extrair_porcentagem_desconto(linha):
    """
    Porcentagem do desconto, CALCULADA a partir de dois valores já
    presentes na linha — não lida do badge "10% off" (esse vem de
    data-deals-other, é cosmético/arredondado e pode divergir do
    cálculo real por conta do arredondamento do Booking).

    Fórmula: valor_desconto_reais / preco_bruto_reais, onde:
    - preco_bruto_reais vem de data-strikethrough-value (mesmo
      atributo usado em extrair_preco_bruto)
    - valor_desconto_reais vem de extrair_valor_desconto(linha)

    Retorna None se não houver desconto ou se o preço bruto não puder
    ser lido — sem preço bruto não há base para calcular porcentagem.
    """
    valor_desconto = extrair_valor_desconto(linha)
    if valor_desconto is None:
        return None

    elemento_bruto = linha.select_one(".bui-price-display__original")
    if not elemento_bruto:
        return None

    preco_bruto_raw = elemento_bruto.get("data-strikethrough-value")
    if not preco_bruto_raw:
        return None

    try:
        preco_bruto = float(preco_bruto_raw)
    except (TypeError, ValueError):
        return None

    if preco_bruto == 0:
        return None

    return round((valor_desconto / preco_bruto), 2)

def extrair_texto_por_test_id(linha, test_id):
    """
    Política de cancelamento/pagamento via atributo `data-testid`.
    """
    localizador = linha.find(attrs={"data-testid": test_id})
    if localizador:
        return localizador.get_text(separator=" ", strip=True)
    return "Não informado"

def extrair_politica_imposto(linha):
    """
    Texto sobre impostos e taxas exibido abaixo do preço de cada linha
    (ex: "+R$ 4 em impostos e taxas" ou "Impostos e taxas incluídos").

    Sem role ou data-testid disponível — só a classe
    .prd-taxes-and-fees-under-price identifica o elemento de forma
    estável. As demais classes do elemento (ex:
    "blockuid-23603153_391842695_...") mudam por linha/renderização —
    são classes próprias, separadas por espaço, então o seletor CSS
    abaixo não é afetado por elas: bate só em
    "prd-taxes-and-fees-under-price" independente do resto.

    Retorna o texto tal como o Booking exibe (visível ao usuário),
    normalizado (sem espaços duplicados) — não deriva valor
    booleano/numérico a partir de data-cur-stage ou
    data-excl-charges-raw. Esses atributos continuam disponíveis no
    HTML caso um dia seja necessário parsear o valor numérico de forma
    mais estruturada.
    """
    elemento = linha.select_one(".prd-taxes-and-fees-under-price")
    if elemento:
        texto = elemento.get_text(separator=" ", strip=True)
        logger.info("Imposto extraido com sucesso.")
        return " ".join(texto.split())

    logger.debug("⚠️ .prd-taxes-and-fees-under-price não encontrado nesta linha — retornando 'Não informado'")
    return "Não informado"

def extrair_condicoes_pensao(linha):
    """
    Condições de pensão da linha (café da manhã, almoço e/ou jantar
    inclusos), lidas dos <li class="bui-list__item ..."> dentro do
    bloco de comodidades da linha.

    O Booking usa pelo menos dois formatos observados para esse <li>:
      1. Com `data-testid="rt-rate-breakfast-included"`, texto
         quebrado em spans aninhados (ex.: qualificação do café da
         manhã em destaque + " incluído" como texto solto ao lado)
      2. Sem data-testid, texto único cobrindo mais de uma refeição
         (ex.: "Café da manhã e jantar incluídos")

    Em vez de mapear cada data-testid individualmente (podem existir
    variações para meia-pensão/pensão completa ainda não vistas), a
    função varre todos os <li class="bui-list__item"> da linha e
    filtra pelas palavras-chave de refeição — retornando o texto
    exatamente como o Booking exibe (sem reescrever/normalizar o
    conteúdo). Se houver mais de um <li> relevante (ex.: café da manhã
    e jantar em itens separados), concatena com "; ".
    """
    palavras_chave = (
        "café da manhã", "cafe da manha",
        "almoço", "almoco",
        "jantar",
        "pensão", "pensao",
    )

    itens_relevantes = []
    for li in linha.select("li.bui-list__item"):
        texto = " ".join(li.get_text(separator=" ", strip=True).split())
        if not texto:
            continue
        if any(palavra in texto.lower() for palavra in palavras_chave):
            itens_relevantes.append(texto)

    if not itens_relevantes:
        return "Não informado"

    return "; ".join(itens_relevantes)

def tem_desconto_genius(linha):
    """
    Procura pelo texto "Genius" (case insensitive) diretamente no texto 
    da linha, ou no atributo `aria-label` de algum elemento interno.
    """
    texto_linha = linha.get_text(separator=" ", strip=True)
    
    # 1. Verifica no texto visível
    if re.search(r"genius", texto_linha, re.IGNORECASE):
        return True
        
    # 2. Verifica por aria-label (ex: badge ou ícone visualmente focado)
    badge_label = linha.find(attrs={"aria-label": re.compile(r"genius", re.IGNORECASE)})
    if badge_label:
        return True
        
    return False