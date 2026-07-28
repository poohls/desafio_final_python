"""
etl/gold.py
------------
Camada GOLD do pipeline de vendas.

Responsável por:
  - Ler o dataframe da camada SILVER (já limpo e padronizado)
  - Construir o modelo dimensional (fato + dimensões)
  - Construir tabelas agregadas para consumo direto de BI/dashboard
  - Construir a série temporal usada como insumo do modelo de previsão de estoque
  - Persistir tudo em um banco DuckDB (data/gold/dw_vendas.duckdb)

Convenção de nomenclatura adotada na GOLD: snake_case, nomes de negócio,
sem abreviações técnicas. Todas as chaves substitutas (surrogate keys)
terminam em "_key"; a chave da fato é "venda_id".
"""

import hashlib
import logging
import duckdb
import pandas as pd
from config.settings import GOLD_DB_PATH

logger = logging.getLogger("pipeline.gold")


# Mapeamento de estado -> região (ajustar/completar conforme os estados presentes no dataset)
REGIAO_POR_ESTADO = {
    "AC": "Norte", "AP": "Norte", "AM": "Norte", "PA": "Norte", "RO": "Norte",
    "RR": "Norte", "TO": "Norte",
    "AL": "Nordeste", "BA": "Nordeste", "CE": "Nordeste", "MA": "Nordeste",
    "PB": "Nordeste", "PE": "Nordeste", "PI": "Nordeste", "RN": "Nordeste",
    "SE": "Nordeste",
    "DF": "Centro-Oeste", "GO": "Centro-Oeste", "MT": "Centro-Oeste",
    "MS": "Centro-Oeste",
    "ES": "Sudeste", "MG": "Sudeste", "RJ": "Sudeste", "SP": "Sudeste",
    "PR": "Sul", "RS": "Sul", "SC": "Sul",
}


def _hash_pii(series: pd.Series) -> pd.Series:
    """Mascara dados sensíveis (PII) via SHA-256, preservando a possibilidade
    de contar/agrupar clientes únicos sem expor o dado real."""
    def _hash(v):
        if pd.isna(v):
            return None
        v = str(v).strip()
        if v == "" or v.lower() in ("nan", "none"):
            return None
        return hashlib.sha256(v.encode("utf-8")).hexdigest()
    return series.apply(_hash)


def _build_dim_produto(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE dim_produto AS
        SELECT
            ROW_NUMBER() OVER (ORDER BY nome_produto, tipo_produto) AS produto_key,
            nome_produto,
            tipo_produto
        FROM (
            SELECT DISTINCT
                produto AS nome_produto,
                tipo_de_produto AS tipo_produto
            FROM df
        )
    """)
    logger.info("dim_produto criada com %s linhas",
                con.execute("SELECT COUNT(*) FROM dim_produto").fetchone()[0])


def _build_dim_cliente(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> None:
    df_cli = df[["cliente", "sexo_do_cliente", "cpf_do_cliente",
                 "telefone_de_contato", "email_de_contato"]].drop_duplicates(
        subset=["cpf_do_cliente"]
    ).copy()

    df_cli["cpf_hash"] = _hash_pii(df_cli["cpf_do_cliente"])
    df_cli["telefone_hash"] = _hash_pii(df_cli["telefone_de_contato"])
    df_cli["email_hash"] = _hash_pii(df_cli["email_de_contato"])
    df_cli = df_cli.reset_index(drop=True)
    df_cli["cliente_key"] = df_cli.index + 1

    desconhecido = pd.DataFrame([{
        "cliente_key": -1, "cliente": "nao_informado", "sexo_do_cliente": "nao_informado",
        "cpf_do_cliente": None, "telefone_de_contato": None, "email_de_contato": None,
        "cpf_hash": None, "telefone_hash": None, "email_hash": None,
    }])
    df_cli = pd.concat([df_cli, desconhecido], ignore_index=True)

    con.execute("""
        CREATE OR REPLACE TABLE dim_cliente AS
        SELECT
            cliente_key,
            cliente AS nome_cliente,
            sexo_do_cliente AS sexo_cliente,
            cpf_hash,
            telefone_hash,
            email_hash
        FROM df_cli
    """)
    logger.info("dim_cliente criada com %s linhas",
                con.execute("SELECT COUNT(*) FROM dim_cliente").fetchone()[0])


def _build_dim_localidade(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> None:
    df_loc = df[["cidade", "estado"]].copy()
    # Estado nulo (ex: "Nao_informado" tratado na silver) vira categoria explícita,
    # nunca NULL solto — evita falha silenciosa de JOIN (NULL != NULL em SQL).
    df_loc["estado"] = df_loc["estado"].fillna("nao_informado")
    df_loc["cidade"] = df_loc["cidade"].fillna("nao_informado")
    df_loc = df_loc.drop_duplicates().reset_index(drop=True)
    df_loc["regiao"] = df_loc["estado"].map(REGIAO_POR_ESTADO).fillna("nao_informado")
    df_loc["localidade_key"] = df_loc.index + 1

    con.execute("""
        CREATE OR REPLACE TABLE dim_localidade AS
        SELECT localidade_key, cidade, estado, regiao
        FROM df_loc
    """)
    logger.info("dim_localidade criada com %s linhas",
                con.execute("SELECT COUNT(*) FROM dim_localidade").fetchone()[0])


def _build_dim_tempo(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> None:
    datas = pd.to_datetime(df["data_da_venda"], errors="coerce").dropna().unique()
    df_tempo = pd.DataFrame({"data_venda": pd.to_datetime(datas)}).drop_duplicates()
    df_tempo = df_tempo.sort_values("data_venda").reset_index(drop=True)

    df_tempo["data_key"] = df_tempo.index + 1
    df_tempo["ano"] = df_tempo["data_venda"].dt.year
    df_tempo["mes"] = df_tempo["data_venda"].dt.month
    df_tempo["dia"] = df_tempo["data_venda"].dt.day
    df_tempo["trimestre"] = df_tempo["data_venda"].dt.quarter
    df_tempo["dia_semana"] = df_tempo["data_venda"].dt.day_name()
    df_tempo["eh_fim_de_semana"] = df_tempo["data_venda"].dt.weekday >= 5

    linha_desconhecida = pd.DataFrame([{
        "data_venda": pd.NaT,
        "data_key": -1,
        "ano": -1, "mes": -1, "dia": -1, "trimestre": -1,
        "dia_semana": "nao_informado",
        "eh_fim_de_semana": False,
    }])
    df_tempo = pd.concat([df_tempo, linha_desconhecida], ignore_index=True)

    con.execute("""
        CREATE OR REPLACE TABLE dim_tempo AS
        SELECT
            data_key,
            data_venda,
            ano, mes, dia, trimestre,
            dia_semana,
            eh_fim_de_semana
        FROM df_tempo
    """)
    logger.info("dim_tempo criada com %s linhas",
                con.execute("SELECT COUNT(*) FROM dim_tempo").fetchone()[0])


def _build_fato_vendas(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> None:
    # DuckDB consegue enxergar o dataframe pandas "df" diretamente no FROM,
    # e as tabelas de dimensão já persistidas na conexão.
    con.execute("""
        CREATE OR REPLACE TABLE fato_vendas AS
        SELECT
            ROW_NUMBER() OVER (ORDER BY s._fonte_arquivo, s._linha_origem) AS venda_id,
            s._fonte_arquivo AS fonte_arquivo,
            s._linha_origem AS linha_origem,
            COALESCE(t.data_key, -1) AS data_key,
            p.produto_key,
            COALESCE(c.cliente_key, -1) AS cliente_key,
            l.localidade_key,
            s.quantidade_vendida,
            s.preco_unitario,
            ROUND(s.quantidade_vendida * s.preco_unitario, 2) AS valor_bruto,
            s.porcentagem_de_desconto AS percentual_desconto,
            s.status_de_desconto AS teve_desconto,
            ROUND(
                s.quantidade_vendida * s.preco_unitario * (s.porcentagem_de_desconto / 100.0), 2
            ) AS valor_desconto,
            ROUND(
                s.quantidade_vendida * s.preco_unitario
                * (1 - s.porcentagem_de_desconto / 100.0), 2
            ) AS valor_liquido,
            s.valor_do_frete AS valor_frete,
            s.item_promocional,
            s.status_da_venda AS status_venda,
            s.status_de_envio AS status_envio,
            s.tipo_de_pagamento AS tipo_pagamento,
            s.avaliacao_do_produto AS avaliacao_produto,
            s.avaliacao_informada,
            CAST(s.data_da_venda AS DATE) AS data_venda,
            CAST(s.data_da_retirada AS DATE) AS data_retirada,
            DATE_DIFF('day', CAST(s.data_da_venda AS DATE), CAST(s.data_da_retirada AS DATE)) AS dias_entrega
        FROM df s
        LEFT JOIN dim_tempo t
            ON CAST(s.data_da_venda AS DATE) = t.data_venda
        LEFT JOIN dim_produto p
            ON s.produto = p.nome_produto AND s.tipo_de_produto = p.tipo_produto
        LEFT JOIN dim_cliente c
            ON sha256(CAST(s.cpf_do_cliente AS VARCHAR)) = c.cpf_hash
        LEFT JOIN dim_localidade l
            ON COALESCE(s.cidade, 'nao_informado') = l.cidade
           AND COALESCE(s.estado, 'nao_informado') = l.estado
    """)
    logger.info("fato_vendas criada com %s linhas",
                con.execute("SELECT COUNT(*) FROM fato_vendas").fetchone()[0])


def _build_tabelas_agregadas(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE agg_vendas_mensal_produto AS
        SELECT
            t.ano, t.mes,
            p.nome_produto AS produto,
            SUM(f.quantidade_vendida) AS quantidade_total,
            SUM(f.valor_liquido) AS receita_liquida_total,
            ROUND(SUM(f.valor_liquido) / NULLIF(COUNT(f.venda_id), 0), 2) AS ticket_medio,
            ROUND(AVG(f.percentual_desconto), 2) AS taxa_desconto_media,
            ROUND(AVG(f.avaliacao_produto) FILTER (WHERE f.avaliacao_informada), 2) AS avaliacao_media
        FROM fato_vendas f
        JOIN dim_tempo t ON f.data_key = t.data_key
        JOIN dim_produto p ON f.produto_key = p.produto_key
        GROUP BY t.ano, t.mes, p.nome_produto
        ORDER BY t.ano, t.mes, p.nome_produto
    """)

    con.execute("""
        CREATE OR REPLACE TABLE agg_vendas_por_regiao AS
        SELECT
            t.ano, t.mes,
            l.estado,
            l.regiao,
            SUM(f.quantidade_vendida) AS quantidade_total,
            SUM(f.valor_liquido) AS receita_liquida_total,
            COUNT(f.venda_id) AS qtd_pedidos
        FROM fato_vendas f
        JOIN dim_tempo t ON f.data_key = t.data_key
        JOIN dim_localidade l ON f.localidade_key = l.localidade_key
        GROUP BY t.ano, t.mes, l.estado, l.regiao
        ORDER BY t.ano, t.mes, l.estado
    """)

    con.execute("""
        CREATE OR REPLACE TABLE agg_logistica AS
        SELECT
            t.ano, t.mes,
            f.status_envio,
            COUNT(f.venda_id) AS qtd_pedidos,
            ROUND(AVG(f.dias_entrega), 2) AS dias_entrega_medio,
            ROUND(AVG(f.valor_frete), 2) AS valor_frete_medio
        FROM fato_vendas f
        JOIN dim_tempo t ON f.data_key = t.data_key
        GROUP BY t.ano, t.mes, f.status_envio
        ORDER BY t.ano, t.mes, f.status_envio
    """)
    logger.info("Tabelas agregadas (agg_vendas_mensal_produto, agg_vendas_por_regiao, "
                "agg_logistica) criadas.")


def _build_serie_temporal_estoque(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE serie_temporal_estoque AS
        SELECT
            f.data_venda AS data,
            p.nome_produto AS produto,
            SUM(f.quantidade_vendida) AS quantidade_vendida,
            MAX(f.item_promocional) AS eh_promocao,
            t.dia_semana,
            t.mes,
            t.eh_fim_de_semana
        FROM fato_vendas f
        JOIN dim_produto p ON f.produto_key = p.produto_key
        JOIN dim_tempo t ON f.data_key = t.data_key
        WHERE f.data_key <> -1
        GROUP BY f.data_venda, p.nome_produto, t.dia_semana, t.mes, t.eh_fim_de_semana
        ORDER BY f.data_venda, p.nome_produto
    """)
    logger.info("serie_temporal_estoque criada com %s linhas",
                con.execute("SELECT COUNT(*) FROM serie_temporal_estoque").fetchone()[0])


def processar_gold(df_silver: pd.DataFrame) -> None:
    """Orquestra a construção completa da camada gold a partir do dataframe silver."""
    GOLD_DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    df = df_silver.copy()
    df.columns = [c.lower() for c in df.columns]

    con = duckdb.connect(str(GOLD_DB_PATH))
    try:
        con.execute("BEGIN TRANSACTION")

        _build_dim_produto(con, df)
        _build_dim_cliente(con, df)
        _build_dim_localidade(con, df)
        _build_dim_tempo(con, df)
        _build_fato_vendas(con, df)
        _build_tabelas_agregadas(con)
        _build_serie_temporal_estoque(con)

        con.execute("COMMIT")
        logger.info("Camada GOLD construída com sucesso em %s", GOLD_DB_PATH)
    except Exception:
        con.execute("ROLLBACK")
        logger.exception("Falha ao construir a camada GOLD — rollback aplicado.")
        raise
    finally:
        con.close()


if __name__ == "__main__":
    # Execução isolada para testes: espera um parquet da silver já pronto.
    logging.basicConfig(level=logging.INFO)
    from config.settings import SILVER_PATH
    df_silver = pd.read_parquet(SILVER_PATH)
    processar_gold(df_silver)
