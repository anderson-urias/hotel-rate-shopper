import re
from utils.logger import get_logger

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