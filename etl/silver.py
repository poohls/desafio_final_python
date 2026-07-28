import pandas as pd
import numpy as np
import unicodedata as uni
import logging
import time
from functools import wraps
import re



logger = logging.getLogger(__name__)


def registrar_execucao(func):

    @wraps(func)
    def wrapper(*args, **kwargs):

        if args and hasattr(args[0], "__len__"):
            logger.info(
                "Iniciando %s (%d registros)",
                func.__name__,
                len(args[0])
            )
        else:
            logger.info("Iniciando %s", func.__name__)

        inicio = time.perf_counter()
        resultado = func(*args, **kwargs)
        tempo = time.perf_counter() - inicio
        logger.info(
            "%s finalizada em %.3f segundos",
            func.__name__,
            tempo
        )
        return resultado
    return wrapper

@registrar_execucao
def conversao_tipos(df):
    """
    Converte os tipos das colunas do dataframe.
    """
    logger.info("Convertendo tipos das colunas...")
    try:
        df["Valor do frete"] = pd.to_numeric(df["Valor do frete"], errors="coerce")
        df["Preço unitário"] = pd.to_numeric(df["Preço unitário"], errors="coerce")
        df["Quantidade vendida"] = pd.to_numeric(df["Quantidade vendida"], errors="coerce").astype("Int64")
        df["Porcentagem de desconto"] = pd.to_numeric(df["Porcentagem de desconto"], errors="coerce").astype("Int64")
        df["Avaliação do produto"] = pd.to_numeric(df["Avaliação do produto"], errors="coerce")
        
    except Exception as e:
        logger.error("Erro ao converter tipos: %s", e)
        raise
    return df

@registrar_execucao
def remover_duplicatas(df):
    """
    Remove registros duplicados do dataframe.
    """
    logger.info("Removendo registros duplicados...")
    qtd_antes = len(df)
    colunas_negocio = [c for c in df.columns if not c.startswith("_")]
    df = df.drop_duplicates(subset=colunas_negocio, keep="first").reset_index(drop=True)
    qtd_removidos = qtd_antes - len(df)

    if qtd_removidos > 0:
        logger.warning(f"[AVISO] {qtd_removidos} registros duplicados removidos")
    else:
        logger.info("[OK] Nenhum registro duplicado encontrado")
    print()

    return df

def corrigir_formato_cpf(valor):
    """
    Corrige CPFs escritos sem pontuação e com 'X' no final (erro conhecido),
    reformatando para o padrão 000.000.000-00.
    Retorna o valor original caso não corresponda a esse erro específico.
    """
    if pd.isnull(valor):
        return valor

    valor_str = str(valor).strip()

    # Verifica o padrão do erro: 11 dígitos seguidos de X
    if valor_str.upper().endswith('X') and valor_str[:-1].isdigit() and len(valor_str[:-1]) == 11:
        digitos = valor_str[:-1]
        cpf_formatado = f"{digitos[0:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:11]}"
        return cpf_formatado

    return valor


@registrar_execucao
def tratar_formato_cpf(df, coluna_cpf):
    """
    Aplica a correção de formato nos valores de CPF que estão sem pontuação
    e com 'X' no final.

    Parâmetros:
        df (DataFrame): dataframe a ser tratado
        coluna_cpf (str): nome da coluna de CPF do cliente
    """
    logger.info("Executando tratamento de formato de CPF...")

    valores_originais = df[coluna_cpf].copy()

    df[coluna_cpf] = df[coluna_cpf].apply(corrigir_formato_cpf)

    qtd_corrigidos = (
        (df[coluna_cpf] != valores_originais)
        & df[coluna_cpf].notnull()
        & valores_originais.notnull()
    ).sum()

    if qtd_corrigidos > 0:
        logger.warning(f"[AVISO] '{coluna_cpf}': {qtd_corrigidos} valores reformatados (removido 'X' e adicionada pontuação)")
    else:
        logger.info(f"[OK] '{coluna_cpf}': nenhum valor no formato incorreto encontrado")
    print()

    return df

    
@registrar_execucao
def tratar_nulos_texto(df, colunas):
    """
    Preenche valores nulos nas colunas de texto especificadas com 'nao_informado'.

    Parâmetros:
        df (DataFrame): dataframe a ser tratado
        colunas (list): lista com os nomes das colunas a preencher
                         (definida em main.py)
    """
    logger.info("Executando tratamento de valores nulos em colunas de texto...")

    for coluna in colunas:

        if coluna == 'CPF do cliente':
            mask_invalido = df[coluna].astype(str).str.strip() == '123'
            qtd_invalidos = mask_invalido.sum()
            df.loc[mask_invalido, coluna] = np.nan

            if qtd_invalidos > 0:
                logger.warning(f"[AVISO] '{coluna}': {qtd_invalidos} valores '123' anulados")

        qtd_nulos = df[coluna].isnull().sum()

        if coluna != 'CPF do cliente' and coluna != 'E-mail de contato':
            df[coluna] = df[coluna].fillna('nao_informado')

        if qtd_nulos > 0:
            logger.warning(f"[AVISO] '{coluna}': {qtd_nulos} valores nulos preenchidos com 'nao_informado'")
        else:
            logger.info(f"[OK] '{coluna}': não havia valores nulos para preencher")
        print()

    return df


@registrar_execucao
def tratar_frete_nulo(df, coluna_frete, coluna_estado):
    """
    Substitui valores nulos na coluna de frete pela mediana do frete
    agrupada pela coluna de estado.

    Parâmetros:
        df (DataFrame): dataframe a ser tratado
        coluna_frete (str): nome da coluna de valor do frete
        coluna_estado (str): nome da coluna de estado, usada para o agrupamento
    """
    logger.info("Executando tratamento de nulos em 'Valor do frete'...")

    qtd_nulos = df[coluna_frete].isnull().sum()

    df[coluna_frete] = df.groupby(coluna_estado)[coluna_frete].transform(
        lambda x: x.fillna(x.median())
    )

    if qtd_nulos > 0:
        logger.warning(f"[AVISO] '{coluna_frete}': {qtd_nulos} valores nulos preenchidos com a mediana por '{coluna_estado}'")
    else:
        logger.info(f"[OK] '{coluna_frete}': não havia valores nulos para preencher")
    print()

    return df


@registrar_execucao
def criar_flag_avaliacao(df, coluna_avaliacao):
    """
    Cria a coluna 'Avaliacao informada' indicando se a avaliação do
    produto foi informada (True) ou não (False).

    Parâmetros:
        df (DataFrame): dataframe a ser tratado
        coluna_avaliacao (str): nome da coluna de avaliação do produto
    """
    logger.info("Executando criação da coluna 'Avaliacao informada'...")

    df['Avaliacao informada'] = df[coluna_avaliacao].notnull()

    if ('Avaliacao informada' in df.columns) and (df['Avaliacao informada'].dtype == bool):
        logger.info(f"[OK] Coluna 'Avaliacao informada' criada a partir de '{coluna_avaliacao}'")
    else:
        logger.error("[AVISO] Erro ao criar a coluna 'Avaliacao informada'")
    print()
    
    return df
    
def converter_data(valor):
    """
    faz o tratamento das colunas de data para o padrao ISO 8601 (YYYY-MM-DD) e retorna NaT para valores nao reconhecidos.
    """
    if pd.isnull(valor):
        return pd.NaT
    
    valor = str(valor).strip()
    
    formatos = [
        '%Y-%m-%d',   # ano-mes-dia (2024-01-31)
        '%Y/%m/%d',   # ano/mes/dia (2024/01/31)
        '%d-%m-%Y',   # dia-mes-ano (31-01-2024)
        '%d/%m/%Y',   # dia/mes/ano (31/01/2024)
        '%m-%d-%Y',   # mes-dia-ano (01-31-2024)
        '%m/%d/%Y',   # mes/dia/ano (01/31/2024)
    ]
    
    for fmt in formatos:
        try:
            return pd.to_datetime(valor, format=fmt)
        except ValueError:
            continue
    
    return pd.NaT  # nenhum formato bateu

@registrar_execucao
def tratar_datas(df, colunas):
    """
    Aplica a conversão de data em uma lista de colunas do dataframe,
    mantendo as colunas originais para rastreabilidade.

    Parâmetros:
        df (DataFrame): dataframe a ser tratado
        colunas (list): lista com os nomes das colunas de data a converter
    """
    logger.info("Executando tratamento de datas...")

    for coluna in colunas:
        df[f'{coluna} original'] = df[coluna]
        df[coluna] = df[coluna].apply(converter_data)
        df[coluna] = pd.to_datetime(df[coluna])

        nao_reconhecidas = df[coluna].isnull() & df[f'{coluna} original'].notnull()
        logger.warning(f"[AVISO] '{coluna}': {nao_reconhecidas.sum()} datas não reconhecidas")
    print()

    return df

def padronizar_texto(valor):
    
    #Padroniza uma string: remove espaços nas pontas e aplica capitalização.
    
    if pd.isnull(valor):
        return valor

    valor = str(valor).strip()
    valor = valor.lower()

    return valor


@registrar_execucao
def padronizar_colunas_texto(df, colunas):
    """
    Aplica a padronização de texto em uma lista de colunas do dataframe.
    Parâmetros:
        df (DataFrame): dataframe a ser tratado
        colunas (list): lista com os nomes das colunas a padronizar, essa lista esta em main.py
    """
    logger.info("Executando padronização de colunas de texto...")

    for coluna in colunas:
        df[coluna] = df[coluna].apply(padronizar_texto)

    logger.info(f"[OK] Colunas de texto padronizadas: {colunas}")
    print()
    
    return df

ESTADOS_VALIDOS = {
    'AC', 'AL', 'AP', 'AM', 'BA', 'CE', 'DF', 'ES', 'GO',
    'MA', 'MT', 'MS', 'MG', 'PA', 'PB', 'PR', 'PE', 'PI',
    'RJ', 'RN', 'RS', 'RO', 'RR', 'SC', 'SP', 'SE', 'TO'
}

MAPA_ESTADOS_NOME_PARA_SIGLA = {
    'ACRE': 'AC', 'ALAGOAS': 'AL', 'AMAPA': 'AP', 'AMAZONAS': 'AM',
    'BAHIA': 'BA', 'CEARA': 'CE', 'DISTRITO FEDERAL': 'DF',
    'ESPIRITO SANTO': 'ES', 'GOIAS': 'GO', 'MARANHAO': 'MA',
    'MATO GROSSO': 'MT', 'MATO GROSSO DO SUL': 'MS', 'MINAS GERAIS': 'MG',
    'PARA': 'PA', 'PARAIBA': 'PB', 'PARANA': 'PR', 'PERNAMBUCO': 'PE',
    'PIAUI': 'PI', 'RIO DE JANEIRO': 'RJ', 'RIO GRANDE DO NORTE': 'RN',
    'RIO GRANDE DO SUL': 'RS', 'RONDONIA': 'RO', 'RORAIMA': 'RR',
    'SANTA CATARINA': 'SC', 'SAO PAULO': 'SP', 'SERGIPE': 'SE',
    'TOCANTINS': 'TO'
}


def padronizar_estado(valor):
    """
    Padroniza a coluna Estado para sigla (UF) maiúscula.
    Aceita tanto sigla quanto nome por extenso (sem acento ou com acento).
    Retorna NaN se o valor não corresponder a nenhum estado válido.
    """
    if pd.isnull(valor):
        return 'nao_informado'

    valor = str(valor).strip().upper()

    # Remove acentuação, pra o dicionário funcionar mesmo com "São Paulo" ou "SAO PAULO"
    valor_sem_acento = (
        uni.normalize('NFKD', valor)
        .encode('ASCII', 'ignore')
        .decode('ASCII')
    )

    if valor_sem_acento in ESTADOS_VALIDOS:
        return valor_sem_acento

    if valor_sem_acento in MAPA_ESTADOS_NOME_PARA_SIGLA:
        return MAPA_ESTADOS_NOME_PARA_SIGLA[valor_sem_acento]

    return 'nao_informado'


@registrar_execucao
def padronizar_coluna_estado(df, coluna):
    """
    Aplica a padronização de estado (UF) em uma coluna do dataframe.
    """
    logger.info("Executando padronização da coluna de estado...")

    df[coluna] = df[coluna].apply(padronizar_estado)

    logger.info(f"[OK] Coluna '{coluna}' padronizada para sigla (UF)")
    print()

    return df


PRODUTOS_VALIDOS = {'Notebook', 'Smartwatch', 'Smartphone'}

MAPA_CORRECAO_PRODUTOS = {
    'NOT-BOOK': 'Notebook',
    'SMART WATCHI': 'Smartwatch',
    'SMART PHON': 'Smartphone',
}

def padronizar_produto(valor):
    """
    Corrige erros conhecidos de digitação nos nomes de produto e valida
    contra a lista de produtos esperados. Retorna NaN se o valor não
    corresponder a nenhum produto válido ou corrigível.
    """
    if pd.isnull(valor):
        return 'nao_informado'

    valor_limpo = str(valor).strip().upper()

    # Caso já seja um nome válido (ignorando maiúsc/minúsc)
    for produto in PRODUTOS_VALIDOS:
        if valor_limpo == produto.upper():
            return produto

    # Caso seja um erro conhecido
    if valor_limpo in MAPA_CORRECAO_PRODUTOS:
        return MAPA_CORRECAO_PRODUTOS[valor_limpo]

    # Não reconhecido
    return 'nao_informado'

@registrar_execucao
def tratar_produtos(df, coluna):
    """
    Aplica a padronização de nomes de produto numa coluna do dataframe.
    Relata erros desconhecidos (não corrigidos automaticamente) antes de anulá-los.
    """
    logger.info("Executando tratamento de nomes de produto...")

    valores_originais = df[coluna].copy()

    df[coluna] = df[coluna].apply(padronizar_produto)

    # Identifica o que virou nulo mas não era nulo originalmente
    mask_nao_reconhecido = (df[coluna] == 'nao_informado') & valores_originais.notnull()
    desconhecidos = valores_originais[mask_nao_reconhecido].unique()

    if len(desconhecidos) > 0:
        logger.warning(f"[AVISO] {mask_nao_reconhecido.sum()} valores de '{coluna}' não reconhecidos e anulados:")
        for val in desconhecidos:
            print(f"   - '{val}'")
    else:
        logger.info(f"[OK] Todos os valores de '{coluna}' foram reconhecidos ou corrigidos.")
    print()

    return df


MAPA_SEXO = {
    '1': 'M',
    '2': 'F',
    'M': 'M',
    'F': 'F',
    'Outro': 'Outro'
}

@registrar_execucao
def tratar_sexo(df, coluna):
    """
    Padroniza a coluna de sexo para 'M', 'F' ou 'Outro'.
    Tratando o problema de valores como '1' e '2' que representam masculino e feminino, respectivamente.
    """
    def converter(valor):
        if pd.isnull(valor):
            return valor
        
        valor = str(valor).strip()
        
        return MAPA_SEXO.get(valor, valor)
    
    logger.info("Executando padronização da coluna de sexo...")

    df[coluna] = df[coluna].apply(converter)

    logger.info(f"[OK] Coluna '{coluna}' padronizada. Valores únicos: {df[coluna].unique()}")
    print()

    return df

@registrar_execucao
def tratar_valores_negativos(df, colunas):
    """
    Corrige valores negativos nas colunas informadas, convertendo-os
    para positivos (assume-se erro de digitação/sinal). Demais valores
    permanecem inalterados.

    Parâmetros:
        df (DataFrame): dataframe a ser tratado
        colunas (list): lista com os nomes das colunas a corrigir
    """
    logger.info("Executando correção de valores negativos...")

    for coluna in colunas:
        mask_negativos = df[coluna] < 0
        qtd_negativos = mask_negativos.sum()

        df[coluna] = df[coluna].abs()

        if qtd_negativos > 0:
            logger.warning(f"[AVISO] '{coluna}': {qtd_negativos} valores negativos corrigidos para positivos")
        else:
            logger.info(f"[OK] '{coluna}': não havia valores negativos para corrigir")
    print()

    return df


@registrar_execucao
def tratar_email_sem_arroba(df, coluna_email):
    """
    Corrige e-mails que não possuem '@' na string, mas já contêm o domínio
    'exemplo.com' grudado no final (ex: 'cliente47697exemplo.com').
    Insere o '@' logo antes da ocorrência de 'exemplo.com'.

    Parâmetros:
        df (DataFrame): dataframe a ser tratado
        coluna_email (str): nome da coluna de e-mail de contato
    """
    logger.info("Executando correção de e-mails sem '@'...")

    dominio = 'exemplo.com'

    df[coluna_email] = df[coluna_email].str.strip()

    mask_sem_arroba = (
        ~df[coluna_email].str.contains('@', na=False)
        & df[coluna_email].str.endswith(dominio, na=False)
    )
    qtd_corrigidos = mask_sem_arroba.sum()

    df.loc[mask_sem_arroba, coluna_email] = (
        df.loc[mask_sem_arroba, coluna_email].str[:-len(dominio)] + '@' + dominio
    )

    if qtd_corrigidos > 0:
        logger.warning(f"[AVISO] '{coluna_email}': {qtd_corrigidos} valores sem '@' corrigidos (inserido antes de '{dominio}')")
    else:
        logger.info(f"[OK] '{coluna_email}': nenhum valor sem '@' encontrado")
    print()

    return df


@registrar_execucao
def adicionar_dominio_email(df, coluna_email):
    """
    Garante que todos os e-mails da coluna terminem com '@exemplo.com'.
    Caso o valor não termine com esse domínio, ele é adicionado ao final.

    Parâmetros:
        df (DataFrame): dataframe a ser tratado
        coluna_email (str): nome da coluna de e-mail de contato
    """
    logger.info("Executando verificação de domínio de e-mail...")

    dominio = '@exemplo.com'

    mask_sem_dominio = ~df[coluna_email].str.endswith(dominio, na=False)
    qtd_corrigidos = mask_sem_dominio.sum()

    df.loc[mask_sem_dominio, coluna_email] = df.loc[mask_sem_dominio, coluna_email].astype(str) + dominio

    if qtd_corrigidos > 0:
        logger.warning(f"[AVISO] '{coluna_email}': {qtd_corrigidos} valores sem '{dominio}' corrigidos")
    else:
        logger.info(f"[OK] '{coluna_email}': todos os valores já continham '{dominio}'")
    print()

    return df

@registrar_execucao
def transformar_para_bool(df, colunas):
    """
    Transforma colunas de texto com valores 'Sim' e 'Não' em booleanos True/False.

    Parâmetros:
        df (DataFrame): dataframe a ser tratado
        colunas (list): lista com os nomes das colunas a transformar
    """
    logger.info("Executando transformação de colunas de texto para booleano...")

    for coluna in colunas:
        # Se a coluna já for booleana (bool nativo), não precisa reprocessar
        if pd.api.types.is_bool_dtype(df[coluna]):
            logger.info(f"[OK] '{coluna}': já é booleana, nenhuma transformação necessária")
            continue
        
        df[coluna] = df[coluna].astype(str).str.strip().str.lower().map({"sim": True,
                                                                         "não": False,
                                                                         "nao": False,
                                                                         "true": True,
                                                                         "false": False,
                                                                          "1": True,
                                                                          "0": False})

        if df[coluna].isnull().any():
            logger.warning(f"[AVISO] '{coluna}': alguns valores não eram 'Sim' ou 'Não' e foram convertidos para NaN")
        else:
            logger.info(f"[OK] '{coluna}': todos os valores transformados para booleano")

        if not pd.api.types.is_bool_dtype(df[coluna]):
            try:
                df[coluna] = df[coluna].astype(bool)
                logger.info(f"[OK] '{coluna}': convertida para dtype bool")
            except (TypeError, ValueError):
                logger.warning(f"[AVISO] '{coluna}': não foi possível converter para dtype bool (provavelmente contém NaN)")
    print()

    return df

@registrar_execucao
def normalizar_nome_coluna(df):
    """
    Normaliza os nomes das colunas de um DataFrame, removendo acentos, caracteres especiais e espaços.
    """
    logger.info("Normalizando nomes das colunas...")
    colunas_novas = []

    for col in df.columns:
        col_str = str(col).replace("-", "")
        col_str = col_str.lower().strip()
        col_str =  uni.normalize('NFD', col_str).encode('ascii', 'ignore').decode('utf-8')
        col_str = re.sub(r'[^a-zA-Z0-9_\s]', '', col_str)
        col_str = col_str.replace(" ", "_")
        col_str = re.sub(r'_+', '_', col_str)
        colunas_novas.append(col_str)

    df.columns = colunas_novas

    logger.info(f"[OK] Quantidade de nomes das colunas normalizados: {len(df.columns)}")
    print()

    return df


COLUNA_CPF = 'CPF do cliente'
COLUNAS_COM__NULOS = ['CPF do cliente', 'Cidade']
COLUNA_AVALIACAO = 'Avaliação do produto'
COLUNAS_TEXTO = ['Cidade', 'Status de envio']
COLUNAS_DATA = ['Data da venda', 'Data da retirada']
COLUNA_ESTADO = 'Estado'
COLUNA_FRETE = 'Valor do frete'
COLUNA_PRODUTO = 'Produto'
COLUNA_SEXO = 'Sexo do cliente'
COLUNAS_NUMERICAS_NEGATIVAS = ['Quantidade vendida', 'Preço unitário']
COLUNA_EMAIL = 'E-mail de contato'
COLUNAS_BOOL = ['Status de desconto', 'Item promocional']

def processar_silver(df):
    df_silver = df.copy()
    df_silver = conversao_tipos(df_silver)
    df_silver = remover_duplicatas(df_silver)
    df_silver = tratar_formato_cpf(df_silver, COLUNA_CPF) 
    df_silver = tratar_nulos_texto(df_silver, COLUNAS_COM__NULOS)
    df_silver = criar_flag_avaliacao(df_silver, COLUNA_AVALIACAO)
    df_silver = tratar_datas(df_silver, COLUNAS_DATA)
    df_silver = padronizar_colunas_texto(df_silver, COLUNAS_TEXTO)
    df_silver = padronizar_coluna_estado(df_silver, COLUNA_ESTADO)
    df_silver = tratar_frete_nulo(df_silver, COLUNA_FRETE, COLUNA_ESTADO)
    df_silver = tratar_produtos(df_silver, COLUNA_PRODUTO)
    df_silver = tratar_sexo(df_silver, COLUNA_SEXO)
    df_silver = tratar_valores_negativos(df_silver, COLUNAS_NUMERICAS_NEGATIVAS)
    df_silver = tratar_email_sem_arroba(df_silver, COLUNA_EMAIL)
    df_silver = adicionar_dominio_email(df_silver, COLUNA_EMAIL)
    df_silver = transformar_para_bool(df_silver, COLUNAS_BOOL)
    df_silver = normalizar_nome_coluna(df_silver)

    return df_silver