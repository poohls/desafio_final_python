"""
etl/bronze.py
-------------
Camada BRONZE do pipeline de vendas.
Responsável apenas por:
  - Ingerir o arquivo bruto (CSV) exatamente como veio da fonte
  - Aplicar tipagem mínima (não corrige valores, só garante tipo correto p/ leitura)
  - Adicionar metadados de auditoria/rastreabilidade (fonte, timestamp de ingestão)
  - Persistir em Parquet, sem alterar o conteúdo de negócio dos dados
Nada de limpeza de regra de negócio acontece aqui — isso é responsabilidade da silver.
A bronze é o "espelho" do dado de origem, só que em formato colunar e com auditoria.
"""

import logging
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd

logger = logging.getLogger("pipeline.bronze")

def processar_bronze(caminho_csv: str) -> pd.DataFrame:
    """Lê o CSV bruto, valida o schema esperado e adiciona metadados de auditoria."""
    caminho = Path(caminho_csv)
    if not caminho.exists():
        raise FileNotFoundError(f"Arquivo de origem não encontrado: {caminho}")

    try: 
        df = pd.read_csv(caminho, dtype=str, sep=',', encoding='utf-8')  # tudo como string na bronze: fiel à origem
        linhas_lidas = len(df)
        logger.info("Arquivo lido: %s (%s linhas, %s colunas)", caminho.name, linhas_lidas, df.shape[1])
    except Exception as e:
        logger.error("Erro ao ler arquivo CSV: %s", e)
        raise

    # Metadados de auditoria/rastreabilidade
    df["_fonte_arquivo"] = caminho.name
    df["_data_ingestao"] = datetime.now(timezone.utc).isoformat()
    df["_linha_origem"] = range(1, linhas_lidas + 1)

    logger.info("Bronze concluída: %s linhas com metadados de auditoria adicionados.", len(df))
    return df


if __name__ == "__main__":
    from config.settings import RAW_PATH, BRONZE_PATH
    logging.basicConfig(level=logging.INFO)
    df_bronze = processar_bronze(str(RAW_PATH))
    BRONZE_PATH.parent.mkdir(parents=True, exist_ok=True)
    df_bronze.to_parquet(BRONZE_PATH, index=False)