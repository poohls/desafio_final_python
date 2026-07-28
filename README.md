# Pipeline de Vendas e Previsão de Estoque

Pipeline de dados em arquitetura medalhão (bronze → silver → gold) que ingere um CSV
bruto de vendas, limpa e padroniza os dados, constrói um modelo dimensional em DuckDB
e entrega um dashboard interativo com KPIs de negócio e recomendação de estoque para
os próximos 3 meses.

## O que o projeto faz

| Etapa | Responsabilidade | Saída |
|---|---|---|
| **Bronze** | Ingestão fiel da origem + metadados de auditoria | `data/bronze/vendas.parquet` |
| **Silver** | Limpeza, padronização e deduplicação | `data/silver/vendas.parquet` |
| **Gold** | Modelo dimensional (fato + dimensões) e agregações | `data/gold/dw_vendas.duckdb` |
| **Quality** | Validação de qualidade e integridade referencial | `logs/quality_metrics.jsonl` |
| **ML** | Previsão de demanda e parâmetros de estoque | consumido pelo dashboard |
| **Analytics** | Dashboard Streamlit e figuras para apresentação | app web + `reports/figuras/` |

## Resultados

A partir de **101.000 linhas brutas**, o pipeline entrega **100.000 vendas** válidas
(1.000 duplicatas exatas removidas), modeladas em um esquema estrela com 4 dimensões.

| Indicador | Valor |
|---|---|
| Receita líquida | R$ 714.971.511,68 |
| Receita bruta | R$ 828.559.376,31 |
| Desconto concedido | R$ 113.587.878,06 (13,7% da bruta) |
| Unidades vendidas | 300.475 |
| Ticket médio | R$ 7.149,72 |
| Tempo médio de entrega | 14,6 dias |
| Taxa de cancelamento | 32,74% |
| Período coberto | 2021-01-01 a 2023-12-31 |

## Como executar

### 1. Criar e ativar o ambiente virtual

Recomendado para isolar as dependências do projeto do Python global da máquina.

**Linux / macOS:**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

**Windows (PowerShell):**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

**Windows (Git Bash):**

```bash
python -m venv .venv
source .venv/Scripts/activate
```

Com o ambiente ativo, o prompt passa a exibir `(.venv)`. Para sair, use `deactivate`.

> No VS Code, selecione o interpretador do ambiente em
> `Ctrl+Shift+P` → **Python: Select Interpreter** → `.venv`. Sem isso, o editor
> aponta para o Python global e marca os imports como não resolvidos, mesmo com
> tudo instalado corretamente.

### 2. Instalar dependências

```bash
pip install -r requirements.txt
```

### 3. Colocar o dado de origem

O arquivo bruto deve estar em `data/raw/Dataset_vendas_1.csv`. O caminho é definido
em `config/settings.py` (constante `RAW_PATH`).

### 4. Rodar o pipeline completo

```bash
python main.py
```

O orquestrador executa bronze → silver → gold, roda as validações de qualidade em
cada transição e grava os logs em `logs/`.

### 5. Abrir o dashboard

```bash
streamlit run analytics/dashboard.py
```

Execute a partir da raiz do projeto.

### 6. (Opcional) Gerar as figuras estáticas para a apresentação

```bash
python analytics/indicadores.py
```

Gera os PNGs em `reports/figuras/` e o resumo de KPIs em `reports/kpis_resumo.json`.

## Estrutura do projeto

```
projeto-vendas/
├── main.py                      # orquestrador do pipeline
├── requirements.txt
├── README.md
├── .venv/                       # ambiente virtual (não versionado)
│
├── config/
│   └── settings.py              # caminhos e parâmetros de negócio (fonte única)
│
├── data/
│   ├── raw/                     # CSV de origem (não versionado)
│   ├── bronze/vendas.parquet    # espelho da origem + auditoria
│   ├── silver/vendas.parquet    # dado limpo e padronizado
│   └── gold/dw_vendas.duckdb    # modelo dimensional + agregações
│
├── etl/
│   ├── bronze.py                # ingestão e metadados
│   ├── silver.py                # limpeza e padronização
│   ├── gold.py                  # modelagem dimensional
│   └── quality.py               # validações e observabilidade
│
├── ml/
│   └── previsao_estoque.py      # previsão de demanda e estoque
│
├── analytics/
│   ├── dashboard.py             # dashboard Streamlit
│   └── indicadores.py           # KPIs e figuras estáticas
│
├── logs/
│   ├── pipeline.log             # log de execução
│   └── quality_metrics.jsonl    # métricas de qualidade (append-only)
│
└── docs/
    ├── arquitetura.md           # decisões de projeto
    └── dicionario_de_dados.md   # descrição de cada tabela e coluna
```

## Configuração

Os parâmetros ficam centralizados em `config/settings.py`. Nenhum outro módulo
declara caminho ou constante de negócio.

| Parâmetro | Padrão | O que faz |
|---|---|---|
| `RAW_PATH` | `data/raw/Dataset_vendas_1.csv` | Arquivo de origem |
| `GOLD_DB_PATH` | `data/gold/dw_vendas.duckdb` | Banco do data warehouse |
| `LEAD_TIME_DIAS` | `15` | Dias entre pedido de reposição e chegada |
| `NIVEL_SERVICO_Z` | `1.65` | Z-score do nível de serviço (1,65 ≈ 95%) |
| `HORIZONTE_PREVISAO_DIAS` | `90` | Horizonte da previsão de demanda |

## Tecnologias utilizadas

| Tecnologia | Papel no projeto |
|---|---|
| **Python 3.12** | Linguagem principal de orquestração do ETL |
| **pandas** | Manipulação e transformação dos dados nas camadas bronze e silver |
| **PyArrow / Parquet** | Formato de persistência das camadas bronze e silver |
| **DuckDB** | Banco analítico da camada gold (data warehouse) |
| **Streamlit** | Dashboard interativo para a área de negócios |
| **Plotly Express** | Gráficos interativos do dashboard |
| **Matplotlib / Seaborn** | Figuras estáticas para a apresentação |
| **fpdf2** | Geração do relatório executivo em PDF |
| **logging** (stdlib) | Log de execução e rastreabilidade das transformações |

A justificativa de cada escolha está em
[`docs/arquitetura.md`](docs/arquitetura.md#9-tecnologias-utilizadas-e-justificativas).

## Requisitos

```
pandas>=2.0
pyarrow>=14.0
duckdb>=1.0
matplotlib>=3.8
seaborn>=0.13
streamlit>=1.51
plotly>=6.0
fpdf2>=2.8
```

`streamlit>=1.51` é obrigatório: o dashboard usa `width='stretch'` nos gráficos
Plotly, disponível a partir dessa versão. O pacote de PDF é o **`fpdf2`**, não o
`fpdf` antigo — o import `from fpdf.enums import XPos, YPos` só existe no fpdf2.

## Documentação

- [`docs/arquitetura.md`](docs/arquitetura.md) — decisões de projeto e justificativas
- [`docs/dicionario_de_dados.md`](docs/dicionario_de_dados.md) — schema completo

## Observações sobre os dados

O dataset utilizado é **sintético**. O pipeline e o método foram validados de ponta a
ponta, mas os números específicos não representam operação real. Ao plugar uma base
real, todos os indicadores e parâmetros de estoque são recalculados automaticamente.
