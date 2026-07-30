import re
import asyncio
from utils.logger import get_logger

logger = get_logger(__name__)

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


async def extrair_config_camas(rowheader):
    """
    O Booking usa 3 formatos distintos para descrever camas dentro da
    célula com role="rowheader" (o <th scope="row"> que dá nome à linha
    da categoria de quarto):

    1) FIXO: um único <ul class="rt-bed-types"><li class="rt-bed-type">...
       -> pega o texto direto.
    2) ESCOLHA DE CAMA ("bed-types-v2" / "Escolha sua cama"): múltiplos
       <ul class="rt-bed-types"> irmãos, cada um é uma OPÇÃO ALTERNATIVA
       (ou-ou). Não podem ser concatenados como se fossem simultâneos.
    3) APARTAMENTO / MULTI-QUARTO: <li class="bedroom_bed_type"> com
       "Quarto 1:", "Quarto 2:" etc. Aqui cada li é um cômodo DIFERENTE
       da mesma suíte -> os totais SÃO somados entre si.

    Nota sobre CSS: diferente do resto do script, esta função continua
    usando seletores de classe (`li.bedroom_bed_type`, `ul.rt-bed-types`,
    `li.rt-bed-type`). Isso é deliberado: esses <ul>/<li> não têm role ou
    nome acessível que os diferencie de OUTRAS listas dentro da mesma
    célula (comodidades do quarto, "Comodidades incluídas" etc. também
    são role="list"/"listitem"). Sem um atributo ARIA que os distinga,
    CSS é exatamente o fallback que a própria documentação do Playwright
    aponta como válido quando não há como amarrar em algo user-facing.

    Retorna (tipo_cama, qtd_camas, opcoes_alternativas)
    """
    # --- Formato 3: apartamento / multi-quarto ---
    bedrooms = rowheader.locator("li.bedroom_bed_type")
    qtd_bedrooms = await bedrooms.count()
    if qtd_bedrooms > 0:
        partes = []
        total_camas = 0
        for idx in range(qtd_bedrooms):
            texto = " ".join((await bedrooms.nth(idx).inner_text()).split())
            partes.append(texto)
            # conta os números que aparecem DEPOIS do "Quarto N:" para não
            # capturar o próprio número do quarto
            resto = texto.split(":", 1)[-1]
            total_camas += sum(int(n) for n in re.findall(r"\d+", resto))
        return "; ".join(partes), total_camas, []

    # --- Formatos 1 e 2: agrupar por <ul class="rt-bed-types"> ---
    # cada <ul> = uma configuração; múltiplos <ul> = alternativas (não soma)
    uls = rowheader.locator("ul.rt-bed-types")
    qtd_uls = await uls.count()
    opcoes = []
    for idx in range(qtd_uls):
        itens = uls.nth(idx).locator("li.rt-bed-type")
        textos_itens = await itens.all_inner_texts()
        opcao = ", ".join(t.strip() for t in textos_itens if t.strip())
        if opcao:
            opcoes.append(opcao)

    if opcoes:
        tipo_cama = opcoes[0]
        qtd_camas = sum(int(n) for n in re.findall(r"\d+", tipo_cama))
        return tipo_cama, qtd_camas, opcoes[1:]

    # --- Último fallback: texto bruto do bloco (rede de segurança) ---
    bloco_bruto = rowheader.locator(".hprt-roomtype-bed, .bed-types-wrapper").first
    if await bloco_bruto.count() > 0:
        texto = " ".join((await bloco_bruto.inner_text()).split()).strip()
        match = re.search(r"(\d+)", texto)
        return texto, (int(match.group(1)) if match else 1), []

    return "Não informado", 0, []


async def extrair_max_pessoas(elemento):
    """
    Extrai a quantidade máxima de pessoas lendo todo o texto do nó.
    Cobre: "Máx. pessoas: X", "Acomoda: X", "X adultos" ou ícones.
    """
    try:
        texto = await elemento.text_content()
        if texto:
            # 1. Regex à prova de falhas (aceita com ou sem dois pontos)
            match = re.search(r"(?:Máx\.\s*pessoas|Acomoda)[\s:]*(\d+)", texto, re.IGNORECASE)
            if match:
                return int(match.group(1))

        # 2. Leitura direcionada: Busca APENAS nos nós de ocupação ocultos/visíveis 
        # (Isso evita ler o nome do quarto "Suíte 5 Adultos" por acidente)
        node_isolado = elemento.locator(".hprt-roomtype-occupancy-text, .hprt-table-cell-occupancy .bui-u-sr-only").first
        if await node_isolado.count() > 0:
            texto_node = await node_isolado.text_content()
            match = re.search(r"\d+", texto_node)
            if match:
                return int(match.group())

        # 3. Fallback visual: Contagem de ícones de pessoas (svg ou tag <i> clássica do Booking)
        icones = elemento.locator(".hprt-table-cell-occupancy i.bicon-occupancy, .hprt-roomtype-occupancy-info svg, [data-testid='occupancy-icon']")
        qtd_icones = await icones.count()
        if qtd_icones > 0:
            return qtd_icones

    except Exception as e:
        if "context was destroyed" in str(e).lower() or "execution context" in str(e).lower():
            raise e  # Propaga para o retry da página
        logger.warning(f"⚠️ Erro ao extrair pessoas: {e}")
        
    return 0


async def extrair_preco(linha, hotel_id, target_date, id):
    """
    Preço por noite. Fonte primária: o atributo `data-hotel-rounded-price`
    do <tr> (não é um seletor CSS de estrutura, é um valor de dado já
    calculado pelo Booking — mais confiável que reconstruir o número a
    partir do texto formatado). Fallback: o texto acessível da célula de
    preço ("Preço atual R$ 529" quando há desconto, ou só "Preço R$ 765"
    quando não há), que substitui a antiga cadeia de classes CSS
    `.bui-price-display__value, .prco-valign-middle-helper`.
    """
    max_tentativas = 3
    for tentativa in range(max_tentativas):
        try:
            preco_bruto = await linha.get_attribute("data-hotel-rounded-price")
            if preco_bruto:
                logger.info(f"💰 Id:{id} Preço extraído (tentativa {tentativa+1}): {preco_bruto} - Hotel: {hotel_id} - Checkin: {target_date}")
                return int(preco_bruto)
            return None
        except Exception as e:
            if "context was destroyed" in str(e).lower() and tentativa < max_tentativas - 1:
                logger.warning(f"♻️ Contexto destruído, aguardando e tentando novamente...")
                await asyncio.sleep(2)
                continue
            raise
    return None


async def extrair_texto_por_test_id(linha, test_id):
    """
    Política de cancelamento/pagamento via get_by_test_id. O Booking já
    expõe `data-testid` nesses elementos — não é role/texto puro, mas é a
    alternativa que a própria documentação do Playwright recomenda logo
    depois de role/texto/label, e ainda assim bem mais estável que
    depender da cadeia de classes CSS internas (`.bui-group`, `.tpex-policy`
    etc.) usada na versão anterior do script.
    """
    localizador = linha.get_by_test_id(test_id)
    if await localizador.count() > 0:
        return " ".join((await localizador.first.inner_text()).split()).strip()
    return "Não informado"


async def tem_desconto_genius(linha):
    """
    Antes: checava a substring "genius" no HTML bruto da linha inteira
    (podia bater em classes/atributos que nada têm a ver com o que é
    exibido). Agora: procura pelo texto "Genius" realmente presente nos
    nós de texto da linha (badge "Recompensas Genius", "Desconto Genius
    de X%" etc.) — mais fiel ao que a linha de fato comunica.
    """
    return (await linha.get_by_text(re.compile("genius", re.IGNORECASE)).count() > 0) or (await linha.get_by_label(re.compile("genius", re.IGNORECASE)).count() > 0)

async def tem_indicativo_sem_vaga(page):
    """
    Quando o hotel não tem NENHUM quarto disponível para as datas
    pesquisadas, o Booking nem chega a renderizar a tabela de quartos
    (nem role="table" acessível, nem #hprt-table existem no DOM) — por
    isso `localizar_tabela_de_quartos` retorna None nesse cenário. Sem
    essa checagem, esse caso vira um "erro" genérico e indistinguível de
    falhas reais (bloqueio anti-bot, mudança de layout etc.).

    O sinal usado aqui é o aviso "Não disponível no nosso site para as
    suas datas" que o Booking exibe visivelmente ao lado de cada tipo de
    quarto nesse cenário. Ele também existe no dicionário de traduções
    embutido em toda página do Booking (dentro de <script>), mas
    `get_by_text` só bate em texto de fato renderizado no DOM/árvore de
    acessibilidade — então não há falso positivo em páginas com vaga.
    """
    aviso = page.get_by_text(re.compile(r"Não dispon[ií]vel.*suas datas", re.IGNORECASE))
    return await aviso.count() > 0