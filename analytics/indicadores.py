"""
analytics/indicadores.py
------------------------
Camada analítica de consumo: calcula os principais KPIs de negócio a partir
da GOLD e gera as visualizações que alimentam a apresentação/dashboard.

Consome diretamente as tabelas já agregadas na gold (agg_vendas_mensal_produto,
agg_vendas_por_regiao, agg_logistica) — não recalcula nada que a gold já
disponibiliza, só formata para consumo (gráfico/relatório).

Saídas:
  - reports/kpis_resumo.json      -> KPIs gerais para citar na apresentação
  - reports/figuras/*.png         -> gráficos prontos para os slides/dashboard
"""

import json
import logging
from pathlib import Path
import sys

# O Python coloca a pasta do script (analytics/) no sys.path quando o arquivo é
# executado diretamente, e não a raiz do projeto. Sem isso, "from ml..." não é
# encontrado. Mesmo problema resolvido no bootstrap do dashboard.py.
RAIZ_PROJETO = Path(__file__).resolve().parent.parent
if str(RAIZ_PROJETO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROJETO))

import duckdb
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
import pandas as pd

from ml.previsao_estoque import carregar_serie, prever_demanda_e_estoque

logger = logging.getLogger("analytics.indicadores")

GOLD_DB_PATH = "data/gold/dw_vendas.duckdb"
PASTA_FIGURAS = Path("reports/figuras")
PASTA_KPIS = Path("reports")

# --- Identidade visual: mesma paleta usada no dashboard Streamlit e nos
# slides da apresentação (apresentacao.pptx), para que os três artefatos
# (dashboard, slides, figuras estáticas) leiam como uma única solução. ---
COR_AZUL = "#4F8DF7"
COR_AZUL_CLARO = "#9BB6E8"
COR_AZUL_CLARO2 = "#C9D3E8"
COR_AMBAR = "#F7A64F"
COR_VERDE = "#5FD3A6"
COR_ROSA = "#FF6B8A"
COR_ROXO = "#C77DFF"
COR_TINTA = "#1B2340"    # títulos e rótulos de dados
COR_MUTED = "#6B7590"    # eixos e legendas
COR_GRADE = "#E8ECF5"    # linhas de grade

PALETA_CATEGORICA = [COR_AZUL, COR_AMBAR, COR_VERDE, COR_ROXO, COR_ROSA]

# Carlito é metricamente compatível com Calibri (fonte usada nos slides),
# então os rótulos dos gráficos ficam com a mesma "voz" tipográfica do deck.
for _fonte in fm.findSystemFonts():
    if "carlito" in _fonte.lower():
        fm.fontManager.addfont(_fonte)

plt.rcParams.update({
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "savefig.facecolor": "white",
    "font.family": "sans-serif",
    "font.sans-serif": ["Carlito", "Calibri", "Arial", "DejaVu Sans"],
    "text.color": COR_TINTA,
    "axes.edgecolor": COR_GRADE,
    "axes.labelcolor": COR_MUTED,
    "axes.titlecolor": COR_TINTA,
    "axes.titlesize": 15,
    "axes.titleweight": "bold",
    "axes.labelsize": 11,
    "xtick.color": COR_MUTED,
    "ytick.color": COR_MUTED,
    "xtick.labelsize": 10,
    "ytick.labelsize": 10,
    "axes.grid": True,
    "axes.grid.axis": "y",
    "grid.color": COR_GRADE,
    "grid.linewidth": 1.0,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.spines.left": False,
    "legend.frameon": False,
    "legend.fontsize": 10,
})


def _sem_grade_x(ax):
    """Remove a grade do eixo X (mantém só as linhas horizontais, como no dashboard)."""
    ax.grid(axis="x", visible=False)
    ax.tick_params(axis="both", length=0)


def _conectar():
    return duckdb.connect(GOLD_DB_PATH, read_only=True)


def calcular_kpis_gerais(con) -> dict:
    """KPIs de alto nível, para abrir a apresentação/dashboard."""
    row = con.execute("""
        SELECT
            COUNT(*) AS total_vendas,
            SUM(valor_liquido) AS receita_liquida_total,
            SUM(quantidade_vendida) AS unidades_vendidas,
            ROUND(AVG(valor_liquido), 2) AS ticket_medio,
            ROUND(AVG(dias_entrega), 2) AS dias_entrega_medio,
            ROUND(100.0 * SUM(CASE WHEN status_venda = 'Cancelada' THEN 1 ELSE 0 END) / COUNT(*), 2) AS taxa_cancelamento,
            ROUND(AVG(avaliacao_produto) FILTER (WHERE avaliacao_informada), 2) AS avaliacao_media_geral
        FROM fato_vendas
    """).fetchone()

    colunas = ["total_vendas", "receita_liquida_total", "unidades_vendidas",
               "ticket_medio", "dias_entrega_medio", "taxa_cancelamento",
               "avaliacao_media_geral"]
    kpis = dict(zip(colunas, row))
    logger.info("KPIs gerais calculados: %s", kpis)
    return kpis


def grafico_receita_mensal(con) -> Path:
    """Evolução da receita líquida mês a mês, por produto (linha)."""
    df = con.execute("""
        SELECT ano, mes, produto, receita_liquida_total
        FROM agg_vendas_mensal_produto
        ORDER BY ano, mes
    """).df()
    df["periodo"] = pd.to_datetime(df["ano"].astype(str) + "-" + df["mes"].astype(str).str.zfill(2) + "-01")

    fig, ax = plt.subplots(figsize=(10, 5))
    for produto, cor in zip(sorted(df["produto"].unique()), PALETA_CATEGORICA):
        sub = df[df["produto"] == produto]
        ax.plot(sub["periodo"], sub["receita_liquida_total"], label=produto,
                color=cor, linewidth=2.2, marker="o", markersize=3)
    ax.set_title("Evolução da receita líquida mensal por produto")
    ax.set_xlabel(None)
    ax.set_ylabel("Receita líquida (R$)")
    ax.legend(title=None, ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.12))
    _sem_grade_x(ax)
    fig.tight_layout()

    caminho = PASTA_FIGURAS / "receita_mensal_por_produto.png"
    fig.savefig(caminho, dpi=150)
    plt.close(fig)
    return caminho


def grafico_receita_por_regiao(con) -> Path:
    """Receita total acumulada por região (barra vertical)."""
    df = con.execute("""
        SELECT regiao, SUM(receita_liquida_total) AS receita_total
        FROM agg_vendas_por_regiao
        GROUP BY regiao
        ORDER BY receita_total DESC
    """).df()

    fig, ax = plt.subplots(figsize=(8, 5))
    barras = ax.bar(df["regiao"], df["receita_total"] / 1_000_000, color=COR_AZUL, width=0.6)
    ax.bar_label(barras, fmt="%.1f", padding=4, fontsize=10, color=COR_TINTA)
    ax.set_title("Receita líquida total por região")
    ax.set_xlabel(None)
    ax.set_ylabel("Receita líquida (R$ milhões)")
    _sem_grade_x(ax)
    fig.tight_layout()

    caminho = PASTA_FIGURAS / "receita_por_regiao.png"
    fig.savefig(caminho, dpi=150)
    plt.close(fig)
    return caminho


def grafico_participacao_produto(con) -> Path:
    """Participação de cada produto na quantidade total vendida (rosca)."""
    df = con.execute("""
        SELECT produto, SUM(quantidade_total) AS quantidade
        FROM agg_vendas_mensal_produto
        GROUP BY produto
    """).df()

    fig, ax = plt.subplots(figsize=(6.5, 6.5))
    wedges, _, autotexts = ax.pie(
        df["quantidade"], labels=None, autopct="%1.1f%%", pctdistance=0.8,
        startangle=90, counterclock=False, wedgeprops=dict(width=0.42, edgecolor="white", linewidth=2),
        colors=PALETA_CATEGORICA, textprops=dict(color="white", fontsize=11, fontweight="bold"),
    )
    ax.legend(wedges, df["produto"], loc="upper center", bbox_to_anchor=(0.5, 0.02), ncol=3)
    ax.set_title("Participação por produto (unidades vendidas)")
    fig.tight_layout()

    caminho = PASTA_FIGURAS / "participacao_produto.png"
    fig.savefig(caminho, dpi=150)
    plt.close(fig)
    return caminho


def grafico_logistica_status_envio(con) -> Path:
    """Tempo médio de entrega por status de envio (barra)."""
    df = con.execute("""
        SELECT status_envio, ROUND(AVG(dias_entrega_medio), 2) AS dias_entrega_medio
        FROM agg_logistica
        GROUP BY status_envio
        ORDER BY dias_entrega_medio DESC
    """).df()

    fig, ax = plt.subplots(figsize=(8.5, 5))
    barras = ax.bar(df["status_envio"], df["dias_entrega_medio"], color=COR_AMBAR, width=0.6)
    ax.bar_label(barras, fmt="%.1f", padding=4, fontsize=10, color=COR_TINTA)
    ax.set_title("Tempo médio de entrega por status de envio")
    ax.set_xlabel(None)
    ax.set_ylabel("Dias médios de entrega")
    _sem_grade_x(ax)
    fig.tight_layout()

    caminho = PASTA_FIGURAS / "logistica_dias_entrega.png"
    fig.savefig(caminho, dpi=150)
    plt.close(fig)
    return caminho


def grafico_desconto_vs_avaliacao(con) -> Path:
    """Relação entre taxa média de desconto e avaliação média, por produto/mês (dispersão)."""
    df = con.execute("""
        SELECT produto, taxa_desconto_media, avaliacao_media
        FROM agg_vendas_mensal_produto
        WHERE avaliacao_media IS NOT NULL
    """).df()

    fig, ax = plt.subplots(figsize=(8, 5))
    for produto, cor in zip(sorted(df["produto"].unique()), PALETA_CATEGORICA):
        sub = df[df["produto"] == produto]
        ax.scatter(sub["taxa_desconto_media"], sub["avaliacao_media"],
                   label=produto, color=cor, s=60, alpha=0.85, edgecolor="white", linewidth=0.5)
    ax.set_title("Taxa de desconto média vs. avaliação média (por produto/mês)")
    ax.set_xlabel("Taxa de desconto média (%)")
    ax.set_ylabel("Avaliação média")
    ax.legend(title=None, ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.12))
    _sem_grade_x(ax)
    fig.tight_layout()

    caminho = PASTA_FIGURAS / "desconto_vs_avaliacao.png"
    fig.savefig(caminho, dpi=150)
    plt.close(fig)
    return caminho


def grafico_receita_por_regiao_horizontal(con) -> Path:
    """Receita líquida total por região, em barra horizontal ordenada (visão executiva,
    mesmo recorte usado no slide de Visualizações Analíticas da apresentação)."""
    df = con.execute("""
        SELECT l.regiao, SUM(f.valor_liquido) AS receita_total
        FROM fato_vendas f
        JOIN dim_localidade l ON f.localidade_key = l.localidade_key
        GROUP BY l.regiao
        ORDER BY receita_total ASC
    """).df()
    df["receita_milhoes"] = df["receita_total"] / 1_000_000

    fig, ax = plt.subplots(figsize=(9, 5))
    barras = ax.barh(df["regiao"], df["receita_milhoes"], color=COR_AZUL, height=0.6)
    ax.bar_label(barras, fmt="%.1f", padding=4, fontsize=10, color=COR_TINTA)
    ax.set_title("Receita líquida por região")
    ax.set_xlabel("Receita líquida (R$ milhões)")
    ax.set_ylabel(None)
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x", visible=True)
    ax.tick_params(axis="both", length=0)
    fig.tight_layout()

    caminho = PASTA_FIGURAS / "receita_por_regiao_horizontal.png"
    fig.savefig(caminho, dpi=150)
    plt.close(fig)
    return caminho


def grafico_volume_por_faixa_desconto(con) -> Path:
    """Quantidade média por pedido em cada faixa de desconto — evidencia se o
    desconto está de fato gerando volume adicional (mesmo achado do slide
    'Achado: o desconto não gera volume' da apresentação)."""
    df = con.execute("""
        SELECT
            CASE
                WHEN percentual_desconto = 0  THEN '0%'
                WHEN percentual_desconto < 10 THEN '1-9%'
                WHEN percentual_desconto < 20 THEN '10-19%'
                ELSE '20%+'
            END AS faixa_desconto,
            SUM(quantidade_vendida) AS quantidade_total,
            COUNT(venda_id) AS qtd_pedidos
        FROM fato_vendas
        GROUP BY 1
    """).df()
    ordem = ["0%", "1-9%", "10-19%", "20%+"]
    df["faixa_desconto"] = pd.Categorical(df["faixa_desconto"], categories=ordem, ordered=True)
    df = df.sort_values("faixa_desconto")
    df["qtd_media_pedido"] = df["quantidade_total"] / df["qtd_pedidos"]

    fig, ax = plt.subplots(figsize=(8, 5))
    ax.plot(df["faixa_desconto"].astype(str), df["qtd_media_pedido"],
            color=COR_AMBAR, linewidth=2.8, marker="o", markersize=8,
            markerfacecolor=COR_AMBAR, markeredgecolor="white", markeredgewidth=1.5)
    for x, y in zip(df["faixa_desconto"].astype(str), df["qtd_media_pedido"]):
        ax.annotate(f"{y:.3f}", (x, y), textcoords="offset points", xytext=(0, 12),
                    ha="center", fontsize=10, color=COR_TINTA)
    ax.set_title("Volume por faixa de desconto")
    ax.set_xlabel("Faixa de desconto")
    ax.set_ylabel("Unidades por pedido")
    ax.set_ylim(df["qtd_media_pedido"].min() - 0.02, df["qtd_media_pedido"].max() + 0.03)
    _sem_grade_x(ax)
    fig.tight_layout()

    caminho = PASTA_FIGURAS / "volume_por_faixa_desconto.png"
    fig.savefig(caminho, dpi=150)
    plt.close(fig)
    return caminho


def grafico_backtest_modelos(resultado_previsao: dict) -> Path:
    """Compara o MAE de cada método candidato por produto — a evidência de que
    a média histórica foi escolhida por validação, não por padrão (mesmo
    gráfico do slide 'Modelo de previsão de estoque'). Recebe o dicionário
    retornado por ml.previsao_estoque.prever_demanda_e_estoque."""
    df = resultado_previsao["backtest"]
    produtos = sorted(df["produto"].unique())
    metodos = ["media_historica", "media_movel_30", "seasonal_naive_7"]
    rotulos = {"media_historica": "Média histórica", "media_movel_30": "Média móvel 30",
               "seasonal_naive_7": "Seasonal naive 7"}
    cores = {"media_historica": COR_AZUL, "media_movel_30": COR_AZUL_CLARO,
             "seasonal_naive_7": COR_AZUL_CLARO2}

    largura = 0.25
    x = range(len(produtos))
    fig, ax = plt.subplots(figsize=(9, 5))
    for i, metodo in enumerate(metodos):
        valores = [df[(df["produto"] == p) & (df["metodo"] == metodo)]["mae"].iloc[0] for p in produtos]
        pos = [xi + (i - 1) * largura for xi in x]
        barras = ax.bar(pos, valores, width=largura, label=rotulos[metodo], color=cores[metodo])
        ax.bar_label(barras, fmt="%.1f", fontsize=8, padding=2, color=COR_TINTA)
    ax.set_xticks(list(x))
    ax.set_xticklabels(produtos)
    ax.set_title("Erro médio absoluto (MAE) por método — menor é melhor")
    ax.set_xlabel(None)
    ax.set_ylabel("MAE (unidades/dia)")
    ax.legend(title=None, ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.12))
    _sem_grade_x(ax)
    fig.tight_layout()

    caminho = PASTA_FIGURAS / "backtest_modelos.png"
    fig.savefig(caminho, dpi=150)
    plt.close(fig)
    return caminho


def grafico_previsao_3_meses(resultado_previsao: dict) -> Path:
    """Demanda prevista por produto nos próximos 3 meses (mesmo gráfico do
    slide 'Demanda prevista para os próximos 3 meses'). Recebe o dicionário
    retornado por ml.previsao_estoque.prever_demanda_e_estoque."""
    df = resultado_previsao["demanda_mensal"]
    meses = sorted(df["mes"].unique())
    produtos = sorted(df["produto"].unique())

    largura = 0.25
    x = range(len(meses))
    fig, ax = plt.subplots(figsize=(9, 5))
    for i, (produto, cor) in enumerate(zip(produtos, PALETA_CATEGORICA)):
        valores = [df[(df["produto"] == produto) & (df["mes"] == m)]["demanda_prevista"].iloc[0] for m in meses]
        pos = [xi + (i - 1) * largura for xi in x]
        barras = ax.bar(pos, valores, width=largura, label=produto, color=cor)
        ax.bar_label(barras, fmt="%.0f", fontsize=8, padding=2, color=COR_TINTA)
    ax.set_xticks(list(x))
    ax.set_xticklabels(meses)
    ax.set_title("Demanda prevista — próximos 3 meses")
    ax.set_xlabel(None)
    ax.set_ylabel("Unidades previstas")
    ax.legend(title=None, ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.12))
    _sem_grade_x(ax)
    fig.tight_layout()

    caminho = PASTA_FIGURAS / "previsao_3_meses.png"
    fig.savefig(caminho, dpi=150)
    plt.close(fig)
    return caminho


def gerar_indicadores() -> dict:
    """Ponto de entrada: calcula KPIs e gera todas as figuras analíticas."""
    PASTA_FIGURAS.mkdir(parents=True, exist_ok=True)
    PASTA_KPIS.mkdir(parents=True, exist_ok=True)

    con = _conectar()
    try:
        kpis = calcular_kpis_gerais(con)
        resultado_previsao = prever_demanda_e_estoque(carregar_serie())

        figuras = {
            "receita_mensal_por_produto": str(grafico_receita_mensal(con)),
            "receita_por_regiao": str(grafico_receita_por_regiao(con)),
            "receita_por_regiao_horizontal": str(grafico_receita_por_regiao_horizontal(con)),
            "participacao_produto": str(grafico_participacao_produto(con)),
            "logistica_dias_entrega": str(grafico_logistica_status_envio(con)),
            "desconto_vs_avaliacao": str(grafico_desconto_vs_avaliacao(con)),
            "volume_por_faixa_desconto": str(grafico_volume_por_faixa_desconto(con)),
            "backtest_modelos": str(grafico_backtest_modelos(resultado_previsao)),
            "previsao_3_meses": str(grafico_previsao_3_meses(resultado_previsao)),
        }

        with open(PASTA_KPIS / "kpis_resumo.json", "w", encoding="utf-8") as f:
            json.dump({"kpis": kpis, "figuras": figuras}, f, ensure_ascii=False, indent=2, default=str)

        logger.info("Indicadores e figuras gerados em '%s' e '%s'.", PASTA_KPIS, PASTA_FIGURAS)
        return {"kpis": kpis, "figuras": figuras}
    finally:
        con.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    resultado = gerar_indicadores()
    print(json.dumps(resultado, indent=2, ensure_ascii=False, default=str))
