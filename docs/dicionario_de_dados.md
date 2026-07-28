# Dicionário de Dados

Descrição de todas as tabelas e colunas do data warehouse (`data/gold/dw_vendas.duckdb`),
mais as convenções adotadas nas camadas anteriores.

Referência do schema: gerada a partir do banco construído com `Dataset_vendas_1.csv`
(101.000 linhas brutas → 100.000 vendas).

---

## Convenções gerais

| Convenção | Regra |
|---|---|
| Nomenclatura | `snake_case`, nomes de negócio, sem abreviações técnicas |
| Chaves substitutas | terminam em `_key` |
| Chave da fato | `venda_id` |
| Valor ausente | sentinela `'nao_informado'` (texto) ou chave `-1` (dimensões) |
| PII | armazenada apenas como hash SHA-256 |

### Valor `nao_informado` e chave `-1`

Campos que não puderam ser corrigidos recebem o sentinela `'nao_informado'` em vez de
`NULL`. Em dimensões, registros sem identificação apontam para a chave `-1`
("membro desconhecido").

Motivo: em SQL, `NULL = NULL` é falso. Uma chave nula faria o `JOIN` falhar e a venda
desapareceria dos relatórios sem qualquer erro ou log.

---

## FATO

### `fato_vendas` — 100.000 linhas

Grão: **uma venda**.

| Coluna | Tipo | Descrição |
|---|---|---|
| `venda_id` | BIGINT | Chave primária. Gerada com `ORDER BY fonte_arquivo, linha_origem` — estável entre execuções |
| `fonte_arquivo` | VARCHAR | Arquivo CSV de origem (rastreabilidade) |
| `linha_origem` | BIGINT | Número da linha no CSV de origem (rastreabilidade) |
| `data_key` | BIGINT | FK → `dim_tempo`. `-1` = data desconhecida |
| `produto_key` | BIGINT | FK → `dim_produto` |
| `cliente_key` | BIGINT | FK → `dim_cliente`. `-1` = cliente sem CPF (4.488 vendas) |
| `localidade_key` | BIGINT | FK → `dim_localidade` |
| `quantidade_vendida` | BIGINT | Unidades vendidas. Faixa observada: 1 a 5 |
| `preco_unitario` | DOUBLE | Preço unitário em R$ |
| `valor_bruto` | DOUBLE | `quantidade_vendida × preco_unitario` |
| `percentual_desconto` | BIGINT | Percentual de desconto (0 a 50) |
| `teve_desconto` | BOOLEAN | Indica se houve desconto aplicado |
| `valor_desconto` | DOUBLE | `valor_bruto × percentual_desconto / 100` |
| `valor_liquido` | DOUBLE | `valor_bruto − valor_desconto` |
| `valor_frete` | DOUBLE | Valor do frete em R$. Nulos imputados pela mediana do estado |
| `item_promocional` | BOOLEAN | Flag de item promocional. ⚠️ Independente de `teve_desconto` (ver observações) |
| `status_venda` | VARCHAR | `Aprovada`, `Cancelada`, `Pendente`, `Desconhecido` |
| `status_envio` | VARCHAR | `em processamento`, `em trânsito`, `enviado`, `entregue` |
| `tipo_pagamento` | VARCHAR | `Boleto`, `Cartão de Crédito`, `PIX` |
| `avaliacao_produto` | DOUBLE | Nota de 1 a 5. Nula quando não informada (2.000 registros) |
| `avaliacao_informada` | BOOLEAN | `False` quando o cliente não avaliou. Usar como filtro ao calcular média |
| `data_venda` | DATE | Data da venda |
| `data_retirada` | DATE | Data da retirada/entrega |
| `dias_entrega` | BIGINT | `data_retirada − data_venda`. ⚠️ Contém valores negativos (ver observações) |

**Medidas aditivas** (podem ser somadas em qualquer recorte): `quantidade_vendida`,
`valor_bruto`, `valor_desconto`, `valor_liquido`, `valor_frete`.

**Medidas não aditivas** (nunca somar, sempre recalcular): `preco_unitario`,
`percentual_desconto`, `avaliacao_produto`, `dias_entrega`.

---

## DIMENSÕES

### `dim_tempo` — 1.096 linhas

Grão: **um dia**. Cobre 2021-01-01 a 2023-12-31, mais o membro desconhecido.

| Coluna | Tipo | Descrição |
|---|---|---|
| `data_key` | BIGINT | Chave substituta. `-1` = data desconhecida |
| `data_venda` | TIMESTAMP | Data. `NULL` no membro `-1` |
| `ano` | BIGINT | Ano. `-1` no membro desconhecido |
| `mes` | BIGINT | Mês (1-12). `-1` no membro desconhecido |
| `dia` | BIGINT | Dia do mês. `-1` no membro desconhecido |
| `trimestre` | BIGINT | Trimestre (1-4). `-1` no membro desconhecido |
| `dia_semana` | VARCHAR | Nome do dia em inglês (`Monday`…`Sunday`) |
| `eh_fim_de_semana` | BOOLEAN | `True` para sábado e domingo |

> Ao filtrar por período, use `ano > 0` para excluir o membro desconhecido.

### `dim_produto` — 3 linhas

| Coluna | Tipo | Descrição |
|---|---|---|
| `produto_key` | BIGINT | Chave substituta |
| `nome_produto` | VARCHAR | `Notebook`, `Smartphone`, `Smartwatch` |
| `tipo_produto` | VARCHAR | `Informática`, `Eletrônico`, `Acessório` |

> Relação 1:1 entre produto e tipo. Análises "por categoria" são idênticas às "por produto".

### `dim_cliente` — 95.514 linhas

Grão: **um cliente**, deduplicado por CPF.

| Coluna | Tipo | Descrição |
|---|---|---|
| `cliente_key` | BIGINT | Chave substituta. `-1` = cliente desconhecido |
| `nome_cliente` | VARCHAR | Nome do cliente |
| `sexo_cliente` | VARCHAR | `M`, `F`, `Outro`, `nao_informado` |
| `cpf_hash` | VARCHAR | SHA-256 do CPF. `NULL` no membro `-1` |
| `telefone_hash` | VARCHAR | SHA-256 do telefone |
| `email_hash` | VARCHAR | SHA-256 do e-mail |

> **PII mascarada.** CPF, telefone e e-mail nunca são armazenados em claro. O hash
> permite contar e agrupar clientes únicos sem expor o dado pessoal.
>
> **Membro `-1`:** as 4.488 vendas sem CPF apontam todas para ele, mesmo tendo nomes e
> contatos distintos. Consequência de usar CPF como chave de deduplicação.

### `dim_localidade` — 42 linhas

Grão: **uma combinação cidade/estado**.

| Coluna | Tipo | Descrição |
|---|---|---|
| `localidade_key` | BIGINT | Chave substituta |
| `cidade` | VARCHAR | Nome da cidade. `nao_informado` quando ausente |
| `estado` | VARCHAR | Sigla UF. `nao_informado` quando ausente ou não reconhecida |
| `regiao` | VARCHAR | `Norte`, `Nordeste`, `Sudeste`, `Sul`, `nao_informado` |

> A região é derivada do estado por mapeamento em `etl/gold.py` (`REGIAO_POR_ESTADO`).
> Não há registros da região Centro-Oeste neste dataset.

---

## TABELAS AGREGADAS

Pré-agregações para consumo direto de BI. Derivadas da fato — **não têm** a dimensão de
localidade nem grão diário (por isso o dashboard lê da fato).

### `agg_vendas_mensal_produto` — 108 linhas

Grão: ano × mês × produto.

| Coluna | Tipo | Descrição |
|---|---|---|
| `ano`, `mes` | BIGINT | Período |
| `produto` | VARCHAR | Nome do produto |
| `quantidade_total` | HUGEINT | Soma de unidades |
| `receita_liquida_total` | DOUBLE | Soma do valor líquido |
| `ticket_medio` | DOUBLE | Receita líquida ÷ número de pedidos |
| `taxa_desconto_media` | DOUBLE | Percentual médio de desconto |
| `avaliacao_media` | DOUBLE | Média das avaliações informadas |

### `agg_vendas_por_regiao` — 432 linhas

Grão: ano × mês × estado × região.

| Coluna | Tipo | Descrição |
|---|---|---|
| `ano`, `mes` | BIGINT | Período |
| `estado`, `regiao` | VARCHAR | Localidade |
| `quantidade_total` | HUGEINT | Soma de unidades |
| `receita_liquida_total` | DOUBLE | Soma do valor líquido |
| `qtd_pedidos` | BIGINT | Contagem de vendas |

### `agg_logistica` — 144 linhas

Grão: ano × mês × status de envio.

| Coluna | Tipo | Descrição |
|---|---|---|
| `ano`, `mes` | BIGINT | Período |
| `status_envio` | VARCHAR | Status do envio |
| `qtd_pedidos` | BIGINT | Contagem de vendas |
| `dias_entrega_medio` | DOUBLE | Média de dias de entrega |
| `valor_frete_medio` | DOUBLE | Valor médio do frete |

> ⚠️ `dias_entrega_medio` e `valor_frete_medio` são médias. **Não tire média dessas
> colunas** ao reagregar — média de média dá resultado errado quando os grupos têm
> tamanhos diferentes. Recalcule a partir da fato.

### `serie_temporal_estoque` — 3.285 linhas

Grão: dia × produto. Insumo do modelo de previsão.

| Coluna | Tipo | Descrição |
|---|---|---|
| `data` | DATE | Data da venda |
| `produto` | VARCHAR | Nome do produto |
| `quantidade_vendida` | HUGEINT | Unidades vendidas no dia |
| `eh_promocao` | BOOLEAN | ⚠️ Inutilizável — sempre `True` (ver observações) |
| `dia_semana` | VARCHAR | Nome do dia em inglês |
| `mes` | BIGINT | Mês |
| `eh_fim_de_semana` | BOOLEAN | `True` para sábado e domingo |

---

## Camada SILVER

`data/silver/vendas.parquet` — 100.000 linhas × 27 colunas.

Mantém os nomes de negócio normalizados em `snake_case`. Além dos campos que alimentam a
gold, preserva:

| Coluna | Descrição |
|---|---|
| `_fonte_arquivo` | Arquivo CSV de origem |
| `_data_ingestao` | Timestamp UTC da ingestão (ISO 8601) |
| `_linha_origem` | Número da linha no CSV |
| `data_da_venda_original` | Valor textual original da data, antes da conversão |
| `data_da_retirada_original` | Valor textual original da data, antes da conversão |
| `avaliacao_informada` | Derivada: `False` quando a avaliação era nula na origem |

As colunas iniciadas com `_` são metadados de auditoria e devem ser excluídas de
qualquer deduplicação ou análise de negócio.

---

## Observações e ressalvas

### `dias_entrega` contém valores negativos

| Faixa | Pedidos | % |
|---|---|---|
| 1 a 30 dias | 93.590 | 93,59% |
| **negativo** (retirada anterior à venda) | **4.665** | **4,67%** |
| mais de 30 dias | 1.735 | 1,74% |
| mesmo dia | 10 | 0,01% |

Faixa completa: -321 a 349 dias. Os negativos são inconsistência da origem (data de
retirada anterior à data de venda) e não recebem tratamento na silver.

**Impacto:** a média de entrega é **14,65 dias** com os negativos e **17,81 dias** sem
eles. O KPI exibido no dashboard usa todos os registros.

### `item_promocional` não corresponde a desconto

| `teve_desconto` | `item_promocional` | Pedidos | Desconto médio |
|---|---|---|---|
| False | False | 25.115 | 0,00% |
| False | True | 24.959 | 0,00% |
| True | False | 25.043 | 27,52% |
| True | True | 24.883 | 27,41% |

Há 24.959 pedidos marcados como promocionais sem nenhum desconto. O significado da flag
precisa ser confirmado com a área de negócio antes de uso analítico.

### `eh_promocao` da `serie_temporal_estoque` é sempre `True`

A coluna usa `MAX(item_promocional)` agrupado por dia. Com ~91 vendas diárias,
praticamente todo dia tem ao menos um item promocional, então o campo colapsa em `True`.
Para torná-la utilizável, trocar por `AVG(CAST(item_promocional AS INT))` (proporção de
vendas promocionais no dia).

### Receita inclui vendas canceladas

`status_venda = 'Cancelada'` representa **32,74%** dos pedidos e R$ 233,1M dos
R$ 715,0M de receita líquida. Nenhum KPI exclui canceladas por padrão. A regra de
negócio precisa ser definida antes de usar a receita como número oficial.

### `status_venda = 'Desconhecido'`

2.000 registros. É o sentinela aplicado na silver para status ausente na origem.

### Avaliações não informadas

2.000 registros têm `avaliacao_produto` nula e `avaliacao_informada = False`. Ao calcular
média de avaliação, sempre filtrar por `avaliacao_informada` — caso contrário a média é
calculada sobre uma base menor sem que isso fique explícito.
