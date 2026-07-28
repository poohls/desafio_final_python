"""
ml/previsao_estoque.py
------------------------
Previsão de demanda (3 meses) e parâmetros de estoque (segurança, ponto de
reposição) a partir da tabela serie_temporal_estoque da camada GOLD.

Modelo: média histórica, validada por backtest com origem móvel contra
alternativas (média móvel, seasonal naive). Ver README/apresentação para a
justificativa — a série não tem tendência, sazonalidade nem autocorrelação
relevante, então modelos mais complexos não se justificam.
"""

import logging
import duckdb
import pandas as pd
import numpy as np

from config.settings import GOLD_DB_PATH, LEAD_TIME_DIAS, NIVEL_SERVICO_Z, HORIZONTE_PREVISAO_DIAS

logger = logging.getLogger("pipeline.ml.previsao_estoque")


def carregar_serie(caminho_db: str = None) -> pd.DataFrame:
    """Lê a serie_temporal_estoque da gold."""
    caminho_db = caminho_db or str(GOLD_DB_PATH)
    con = duckdb.connect(caminho_db, read_only=True)
    try:
        s = con.execute("SELECT data, produto, quantidade_vendida FROM serie_temporal_estoque").df()
    finally:
        con.close()
    s["data"] = pd.to_datetime(s["data"])
    return s


def backtest(serie_diaria: pd.Series, horizonte: int = HORIZONTE_PREVISAO_DIAS,
             n_cortes: int = 6) -> dict:
    """Origem móvel: treina até um corte, prevê `horizonte` dias, mede MAE.
    Repete `n_cortes` vezes. Retorna o MAE médio por método candidato."""
    serie_diaria = serie_diaria.sort_index()
    resultados = {"media_movel_30": [], "seasonal_naive_7": [], "media_historica": []}

    for k in range(n_cortes, 0, -1):
        corte = serie_diaria.index.max() - pd.Timedelta(days=horizonte * k)
        treino = serie_diaria[serie_diaria.index <= corte]
        teste = serie_diaria[(serie_diaria.index > corte) &
                              (serie_diaria.index <= corte + pd.Timedelta(days=horizonte))]
        if len(teste) == 0 or len(treino) < 60:
            continue

        real = teste.values
        prev_mm = np.repeat(treino.tail(30).mean(), len(real))
        prev_sn = np.resize(treino.tail(7).values, len(real))
        prev_mh = np.repeat(treino.mean(), len(real))

        for nome, prev in [("media_movel_30", prev_mm),
                            ("seasonal_naive_7", prev_sn),
                            ("media_historica", prev_mh)]:
            resultados[nome].append(np.mean(np.abs(real - prev)))

    return {k: float(np.mean(v)) for k, v in resultados.items() if v}


def prever_demanda_e_estoque(s: pd.DataFrame,
                              lead_time_dias: int = LEAD_TIME_DIAS,
                              nivel_servico_z: float = NIVEL_SERVICO_Z,
                              horizonte_dias: int = HORIZONTE_PREVISAO_DIAS) -> dict:
    """Para cada produto: roda o backtest, projeta a demanda mensal dos próximos
    `horizonte_dias` e calcula estoque de segurança / ponto de reposição.

    Retorna {"backtest": DataFrame, "demanda_mensal": DataFrame, "parametros_estoque": DataFrame}
    """
    ultimo = s["data"].max()
    futuro = pd.date_range(ultimo + pd.Timedelta(days=1), periods=horizonte_dias, freq="D")

    linhas_backtest, linhas_demanda, linhas_estoque = [], [], []

    for produto in sorted(s["produto"].unique()):
        hist = s[s["produto"] == produto]
        serie = hist.set_index("data")["quantidade_vendida"].asfreq("D")

        r_bt = backtest(serie, horizonte=horizonte_dias)
        melhor = min(r_bt, key=r_bt.get) if r_bt else "media_historica"
        for metodo, mae in r_bt.items():
            linhas_backtest.append({"produto": produto, "metodo": metodo, "mae": round(mae, 2),
                                     "escolhido": metodo == melhor})

        mu_dia = hist["quantidade_vendida"].mean()
        sigma_dia = hist["quantidade_vendida"].std()

        prev = pd.DataFrame({"data": futuro, "demanda_prevista": mu_dia})
        prev["ano_mes"] = prev["data"].dt.to_period("M").astype(str)
        mensal = prev.groupby("ano_mes")["demanda_prevista"].sum().round(0)
        for ano_mes, qtd in mensal.items():
            linhas_demanda.append({"produto": produto, "mes": ano_mes, "demanda_prevista": int(qtd)})

        estoque_seguranca = nivel_servico_z * sigma_dia * np.sqrt(lead_time_dias)
        ponto_reposicao = mu_dia * lead_time_dias + estoque_seguranca
        linhas_estoque.append({
            "produto": produto,
            "demanda_media_dia": round(mu_dia, 1),
            "desvio_dia": round(sigma_dia, 1),
            "estoque_seguranca": int(round(estoque_seguranca)),
            "ponto_reposicao": int(round(ponto_reposicao)),
            "necessidade_periodo": int(round(mu_dia * horizonte_dias + estoque_seguranca)),
        })

    logger.info("Previsão de demanda e estoque calculada para %s produtos.",
                s["produto"].nunique())

    return {
        "backtest": pd.DataFrame(linhas_backtest),
        "demanda_mensal": pd.DataFrame(linhas_demanda),
        "parametros_estoque": pd.DataFrame(linhas_estoque),
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    serie = carregar_serie()
    resultado = prever_demanda_e_estoque(serie)

    print("\n=== BACKTEST (MAE por método) ===")
    print(resultado["backtest"].to_string(index=False))

    print("\n=== DEMANDA PREVISTA (mensal) ===")
    print(resultado["demanda_mensal"].pivot(index="mes", columns="produto",
                                             values="demanda_prevista").to_string())

    print("\n=== PARÂMETROS DE ESTOQUE ===")
    print(resultado["parametros_estoque"].to_string(index=False))
