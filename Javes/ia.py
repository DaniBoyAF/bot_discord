"""
Javes/ia.py

A camada inteligente da Javes: engenheira de pista com IA.

Duas camadas, do jeito combinado:
  1. Rapida e local (analisador.py): pneu, combustivel, gap, janela de
     box. Numero exato, resposta instantanea, custo zero. A IA nunca
     calcula numero de cabeca.
  2. Inteligente (este arquivo): pergunta aberta de julgamento --
     "vale tentar o undercut?", "o que faco com a chuva chegando?",
     "resume minha corrida". O modelo recebe os numeros JA calculados
     pela camada local e so interpreta, com memoria da conversa.

Modelo: Meta Model API (dev.meta.ai), endpoint compativel com
Chat Completions. Padrao muse-spark-1.3 (rapido e barato); para o
modelo mais forte, defina JAVES_MODELO=muse-wonder-1.0.

Chave: SOMENTE por variavel de ambiente, nunca no codigo nem no GitHub:
    MODEL_API_KEY   (nome oficial da Meta; META_API_KEY tambem aceita)
Sem chave, ou se a chamada falhar, a Javes responde pela camada local
-- o radio nunca fica mudo por causa da nuvem.
"""

from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
from collections import deque

from Javes import analisador
from Javes.estado import montar_estado

URL_API = os.environ.get("JAVES_API_URL", "https://api.meta.ai/v1/chat/completions")
MODELO = os.environ.get("JAVES_MODELO", "muse-spark-1.3")
TIMEOUT_SEGUNDOS = 12

# Palavras que indicam pergunta de julgamento: vai para a IA mesmo se
# a camada local reconheceria uma intencao simples.
_PALAVRAS_ESTRATEGIA = (
    "vale", "devo", "estrategia", "undercut", "overcut", "acha",
    "recomenda", "plano", "arriscar", "segurar", "atacar", "defender",
    "resume", "resumo da corrida", "o que faco", "que faco",
)

# Memoria da conversa da corrida: ultimas perguntas e respostas.
# Limpa sozinha quando a sessao muda de pista (corrida nova).
_historico: deque = deque(maxlen=8)
_trava = threading.Lock()
_ultima_pista = None


def _chave() -> str | None:
    return os.environ.get("MODEL_API_KEY") or os.environ.get("META_API_KEY") or None


def ia_disponivel() -> bool:
    return _chave() is not None


def status_ia() -> dict:
    return {"ia_disponivel": ia_disponivel(), "ia_modelo": MODELO if ia_disponivel() else None}


def _resumo_piloto(piloto: dict) -> dict:
    campos = ("posicao", "nome", "tyres", "tyresAgeLaps", "tyre_wear",
              "fuelRemainingLaps", "ERS_pourcentage", "delta_to_leader",
              "lastLapTime", "bestLapTime", "penalties", "pit")
    return {c: piloto.get(c) for c in campos if piloto.get(c) is not None}


def _contexto(estado: dict, foco) -> dict:
    """Retrato enxuto para a IA: sessao, piloto foco e vizinhos.

    delta_to_leader esta em milissegundos; tempos de volta em segundos;
    tyre_wear na ordem [traseira esq, traseira dir, dianteira esq,
    dianteira dir], em porcentagem.
    """
    pilotos = estado.get("pilotos") or []
    piloto = analisador._escolher_piloto(pilotos, foco)
    posicao = int(analisador._num((piloto or {}).get("posicao"), 0) or 0)
    vizinhos = [p for p in pilotos
                if abs(int(analisador._num(p.get("posicao"), 99) or 99) - posicao) <= 2]
    return {
        "sessao": estado.get("sessao") or {},
        "total_pilotos": len(pilotos),
        "piloto_foco": _resumo_piloto(piloto) if piloto else None,
        "vizinhos": [_resumo_piloto(p) for p in vizinhos],
        "lider": _resumo_piloto(pilotos[0]) if pilotos else None,
    }


_SISTEMA = (
    "Voce e a Javes, engenheira de pista de Formula 1 falando pelo radio "
    "com o piloto, em portugues brasileiro. Responda em no maximo duas "
    "frases curtas, estilo radio de F1: direto, sem enrolacao, sem "
    "cumprimento. Use SOMENTE os numeros do contexto de telemetria "
    "fornecido; nunca invente numero, posicao ou tempo. Se o dado nao "
    "estiver no contexto, diga que nao tem essa leitura. delta_to_leader "
    "esta em milissegundos. tyre_wear e porcentagem de desgaste na ordem "
    "[traseira esquerda, traseira direita, dianteira esquerda, dianteira "
    "direita]. Quando recomendar estrategia, de a recomendacao e o motivo "
    "em uma frase."
)


def _chamar_modelo(pergunta: str, contexto: dict) -> str | None:
    chave = _chave()
    if not chave:
        return None

    with _trava:
        historico = list(_historico)

    mensagens = [{"role": "system", "content": _SISTEMA}]
    for pergunta_antiga, resposta_antiga in historico:
        mensagens.append({"role": "user", "content": pergunta_antiga})
        mensagens.append({"role": "assistant", "content": resposta_antiga})
    mensagens.append({
        "role": "user",
        "content": (
            "Contexto atual da corrida (telemetria):\n"
            + json.dumps(contexto, ensure_ascii=False)
            + f"\n\nPergunta do piloto: {pergunta}"
        ),
    })

    corpo = json.dumps({
        "model": MODELO,
        "messages": mensagens,
        "reasoning_effort": "minimal",
        "max_tokens": 220,
    }).encode("utf-8")
    pedido = urllib.request.Request(
        URL_API,
        data=corpo,
        headers={
            "Authorization": f"Bearer {chave}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(pedido, timeout=TIMEOUT_SEGUNDOS) as resposta:
            dados = json.loads(resposta.read().decode("utf-8"))
        texto = dados["choices"][0]["message"]["content"].strip()
        return texto or None
    except (urllib.error.URLError, KeyError, IndexError, ValueError, TimeoutError):
        return None


def responder_radio_ia(pergunta="", foco=None) -> dict:
    """Radio completo: camada local primeiro, IA na pergunta aberta."""
    global _ultima_pista

    estado = montar_estado()
    local = analisador.responder_radio(pergunta, estado=estado, foco=foco)
    if not local.get("ok"):
        return {**local, "fonte": "local"}

    # Corrida nova (pista mudou): memoria da conversa recomeca.
    pista = (estado.get("sessao") or {}).get("pista")
    with _trava:
        if pista != _ultima_pista:
            _historico.clear()
            _ultima_pista = pista

    texto = analisador._normalizar(pergunta)
    aberta = local["intencao"] == "resumo" or any(
        palavra in texto for palavra in _PALAVRAS_ESTRATEGIA
    )
    if not aberta or not ia_disponivel():
        return {**local, "fonte": "local"}

    resposta_ia = _chamar_modelo(pergunta, _contexto(estado, foco))
    if not resposta_ia:
        # Sem chave valida, sem internet ou modelo fora do ar:
        # a camada local segura o radio.
        return {**local, "fonte": "local"}

    with _trava:
        _historico.append((str(pergunta), resposta_ia))
    return {"ok": True, "intencao": "ia", "piloto": local.get("piloto"),
            "resposta": resposta_ia, "fonte": "ia"}
