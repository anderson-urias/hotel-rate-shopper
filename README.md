# Hotel Rate Shopper

Sistema de coleta automatizada de tarifas hoteleiras, desenvolvido
em Python, voltado ao monitoramento de preços e à análise competitiva
no setor de hotelaria.

Projeto desenvolvido no contexto da Predicta, como componente de
backend de uma aplicação SaaS voltada ao Revenue Management hoteleiro.

## Contexto e problema de negócio

Gestores de receita precisam acompanhar constantemente os preços,
as condições comerciais e a disponibilidade dos hotéis concorrentes
para orientar suas estratégias de precificação.

Esse monitoramento, quando realizado manualmente, demanda tempo
e envolve consultas repetitivas para diferentes hotéis e datas.

O Rate Shopper automatiza esse processo, permitindo solicitar
múltiplas consultas por meio de uma API e receber os resultados
de forma estruturada e incremental.

## Funcionalidades

- API REST desenvolvida com FastAPI.
- Coleta automatizada de tarifas hoteleiras.
- Consultas para múltiplas combinações de hotéis e datas.
- Processamento assíncrono com concorrência configurável.
- Extração e estruturação de informações a partir de HTML.
- Identificação de tarifas e condições comerciais.
- Envio incremental de resultados por callbacks HTTP.
- Acompanhamento do progresso das consultas.
- Tratamento de exceções e timeouts.
- Retentativas no envio de callbacks.
- Autenticação por API Key.
- Rate limiting.
- Execução local e em infraestrutura cloud.
- Configuração de otimização do consumo de banda.

## Tecnologias utilizadas

| Tecnologia | Finalidade |
|---|---|
| Python | Linguagem principal |
| FastAPI | Desenvolvimento da API REST |
| Pydantic | Validação e modelagem de dados |
| Asyncio | Processamento assíncrono e concorrência |
| Playwright (Rebrowser) | Automação de navegador |
| BeautifulSoup | Extração de informações do HTML |
| lxml | Parsing de HTML |
| HTTPX | Comunicação HTTP assíncrona |
| SlowAPI | Rate limiting |
| Docker | Conteinerização |
| Google Cloud Run | Hospedagem da API |
| Google Cloud Run Jobs | Execução dos processos de coleta |
| Google Cloud Build | Automação de build e deploy |
| Supabase | Integração com a aplicação SaaS |

## Arquitetura

O projeto separa o recebimento das requisições HTTP do processamento
das tarefas de coleta, permitindo que a API responda rapidamente
sem aguardar a conclusão de todo o scan.

```mermaid
flowchart TD
    A[Frontend SaaS - Vercel] --> B[Supabase Edge Function 1]
    B --> C[FastAPI - Cloud Run Service]
    C --> D[Cloud Run Job]
    D --> E[Orquestrador assíncrono]
    E --> F[Playwright]
    F --> G[BeautifulSoup e lxml]
    G --> H[Dados estruturados]
    H --> I[Supabase Edge Function 2]
    I --> J[Aplicação SaaS]
```

Este repositório contém a API de coleta e seu motor de processamento.
O frontend e as Edge Functions fazem parte da arquitetura mais ampla
do SaaS e não integram o núcleo deste repositório.

### Ambiente de desenvolvimento

Em ambiente local, as tarefas são executadas em background no
próprio processo da API, utilizando `asyncio.create_task()`.

Essa abordagem permite desenvolver e testar o sistema sem depender
da infraestrutura do Google Cloud.

### Ambiente de produção

Em produção, a API é executada como um Cloud Run Service e delega
o processamento das consultas a um Cloud Run Job.

Essa separação evita que o processamento de longa duração dependa
do ciclo de vida da instância responsável pela requisição HTTP.

Também permite configurar os recursos computacionais do serviço
e dos jobs de maneira independente.

## Decisões técnicas

### Processamento concorrente

Cada combinação de hotel e data representa uma tarefa independente.

O sistema utiliza `asyncio.gather()` para coordenar as tarefas e
`asyncio.Semaphore()` para limitar a quantidade de consultas
executadas simultaneamente.

O limite de concorrência é configurável por variável de ambiente,
permitindo equilibrar:

- Tempo de execução.
- Consumo de memória e CPU.
- Utilização de recursos computacionais.
- Custos de infraestrutura.

### Separação entre navegação e extração

Inicialmente, a extração das informações era realizada diretamente
por meio do Playwright.

Durante o desenvolvimento, foram identificadas inconsistências
relacionadas à perda do contexto JavaScript durante a navegação.

Para reduzir a dependência do estado da página, a arquitetura
passou a separar duas responsabilidades:

1. Playwright: navegação, carregamento da página e captura do HTML.
2. BeautifulSoup e lxml: interpretação e extração dos dados em memória.

Essa abordagem reduz a dependência do contexto JavaScript durante
a etapa de extração e facilita a manutenção das regras de parsing.

### Comunicação por callbacks

Em vez de aguardar a conclusão de todas as consultas para retornar
os resultados, o sistema envia um callback HTTP sempre que uma
combinação de hotel e data termina de ser processada.

Cada callback contém:

- Identificador do scan.
- Identificador do hotel.
- Data consultada.
- Status da consulta.
- Dados extraídos ou informações sobre a falha.
- Progresso atual.
- Quantidade total de consultas.
- Indicador de conclusão.

O envio possui um mecanismo de retentativas com backoff exponencial.

### Otimização de recursos

O projeto permite configurar a concorrência e habilitar mecanismos
de otimização do consumo de banda durante a navegação.

Essas configurações possibilitam avaliar o equilíbrio entre
desempenho, confiabilidade e custo operacional.

## Estrutura do projeto

```text
hotel-rate-shopper/
├── jobs/
│   ├── __init__.py
│   └── scan_runner.py
├── scraper/
│   ├── __init__.py
│   ├── browser.py
│   ├── extractor.py
│   └── scrape_hotel_date.py
├── utils/
│   ├── __init__.py
│   ├── auth.py
│   ├── callback.py
│   ├── logger.py
│   └── models.py
├── tests/
├── main.py
├── Dockerfile
├── cloudbuild.yaml
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```

## Instalação e execução local

### 1. Clonar o repositório

```bash
git clone https://github.com/anderson-urias/hotel-rate-shopper.git
cd hotel-rate-shopper
```

### 2. Criar o ambiente virtual

```bash
python -m venv venv
source venv/bin/activate
```

### 3. Instalar as dependências

```bash
pip install -r requirements.txt
python -m rebrowser_playwright install chromium
```

### 4. Configurar as variáveis de ambiente

```bash
cp .env.example .env
```

Preencha as configurações necessárias no arquivo `.env`.

| Variável | Descrição |
|---|---|
| `ENVIRONMENT` | Ambiente de execução: DEV ou PROD |
| `API_KEY_NAME` | Chave de autenticação da API |
| `CALLBACK_URL` | Endpoint que receberá os resultados |
| `PROXY_SERVER` | Endereço do servidor proxy |
| `PROXY_USER` | Usuário do proxy |
| `PROXY_PASS` | Senha do proxy |
| `MAX_CONCURRENT_JOBS` | Limite de consultas simultâneas |
| `OPTIMIZE_BANDWIDTH` | Habilita a otimização de banda |

As demais variáveis presentes no `.env.example` podem ser
utilizadas nas configurações e nos testes individuais de coleta.

Para executar em produção, também é necessário configurar
`GCP_PROJECT_ID`, `GCP_REGION` e `SCAN_JOB_NAME`.

### 5. Iniciar a API

```bash
python main.py
```

A documentação interativa estará disponível em:

http://localhost:8000/docs

Para receber os resultados, mantenha um receptor HTTP disponível
no endereço configurado em `CALLBACK_URL`.

## Endpoints

### GET /health

Verifica a disponibilidade da API.

Exemplo de resposta:

```json
{
  "status": "ok"
}
```

### POST /scan

Inicia um processo de coleta de tarifas.

A requisição deve conter a chave de autenticação no cabeçalho
`X-API-Key`.

Exemplo de payload:

```json
{
  "scan_id": "scan_001",
  "hotel_ids": [
    "example-hotel-1",
    "example-hotel-2"
  ],
  "target_date": [
    "2027-01-10",
    "2027-01-11"
  ],
  "qtd_adults": 2,
  "qtd_children": 0
}
```

Nesse exemplo, serão geradas quatro tarefas de coleta,
correspondentes às combinações entre dois hotéis e duas datas.

Utilize identificadores válidos de hotéis, datas futuras e fontes
para as quais a coleta automatizada esteja autorizada.

A resposta HTTP confirma o início do processamento.
Os resultados são enviados posteriormente por callbacks.

## Infraestrutura e deploy

O projeto possui um Dockerfile para construção da imagem
do serviço e um arquivo `cloudbuild.yaml` para automação
do processo de build e deploy no Google Cloud.

A arquitetura de produção utiliza:

- Cloud Run Service para disponibilização da API.
- Cloud Run Jobs para processamento das consultas.
- Cloud Build para automação do build e deploy.
- Artifact Registry para armazenamento das imagens Docker.

## Possíveis melhorias

- Ampliação da cobertura de testes automatizados.
- Implementação de testes de integração e regressão.
- Persistência distribuída do estado dos scans.
- Maior observabilidade por meio de métricas e tracing.
- Monitoramento automatizado de alterações na estrutura HTML.
- Aprimoramento dos mecanismos de recuperação de falhas.
- Internacionalização das consultas.

## Minha contribuição

O projeto foi desenvolvido colaborativamente no contexto da Predicta.

Minha principal responsabilidade foi o desenvolvimento do motor
de coleta e processamento de tarifas, incluindo:

- Desenvolvimento da API em Python e FastAPI.
- Automação de navegador e extração de dados.
- Orquestração assíncrona das consultas.
- Controle de concorrência.
- Integração por callbacks HTTP.
- Tratamento de falhas e otimização de recursos.
- Arquitetura de execução no Google Cloud.

O frontend e parte da integração com o Supabase foram desenvolvidos
em colaboração com outro integrante da equipe.

## Considerações

O projeto demonstra a aplicação de engenharia de software,
automação, integração de sistemas e processamento de dados
na resolução de um problema real de negócio.

A utilização da aplicação deve respeitar as autorizações de acesso,
os termos aplicáveis às fontes de dados e a legislação vigente.

## Autor

**Anderson Urias da Silva**

- GitHub: https://github.com/anderson-urias
- LinkedIn: https://www.linkedin.com/in/anderson-urias-da-silva/