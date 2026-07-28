# Dashboard de Vendas e Previsão de Estoque — camada GOLD (DuckDB)


# --- Bloco 1: Importação de Bibliotecas e Configuração da Página ---

import sys
from pathlib import Path

# O Streamlit coloca a pasta do script (analytics/) no sys.path, e não a raiz do
# projeto. Sem isso, "from config..." e "from ml..." não são encontrados.
RAIZ_PROJETO = Path(__file__).resolve().parent.parent
if str(RAIZ_PROJETO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROJETO))

import duckdb                    # Para ler o banco DuckDB da camada gold
import pandas as pd              # Manipulação de DataFrames
import plotly.express as px      # Gráficos interativos
import streamlit as st           # Framework do dashboard

from fpdf import FPDF                     # Geração do relatório PDF
from fpdf.enums import XPos, YPos         # Posicionamento das células no PDF
from datetime import datetime, date       # Carimbo de data/hora no relatório

# Caminhos e parâmetros centralizados (config/settings.py)
from config.settings import GOLD_DB_PATH

# Módulo de previsão (ml/previsao_estoque.py)
from ml.previsao_estoque import carregar_serie, prever_demanda_e_estoque

# Configuração inicial da página
st.set_page_config(
    page_title="Vendas & Estoque | Data Warehouse",
    page_icon="📦",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Paleta de cores usada nos gráficos (mantém identidade visual consistente)
COR_PRIMARIA = "#4F8DF7"
COR_SECUNDARIA = "#F7A64F"
PALETA = ["#4F8DF7", "#F7A64F", "#5FD3A6", "#C77DFF", "#FF6B8A"]
TEMPLATE_PLOTLY = "plotly_dark"


# --- Bloco 2: Carregamento de Dados da Camada GOLD ---

@st.cache_data(ttl=600)
def carrega_base():
    """
    Lê a fato_vendas já agregada no menor grão que atende a todos os filtros e
    perguntas do dashboard: dia x produto x estado x região x status de envio x
    item promocional x faixa de desconto.

    As tabelas agg_* não têm a dimensão de localidade nem o grão diário, por isso
    a leitura é feita a partir da fato com as dimensões. O resultado tem ~93 mil
    linhas (15 MB), então os filtros e as reagregações rodam em memória.

    Guarda apenas medidas ADITIVAS (somas e contagens). Médias como ticket médio
    e dias de entrega são recalculadas depois do filtro, a partir dessas somas —
    média de média daria resultado errado.
    """
    consulta = """
        SELECT
            t.ano,
            t.mes,
            f.data_venda,
            p.nome_produto AS produto,
            p.tipo_produto AS categoria,
            l.estado,
            l.regiao,
            f.status_envio,
            f.item_promocional,
            CASE
                WHEN f.percentual_desconto = 0  THEN '0%'
                WHEN f.percentual_desconto < 10 THEN '1-9%'
                WHEN f.percentual_desconto < 20 THEN '10-19%'
                ELSE '20%+'
            END AS faixa_desconto,
            SUM(f.quantidade_vendida) AS quantidade_total,
            SUM(f.valor_liquido)      AS receita_liquida_total,
            SUM(f.valor_bruto)        AS receita_bruta_total,
            SUM(f.valor_desconto)     AS desconto_total,
            COUNT(f.venda_id)         AS qtd_pedidos,
            SUM(f.dias_entrega)       AS soma_dias_entrega,
            COUNT(f.dias_entrega)     AS n_dias_entrega,
            SUM(f.valor_frete)        AS soma_frete
        FROM fato_vendas f
        JOIN dim_tempo t      ON f.data_key = t.data_key
        JOIN dim_produto p    ON f.produto_key = p.produto_key
        JOIN dim_localidade l ON f.localidade_key = l.localidade_key
        GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, 9, 10
    """
    con = duckdb.connect(str(GOLD_DB_PATH), read_only=True)
    try:
        base = con.execute(consulta).df()
    finally:
        con.close()

    base["data_venda"] = pd.to_datetime(base["data_venda"])

    # Primeiro dia do mês, para agregar a série no grão mensal.
    # Linhas com data desconhecida (ano = -1) ficam sem data e são tratadas na main.
    validas = base["ano"] > 0
    base["data_mes"] = pd.NaT
    base.loc[validas, "data_mes"] = pd.to_datetime(
        dict(year=base.loc[validas, "ano"], month=base.loc[validas, "mes"], day=1)
    )

    return base


@st.cache_data(ttl=600)
def carrega_previsao():
    """Roda o modelo de previsão de estoque e devolve os DataFrames de resultado."""
    serie = carregar_serie()
    return prever_demanda_e_estoque(serie)


# --- Bloco 3: Estilização (CSS customizado) ---

def aplica_tema():
    """Injeta o CSS dos cards de KPI e ajustes visuais que o Streamlit não expõe."""
    css = """
    <style>
        /* Cards de KPI: fundo escuro com faixa colorida na lateral esquerda */
        .kpi-card {
            background: linear-gradient(145deg, #1C1F2B 0%, #232735 100%);
            border-left: 4px solid #4F8DF7;
            border-radius: 8px;
            padding: 18px 20px;
            margin-bottom: 10px;
        }
        .kpi-card .rotulo {
            font-size: 0.8rem;
            color: #8B93A7;
            text-transform: uppercase;
            letter-spacing: 0.5px;
            margin: 0;
        }
        .kpi-card .valor {
            font-size: 1.9rem;
            font-weight: 700;
            color: #FAFAFA;
            margin: 6px 0 0 0;
        }
        .kpi-card .nota {
            font-size: 0.8rem;
            color: #5FD3A6;
            margin-top: 4px;
        }

        /* Aumenta a área dos filtros multiselect na sidebar */
        [data-testid="stMultiSelect"] div[data-baseweb="select"] > div:first-child {
            min-height: 80px !important;
            overflow-y: auto !important;
        }

        /* Pílulas dos itens selecionados nos filtros */
        [data-baseweb="tag"] {
            background-color: #4F8DF7 !important;
            border-radius: 4px !important;
        }
    </style>
    """
    st.markdown(css, unsafe_allow_html=True)


# --- Bloco 4: Sidebar e Filtros ---

def filtros_sidebar(base):
    """
    Monta os filtros da barra lateral e devolve as seleções.
    Todos os filtros incidem sobre a mesma base, então qualquer alteração
    afeta os KPIs e todos os gráficos ao mesmo tempo.
    """
    st.sidebar.markdown(
        """
        <div style="background:#4F8DF7; padding:12px; border-radius:6px;
                    text-align:center; margin-bottom:18px;">
            <h3 style="color:white; margin:0;">📦 Vendas & Estoque</h3>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.sidebar.header("🔍 Filtros")

    # Período (por ano, já que a base é mensal). Ignora ano = -1 (data desconhecida).
    anos = sorted(a for a in base["ano"].unique() if a > 0)
    ano_ini, ano_fim = st.sidebar.select_slider(
        "Período (ano)",
        options=anos,
        value=(min(anos), max(anos)),
    )

    produtos = sorted(base["produto"].unique())
    produtos_sel = st.sidebar.multiselect("Produtos", produtos, default=produtos)

    regioes = sorted(base["regiao"].unique())
    regioes_sel = st.sidebar.multiselect("Regiões", regioes, default=regioes)

    status = sorted(base["status_envio"].dropna().unique())
    status_sel = st.sidebar.multiselect("Status de envio", status, default=status)

    st.sidebar.markdown("---")
    st.sidebar.caption(
        "Dados originados do pipeline medalhão (bronze → silver → gold) "
        "e lidos da camada gold em DuckDB."
    )

    return ano_ini, ano_fim, produtos_sel, regioes_sel, status_sel


# --- Bloco 5: Cards de KPIs ---

def renderiza_kpis(base_f):
    """
    Calcula e exibe os KPIs a partir da base JÁ FILTRADA.
    Ticket médio e dias de entrega são médias ponderadas, reconstruídas a partir
    das somas — por isso respondem corretamente a qualquer combinação de filtros.
    """
    receita_total = base_f["receita_liquida_total"].sum()
    qtd_total = base_f["quantidade_total"].sum()
    pedidos = base_f["qtd_pedidos"].sum()
    n_entregas = base_f["n_dias_entrega"].sum()

    ticket_medio = receita_total / pedidos if pedidos else 0
    dias_entrega = base_f["soma_dias_entrega"].sum() / n_entregas if n_entregas else 0

    c1, c2, c3, c4 = st.columns(4)

    with c1:
        st.markdown(f"""
        <div class="kpi-card">
            <p class="rotulo">Receita Líquida</p>
            <p class="valor">R$ {receita_total/1_000_000:,.1f}M</p>
            <p class="nota">{pedidos:,.0f} pedidos</p>
        </div>
        """, unsafe_allow_html=True)

    with c2:
        st.markdown(f"""
        <div class="kpi-card" style="border-left-color:#F7A64F;">
            <p class="rotulo">Unidades Vendidas</p>
            <p class="valor">{qtd_total:,.0f}</p>
            <p class="nota" style="color:#F7A64F;">Volume total</p>
        </div>
        """, unsafe_allow_html=True)

    with c3:
        st.markdown(f"""
        <div class="kpi-card" style="border-left-color:#5FD3A6;">
            <p class="rotulo">Ticket Médio</p>
            <p class="valor">R$ {ticket_medio:,.2f}</p>
            <p class="nota">Por pedido</p>
        </div>
        """, unsafe_allow_html=True)

    with c4:
        st.markdown(f"""
        <div class="kpi-card" style="border-left-color:#C77DFF;">
            <p class="rotulo">Entrega Média</p>
            <p class="valor">{dias_entrega:,.1f} dias</p>
            <p class="nota" style="color:#C77DFF;">Da venda à retirada</p>
        </div>
        """, unsafe_allow_html=True)

    return receita_total, qtd_total, ticket_medio, dias_entrega


# --- Bloco 6: Geração do Relatório PDF ---

def gera_pdf(base_f, estoque_df, receita_total, qtd_total, ticket_medio, dias_entrega):
    """
    Monta o relatório PDF com os KPIs do período filtrado, os parâmetros de
    estoque previstos e o ranking de receita por produto/região.
    Retorna os bytes do arquivo, prontos para o botão de download.
    """
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 10, "Relatorio de Vendas e Previsao de Estoque",
             align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 8, f"Gerado em: {datetime.now().strftime('%d/%m/%Y %H:%M')}",
             new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(4)

    # KPIs
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "Indicadores do periodo filtrado", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 11)
    pdf.cell(0, 7, f"Receita liquida: R$ {receita_total:,.2f}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.cell(0, 7, f"Unidades vendidas: {qtd_total:,.0f}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.cell(0, 7, f"Ticket medio: R$ {ticket_medio:,.2f}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.cell(0, 7, f"Tempo medio de entrega: {dias_entrega:,.1f} dias", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(6)

    # Parâmetros de estoque (saída do modelo)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "Parametros de estoque recomendados", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    larguras = [45, 35, 40, 40]
    cabecalho = ["Produto", "Demanda/dia", "Estoque seguranca", "Ponto reposicao"]

    pdf.set_font("Helvetica", "B", 9)
    for i, titulo in enumerate(cabecalho):
        pdf.cell(larguras[i], 8, titulo, 1, align="C", new_x=XPos.RIGHT, new_y=YPos.TOP)
    pdf.ln()

    pdf.set_font("Helvetica", "", 9)
    for _, linha in estoque_df.iterrows():
        valores = [
            str(linha["produto"]),
            f"{linha['demanda_media_dia']:,.1f}",
            f"{linha['estoque_seguranca']:,}",
            f"{linha['ponto_reposicao']:,}",
        ]
        for i, valor in enumerate(valores):
            # FPDF trabalha com latin-1: substitui caracteres incompativeis
            texto = str(valor).encode("latin-1", "replace").decode("latin-1")
            pdf.cell(larguras[i], 7, texto, 1, align="C", new_x=XPos.RIGHT, new_y=YPos.TOP)
        pdf.ln()

    pdf.ln(6)

    # Receita por produto e regiao (respeita os filtros aplicados)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "Receita por produto e regiao", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    larguras2 = [45, 45, 50, 40]
    cabecalho2 = ["Produto", "Regiao", "Receita liquida", "Quantidade"]

    pdf.set_font("Helvetica", "B", 9)
    for i, titulo in enumerate(cabecalho2):
        pdf.cell(larguras2[i], 8, titulo, 1, align="C", new_x=XPos.RIGHT, new_y=YPos.TOP)
    pdf.ln()

    pdf.set_font("Helvetica", "", 9)
    resumo = (base_f.groupby(["produto", "regiao"])[["receita_liquida_total", "quantidade_total"]]
              .sum().reset_index()
              .sort_values("receita_liquida_total", ascending=False).head(12))

    for _, linha in resumo.iterrows():
        valores = [
            str(linha["produto"]),
            str(linha["regiao"]),
            f"R$ {linha['receita_liquida_total']:,.2f}",
            f"{linha['quantidade_total']:,.0f}",
        ]
        for i, valor in enumerate(valores):
            texto = str(valor).encode("latin-1", "replace").decode("latin-1")
            pdf.cell(larguras2[i], 7, texto, 1, align="C", new_x=XPos.RIGHT, new_y=YPos.TOP)
        pdf.ln()

    resultado = pdf.output()
    return bytes(resultado)


# --- Bloco 7: Função Principal ---

def main():

    aplica_tema()

    # Base única da camada gold (cacheada)
    base = carrega_base()

    # Filtros da barra lateral
    ano_ini, ano_fim, produtos_sel, regioes_sel, status_sel = filtros_sidebar(base)

    st.title("📦 Dashboard de Vendas e Previsão de Estoque")
    st.caption(
        "Pipeline medalhão (bronze → silver → gold) em DuckDB · "
        "KPIs de vendas, logística e recomendação de estoque para os próximos 3 meses."
    )
    st.markdown("---")

    # Aplica TODOS os filtros sobre a mesma base:
    # KPIs e gráficos passam a responder a qualquer combinação de seleções.
    base_f = base[
        (base["ano"] >= ano_ini) &
        (base["ano"] <= ano_fim) &
        (base["produto"].isin(produtos_sel)) &
        (base["regiao"].isin(regioes_sel)) &
        (base["status_envio"].isin(status_sel))
    ].copy()

    if base_f.empty:
        st.warning("⚠️ Nenhum dado encontrado com os filtros selecionados.")
        return

    # Vendas com data desconhecida não entram no recorte por ano — avisa em vez de sumir em silêncio
    qtd_sem_data = base.loc[base["ano"] == -1, "quantidade_total"].sum()
    if qtd_sem_data > 0:
        st.info(
            f"ℹ️ {qtd_sem_data:,.0f} unidades têm data de venda desconhecida e não "
            "aparecem no recorte por período."
        )

    # KPIs no topo
    receita_total, qtd_total, ticket_medio, dias_entrega = renderiza_kpis(base_f)

    st.markdown("---")

    aba1, aba2, aba3, aba4 = st.tabs([
        "📈 Visão Geral",
        "💸 Descontos",
        "📦 Previsão de Estoque",
        "📄 Dados & Exportação",
    ])

    # --- Aba 1: gráficos de vendas, região e logística ---
    with aba1:

        col_esq, col_dir = st.columns([2, 1])

        with col_esq:
            st.subheader("Receita líquida ao longo do tempo")

            # Seletor de granularidade: responde "vendas por dia / mês / ano"
            # com o mesmo conjunto de dados, sem nova consulta ao banco.
            granularidade = st.radio(
                "Granularidade",
                ["Dia", "Mês", "Ano"],
                index=1,
                horizontal=True,
                label_visibility="collapsed",
            )
            coluna_tempo = {"Dia": "data_venda", "Mês": "data_mes", "Ano": "ano"}[granularidade]

            serie = base_f.groupby(coluna_tempo)[
                ["receita_liquida_total", "quantidade_total", "qtd_pedidos"]
            ].sum().reset_index()

            fig = px.area(serie, x=coluna_tempo, y="receita_liquida_total",
                          template=TEMPLATE_PLOTLY, height=340,
                          hover_data=["quantidade_total", "qtd_pedidos"])
            fig.update_traces(line=dict(color=COR_PRIMARIA, width=2.5),
                              fillcolor="rgba(79,141,247,0.15)")
            fig.update_layout(margin=dict(t=20, b=20), xaxis_title=None, yaxis_title="R$")
            if granularidade == "Ano":
                fig.update_xaxes(type="category")
            st.plotly_chart(fig, width='stretch')

        with col_dir:
            st.subheader("Participação por produto")
            mix = base_f.groupby("produto")[["receita_liquida_total"]].sum().reset_index()
            fig = px.pie(mix, values="receita_liquida_total", names="produto", hole=0.55,
                         template=TEMPLATE_PLOTLY, height=380,
                         color_discrete_sequence=PALETA)
            fig.update_layout(margin=dict(t=20, b=20), legend=dict(orientation="h", y=-0.1))
            st.plotly_chart(fig, width='stretch')

        col_a, col_b = st.columns(2)

        with col_a:
            st.subheader("Quantidade vendida por produto")
            qtd_prod = base_f.groupby(["data_mes", "produto"])[["quantidade_total"]].sum().reset_index()
            fig = px.line(qtd_prod, x="data_mes", y="quantidade_total", color="produto",
                          template=TEMPLATE_PLOTLY, height=350,
                          color_discrete_sequence=PALETA)
            fig.update_layout(margin=dict(t=20, b=20), xaxis_title=None, yaxis_title="unidades")
            st.plotly_chart(fig, width='stretch')

        with col_b:
            st.subheader("Receita por região")
            por_regiao = base_f.groupby("regiao")[["receita_liquida_total"]].sum().reset_index()
            por_regiao = por_regiao.sort_values("receita_liquida_total", ascending=True)
            fig = px.bar(por_regiao, x="receita_liquida_total", y="regiao", orientation="h",
                         template=TEMPLATE_PLOTLY, height=350, text_auto=".2s",
                         color_discrete_sequence=[COR_SECUNDARIA])
            fig.update_layout(margin=dict(t=20, b=20), xaxis_title="R$", yaxis_title=None)
            st.plotly_chart(fig, width='stretch')

        st.subheader("Logística: tempo médio de entrega por status")
        # Média ponderada: soma dos dias dividida pela contagem de entregas
        entrega = base_f.groupby(["data_mes", "status_envio"])[
            ["soma_dias_entrega", "n_dias_entrega"]
        ].sum().reset_index()
        entrega["dias_entrega_medio"] = (
            entrega["soma_dias_entrega"] / entrega["n_dias_entrega"]
        )
        fig = px.line(entrega, x="data_mes", y="dias_entrega_medio", color="status_envio",
                      template=TEMPLATE_PLOTLY, height=380,
                      color_discrete_sequence=PALETA)
        fig.update_layout(margin=dict(t=20, b=20), xaxis_title=None, yaxis_title="dias")
        st.plotly_chart(fig, width='stretch')

    # --- Aba 2: eficiência dos descontos ---
    with aba2:

        st.subheader("O desconto está gerando volume?")
        st.caption(
            "Compara pedidos com e sem item promocional e a curva por faixa de "
            "desconto. Se o desconto funciona, a quantidade média por pedido "
            "deve subir conforme o desconto aumenta."
        )

        # --- KPIs de desconto ---
        bruto = base_f["receita_bruta_total"].sum()
        desconto = base_f["desconto_total"].sum()
        liquido = base_f["receita_liquida_total"].sum()
        perc_desconto = (desconto / bruto * 100) if bruto else 0

        d1, d2, d3 = st.columns(3)
        with d1:
            st.markdown(f"""
            <div class="kpi-card" style="border-left-color:#FF6B8A;">
                <p class="rotulo">Desconto Concedido</p>
                <p class="valor">R$ {desconto/1_000_000:,.1f}M</p>
                <p class="nota" style="color:#FF6B8A;">{perc_desconto:.1f}% da receita bruta</p>
            </div>
            """, unsafe_allow_html=True)
        with d2:
            st.markdown(f"""
            <div class="kpi-card">
                <p class="rotulo">Receita Bruta</p>
                <p class="valor">R$ {bruto/1_000_000:,.1f}M</p>
                <p class="nota">Antes do desconto</p>
            </div>
            """, unsafe_allow_html=True)
        with d3:
            st.markdown(f"""
            <div class="kpi-card" style="border-left-color:#5FD3A6;">
                <p class="rotulo">Receita Líquida</p>
                <p class="valor">R$ {liquido/1_000_000:,.1f}M</p>
                <p class="nota">Depois do desconto</p>
            </div>
            """, unsafe_allow_html=True)

        st.markdown("---")

        col_p, col_f = st.columns(2)

        # --- Promocional x não promocional ---
        with col_p:
            st.markdown("**Item promocional x não promocional**")
            promo = base_f.groupby("item_promocional")[
                ["quantidade_total", "qtd_pedidos", "receita_liquida_total"]
            ].sum().reset_index()
            promo["rotulo"] = promo["item_promocional"].map({True: "Promocional",
                                                              False: "Sem promoção"})
            promo["qtd_media_pedido"] = promo["quantidade_total"] / promo["qtd_pedidos"]
            promo["ticket_medio"] = promo["receita_liquida_total"] / promo["qtd_pedidos"]

            fig = px.bar(promo, x="rotulo", y="qtd_media_pedido",
                         template=TEMPLATE_PLOTLY, height=320, text_auto=".3f",
                         color="rotulo", color_discrete_sequence=[COR_SECUNDARIA, COR_PRIMARIA])
            fig.update_layout(margin=dict(t=20, b=20), showlegend=False,
                              xaxis_title=None, yaxis_title="unidades por pedido")
            st.plotly_chart(fig, width='stretch')

            st.dataframe(
                promo[["rotulo", "qtd_pedidos", "qtd_media_pedido", "ticket_medio"]]
                .rename(columns={"rotulo": "grupo", "qtd_pedidos": "pedidos",
                                  "qtd_media_pedido": "unid./pedido",
                                  "ticket_medio": "ticket médio"}),
                width='stretch', hide_index=True,
            )

        # --- Curva por faixa de desconto ---
        with col_f:
            st.markdown("**Volume e ticket por faixa de desconto**")
            ordem = ["0%", "1-9%", "10-19%", "20%+"]
            faixa = base_f.groupby("faixa_desconto")[
                ["quantidade_total", "qtd_pedidos", "receita_liquida_total"]
            ].sum().reset_index()
            faixa["qtd_media_pedido"] = faixa["quantidade_total"] / faixa["qtd_pedidos"]
            faixa["ticket_medio"] = faixa["receita_liquida_total"] / faixa["qtd_pedidos"]
            faixa["faixa_desconto"] = pd.Categorical(faixa["faixa_desconto"],
                                                      categories=ordem, ordered=True)
            faixa = faixa.sort_values("faixa_desconto")

            fig = px.line(faixa, x="faixa_desconto", y="qtd_media_pedido",
                          template=TEMPLATE_PLOTLY, height=320, markers=True)
            fig.update_traces(line=dict(color=COR_SECUNDARIA, width=3))
            fig.update_layout(margin=dict(t=20, b=20), xaxis_title="faixa de desconto",
                              yaxis_title="unidades por pedido")
            st.plotly_chart(fig, width='stretch')

            st.dataframe(
                faixa[["faixa_desconto", "qtd_pedidos", "qtd_media_pedido", "ticket_medio"]]
                .rename(columns={"faixa_desconto": "faixa", "qtd_pedidos": "pedidos",
                                  "qtd_media_pedido": "unid./pedido",
                                  "ticket_medio": "ticket médio"}),
                width='stretch', hide_index=True,
            )

        # --- Leitura automática do resultado ---
        if len(promo) == 2:
            com = promo.loc[promo["item_promocional"] == True, "qtd_media_pedido"].iloc[0]
            sem = promo.loc[promo["item_promocional"] == False, "qtd_media_pedido"].iloc[0]
            variacao = (com - sem) / sem * 100 if sem else 0
            if abs(variacao) < 2:
                st.warning(
                    f"⚠️ Itens promocionais vendem {variacao:+.1f}% de unidades por pedido "
                    "em relação aos não promocionais — diferença dentro do ruído. "
                    "Neste recorte, o desconto **não está gerando volume adicional**, "
                    "apenas reduzindo a receita líquida."
                )
            else:
                st.info(
                    f"Itens promocionais vendem {variacao:+.1f}% de unidades por pedido "
                    "em relação aos não promocionais."
                )

    # --- Aba 3: previsão de demanda e parâmetros de estoque ---
    with aba3:

        with st.spinner("Calculando previsão..."):
            previsao = carrega_previsao()

        demanda = previsao["demanda_mensal"]
        estoque = previsao["parametros_estoque"]
        backtest = previsao["backtest"]

        # A previsão usa todo o histórico da série, sem os filtros da sidebar.
        st.caption(
            "⚠️ A previsão considera o histórico completo de todos os produtos — "
            "não é afetada pelos filtros da barra lateral."
        )

        st.subheader("Demanda prevista para os próximos 3 meses")

        col_g, col_t = st.columns([2, 1])

        with col_g:
            fig = px.bar(demanda, x="mes", y="demanda_prevista", color="produto",
                         barmode="group", template=TEMPLATE_PLOTLY, height=380,
                         text_auto=".3s", color_discrete_sequence=PALETA)
            fig.update_layout(margin=dict(t=20, b=20), xaxis_title=None,
                              yaxis_title="unidades previstas")
            st.plotly_chart(fig, width='stretch')

        with col_t:
            st.markdown("**Previsão em números**")
            st.dataframe(
                demanda.pivot(index="mes", columns="produto", values="demanda_prevista"),
                width='stretch',
            )

        st.markdown("---")
        st.subheader("Parâmetros de estoque recomendados")
        st.caption(
            "Estoque de segurança = Z × desvio diário × √lead time · "
            "Ponto de reposição = demanda média × lead time + estoque de segurança. "
            "Ajuste o lead time e o nível de serviço em config/settings.py."
        )
        st.dataframe(estoque, width='stretch', hide_index=True)

        with st.expander("🔬 Validação do modelo (backtest)", expanded=False):
            st.write(
                "Erro médio absoluto (MAE) de cada método candidato, medido em períodos "
                "que o modelo não viu durante o treino. O método marcado como escolhido "
                "é o de menor erro."
            )
            st.dataframe(backtest, width='stretch', hide_index=True)

    # --- Aba 4: tabela de dados e exportação ---
    with aba4:

        st.subheader("Dados filtrados")
        colunas = ["data_venda", "produto", "categoria", "estado", "regiao",
                   "status_envio", "item_promocional", "faixa_desconto",
                   "quantidade_total", "receita_liquida_total", "qtd_pedidos"]
        st.dataframe(base_f[colunas], width='stretch', height=400)

        st.markdown("### 📥 Exportação")

        col_csv, col_pdf = st.columns(2)

        with col_csv:
            csv = base_f[colunas].to_csv(index=False).encode("utf-8")
            st.download_button(
                label="💾 Baixar CSV",
                data=csv,
                file_name="vendas_filtradas.csv",
                mime="text/csv",
                width='stretch',
            )

        with col_pdf:
            if st.button("📄 Gerar relatório PDF", width='stretch'):
                with st.spinner("Renderizando PDF..."):
                    estoque = carrega_previsao()["parametros_estoque"]
                    pdf_bytes = gera_pdf(base_f, estoque, receita_total,
                                          qtd_total, ticket_medio, dias_entrega)
                    st.download_button(
                        label="⬇️ Clique para salvar o PDF",
                        data=pdf_bytes,
                        file_name=f"relatorio_vendas_{date.today()}.pdf",
                        mime="application/pdf",
                        key="download-pdf",
                    )

    st.markdown("---")
    with st.expander("ℹ️ Sobre este dashboard", expanded=False):
        st.markdown("""
        - **Origem dos dados:** camada gold (DuckDB), construída pelo pipeline medalhão.
        - **Leitura:** `fato_vendas` agregada com `dim_tempo`, `dim_produto` e
          `dim_localidade`, no grão ano × mês × produto × estado × região × status.
        - **Filtros:** todos incidem sobre a mesma base, então KPIs e gráficos
          respondem juntos a qualquer seleção.
        - **Modelo de previsão:** média histórica validada por backtest de origem
          móvel (`ml/previsao_estoque.py`).
        - **Performance:** a leitura do banco é cacheada com `@st.cache_data`.
        """)


# --- Bloco 8: Ponto de Entrada ---

if __name__ == "__main__":
    main()
