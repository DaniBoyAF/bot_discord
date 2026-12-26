"""
Javes/api.py

A API da Javes: junta o parser que voce ja tem com o estado.py e entrega
o retrato da corrida em JSON para o painel/HTML ler.

    Jogo F1 --UDP 20777--> Bot/parser2025.py --atualiza--> JOGADORES/SESSION
                                                              |
    painel/HTML <--JSON-- Javes/api.py <--le-- Javes/estado.py

Por que o api.py sobe o parser, e nao o leitor.py?
Porque so um programa pode escutar a porta 20777 por vez, e quem
decodifica os pacotes e atualiza os JOGADORES e o seu parser. O
leitor.py continua util como ferramenta de diagnostico sozinho
(python -m Javes.leitor), mas ele e o parser nao rodam juntos.

Rodar sozinho, a partir da raiz do projeto, com o main.py FECHADO:
    python -m Javes.api
    # abre http://127.0.0.1:5050/api/javes/status
    #      http://127.0.0.1:5050/api/javes/estado
    #      http://127.0.0.1:5050/api/javes/stream   (atualiza 4x/s)

Opcoes:
    python -m Javes.api --porta 5050
    python -m Javes.api --sem-parser   # so a API, sem escutar UDP

Usar dentro do painel que ja existe (painel/app.py), sem subir parser
de novo, porque o main.py ja subiu:
    from Javes.api import javes_bp
    app.register_blueprint(javes_bp)
"""

import argparse
import json
import threading
import time
import traceback
from collections.abc import Callable

from flask import Blueprint, Flask, Response, jsonify, request

from Javes import analisador , ia
from Javes.estado import montar_estado

# O tipo declarado evita o VS Code inferir "None" a partir do except e
# reclamar que start_udp_listener nao pode ser chamado.
start_udp_listener: Callable[[], None] | None
try:
    from Bot.parser2025 import start_udp_listener as _start_udp_listener

    start_udp_listener = _start_udp_listener
    _ERRO_IMPORTACAO_PARSER = None
except Exception as erro:  # fora da raiz do projeto, por exemplo
    start_udp_listener = None
    _ERRO_IMPORTACAO_PARSER = repr(erro)


# ----------------------------------------------------------------------
# Parser em thread separada (uma vez so)
# ----------------------------------------------------------------------
_trava_parser = threading.Lock()
_thread_parser: threading.Thread | None = None
_parser_iniciado_em: float | None = None
_parser_erro: str | None = _ERRO_IMPORTACAO_PARSER


def _rodar_parser() -> None:
    global _parser_erro
    if start_udp_listener is None:
        _parser_erro = _ERRO_IMPORTACAO_PARSER or "parser nao importado"
        return
    try:
        start_udp_listener()
    except Exception as erro:
        # Ex.: porta 20777 ocupada porque o main.py ja esta aberto.
        # A API continua de pe e o /status mostra este erro.
        _parser_erro = repr(erro)
        traceback.print_exc()


def iniciar_parser() -> bool:
    """Sobe o start_udp_listener numa thread. False se ja estava rodando."""
    global _thread_parser, _parser_iniciado_em

    with _trava_parser:
        if _thread_parser is not None and _thread_parser.is_alive():
            return False
        if start_udp_listener is None:
            return False

        _parser_iniciado_em = time.time()
        _thread_parser = threading.Thread(
            target=_rodar_parser, name="javes-parser-udp", daemon=True
        )
        _thread_parser.start()
        return True


def _status_parser() -> dict:
    vivo = _thread_parser is not None and _thread_parser.is_alive()
    return {
        "parser_rodando": vivo,
        "parser_iniciado_em": _parser_iniciado_em,
        "parser_uptime_segundos": (
            round(time.time() - _parser_iniciado_em, 1)
            if vivo and _parser_iniciado_em is not None
            else None
        ),
        "parser_erro": _parser_erro,
    }


# ----------------------------------------------------------------------
# Rotas
# ----------------------------------------------------------------------
# static_folder: serve o Javes/javes.js (do lado deste api.py) em
# /javes/static/javes.js, para o painel.html e o mapa.html incluirem a
# camada da Javes com uma linha de <script>, sem copiar arquivo para
# dentro de painel/.
javes_bp = Blueprint(
    "javes",
    __name__,
    url_prefix="/api/javes",
    static_folder=".",
    static_url_path="/javes/static",
)


@javes_bp.before_app_request
def _so_o_javes_js():
    # A pasta estatica e a propria Javes/, entao sem esta trava daria
    # para baixar os .py pelo navegador. So o javes.js sai daqui.
    if request.path.startswith("/javes/static/") and request.path != "/javes/static/javes.js":
        return "", 404


@javes_bp.after_request
def _liberar_cors(resposta):
    # O painel pode estar em outra porta (5000) durante o desenvolvimento.
    # A API escuta so em 127.0.0.1 por padrao, entao isto e uso local.
    resposta.headers["Access-Control-Allow-Origin"] = "*"
    return resposta


@javes_bp.get("/status")
def status():
    """A API esta de pe? O parser esta rodando? Ja chegou dado do jogo?"""
    estado = montar_estado()
    sessao = estado.get("sessao") or {}
    return jsonify(
        {
            "api": "ok",
            **_status_parser(),
            # Sem contador de pacotes no parser, o sinal honesto de
            # "chegou dado" e ter piloto valido no retrato.
            "tem_dados": estado["total_pilotos"] > 0,
            "total_pilotos": estado["total_pilotos"],
            "pista": sessao.get("pista"),
            "volta_atual": sessao.get("volta_atual"),
            "gerado_em": estado["gerado_em"],
            **ia.status_ia(),
        }
    )


@javes_bp.get("/estado")
def estado():
    """Retrato atual da corrida. ?completo=1 traz todos os campos."""
    completo = request.args.get("completo", "").lower() in ("1", "true", "sim")
    return jsonify(montar_estado(completo=completo))


@javes_bp.post("/radio")
def radio():
    """Radio da Javes: pergunta em texto, resposta curta.

    Pergunta de numero (pneu, gap, box) responde na camada local,
    instantanea e gratis. Pergunta aberta de estrategia vai para a IA
    (Javes/ia.py), se houver chave no ambiente; sem chave, a camada
    local responde do mesmo jeito.

    Corpo JSON: {"pergunta": "como ta meu pneu?", "piloto": "nome ou indice"}
    O campo piloto e opcional; sem ele, responde pelo piloto humano.
    """
    dados = request.get_json(silent=True) or {}
    pergunta = dados.get("pergunta") or request.form.get("pergunta") or ""
    foco = dados.get("piloto") or request.form.get("piloto")
    return jsonify(ia.responder_radio_ia(pergunta, foco=foco))


@javes_bp.get("/stream")
def stream():
    """Retrato ao vivo em SSE: o painel recebe um JSON novo 4x por segundo.

    No HTML:
        const fonte = new EventSource("http://127.0.0.1:5050/api/javes/stream");
        fonte.onmessage = (evento) => {
            const estado = JSON.parse(evento.data);
            console.log(estado.total_pilotos, estado.pilotos);
        };
    """

    def gerar():
        while True:
            dados = json.dumps(montar_estado(), ensure_ascii=False)
            yield f"data: {dados}\n\n"
            time.sleep(0.25)

    return Response(
        gerar(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # nao segurar o stream em proxy
        },
    )


# ----------------------------------------------------------------------
# App sozinho
# ----------------------------------------------------------------------
def criar_app(iniciar_parser_agora: bool = True) -> Flask:
    app = Flask(__name__)
    app.register_blueprint(javes_bp)

    @app.get("/")
    def raiz():
        return jsonify(
            {
                "api": "Javes",
                "rotas": [
                    "/api/javes/status",
                    "/api/javes/estado",
                    "/api/javes/estado?completo=1",
                    "/api/javes/stream",
                ],
            }
        )

    if iniciar_parser_agora:
        iniciar_parser()
    return app


if __name__ == "__main__":
    parser_args = argparse.ArgumentParser(description="API da Javes")
    parser_args.add_argument("--host", default="127.0.0.1")
    parser_args.add_argument("--porta", type=int, default=5050)
    parser_args.add_argument(
        "--sem-parser",
        action="store_true",
        help="sobe so a API, sem escutar UDP (parser ja rodando em outro lugar)",
    )
    args = parser_args.parse_args()

    app = criar_app(iniciar_parser_agora=not args.sem_parser)
    print(f"API da Javes em http://{args.host}:{args.porta}/api/javes/status")
    if not args.sem_parser:
        print("Parser UDP subindo junto. Se a porta 20777 estiver ocupada,")
        print("feche o main.py -- so um programa escuta o jogo por vez.")
    # use_reloader=False e importante: com reloader, o Flask sobe dois
    # processos e os dois tentam abrir a porta UDP.
    app.run(host=args.host, port=args.porta, debug=False, use_reloader=False)
