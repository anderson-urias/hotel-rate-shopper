"""
Configuração centralizada de logging para toda a pipeline.
Garante padronização de formato, emojis e estrutura de mensagens.
"""

import logging


def setup_logger(name: str, level=logging.INFO) -> logging.Logger:
    """
    Configura um logger padronizado com formatter e handlers.
    
    Args:
        name: Nome do logger (ex: "pipeline.load.setup")
        level: Nível de log (padrão: INFO)
    
    Returns:
        Logger configurado e pronto para uso
    """
    logger = logging.getLogger(name)
    
    # Limpar handlers anteriores se existirem
    if logger.handlers:
        logger.handlers.clear()
    
    # Configurar nível
    logger.setLevel(level)
    
    # Handler para stdout (console)
    handler = logging.StreamHandler()
    handler.setLevel(level)
    
    # Formatter padronizado: timestamp | LEVEL | mensagem
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    handler.setFormatter(formatter)
    
    # Adicionar handler ao logger
    logger.addHandler(handler)
    
    # Evitar propagação para root logger (evita logs duplicados)
    logger.propagate = False
    
    return logger
