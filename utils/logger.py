import logging
import os
import sys


def setup_logging():
    """
    Configuração única de logging estruturado para toda a aplicação.
    Deve ser chamada uma vez, no início do processo (main.py e no bloco
    __main__ de scan_runner.py, quando rodado isoladamente).
    """
    log_level = os.getenv("LOG_LEVEL", "INFO").upper()

    logging.basicConfig(
        level=log_level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.StreamHandler(sys.stdout),
        ],
        force=True,  # garante que reconfigura mesmo se algo já chamou basicConfig antes
    )

    # Bibliotecas de terceiros tendem a ser muito verbosas em DEBUG/INFO;
    # sobe o nível delas especificamente para não poluir o log do projeto.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.WARNING)


def get_logger(name):
    """
    Retorna um logger nomeado por módulo — usar sempre com __name__
    no ponto de chamada, para o log identificar de onde veio.
    """
    return logging.getLogger(name)