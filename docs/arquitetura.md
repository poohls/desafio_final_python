# Arquitetura e Decisões de Projeto

Este documento registra **como** o pipeline está construído e, principalmente, **por que**
cada decisão foi tomada. Decisões sem justificativa viram mistério em três meses.

---

## 1. Visão geral

```
CSV bruto
   │
   ▼
┌─────────┐   espelho da origem + auditoria
│ BRONZE  │   → data/bronze/vendas.parquet
└─────────┘
   │
   ▼
┌─────────┐   limpeza, padronização, deduplicação
│ SILVER  │   → data/silver/vendas.parquet
└─────────┘
   │
   ▼
┌─────────┐   modelo dimensional + agregações
│  GOLD   │   → data/gold/dw_vendas.duckdb
└─────────┘
   │
   ├──► ml/previsao_estoque.py   (previsão de demanda)
   └──► analytics/               (dashboard e figuras)
```

A cada transição, `etl/quality.py` roda validações e grava métricas em
`logs/quality_metrics.jsonl` (append-only, auditável).

### Por que arquitetura medalhão

A separação em três camadas permite responder "de onde veio esse número?" em qualquer
ponto. Se um indicador parece errado, dá para descer camada por camada até o CSV
original. Sem essa separação, limpeza e modelagem se misturam e a origem do erro fica
indistinguível.

---

## 2. Camada BRONZE

**Responsabilidade:** ingerir o dado exatamente como veio, sem nenhuma regra de negócio.

Decisões:

- **Tudo lido como string** (`dtype=str`). Deixar o pandas inferir tipos na ingestão
  causaria perda silenciosa: um CPF `01234567890` viraria número e perderia o zero à
  esquerda. A tipagem correta é responsabilidade da silver.
- **Três colunas de auditoria** são adicionadas:
  - `_fonte_arquivo` — nome do arquivo de origem
  - `_data_ingestao` — timestamp UTC da ingestão
  - `_linha_origem` — número da linha no CSV (1, 2, 3...)

Essas colunas sobrevivem até a `fato_vendas`, onde viram `fonte_arquivo` e
`linha_origem`. É o que permite pegar qualquer venda do data warehouse e achar a linha
exata no arquivo bruto.

---

## 3. Camada SILVER

**Responsabilidade:** limpar e padronizar, mantendo uma linha de entrada = uma linha de saída
(exceto duplicatas).

### Regra central: substituir, não apagar

A regra definida pela equipe é **corrigir valores em vez de descartar linhas**. Nenhum
registro é removido por estar inválido — apenas duplicatas exatas são eliminadas.

Consequência importante: como as linhas não são descartadas, elas precisam de um valor
válido para não sumirem depois nos `JOIN` da gold. Por isso todo campo que não pôde ser
corrigido recebe o sentinela **`'nao_informado'`** em vez de `NULL`.

### Por que sentinela e não NULL

Em SQL, `NULL = NULL` é falso. Se um produto não reconhecido virasse `NULL`, ele entraria
na `dim_produto` como linha nula, o `JOIN` da fato falharia, `produto_key` ficaria nulo e
a venda **desapareceria** de todos os relatórios — sem erro, sem log, sem ninguém saber.

O sentinela `'nao_informado'` garante que o `JOIN` sempre encontra correspondência. A
venda continua na base, aparece nos totais e fica visível como "não informado" em vez de
sumir.

O mesmo raciocínio se aplica a `groupby` no pandas: chaves nulas são **ignoradas**
silenciosamente. A imputação de frete pela mediana por estado, por exemplo, não
funcionaria para linhas com estado nulo.

### Deduplicação

`drop_duplicates()` usa `subset` com apenas as colunas de negócio, excluindo as que
começam com `_`. Sem isso, a deduplicação nunca removeria nada: `_linha_origem` é única
por construção, então toda linha seria considerada distinta.

**Resultado: 101.000 → 100.000 linhas** (1.000 duplicatas exatas).

### Datas inválidas

Datas que não puderam ser interpretadas permanecem nulas. Não existe valor plausível para
substituir uma data ilegível — inventar uma corromperia a série temporal. As colunas
originais são preservadas em `data_da_venda_original` e `data_da_retirada_original` para
rastreabilidade.

O tratamento acontece na gold, via membro desconhecido (ver seção 4).

---

## 4. Camada GOLD

**Responsabilidade:** modelo dimensional para consulta analítica.

### Esquema estrela

```
                  ┌──────────────┐
                  │  dim_tempo   │
                  └──────┬───────┘
                         │
┌──────────────┐  ┌──────▼───────┐  ┌─────────────────┐
│ dim_produto  ├──┤ fato_vendas  ├──┤ dim_localidade  │
└──────────────┘  └──────┬───────┘  └─────────────────┘
                         │
                  ┌──────▼───────┐
                  │ dim_cliente  │
                  └──────────────┘
```

| Tabela | Linhas | Grão |
|---|---|---|
| `fato_vendas` | 100.000 | uma venda |
| `dim_tempo` | 1.096 | um dia (+ membro desconhecido) |
| `dim_produto` | 3 | um produto |
| `dim_cliente` | 95.514 | um cliente (+ membro desconhecido) |
| `dim_localidade` | 42 | uma combinação cidade/estado |

### Membro desconhecido (chave `-1`)

Duas dimensões têm uma linha especial com chave `-1`:

- **`dim_tempo`**: recebe vendas cuja data não foi reconhecida na silver.
- **`dim_cliente`**: recebe as **4.488 vendas sem CPF**. Como o CPF é a chave de
  deduplicação da dimensão, todas as vendas sem CPF colapsariam em uma linha com
  `cpf_hash = NULL`, e o join `sha256(cpf) = cpf_hash` nunca encontraria correspondência.

Na fato, o join usa `COALESCE(chave, -1)`. Assim nenhuma FK fica nula, o faturamento
fecha e os registros incompletos ficam visíveis como "não informado" em vez de sumir.

**Efeito verificado:** todas as FKs da fato têm zero nulos, e a reconciliação
silver ↔ gold fecha em linhas e em soma de quantidade.

### Mascaramento de PII

CPF, telefone e e-mail são armazenados apenas como hash SHA-256 (`cpf_hash`,
`telefone_hash`, `email_hash`). Isso permite contar e agrupar clientes únicos sem expor
o dado pessoal — relevante para LGPD.

### Chave da fato

`venda_id` é gerado com `ROW_NUMBER() OVER (ORDER BY _fonte_arquivo, _linha_origem)`.
O `ORDER BY` é obrigatório: sem ele, a mesma linha física receberia um `venda_id`
diferente a cada execução do pipeline.

### Transação e rollback

Toda a construção da gold roda dentro de uma transação. Se qualquer etapa falhar, o
`ROLLBACK` é aplicado e o banco não fica em estado parcial.

---

## 5. Qualidade e observabilidade

`etl/quality.py` implementa três níveis de verificação:

| Função | Quando roda | O que verifica |
|---|---|---|
| `validar_qualidade` | após bronze e após silver | volume, duplicatas, % de nulos por coluna |
| `validar_integridade_gold` | após a gold | FKs nulas, tabelas vazias, valores fora de domínio |
| `reconciliar_silver_gold` | ao final | soma de quantidade e contagem de linhas batem entre camadas |

As métricas são gravadas em `logs/quality_metrics.jsonl` no formato append-only, o que
permite acompanhar a evolução da qualidade ao longo do tempo.

A reconciliação é a validação mais importante: ela prova que nenhuma venda foi perdida
ou duplicada na modelagem dimensional.

---

## 6. Modelo de previsão de estoque

**Modelo escolhido: média histórica.**

Essa escolha é deliberada e foi validada por backtest, não é simplificação. O diagnóstico
da série mostrou:

- **Tendência:** ausente (2021: 33.754 un., 2022: 33.534 un., 2023: 33.201 un. para Notebook)
- **Sazonalidade:** ausente (variação por dia da semana de ±1%)
- **Autocorrelação:** ≈ 0 nos lags 1, 7 e 30

Quando a autocorrelação é zero, o valor de ontem não ajuda a prever o de amanhã, e
**nenhum modelo supera a média** — ARIMA, Prophet ou uma rede neural convergiriam para o
mesmo resultado, com mais complexidade e mais risco de overfit no ruído.

### Backtest

`ml/previsao_estoque.py` implementa validação por **origem móvel**: treina até um corte,
prevê 90 dias, mede o erro (MAE), e repete em 6 cortes distintos. Compara três candidatos:

| Método | MAE Notebook | MAE Smartphone | MAE Smartwatch |
|---|---|---|---|
| Média histórica | **14,25** | **14,09** | **14,79** |
| Média móvel 30 | 14,32 | 14,54 | 15,23 |
| Seasonal naive 7 | 20,23 | 18,97 | 19,19 |

A média histórica venceu nos três produtos.

O backtest continua rodando a cada execução. Se a demanda passar a ter tendência ou
sazonalidade, outro método vence automaticamente e a escolha muda sem reescrever código.

### Da previsão para a decisão de estoque

Como a demanda esperada é trivial, o valor está em converter demanda + variabilidade em
parâmetros operacionais:

```
estoque_seguranca = Z × desvio_diário × √lead_time
ponto_reposicao   = demanda_média × lead_time + estoque_seguranca
```

| Produto | Demanda/dia | Estoque segurança | Ponto de reposição |
|---|---|---|---|
| Notebook | 91,8 | 114 | 1.491 |
| Smartphone | 91,8 | 117 | 1.495 |
| Smartwatch | 90,8 | 116 | 1.479 |

`LEAD_TIME_DIAS` e `NIVEL_SERVICO_Z` são parâmetros de negócio em `config/settings.py`.
Nível de serviço maior (Z = 2,33 ≈ 99%) aumenta o colchão de segurança e o capital
imobilizado — é uma decisão de negócio, não técnica.

### Classificação do modelo

É um **modelo estatístico validado com metodologia de Machine Learning** (backtest
out-of-sample). Não é Machine Learning no sentido estrito: nenhum parâmetro é ajustado
iterativamente para minimizar erro. Abordagens de ML foram testadas e descartadas por
não se justificarem para esse padrão de demanda.

---

## 7. Dashboard

`analytics/dashboard.py` lê a `fato_vendas` com as dimensões em **uma única consulta**,
agregada no grão:

```
dia × produto × categoria × estado × região × status de envio × item promocional × faixa de desconto
```

Resultado: ~93 mil linhas (15 MB), carregadas uma vez e cacheadas com `@st.cache_data`.
Filtrar e reagregar tudo leva ~36 ms, então nenhuma interação do usuário volta ao banco.

### Por que ler da fato e não das tabelas `agg_*`

As tabelas `agg_*` são pré-agregadas e rápidas, mas **não têm a dimensão de localidade
nem o grão diário**. Com elas, o filtro de região não afetaria os KPIs. Ler da fato custa
uma consulta a mais no carregamento e resolve todos os filtros de uma vez.

### Medidas aditivas

A base guarda **apenas somas e contagens**. Médias (ticket médio, dias de entrega) são
recalculadas após o filtro, a partir dessas somas:

```
ticket_medio = soma(receita) / soma(pedidos)
dias_entrega = soma(dias) / contagem(entregas)
```

Guardar a média pronta e tirar a média dela daria resultado errado sempre que os grupos
tivessem tamanhos diferentes — média de média não é média.

### Bootstrap de `sys.path`

O Streamlit insere no `sys.path` a pasta **do script** (`analytics/`), não a raiz do
projeto. Sem o bloco de bootstrap no topo do arquivo, `from config...` e `from ml...`
falham com `ModuleNotFoundError`, independentemente de onde o comando foi executado.

---

## 8. Achados de análise

### O desconto não gera volume

| | Pedidos | Unidades por pedido | Ticket líquido |
|---|---|---|---|
| Com promoção | 49.842 | 3,002 | R$ 7.131,84 |
| Sem promoção | 50.158 | 3,008 | R$ 7.167,48 |

Diferença de **-0,2%** — dentro do ruído. Por faixa de desconto o quadro se confirma: com
0% de desconto a quantidade média é 3,006; com mais de 20%, é 3,003. O desconto derruba o
ticket líquido de R$ 8.292 para R$ 5.378 sem mover volume.

### `item_promocional` e `teve_desconto` são independentes

| teve_desconto | item_promocional | Pedidos | Desconto médio |
|---|---|---|---|
| False | False | 25.115 | 0,00% |
| False | True | 24.959 | 0,00% |
| True | False | 25.043 | 27,52% |
| True | True | 24.883 | 27,41% |

Existem 24.959 pedidos marcados como promocionais **sem desconto algum**, e 25.043 não
promocionais com 27,5% de desconto médio. A flag não tem relação com desconto aplicado —
seu significado precisa ser confirmado com a área de negócio antes de uso analítico.

---

## 9. Tecnologias utilizadas e justificativas

O desafio define Python como linguagem obrigatória de orquestração e deixa as demais
escolhas a critério do desenvolvedor. Esta seção registra o que foi escolhido e por quê.

### Visão geral

| Camada / função | Tecnologia | Alternativas consideradas |
|---|---|---|
| Orquestração | Python 3.12 + `logging` | Airflow, Prefect, Dagster |
| Transformação | pandas | Polars, PySpark |
| Persistência bronze/silver | Parquet (via PyArrow) | CSV, SQLite |
| Data warehouse (gold) | DuckDB | SQLite, PostgreSQL, BigQuery |
| Dashboard | Streamlit + Plotly Express | Power BI, Metabase, Dash |
| Figuras para apresentação | Matplotlib + Seaborn | exportação manual do Plotly |
| Relatório PDF | fpdf2 | ReportLab, WeasyPrint |

### DuckDB como data warehouse

**Por que:** é um banco analítico colunar embarcado — roda como uma biblioteca, sem
servidor, sem instalação e sem credenciais. Para uma PoC entregue como código-fonte, isso
significa que o avaliador roda `python main.py` e tem um data warehouse funcional, em vez
de precisar subir um Postgres antes.

Além disso, é **OLAP por natureza**: colunar, vetorizado e otimizado para agregações sobre
milhões de linhas, que é exatamente o padrão de uso da camada gold. Um recurso decisivo é
conseguir consultar DataFrames pandas diretamente em SQL, o que elimina etapas de carga
intermediária na construção do modelo dimensional.

**Por que não SQLite:** é orientado a linha e voltado a OLTP. Agregações sobre 100 mil
linhas com múltiplos joins são significativamente mais lentas, e ele não tem tipos
adequados para análise.

**Por que não PostgreSQL:** exigiria servidor, instalação e configuração de acesso —
atrito desproporcional para uma PoC, sem ganho analítico sobre o DuckDB nesta escala.

**Limitação aceita:** o DuckDB não suporta `ALTER TABLE ... ADD FOREIGN KEY`. Declarar
constraints exigiria reescrever as tabelas no padrão `CREATE TABLE` + `INSERT`. A
integridade referencial é garantida por `validar_integridade_gold` (ver seção 5).

### Parquet nas camadas bronze e silver

**Por que:** formato colunar com compressão e **preservação de tipos**. Ao reler o arquivo,
uma coluna `datetime` continua `datetime` e um `Int64` continua `Int64` — com CSV, tudo
volta como texto e a tipagem teria que ser refeita a cada leitura, com risco de divergir
entre execuções.

O ganho de espaço é relevante mesmo nesta escala, e o formato é padrão de mercado em
arquiteturas de lakehouse, o que mantém o projeto alinhado a como pipelines reais são
construídos.

### pandas na transformação

**Por que:** é a ferramenta padrão para manipulação tabular em Python, com a maior
cobertura de operações de limpeza (imputação, normalização de texto, deduplicação,
conversão de tipos) e a menor curva de aprendizado para quem for manter o projeto.

**Por que não Polars ou PySpark:** o volume (101 mil linhas) cabe folgadamente em memória.
PySpark traria overhead de JVM e configuração de cluster sem nenhum ganho; Polars seria
mais rápido, mas a diferença é irrelevante nesta escala e o ecossistema de integração
(DuckDB, Streamlit, Parquet) é mais maduro com pandas.

### Orquestração com Python puro

**Por que:** o desafio pede "um script central de orquestração". O `main.py` cumpre isso
com controle explícito de ordem das etapas, tratamento de exceção e logging estruturado,
sem dependência externa.

**Por que não Airflow / Prefect / Dagster:** essas ferramentas resolvem agendamento,
retry, paralelismo e monitoramento distribuído — problemas que uma PoC de execução única e
sequencial não tem. Adicioná-las seria complexidade sem contrapartida. Se o pipeline for
para produção com execução recorrente, é o próximo passo natural, e a estrutura atual
(funções puras por camada, com entrada e saída explícitas) já facilita essa migração:
cada `processar_*` viraria uma task.

### Streamlit + Plotly no dashboard

**Por que Streamlit:** mantém toda a solução em Python, sem exigir licença nem ferramenta
externa, e o dashboard fica versionado junto com o pipeline — é código, não um artefato
binário à parte. Isso importa para o requisito de rastreabilidade: a lógica de cada KPI é
auditável no repositório.

**Por que não Power BI ou Metabase:** exigiriam ferramenta externa, e a lógica dos
indicadores ficaria fora do controle de versão.

**Por que Plotly:** gera gráficos interativos (zoom, hover, filtro por legenda) nativamente
integrados ao Streamlit, o que permite explorar os dados durante a apresentação em vez de
mostrar imagens estáticas.

### Matplotlib e Seaborn nas figuras estáticas

Coexistem com o Plotly por servirem a um propósito diferente: `analytics/indicadores.py`
gera PNGs para slides e documentos. Não se cola um dashboard interativo em um PowerPoint.

### fpdf2 no relatório

**Por que:** biblioteca leve, sem dependências de sistema, que gera PDF programaticamente a
partir dos dados já filtrados no dashboard.

**Atenção:** é o pacote `fpdf2`, não o `fpdf` original (abandonado na versão 1.7.2). O
import `from fpdf.enums import XPos, YPos` só existe no fpdf2.

---

## 10. Limitações conhecidas

**Receita inclui vendas canceladas.** A taxa de cancelamento é de **32,74%**, o que
significa que R$ 233,1M dos R$ 715,0M de receita reportada vêm de vendas canceladas. A
receita efetiva seria R$ 481,9M. Não é um bug: é uma regra de negócio que precisa ser
definida. As opções são excluir canceladas do KPI, adicionar filtro de status de venda,
ou exibir a taxa de cancelamento ao lado da receita.

**Clientes sem CPF colapsam em um só.** As 4.488 vendas sem CPF apontam para
`cliente_key = -1`, mesmo tendo nomes, telefones e e-mails distintos. É consequência
inevitável de usar CPF como chave de negócio da dimensão.

**`eh_promocao` da `serie_temporal_estoque` é inutilizável.** A coluna usa
`MAX(item_promocional)` por dia; como há ~91 vendas por dia, praticamente todo dia tem ao
menos uma promoção e o campo é sempre `True`. Para usar promoção como variável
explicativa, trocar por `AVG(CAST(item_promocional AS INT))`.

**Categoria é redundante com produto.** Cada `tipo_produto` tem exatamente um produto
(Informática→Notebook, Eletrônico→Smartphone, Acessório→Smartwatch). Análises "por
categoria" seriam idênticas às "por produto".

**Sem constraints declaradas no banco.** O DuckDB não suporta
`ALTER TABLE ... ADD FOREIGN KEY`; declarar FKs exigiria reescrever as tabelas no padrão
`CREATE TABLE` + `INSERT`. A integridade referencial é garantida por
`validar_integridade_gold`, que verifica FKs nulas após a construção.

**Dataset sintético.** Os números não representam operação real. O que foi validado é o
pipeline e o método.
