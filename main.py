#!/usr/bin/env python3
"""Analisador de Baixas e Identificador de Erros em Logs (Python stdlib)."""

from __future__ import annotations

import argparse
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Tuple


# =============================================================================
# Modelos de Dados
# =============================================================================

@dataclass
class RegistroBruto:
    """Representa um bloco de log (possivelmente multilinha ou truncado)."""
    linhas: List[str]
    linha_inicial: int
    linha_final: int
    truncado_no_fim: bool = False

    @property
    def texto(self) -> str:
        return "\n".join(self.linhas)


@dataclass
class OperacaoAnalisada:
    """Estrutura normalizada de cada operação para exportação JSON."""
    horario: Optional[str]
    valor: float
    valor_formatado: str
    situacao: str  # "Sucesso" | "Falha" | "Sem retorno"
    referencia: str
    diagnostico: str
    linha_log: int
    _horario_obj: Optional[time] = field(default=None, repr=False)
    _valor_decimal: Decimal = field(default=Decimal("0.00"), repr=False)

    def to_dict(self) -> dict:
        return {
            "horario": self.horario,
            "valor": self.valor,
            "valor_formatado": self.valor_formatado,
            "situacao": self.situacao,
            "referencia": self.referencia,
            "diagnostico": self.diagnostico,
            "linha_log": self.linha_log,
        }


@dataclass(frozen=True)
class RegraDiagnostico:
    """Regra extensível de classificação e diagnóstico."""
    nome: str
    situacao: str  # "Sucesso" | "Falha" | "Sem retorno"
    diagnostico: str
    prioridade: int
    condicao: Callable[[str], bool]


# =============================================================================
# 1. Leitura Resiliente e Agrupamento de Blocos Multilinha
# =============================================================================

class LeitorLogResiliente:
    """Lê arquivos de log com fallback de encoding e agrupa registros multilinha."""

    ENCODINGS = ("utf-8-sig", "utf-8", "cp1252", "latin-1")

    # Detecta início de uma nova entrada de log (ex.: [2026-12-09 17:58:16], 17:58:16, etc.)
    REGEX_INICIO_REGISTRO = re.compile(
        r"^\s*(?:\[\d{4}-\d{2}-\d{2}[T\s]|\d{4}-\d{2}-\d{2}[T\s]|\[)?\b(\d{2}:\d{2}:\d{2})(?:\.\d+)?\]?\b"
    )

    # Indicadores de que uma linha provavelmente foi cortada no meio
    REGEX_CORTE_ABRUPTO = re.compile(
        r"(?:=|:\s*$|->\s*$|ret(?:orno)?\s*[:=]\s*$|msg\s*[:=]\s*\"[^\"']*$|truncat|cortad)",
        re.IGNORECASE,
    )

    def ler_linhas(self, caminho: Path) -> Tuple[List[str], str]:
        """Retorna (linhas_sem_quebra, encoding_utilizado)."""
        if not caminho.exists() or not caminho.is_file():
            raise FileNotFoundError(f"Arquivo de log não encontrado: {caminho}")

        for enc in self.ENCODINGS:
            try:
                with caminho.open("r", encoding=enc, errors="strict") as f:
                    return [ln.rstrip("\r\n") for ln in f.readlines()], enc
            except UnicodeDecodeError:
                continue

        # Último recurso: não interrompe a análise por bytes inválidos
        with caminho.open("r", encoding="utf-8", errors="replace") as f:
            return [ln.rstrip("\r\n") for ln in f.readlines()], "utf-8 (replace)"

    def agrupar_registros(self, linhas: Iterable[str]) -> List[RegistroBruto]:
        """Agrupa linhas contínuas de uma mesma operação e marca possível corte no final."""
        registros: List[RegistroBruto] = []
        buffer_linhas: List[str] = []
        linha_inicio: Optional[int] = None
        ultima_linha_nao_vazia: int = 0

        for idx, raw in enumerate(linhas, start=1):
            stripped = raw.strip()
            if not stripped:
                continue

            eh_novo_registro = bool(self.REGEX_INICIO_REGISTRO.match(stripped))

            if eh_novo_registro:
                if buffer_linhas and linha_inicio is not None:
                    registros.append(
                        RegistroBruto(
                            linhas=buffer_linhas,
                            linha_inicial=linha_inicio,
                            linha_final=ultima_linha_nao_vazia,
                            truncado_no_fim=False,
                        )
                    )
                buffer_linhas = [stripped]
                linha_inicio = idx
            else:
                if not buffer_linhas:
                    # Linha solta antes do primeiro timestamp
                    buffer_linhas = [stripped]
                    linha_inicio = idx
                else:
                    buffer_linhas.append(stripped)

            ultima_linha_nao_vazia = idx

        if buffer_linhas and linha_inicio is not None:
            texto_final = " ".join(buffer_linhas)
            parece_cortado = bool(self.REGEX_CORTE_ABRUPTO.search(texto_final))
            registros.append(
                RegistroBruto(
                    linhas=buffer_linhas,
                    linha_inicial=linha_inicio,
                    linha_final=ultima_linha_nao_vazia,
                    truncado_no_fim=parece_cortado,
                )
            )

        return registros


# =============================================================================
# 2. Extração e Normalização de Campos
# =============================================================================

class ExtratorCampos:
    """Extrai horário, valor monetário e referência de um registro de log."""

    REGEX_HORARIO = re.compile(r"\b([01]\d|2[0-3]):([0-5]\d):([0-5]\d)\b")

    # Exemplos suportados: R$ 62,00 | R$62.00 | valor=62,00 | vlr: 190.50 | total=45,90
    REGEX_VALOR_MOEDA = re.compile(
        r"(?:R\$\s*|valor\s*[:=]\s*R?\$?\s*|vlr\s*[:=]\s*R?\$?\s*|total\s*[:=]\s*R?\$?\s*)"
        r"(\d{1,3}(?:\.\d{3})*,\d{2}|\d+(?:\.\d{1,2})?)",
        re.IGNORECASE,
    )
    REGEX_NUMERO_SOLTO = re.compile(r"\b(\d+,\d{2}|\d+\.\d{2})\b")

    # Exemplos suportados: DEMO-03, PED-12345, NFCE=98765, REF: ABC-01
    REGEX_REFERENCIA = re.compile(
        r"\b(?:ref(?:erencia)?|operacao|op|pedido|nfce|nfe|doc|id)\s*[:=#-]?\s*([A-Z0-9_-]{3,30})\b",
        re.IGNORECASE,
    )
    REGEX_CODIGO_PADRAO = re.compile(r"\b(DEMO-\d+|PED-\d+|NFCE-\d+|OP-\d+)\b", re.IGNORECASE)

    def extrair_horario(self, texto: str) -> Tuple[Optional[str], Optional[time]]:
        match = self.REGEX_HORARIO.search(texto)
        if not match:
            return None, None
        h, m, s = int(match.group(1)), int(match.group(2)), int(match.group(3))
        return f"{h:02d}:{m:02d}:{s:02d}", time(hour=h, minute=m, second=s)

    def _parse_decimal(self, bruto: str) -> Optional[Decimal]:
        limpo = bruto.strip()
        if "," in limpo and "." in limpo:
            # Formato brasileiro com milhar: 1.234,56 -> 1234.56
            limpo = limpo.replace(".", "").replace(",", ".")
        elif "," in limpo:
            limpo = limpo.replace(",", ".")
        try:
            val = Decimal(limpo)
            return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except InvalidOperation:
            return None

    def extrair_valor(self, texto: str) -> Tuple[Decimal, float, str]:
        match = self.REGEX_VALOR_MOEDA.search(texto)
        if not match:
            match = self.REGEX_NUMERO_SOLTO.search(texto)

        decimal_val = self._parse_decimal(match.group(1)) if match else Decimal("0.00")
        if decimal_val is None:
            decimal_val = Decimal("0.00")

        return decimal_val, float(decimal_val), self.formatar_brl(decimal_val)

    @staticmethod
    def formatar_brl(valor: Decimal) -> str:
        quantizado = valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        sinal = "-" if quantizado < 0 else ""
        absoluto = abs(quantizado)
        inteiro, centavos = f"{absoluto:.2f}".split(".")
        inteiro_fmt = re.sub(r"\B(?=(\d{3})+(?!\d))", ".", inteiro)
        return f"{sinal}R$ {inteiro_fmt},{centavos}"

    def extrair_referencia(self, texto: str, linha_fallback: int) -> str:
        match_padrao = self.REGEX_CODIGO_PADRAO.search(texto)
        if match_padrao:
            return match_padrao.group(1).upper()

        match_rotulo = self.REGEX_REFERENCIA.search(texto)
        if match_rotulo:
            return match_rotulo.group(1).upper()

        return f"LINHA-{linha_fallback:04d}"


# =============================================================================
# 3. Classificação Extensível de Situações e Diagnósticos
# =============================================================================

class ClassificadorOperacao:
    """Avalia regras ordenadas por prioridade para definir situação e diagnóstico."""

    def __init__(self, regras: Optional[List[RegraDiagnostico]] = None) -> None:
        self.regras: List[RegraDiagnostico] = sorted(
            regras if regras is not None else self._regras_padrao(),
            key=lambda r: r.prioridade,
        )

    def registrar_regra(self, regra: RegraDiagnostico) -> None:
        """Adiciona uma nova regra em tempo de execução mantendo a ordenação."""
        self.regras.append(regra)
        self.regras.sort(key=lambda r: r.prioridade)

    @staticmethod
    def _regras_padrao() -> List[RegraDiagnostico]:
        return [
            # Prioridade 10: Log truncado / sem retorno explícito
            RegraDiagnostico(
                nome="retorno_ausente_explicito",
                situacao="Sem retorno",
                diagnostico="Retorno ausente no arquivo",
                prioridade=10,
                condicao=lambda t: bool(
                    re.search(
                        r"\b(sem\s+retorno|retorno\s+ausente|aguardando\s+retorno|timeout|sem\s+resposta|log\s+cortado|truncad)\b",
                        t,
                        re.IGNORECASE,
                    )
                ),
            ),
            # Prioridade 20: Erros conhecidos de negócio / integração / validação
            RegraDiagnostico(
                nome="vendedor_nao_localizado",
                situacao="Falha",
                diagnostico="Vendedor não localizado",
                prioridade=20,
                condicao=lambda t: bool(
                    re.search(r"\b(vendedor\s+n[aã]o\s+(localizado|encontrado)|cod_?vendedor\s+inv[aá]lido)\b", t, re.IGNORECASE)
                ),
            ),
            RegraDiagnostico(
                nome="falha_integracao_sefaz_erp",
                situacao="Falha",
                diagnostico="Falha de integração com o sistema/servidor",
                prioridade=25,
                condicao=lambda t: bool(
                    re.search(r"\b(erro\s+integracao|falha\s+integracao|connection\s*refused|http\s*5\d\d|sefaz\s+indispon[ií]vel)\b", t, re.IGNORECASE)
                ),
            ),
            RegraDiagnostico(
                nome="rejeicao_validacao_baixa",
                situacao="Falha",
                diagnostico="Operação rejeitada na validação de baixa",
                prioridade=30,
                condicao=lambda t: bool(
                    re.search(r"\b(rejeitad[ao]|saldo\s+insuficiente|estoque\s+insuficiente|falha|erro|exception|denied)\b", t, re.IGNORECASE)
                ),
            ),
            # Prioridade 40: Sucesso explícito
            RegraDiagnostico(
                nome="venda_gerada_sucesso",
                situacao="Sucesso",
                diagnostico="Venda gerada",
                prioridade=40,
                condicao=lambda t: bool(
                    re.search(r"\b(venda\s+gerada|baixa\s+conclu[ií]da|sucesso|autorizad[ao]|ok)\b", t, re.IGNORECASE)
                ),
            ),
            # Prioridade 90: Fallback quando não há confirmação de sucesso
            RegraDiagnostico(
                nome="sem_retorno_fallback",
                situacao="Sem retorno",
                diagnostico="Retorno ausente no arquivo",
                prioridade=90,
                condicao=lambda _t: True,
            ),
        ]

    def classificar(self, registro: RegistroBruto) -> Tuple[str, str]:
        texto = registro.texto
        if registro.truncado_no_fim:
            return "Sem retorno", "Retorno ausente no arquivo (possível corte no final do log)"

        for regra in self.regras:
            if regra.condicao(texto):
                return regra.situacao, regra.diagnostico

        return "Sem retorno", "Retorno ausente no arquivo"


# =============================================================================
# 4. Filtro de Período, Resumo e Exportação JSON
# =============================================================================

def parse_horario_filtro(valor: Optional[str], fim_de_minuto: bool = False) -> Optional[time]:
    """Converte 'HH:MM' ou 'HH:MM:SS' em objeto datetime.time."""
    if not valor:
        return None

    partes = valor.strip().split(":")
    if len(partes) not in (2, 3):
        raise ValueError(f"Formato de horário inválido: '{valor}'. Use HH:MM ou HH:MM:SS.")

    try:
        h = int(partes[0])
        m = int(partes[1])
        s = int(partes[2]) if len(partes) == 3 else (59 if fim_de_minuto else 0)
        return time(hour=h, minute=m, second=s)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Formato de horário inválido: '{valor}'. Use HH:MM ou HH:MM:SS."
        ) from exc


def filtrar_por_periodo(
    operacoes: Iterable[OperacaoAnalisada],
    inicio: Optional[time],
    fim: Optional[time],
) -> List[OperacaoAnalisada]:
    """Filtra operações dentro de [inicio, fim]. Operações sem horário são excluídas se houver filtro."""
    if inicio is None and fim is None:
        return list(operacoes)

    resultado: List[OperacaoAnalisada] = []
    for op in operacoes:
        if op._horario_obj is None:
            continue
        if inicio is not None and op._horario_obj < inicio:
            continue
        if fim is not None and op._horario_obj > fim:
            continue
        resultado.append(op)
    return resultado


def construir_payload_json(
    arquivo_origem: str,
    operacoes: List[OperacaoAnalisada],
    inicio: Optional[time],
    fim: Optional[time],
    gerado_em: Optional[str] = None,
) -> dict:
    total_sucesso = sum(1 for op in operacoes if op.situacao == "Sucesso")
    total_falha = sum(1 for op in operacoes if op.situacao == "Falha")
    total_sem_retorno = sum(1 for op in operacoes if op.situacao == "Sem retorno")
    soma_valores = sum((op._valor_decimal for op in operacoes), Decimal("0.00"))

    periodo_info = None
    if inicio is not None or fim is not None:
        ini_str = inicio.strftime("%H:%M:%S") if inicio else None
        fim_str = fim.strftime("%H:%M:%S") if fim else None
        rotulo = (
            f"{inicio.strftime('%Hh%M')} a {fim.strftime('%Hh%M')}"
            if (inicio and fim)
            else None
        )
        periodo_info = {
            "inicio": ini_str,
            "fim": fim_str,
            "rotulo": rotulo,
        }

    return {
        "metadata": {
            "arquivo_origem": os.path.basename(arquivo_origem),
            "gerado_em": gerado_em or datetime.now().isoformat(timespec="seconds"),
            "periodo_selecionado": periodo_info,
        },
        "resumo": {
            "total_operacoes": len(operacoes),
            "sucesso": total_sucesso,
            "falha": total_falha,
            "sem_retorno": total_sem_retorno,
            "valor_total": float(soma_valores),
            "valor_total_formatado": ExtratorCampos.formatar_brl(soma_valores),
        },
        "operacoes": [op.to_dict() for op in operacoes],
    }


def analisar_arquivo_log(
    caminho_entrada: str | Path,
    caminho_saida: Optional[str | Path] = None,
    inicio_str: Optional[str] = None,
    fim_str: Optional[str] = None,
    classificador: Optional[ClassificadorOperacao] = None,
) -> dict:
    """Executa o pipeline completo de leitura, análise e exportação JSON."""
    entrada = Path(caminho_entrada)
    leitor = LeitorLogResiliente()
    extrator = ExtratorCampos()
    classif = classificador or ClassificadorOperacao()

    linhas, _ = leitor.ler_linhas(entrada)
    blocos = leitor.agrupar_registros(linhas)

    operacoes: List[OperacaoAnalisada] = []
    for bloco in blocos:
        texto_bloco = bloco.texto
        horario_str, horario_obj = extrator.extrair_horario(texto_bloco)
        valor_dec, valor_float, valor_fmt = extrator.extrair_valor(texto_bloco)
        referencia = extrator.extrair_referencia(texto_bloco, bloco.linha_inicial)
        situacao, diagnostico = classif.classificar(bloco)

        operacoes.append(
            OperacaoAnalisada(
                horario=horario_str,
                valor=valor_float,
                valor_formatado=valor_fmt,
                situacao=situacao,
                referencia=referencia,
                diagnostico=diagnostico,
                linha_log=bloco.linha_inicial,
                _horario_obj=horario_obj,
                _valor_decimal=valor_dec,
            )
        )

    inicio_time = parse_horario_filtro(inicio_str, fim_de_minuto=False)
    fim_time = parse_horario_filtro(fim_str, fim_de_minuto=True)
    operacoes_filtradas = filtrar_por_periodo(operacoes, inicio_time, fim_time)

    payload = construir_payload_json(
        arquivo_origem=str(entrada),
        operacoes=operacoes_filtradas,
        inicio=inicio_time,
        fim=fim_time,
    )

    if caminho_saida is not None:
        saida = Path(caminho_saida)
        saida.parent.mkdir(parents=True, exist_ok=True)
        with saida.open("w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)

    return payload


# =============================================================================
# 5. Interface CLI
# =============================================================================

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Analisa logs de baixas, classifica situações/erros e gera JSON."
    )
    parser.add_argument("entrada", help="Caminho do arquivo de log de entrada (.log, .txt)")
    parser.add_argument("saida", nargs="?", default="logs.json", help="Caminho do JSON de saída")
    parser.add_argument("--inicio", help="Horário inicial do filtro (ex.: 17:56 ou 17:56:00)")
    parser.add_argument("--fim", help="Horário final do filtro (ex.: 17:59 ou 17:59:59)")
    args = parser.parse_args()

    try:
        payload = analisar_arquivo_log(
            caminho_entrada=args.entrada,
            caminho_saida=args.saida,
            inicio_str=args.inicio,
            fim_str=args.fim,
        )
    except (FileNotFoundError, ValueError, OSError) as exc:
        parser.error(str(exc))

    print(f"JSON gerado com sucesso em '{args.saida}' ({payload['resumo']['total_operacoes']} operações).")


if __name__ == "__main__":
    main()