"""
etl/quality.py
--------------
Validações de qualidade e observabilidade aplicadas em cada etapa do pipeline.
Cada função retorna um dicionário de métricas e loga alertas (não interrompe o
pipeline por padrão) — a ideia é dar visibilidade contínua da saúde dos dados,
que é justamente o requisito de "observabilidade" pedido no desafio.
As métricas podem ser persistidas em log/arquivo/tabela para acompanhar a
evolução da qualidade ao longo do tempo (ex: dashboard de observabilidade).
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
import duckdb
import pandas as pd
from config.settings import GOLD_DB_PATH, SILVER_PATH, QUALITY_LOG_PATH as LOG_QUALIDADE_PATH

logger = logging.getLogger("pipeline.quality")


def _registrar_metrica(etapa: str, metricas: dict) -> None:
    """Acrescenta um registro de métricas de qualidade ao log (append-only, auditável)."""
    LOG_QUALIDADE_PATH.parent.mkdir(parents=True, exist_ok=True)
    registro = {
        "etapa": etapa,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **metricas,
    }
    with open(LOG_QUALIDADE_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, default=str, ensure_ascii=False) + "\n")


def validar_qualidade(df: pd.DataFrame, etapa: str) -> dict:
    """Validações genéricas aplicáveis a qualquer camada (bronze/silver)."""
    total_linhas = len(df)
    percentual_nulos = (df.isna().sum() / total_linhas * 100).round(2).to_dict() if total_linhas else {}
    duplicatas = int(df.duplicated().sum())

    metricas = {
        "total_linhas": total_linhas,
        "total_colunas": df.shape[1],
        "duplicatas_exatas": duplicatas,
        "percentual_nulos_por_coluna": {k: v for k, v in percentual_nulos.items() if v > 0},
    }

    if duplicatas > 0:
        logger.warning("[%s] %s duplicatas exatas encontradas.", etapa, duplicatas)
    colunas_criticas_nulas = {k: v for k, v in percentual_nulos.items() if v > 50}
    if colunas_criticas_nulas:
        logger.warning("[%s] Colunas com mais de 50%% de nulos: %s", etapa, colunas_criticas_nulas)

    logger.info("[%s] Qualidade validada: %s linhas, %s colunas, %s duplicatas.",
                etapa, total_linhas, df.shape[1], duplicatas)

    _registrar_metrica(etapa, metricas)
    return metricas


def validar_integridade_gold(caminho_db: str = None) -> dict:
    caminho_db = caminho_db or str(GOLD_DB_PATH)
    """Validações específicas da camada gold: integridade referencial e reconciliação."""
    con = duckdb.connect(caminho_db, read_only=True)
    try:
        resultados = {}

        # 1. FKs nulas na fato (indicam falha de join com alguma dimensão)
        for fk in ["data_key", "produto_key", "cliente_key", "localidade_key"]:
            n_nulos = con.execute(f"SELECT COUNT(*) FROM fato_vendas WHERE {fk} IS NULL").fetchone()[0]
            resultados[f"fato_vendas.{fk}_nulos"] = n_nulos
            if n_nulos > 0:
                logger.error("Integridade referencial quebrada: %s registros com %s nulo.", n_nulos, fk)

        # 2. Contagem de linhas por tabela (observabilidade de volume)
        tabelas = [
            "dim_produto", "dim_cliente", "dim_localidade", "dim_tempo", "fato_vendas",
            "agg_vendas_mensal_produto", "agg_vendas_por_regiao", "agg_logistica",
            "serie_temporal_estoque",
        ]
        for tabela in tabelas:
            n = con.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]
            resultados[f"{tabela}_linhas"] = n
            if n == 0:
                logger.error("Tabela %s está vazia — possível falha no pipeline.", tabela)

        # 3. Checagem de valores fora de domínio esperado
        qtd_negativa = con.execute(
            "SELECT COUNT(*) FROM fato_vendas WHERE quantidade_vendida <= 0"
        ).fetchone()[0]
        resultados["quantidade_vendida_invalida"] = qtd_negativa

        logger.info("Validação de integridade da gold concluída: %s", resultados)
        _registrar_metrica("gold", resultados)
        return resultados
    finally:
        con.close()


def reconciliar_silver_gold(df_silver: pd.DataFrame, caminho_db: str = None) -> dict:
    caminho_db = caminho_db or str(GOLD_DB_PATH)
    """Confere se métricas-chave batem entre a silver e a gold (nenhuma perda/duplicação)."""
    con = duckdb.connect(caminho_db, read_only=True)
    try:
        soma_silver = df_silver["quantidade_vendida"].sum()
        soma_gold = con.execute("SELECT SUM(quantidade_vendida) FROM fato_vendas").fetchone()[0]

        linhas_silver = len(df_silver)
        linhas_gold = con.execute("SELECT COUNT(*) FROM fato_vendas").fetchone()[0]

        resultado = {
            "soma_quantidade_silver": int(soma_silver),
            "soma_quantidade_gold": int(soma_gold),
            "reconciliacao_quantidade_ok": int(soma_silver) == int(soma_gold),
            "linhas_silver": linhas_silver,
            "linhas_gold": linhas_gold,
            "reconciliacao_linhas_ok": linhas_silver == linhas_gold,
        }

        if not resultado["reconciliacao_quantidade_ok"] or not resultado["reconciliacao_linhas_ok"]:
            logger.error("Divergência na reconciliação silver -> gold: %s", resultado)
        else:
            logger.info("Reconciliação silver -> gold OK: %s", resultado)

        _registrar_metrica("reconciliacao_silver_gold", resultado)
        return resultado
    finally:
        con.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    df_silver = pd.read_parquet(SILVER_PATH)
    validar_qualidade(df_silver, etapa="silver")
    validar_integridade_gold()
    reconciliar_silver_gold(df_silver)
