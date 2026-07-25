import os
from fastapi import HTTPException, Security, status
from fastapi.security.api_key import APIKeyHeader

# Define o nome do cabeçalho que o FastAPI vai procurar
API_KEY_NAME = "X-API-Key"

# auto_error=False permite que nós mesmos tratemos o erro para mandar uma mensagem personalizada
api_key_header = APIKeyHeader(name=API_KEY_NAME, auto_error=False)

VALID_API_KEY = os.getenv("API_KEY_NAME")

async def verify_api_key(api_key: str = Security(api_key_header)):
    """
    Verifica se a chave enviada no cabeçalho bate com a chave do servidor.
    Se falhar, bloqueia a requisição retornando erro 403 (Forbidden).
    """
    if api_key != VALID_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso Negado: Chave de API inválida ou ausente."
        )
    return api_key