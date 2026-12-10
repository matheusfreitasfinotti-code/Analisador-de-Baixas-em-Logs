#!/usr/bin/env python3
"""Servidor local do Analisador de Baixas com API para arquivos de log."""

from __future__ import annotations

import json
import sys
import tempfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from main import analisar_arquivo_log

PASTA_PROJETO = Path(__file__).resolve().parent
MAX_CONTEUDO = 10 * 1024 * 1024


class ServidorAnalisador(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(PASTA_PROJETO), **kwargs)

    def _responder_json(self, codigo: int, dados: dict) -> None:
        corpo = json.dumps(dados, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/api/analisar":
            self._responder_json(404, {"erro": "Endpoint não encontrado."})
            return

        try:
            tamanho = int(self.headers.get("Content-Length", "0"))
            if tamanho <= 0:
                raise ValueError("Nenhum conteúdo enviado.")
            if tamanho > MAX_CONTEUDO:
                raise ValueError("Arquivo excede o limite de 10 MB.")

            requisicao = json.loads(self.rfile.read(tamanho).decode("utf-8"))
            nome = str(requisicao.get("nome", "arquivo.log")).strip() or "arquivo.log"
            conteudo = str(requisicao.get("conteudo", ""))

            if not conteudo:
                raise ValueError("O arquivo está vazio.")

            sufixo = ".log" if nome.lower().endswith(".log") else ".txt"
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=sufixo, delete=False) as temp:
                temp.write(conteudo)
                caminho_temp = Path(temp.name)

            try:
                payload = analisar_arquivo_log(caminho_temp, caminho_saida=None)
            finally:
                caminho_temp.unlink(missing_ok=True)

            self._responder_json(200, payload)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, OSError) as erro:
            self._responder_json(400, {"erro": str(erro)})

    def log_message(self, formato: str, *args) -> None:
        print("%s - %s" % (self.address_string(), formato % args))


def main() -> None:
    porta = int(sys.argv[1]) if len(sys.argv) > 1 else 5500
    servidor = ThreadingHTTPServer(("127.0.0.1", porta), ServidorAnalisador)
    print(f"Servidor iniciado em http://127.0.0.1:{porta}")
    print("Envie JSON, LOG ou TXT pelo botão da página.")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor encerrado.")
    finally:
        servidor.server_close()


if __name__ == "__main__":
    main()
