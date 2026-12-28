#!/usr/bin/env python3
"""Acesso à planilha experimental via conta de serviço (gspread).

Substitui a ponte por Apps Script Web App: em vez de URL + token (que exigia
reimplantar a cada rotação), a planilha é compartilhada com o e-mail da conta
de serviço e os scripts a abrem direto pela Google Sheets API.

A chave JSON da conta de serviço NUNCA é versionada (ver .gitignore). O caminho
padrão é credenciais_sa.json na raiz do repositório; pode ser sobrescrito por
--credenciais ou pela variável de ambiente GOOGLE_APPLICATION_CREDENTIALS.
"""

from __future__ import annotations

import json
import os
import re
import time
import unicodedata
from pathlib import Path
from typing import Any

import gspread


RAIZ = Path(__file__).resolve().parents[1]
CREDENCIAIS_PADRAO = RAIZ / "credenciais_sa.json"
ID_LOCAL = RAIZ / "spreadsheet_id.local"  # arquivo gitignored (uso local)
CACHE_ENV = "PLANILHA_CACHE_JSON"


class LocalWorksheet:
    """Subconjunto read-only de gspread.Worksheet, usado por cache local."""

    def __init__(self, title: str, values: list[list[Any]]):
        self.title = title
        self._values = [list(r) for r in values]

    def get_all_values(self, *args, **kwargs) -> list[list[Any]]:  # noqa: ARG002
        return [list(r) for r in self._values]

    def get_values(self, range_name: str | None = None, *args, **kwargs) -> list[list[Any]]:  # noqa: ARG002
        return _slice_a1(self._values, range_name)

    def row_values(self, row: int) -> list[Any]:
        idx = max(int(row) - 1, 0)
        return list(self._values[idx]) if idx < len(self._values) else []


class LocalSpreadsheet:
    """Subconjunto read-only de gspread.Spreadsheet, usado por cache local."""

    def __init__(self, worksheets: dict[str, list[list[Any]]]):
        self._worksheets = {
            nome: LocalWorksheet(nome, valores)
            for nome, valores in worksheets.items()
        }

    def worksheet(self, nome: str) -> LocalWorksheet:
        try:
            return self._worksheets[nome]
        except KeyError as exc:
            raise gspread.WorksheetNotFound(nome) from exc

    def worksheets(self) -> list[LocalWorksheet]:
        return list(self._worksheets.values())

    def add_worksheet(self, *args, **kwargs):  # noqa: ANN001, ARG002
        raise RuntimeError("Cache local e read-only; escrita na planilha desabilitada.")


def _coluna_indice_zero(letras: str | None, default: int) -> int:
    if not letras:
        return default
    n = 0
    for c in letras.upper():
        if not ("A" <= c <= "Z"):
            continue
        n = n * 26 + (ord(c) - 64)
    return max(n - 1, 0)


def _slice_a1(valores: list[list[Any]], range_a1: str | None) -> list[list[Any]]:
    """Recorta matriz local para intervalos A1 simples usados pelos scripts."""
    if not range_a1:
        return [list(r) for r in valores]
    rng = str(range_a1).split("!", 1)[-1].upper().replace("$", "").strip()
    if ":" not in rng:
        rng = f"{rng}:{rng}"
    m = re.fullmatch(r"([A-Z]*)(\d*)\:([A-Z]*)(\d*)", rng)
    if not m:
        return [list(r) for r in valores]
    col_ini_s, lin_ini_s, col_fim_s, lin_fim_s = m.groups()
    col_ini = _coluna_indice_zero(col_ini_s, 0)
    col_fim = _coluna_indice_zero(col_fim_s, max((len(r) for r in valores), default=0) - 1)
    lin_ini = max(int(lin_ini_s) - 1, 0) if lin_ini_s else 0
    lin_fim = int(lin_fim_s) if lin_fim_s else len(valores)
    if col_fim < col_ini:
        col_ini, col_fim = col_fim, col_ini
    out: list[list[Any]] = []
    for linha in valores[lin_ini:lin_fim]:
        row = list(linha)
        out.append(row[col_ini:min(len(row), col_fim + 1)])
    return out


def _cache_configurado() -> Path | None:
    valor = os.getenv(CACHE_ENV)
    if not valor:
        return None
    caminho = Path(valor)
    if not caminho.is_absolute():
        caminho = RAIZ / caminho
    return caminho


def _abrir_cache(caminho: Path) -> LocalSpreadsheet:
    with caminho.open("r", encoding="utf-8") as f:
        payload = json.load(f)
    abas = payload.get("worksheets") or {}
    if not isinstance(abas, dict):
        raise RuntimeError(f"Cache invalido em {caminho}: campo worksheets ausente.")
    return LocalSpreadsheet({str(k): v.get("values", []) if isinstance(v, dict) else v for k, v in abas.items()})


def id_planilha(config: dict) -> str:
    """ID da planilha SEM expor no repo público.

    Ordem: variável de ambiente SPREADSHEET_ID (GitHub Secret no CI) ->
    arquivo local `spreadsheet_id.local` (gitignored) -> config (se preenchido).
    """
    env = os.getenv("SPREADSHEET_ID")
    if env and env.strip():
        return env.strip()
    if ID_LOCAL.exists():
        valor = ID_LOCAL.read_text(encoding="utf-8").strip()
        if valor:
            return valor
    valor = str((config or {}).get("spreadsheet_id") or "").strip()
    if not valor:
        raise RuntimeError(
            "ID da planilha não definido. Configure o Secret/variável SPREADSHEET_ID "
            "(CI) ou crie o arquivo spreadsheet_id.local na raiz (uso local)."
        )
    return valor


def resolver_credenciais(caminho: str | Path | None = None) -> Path:
    if caminho:
        return Path(caminho)
    env = os.getenv("GOOGLE_APPLICATION_CREDENTIALS") or os.getenv("GCP_SA_KEY_FILE")
    if env:
        return Path(env)
    return CREDENCIAIS_PADRAO


def _cliente(credenciais: str | Path | None = None):
    cred = resolver_credenciais(credenciais)
    if not cred.exists():
        raise FileNotFoundError(
            f"Credenciais da conta de serviço não encontradas em {cred}. "
            "Salve a chave JSON como credenciais_sa.json na raiz do repo, ou "
            "defina GOOGLE_APPLICATION_CREDENTIALS."
        )
    # utf-8-sig tolera BOM (que pode ser inserido ao gravar a chave a partir de secret).
    with cred.open("r", encoding="utf-8-sig") as arquivo:
        info = json.load(arquivo)
    return gspread.service_account_from_dict(info)


# Erros TRANSITORIOS da API do Google (servidor/limite), que devem ser re-tentados em
# vez de derrubar o workflow. Inclui 5xx (ex.: "[500]: Internal error encountered") e
# limites/rate (429). A maior concorrencia entre os fluxos de 15 min torna isso mais comum.
_API_TRANSITORIA = ("429", "500", "502", "503", "internal error", "quota",
                    "rate limit", "backenderror", "service is currently unavailable",
                    "deadline", "timeout")


def _erro_api_transitorio(e) -> bool:
    msg = str(e).lower()
    return any(t in msg for t in _API_TRANSITORIA)


def _com_retry(fn, *, tentativas: int = 5, base: int = 10, rotulo: str = "api"):
    """Executa fn() com retry exponencial em erros TRANSITORIOS da API (5xx/429).
    Erros nao transitorios (permissao, planilha inexistente, etc.) sobem na hora."""
    for tentativa in range(1, tentativas + 1):
        try:
            return fn()
        except gspread.exceptions.APIError as e:
            if not _erro_api_transitorio(e) or tentativa >= tentativas:
                raise
            espera = base * tentativa
            print(f"[{rotulo}] erro transitorio da API ({str(e)[:70]}); "
                  f"retry {tentativa}/{tentativas} em {espera}s")
            time.sleep(espera)


def abrir_planilha(spreadsheet_id: str, credenciais: str | Path | None = None):
    """Abre o workbook (Spreadsheet) inteiro, para acessar várias abas."""
    cache = _cache_configurado()
    if cache:
        if not cache.exists():
            raise FileNotFoundError(f"Cache local da planilha nao encontrado em {cache}.")
        return _abrir_cache(cache)
    return _com_retry(lambda: _cliente(credenciais).open_by_key(spreadsheet_id),
                      rotulo="abrir_planilha")


def abrir_worksheet(spreadsheet_id: str, aba: str, credenciais: str | Path | None = None):
    """Abre uma aba específica usando a conta de serviço."""
    return abrir_planilha(spreadsheet_id, credenciais).worksheet(aba)


def aba_por_nome(sh, nome: str, linhas: int = 1000, colunas: int = 26):
    """Retorna a aba; cria se não existir."""
    try:
        return sh.worksheet(nome)
    except gspread.WorksheetNotFound:
        return sh.add_worksheet(title=nome, rows=max(linhas, 100), cols=max(colunas, 1))


def append_aba(sh, nome: str, cabecalho: list[str], linhas: list[list[Any]],
               colunas_percentuais: list[int] | None = None) -> int:
    """Acrescenta linhas ao fim da aba (cria + cabeçalho + formato % na 1ª vez).

    colunas_percentuais: índices 1-based de colunas a formatar como porcentagem
    (os valores devem ser frações 0-1).
    """
    ws = aba_por_nome(sh, nome, linhas=20000, colunas=max(len(cabecalho), 1))
    try:
        tem_header = bool(ws.acell("A1").value)
    except Exception:  # noqa: BLE001
        tem_header = False
    if not tem_header:
        ws.update(range_name="A1", values=[cabecalho], value_input_option="RAW")
        try:
            ws.freeze(rows=1)
        except Exception:  # noqa: BLE001
            pass
        for c in (colunas_percentuais or []):
            letra = _coluna_letra(c)
            try:
                ws.format(f"{letra}2:{letra}20000",
                          {"numberFormat": {"type": "PERCENT", "pattern": "0.00%"}})
            except Exception:  # noqa: BLE001
                pass
    if linhas:
        ws.append_rows([list(r) for r in linhas], value_input_option="RAW")
    return len(linhas)


def escrever_aba(sh, nome: str, cabecalho: list[str], linhas: list[list[Any]],
                 colunas_percentuais: list[int] | None = None) -> int:
    """Limpa e grava cabeçalho + linhas em UMA escrita em lote (1 chamada).

    colunas_percentuais: índices 1-based formatados como % (valores em fração 0-1).
    """
    ws = aba_por_nome(sh, nome, linhas=len(linhas) + 10, colunas=len(cabecalho))
    ws.clear()
    ws.update(range_name="A1", values=[cabecalho] + linhas, value_input_option="RAW")
    try:
        ws.freeze(rows=1)
    except Exception:  # noqa: BLE001
        pass
    for c in (colunas_percentuais or []):
        letra = _coluna_letra(c)
        try:
            ws.format(f"{letra}2:{letra}{len(linhas) + 1}",
                      {"numberFormat": {"type": "PERCENT", "pattern": "0.00%"}})
        except Exception:  # noqa: BLE001
            pass
    return len(linhas)


def dropdown(ws, col_1based: int, linha_ini: int, linha_fim: int, opcoes: list[str]) -> None:
    """Aplica validação de dados (lista suspensa) numa coluna."""
    req = {"setDataValidation": {
        "range": {"sheetId": ws.id, "startRowIndex": linha_ini - 1, "endRowIndex": linha_fim,
                  "startColumnIndex": col_1based - 1, "endColumnIndex": col_1based},
        "rule": {"condition": {"type": "ONE_OF_LIST",
                               "values": [{"userEnteredValue": o} for o in opcoes]},
                 "showCustomUi": True, "strict": False}}}
    try:
        ws.spreadsheet.batch_update({"requests": [req]})
    except Exception:  # noqa: BLE001
        pass


def ler_valores(ws, range_a1: str = "A:M") -> list[list[Any]]:
    """Lê os valores do intervalo (1 chamada de API), sem formatação.

    UNFORMATTED_VALUE retorna números crus (ex.: 0.8887 em vez de "88,87%"),
    o que permite comparar confiança numericamente na reclassificação.
    """
    # Retry em erros transitorios (429 quota E 5xx server, ex.: [500] Internal error).
    return _com_retry(
        lambda: ws.get_values(range_a1, value_render_option="UNFORMATTED_VALUE"),
        tentativas=5, base=30, rotulo="ler_valores")


def ler_coluna_ids_gravados(sh, aba: str, range_a1: str = "C:C") -> list[list[Any]]:
    """Coluna de ids de uma aba de resultado; [] SOMENTE se a aba nao existe.

    Falha de leitura (429, 5xx, rede) sobe para quem chamou depois dos retries.
    Devolver vazio nesse caso faria a base inteira parecer pendente, ser refeita
    e ACRESCENTADA a aba, o que levou a planilha a 96% do limite de celulas
    entre outubro e dezembro de 2026.
    """
    try:
        ws = _com_retry(lambda: sh.worksheet(aba), base=30, rotulo=f"abrir {aba}")
    except gspread.WorksheetNotFound:
        return []
    return ler_valores(ws, range_a1)


def ler_historico_combinado(sh, aba_historico: str,
                            arquivo_csv: str | Path | None = None,
                            range_a1: str = "A:X") -> list[list[Any]]:
    """Lê RECLASS_HISTORICO da planilha viva e, se `arquivo_csv` for dado,
    combina com um export arquivado (Fase 1/3 do plano de redução de células,
    09/2026) -- necessário desde que a aba viva foi truncada: só mantém
    entradas recentes; o histórico anterior ao truncamento só existe no
    arquivo (ver scripts/migracoes/exportar_reclass_historico.py e
    scripts/migracoes/truncar_reclass_historico.py).

    O cabeçalho vem da planilha viva (fonte de verdade do schema atual); as
    linhas do arquivo são concatenadas ANTES das linhas da planilha viva --
    a ordem não importa para quem consome (ambos os consumidores, restaurar
    por data de corte e conferir alinhamento, tomam a entrada mais recente
    por id/linha, não dependem de ordem de leitura).

    Sem `arquivo_csv`: comportamento idêntico a ler antes (só a planilha
    viva) -- retrocompatível com quem chamava a leitura direta.
    """
    hist_vivo = ler_valores(sh.worksheet(aba_historico), range_a1)
    if not arquivo_csv:
        return hist_vivo

    import csv  # noqa: PLC0415

    caminho = Path(arquivo_csv)
    with caminho.open("r", encoding="utf-8", newline="") as f:
        linhas_arquivo = list(csv.reader(f))
    if not linhas_arquivo:
        return hist_vivo

    cabecalho = hist_vivo[0] if hist_vivo else linhas_arquivo[0]
    dados_arquivo = linhas_arquivo[1:]
    dados_vivo = hist_vivo[1:] if hist_vivo else []
    return [cabecalho] + dados_arquivo + dados_vivo


def _norm_veredito(valor) -> str | None:
    """Normaliza uma celula de conferencia: 'Correto' (qualquer caixa) -> 'Correto';
    qualquer outro valor nao vazio -> 'Errado'; vazio -> None (nao validado)."""
    s = str(valor or "").strip()
    if not s:
        return None
    return "Correto" if s.casefold() == "correto" else "Errado"


def normalizar_cabecalho(valor: Any) -> str:
    """Normaliza cabecalho: sem acento, caixa, espacos duplicados e espacos nas pontas."""
    texto = unicodedata.normalize("NFKD", str(valor or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(texto.split()).casefold()


def mapa_cabecalhos(cabecalho: list[Any]) -> dict[str, int]:
    """Mapa normalizado -> indice 1-based."""
    return {normalizar_cabecalho(nome): i for i, nome in enumerate(cabecalho, start=1)}


_CATEGORIAS_CANONICAS_CACHE: dict[str, str] | None = None
CONFIG_CATEGORIAS_CANONICAS = RAIZ / "config_categorias_canonicas.json"


def _carregar_mapa_categorias_canonicas() -> dict[str, str]:
    global _CATEGORIAS_CANONICAS_CACHE
    if _CATEGORIAS_CANONICAS_CACHE is None:
        try:
            dados = json.loads(CONFIG_CATEGORIAS_CANONICAS.read_text(encoding="utf-8"))
            _CATEGORIAS_CANONICAS_CACHE = dict(dados.get("mapa", {}))
        except Exception:  # noqa: BLE001
            _CATEGORIAS_CANONICAS_CACHE = {}
    return _CATEGORIAS_CANONICAS_CACHE


def normalizar_categoria(categoria: str) -> str:
    """Converte um nome de categoria obsoleto (renomeado no GLPI) para o nome
    atual, usando o mapa de-para em config_categorias_canonicas.json.

    Aplicar SEMPRE que uma categoria da coluna 'CATEGORIA COMPLETA' (rotulo
    historico/verdade do GLPI) for usada como rotulo de treino, referencia de
    comparacao (decisao/veto) ou saida de diagnostico — para que o pipeline
    inteiro (classificacao, reclassificacao, decisao validada, cruzamento de
    taxonomia) veja sempre a nomenclatura atual, mesmo quando o historico da
    planilha ainda tem o nome antigo. Categorias fora do mapa retornam
    inalteradas. Novos casos de renomeacao do GLPI devem ser adicionados ao
    JSON, nao hardcoded em scripts individuais.
    """
    mapa = _carregar_mapa_categorias_canonicas()
    return mapa.get(categoria, categoria)


ABA_MUDANCA_CATEGORIAS = "MUDANCA_CATEGORIAS"


def ler_mudanca_categorias(sh) -> dict[str, str]:
    """{id_chamado: categoria nova} dos chamados reclassificados um a um.

    Em 28/12/2026 o pesquisador reviu as categorias e trocou 2.858 chamados no
    GLPI. As conferencias M/N/P e a manual Q desses chamados foram feitas sobre
    as categorias antigas e ficam como registro do experimento. Para treino e
    comparacao vale a decisao mais nova, que esta nesta aba.

    Exige os cabecalhos 'ID Chamado' e 'Categoria nova'. Sem a aba, avisa e
    devolve vazio.
    """
    try:
        bloco = sh.worksheet(ABA_MUDANCA_CATEGORIAS).get_values(
            "A:H", value_render_option="UNFORMATTED_VALUE")
    except Exception as exc:  # noqa: BLE001
        print(f"[aviso] aba {ABA_MUDANCA_CATEGORIAS} indisponivel: {type(exc).__name__}")
        return {}
    mapa = mapa_cabecalhos(bloco[0]) if bloco else {}
    c_id = mapa.get(normalizar_cabecalho("ID Chamado"))
    c_cat = mapa.get(normalizar_cabecalho("Categoria nova"))
    if not c_id or not c_cat:
        return {}
    out: dict[str, str] = {}
    for linha in bloco[1:]:
        if len(linha) < max(c_id, c_cat):
            continue
        id_chamado = str(linha[c_id - 1] or "").strip()
        try:
            id_chamado = str(int(float(id_chamado)))
        except (TypeError, ValueError):
            pass
        categoria = normalizar_categoria(str(linha[c_cat - 1] or "").strip())
        if id_chamado and categoria:
            out[id_chamado] = categoria
    return out


def localizar_coluna(cabecalho: list[Any], nomes: list[str] | tuple[str, ...],
                     default_1based: int) -> int:
    """Localiza a primeira coluna por cabecalho normalizado; usa fallback posicional."""
    mapa = mapa_cabecalhos(cabecalho)
    for nome in nomes:
        idx = mapa.get(normalizar_cabecalho(nome))
        if idx:
            return idx
    return default_1based


def ler_conferencias(sh, aba_principal: str, col_glpi_1based: int = 13,
                     col_ia_1based: int = 14, col_reclass_1based: int = 16,
                     chave: str = "linha") -> dict:
    """Le as CONFERENCIAS HUMANAS da aba principal (modo de validacao atual).

    Convencao definida pelo usuario, em CHAMADOS_ESQUELETO_REDUZIDO:
    - coluna M (CONFERENCIA GLPI):   a classificacao historica (col C) esta 'Correto'/'Errado';
    - coluna N (CONFERENCIA IA):     a classificacao da IA (col G) esta 'Correto'/'Errado';
    - coluna P (CONFERENCIA IA - 2): a RECLASSIFICACAO (col O) esta 'Correto'/'Errado'.
    'Correto' (qualquer caixa) = acerto; outro valor nao vazio = 'Errado'; vazio = nao validado.

    Retorna {linha_planilha (str): {'ia': ..., 'glpi': ..., 'reclass': ...}} (cada um
    'Correto'|'Errado'|None) apenas para linhas com ao menos uma das colunas preenchida.
    A linha_planilha e a propria posicao na planilha (cabecalho na linha 1).
    Independente da ordem das colunas. Read-only.
    """
    try:
        ws = sh.worksheet(aba_principal)
        bloco = ws.get_values("A:P", value_render_option="UNFORMATTED_VALUE")
    except Exception:  # noqa: BLE001
        return {}
    cab = bloco[0] if bloco else []
    col_glpi_1based = localizar_coluna(
        cab, ("CONFERENCIA GLPI", "CONFERÊNCIA GLPI"), col_glpi_1based)
    col_ia_1based = localizar_coluna(
        cab, ("CONFERENCIA IA", "CONFERÊNCIA IA"), col_ia_1based)
    col_reclass_1based = localizar_coluna(
        cab, ("CONFERENCIA IA - 2", "CONFERÊNCIA IA - 2"), col_reclass_1based)

    out = {}
    for pos, linha in enumerate(bloco[1:], start=2):
        def _cel(c1):
            idx = c1 - 1
            return _norm_veredito(linha[idx]) if len(linha) > idx else None
        v_glpi = _cel(col_glpi_1based)
        v_ia = _cel(col_ia_1based)
        v_reclass = _cel(col_reclass_1based)
        if v_ia is None and v_glpi is None and v_reclass is None:
            continue
        if chave == "id":
            bruto = str(linha[0] or "").strip() if linha else ""
            try:
                k = str(int(float(bruto))) if bruto else ""
            except (TypeError, ValueError):
                k = bruto
            if not k:
                continue
        else:
            k = str(pos)
        out[k] = {"ia": v_ia, "glpi": v_glpi, "reclass": v_reclass}
    return out


def indice_coluna_por_cabecalho(ws, nome: str, default_1based: int) -> int:
    """Indice (1-based) da coluna cujo cabecalho (linha 1) casa com `nome`
    (normalizado: sem caixa, sem espacos extras e SEM acentos). Se nao encontrar,
    retorna default_1based."""
    try:
        cab = ws.row_values(1)
    except Exception:  # noqa: BLE001
        return default_1based
    alvo = normalizar_cabecalho(nome)
    for i, c in enumerate(cab, start=1):
        if normalizar_cabecalho(c) == alvo:
            return i
    return default_1based


def escrever_coluna_por_linha(ws, col_1based: int, mapa: dict,
                              value_input_option: str = "RAW") -> int:
    """Escreve valores em celulas especificas de UMA coluna, em 1 chamada (batch_update).

    mapa: {linha_1based: valor}. Nao toca em nenhuma outra celula/coluna — preserva
    G (classificacao original), M/N (conferencias) e demais campos.
    """
    if not mapa:
        return 0
    letra = _coluna_letra(col_1based)
    data = [{"range": f"{letra}{int(ln)}", "values": [[mapa[ln]]]} for ln in sorted(mapa)]
    ws.batch_update(data, value_input_option=value_input_option)
    return len(data)


def _coluna_letra(indice_1based: int) -> str:
    """Converte índice de coluna (1=A) para letra(s) A1."""
    letras = ""
    n = indice_1based
    while n > 0:
        n, resto = divmod(n - 1, 26)
        letras = chr(65 + resto) + letras
    return letras


def _normalizar(bloco: list[list[Any]], n_linhas: int, n_cols: int) -> list[list[Any]]:
    """Garante matriz n_linhas x n_cols preenchendo com '' (get_values corta vazios)."""
    saida = []
    for i in range(n_linhas):
        linha = list(bloco[i]) if i < len(bloco) else []
        linha = linha[:n_cols] + [""] * (n_cols - len(linha))
        saida.append(linha)
    return saida


def exportar_lote_gj(
    ws,
    linhas: list[dict[str, Any]],
    col_inicio: int = 7,   # G
    col_fim: int = 10,     # J
    col_conferencia: int = 13,  # M
    respeitar_conferencia: bool = True,
    ignorar_vazios: bool = True,
) -> dict[str, Any]:
    """Grava G:J em UMA escrita em lote (read-modify-write em bloco).

    - Pula linhas com CONFERÊNCIA (col M) verdadeira.
    - Não sobrescreve célula com valor vazio (preserva o que já está na planilha).
    Faz 2 leituras (bloco G:J + coluna M, em 1 batch_get) e 1 escrita.
    """
    alvos = {
        int(item["linha"]): (item.get("valores") or [])
        for item in linhas
        if int(item.get("linha", 0)) >= 2
    }
    if not alvos:
        return {"ok": False, "erro": "linhas_sem_numero_valido"}

    min_l, max_l = min(alvos), max(alvos)
    n_linhas = max_l - min_l + 1
    n_cols = col_fim - col_inicio + 1

    rng_bloco = f"{_coluna_letra(col_inicio)}{min_l}:{_coluna_letra(col_fim)}{max_l}"
    rng_conf = f"{_coluna_letra(col_conferencia)}{min_l}:{_coluna_letra(col_conferencia)}{max_l}"

    bloco_raw, conf_raw = ws.batch_get([rng_bloco, rng_conf])
    bloco = _normalizar(bloco_raw, n_linhas, n_cols)
    conf = _normalizar(conf_raw, n_linhas, 1)

    def eh_verdadeiro(valor: Any) -> bool:
        return str(valor or "").strip().upper() in {"TRUE", "VERDADEIRO", "SIM"}

    gravadas = 0
    puladas_conf = 0
    for linha_num, valores in alvos.items():
        off = linha_num - min_l
        if respeitar_conferencia and eh_verdadeiro(conf[off][0]):
            puladas_conf += 1
            continue
        for c in range(n_cols):
            novo = valores[c] if c < len(valores) else ""
            if ignorar_vazios and (novo == "" or novo is None):
                continue
            bloco[off][c] = novo
        gravadas += 1

    ws.update(range_name=rng_bloco, values=bloco, value_input_option="RAW")

    # Coluna H (Avaliação) = 2ª coluna do bloco (G+1): formatar como porcentagem.
    col_pct = col_inicio + 1
    rng_pct = f"{_coluna_letra(col_pct)}{min_l}:{_coluna_letra(col_pct)}{max_l}"
    try:
        ws.format(rng_pct, {"numberFormat": {"type": "PERCENT", "pattern": "0.00%"}})
    except Exception:  # noqa: BLE001
        pass  # formatação é cosmética; não falhar a exportação por causa dela

    return {
        "ok": True,
        "intervalo_linhas": [min_l, max_l],
        "range": rng_bloco,
        "range_percentual": rng_pct,
        "linhas_recebidas": len(alvos),
        "linhas_gravadas": gravadas,
        "linhas_puladas_conferencia": puladas_conf,
    }
