"""
main.py
-------
Orquestrador central do pipeline de dados de vendas (arquitetura medalhão).
Fluxo: RAW -> BRONZE -> SILVER -> GOLD, com validações de qualidade e
observabilidade em cada transição de camada.
Uso:
    python main.py
"""

import logging
import sys
from etl.bronze import processar_bronze
from etl.silver import processar_silver
from etl.gold import processar_gold
from etl.quality import validar_qualidade, validar_integridade_gold, reconciliar_silver_gold
from config.settings import RAW_PATH, BRONZE_PATH, SILVER_PATH, GOLD_DB_PATH, PIPELINE_LOG_PATH

for _pasta in [BRONZE_PATH.parent, SILVER_PATH.parent, GOLD_DB_PATH.parent, PIPELINE_LOG_PATH.parent]:
    _pasta.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(PIPELINE_LOG_PATH, encoding="utf-8"),
    ],
)
logger = logging.getLogger("pipeline.main")


def main() -> None:

    logger.info("========== INÍCIO DO PIPELINE ==========")

    # --- BRONZE ---
    logger.info("Etapa 1/4: BRONZE — ingestão do dado bruto")
    df_bronze = processar_bronze(RAW_PATH)
    df_bronze.to_parquet(BRONZE_PATH, index=False)
    validar_qualidade(df_bronze, etapa="bronze")

    # --- SILVER ---
    logger.info("Etapa 2/4: SILVER — limpeza e padronização")
    df_silver = processar_silver(df_bronze)
    df_silver.to_parquet(SILVER_PATH, index=False)
    validar_qualidade(df_silver, etapa="silver")

    # --- GOLD ---
    logger.info("Etapa 3/4: GOLD — modelagem dimensional e agregações")
    processar_gold(df_silver)

    # --- VALIDAÇÃO FINAL ---
    logger.info("Etapa 4/4: Validação de integridade e reconciliação")
    validar_integridade_gold()
    reconciliar_silver_gold(df_silver)

    logger.info("========== PIPELINE CONCLUÍDO COM SUCESSO ==========")


if __name__ == "__main__":
    main()
