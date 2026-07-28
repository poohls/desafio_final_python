"""
config/settings.py
-------------------
Configurações centrais do pipeline: caminhos de arquivo e parâmetros de negócio.
Nenhum outro módulo deve hardcodar path ou constante de negócio — todos importam daqui.
"""

from pathlib import Path

# --- Raiz do projeto (funciona independente de onde o script é chamado) ---
BASE_DIR = Path(__file__).resolve().parent.parent

# --- Camada RAW ---
RAW_PATH = BASE_DIR / "data/raw/Dataset_vendas_1.csv"

# --- Camada BRONZE ---
BRONZE_DIR = BASE_DIR / "data/bronze"
BRONZE_PATH = BRONZE_DIR / "vendas.parquet"

# --- Camada SILVER ---
SILVER_DIR = BASE_DIR / "data/silver"
SILVER_PATH = SILVER_DIR / "vendas.parquet"

# --- Camada GOLD ---
GOLD_DIR = BASE_DIR / "data/gold"
GOLD_DB_PATH = GOLD_DIR / "dw_vendas.duckdb"

# --- Logs ---
LOGS_DIR = BASE_DIR / "logs"
PIPELINE_LOG_PATH = LOGS_DIR / "pipeline.log"
QUALITY_LOG_PATH = LOGS_DIR / "quality_metrics.jsonl"

# --- Parâmetros de negócio: previsão de estoque (ml/) ---
LEAD_TIME_DIAS = 15       # dias entre disparar pedido e produto chegar
NIVEL_SERVICO_Z = 1.65    # z-score do nível de serviço (1.65 ~95%, 2.33 ~99%)
HORIZONTE_PREVISAO_DIAS = 90
