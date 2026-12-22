"""
Javes/analisador.py

O cerebro da Javes: transforma o retrato da corrida (estado.py) em
resposta de engenheiro de pista, com regra deterministica. Sem IA
externa, sem chave, sem custo por chamada: a mesma pergunta com os
mesmos dados sempre da a mesma resposta, e nenhum numero e inventado
-- se o dado nao esta no retrato, a Javes diz que nao tem.

Substitui o radio do Gemini:
    mapa.html (microfone do navegador, texto) -> POST /api/javes/radio
    -> analisador.responder(pergunta) -> texto curto -> mapa fala (TTS)

Perguntas que ela entende nesta versao:
    pneu / desgaste        "como ta meu pneu?"
    box / janela / parar   "janela de box?" / "quando paro?"
    combustivel            "como ta o combustivel?"
    ers / bateria          "e o ers?"
    gap / frente / atras   "gap pro carro da frente?"
    posicao                "que posicao eu to?"
    volta / tempo          "minha ultima volta?"
    dano                   "tenho dano?"
    penalidade             "tenho penalidade?"
    chuva / clima          "vai chover?"
    resumo                 qualquer outra coisa: resumo da situacao

Piloto foco: por padrao o piloto humano (m_ai_controlled == 0); a
pagina pode mandar o nome ou o indice de outro piloto.
"""

from __future__ import annotations

import re
import unicodedata
from typing import overload

from Javes.estado import montar_estado

COMPOSTOS = {0: "macio", 16: "macio", 17: "medio", 18: "duro",
             7: "intermediario", 8: "de chuva"}
RODAS = ("traseira esquerda", "traseira direita",
         "dianteira esquerda", "dianteira direita")  # ordem [RL, RR, FL, FR]


def _normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFD", str(texto or "").lower())
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]", " ", texto)


@overload
def _num(valor, padrao: float) -> float: ...


@overload
def _num(valor, padrao: None = None) -> float | None: ...


def _num(valor, padrao=None):
    try:
        return float(valor)
    except (TypeError, ValueError):
        return padrao


def _fmt(valor, casas=1):
    return f"{valor:.{casas}f}".replace(".", ",")


def _tempo(segundos):
    if not segundos or segundos <= 0:
        return None
    minutos = int(segundos // 60)
    resto = segundos - minutos * 60
    return f"{minutos}:{resto:06.3f}".replace(".", ",")


def _nome(piloto):
    return piloto.get("nome") or piloto.get("name") or "piloto"


def _escolher_piloto(pilotos, foco=None) -> dict | None:
    if not pilotos:
        return None
    if foco not in (None, ""):
        alvo = _normalizar(foco)
        for piloto in pilotos:
            if str(piloto.get("indice")) == str(foco) or alvo in _normalizar(_nome(piloto)):
                return piloto
    for piloto in pilotos:
        if _num(piloto.get("m_ai_controlled"), 1) == 0:
            return piloto
    return pilotos[0]


def _desgaste(piloto):
    valores = [_num(v) for v in (piloto.get("tyre_wear") or [])]
    valores = [v for v in valores if v is not None]
    if not valores:
        return None, None, None
    pior = max(valores)
    roda = RODAS[valores.index(pior)] if len(valores) == 4 else None
    return pior, sum(valores) / len(valores), roda


def _resposta_pneu(piloto):
    pior, medio, roda = _desgaste(piloto)
    if pior is None:
        return "Ainda nao tenho leitura de desgaste do seu pneu."
    composto = COMPOSTOS.get(int(_num(piloto.get("tyres"), -1)), "")
    idade = _num(piloto.get("tyresAgeLaps"))
    partes = [f"Pneu {composto} com {_fmt(medio, 0)}% de desgaste medio" if composto
              else f"Desgaste medio de {_fmt(medio, 0)}%"]
    if roda:
        partes.append(f"pior roda e a {roda}, com {_fmt(pior, 0)}%")
    if idade:
        partes.append(f"{int(idade)} voltas de idade")
    if pior >= 75:
        partes.append("esta no limite, box agora")
    elif pior >= 60:
        partes.append("comecando a cair, preparar a parada")
    else:
        partes.append("ainda esta saudavel")
    return ", ".join(partes) + "."


def _resposta_box(piloto, sessao):
    pior, _, _ = _desgaste(piloto)
    if pior is None:
        return "Sem leitura de desgaste, nao consigo calcular a janela."
    if pior >= 75:
        return f"Box agora. Pior roda com {_fmt(pior, 0)}% de desgaste."
    idade = _num(piloto.get("tyresAgeLaps"))
    if idade and idade > 0 and pior > 0:
        por_volta = pior / idade
        voltas_ate_limite = (75 - pior) / por_volta
        volta_atual = _num(sessao.get("volta_atual"))
        if volta_atual:
            janela = int(volta_atual + max(0, voltas_ate_limite))
            return (f"Desgaste de {_fmt(por_volta)}% por volta. "
                    f"Janela de box por volta da {janela}, "
                    f"faltam umas {max(0, int(round(voltas_ate_limite)))} voltas.")
        return (f"Desgaste de {_fmt(por_volta)}% por volta, "
                f"da pra rodar mais umas {max(0, int(round(voltas_ate_limite)))} voltas.")
    return f"Pior roda com {_fmt(pior, 0)}%. Ainda da pra rodar, sigo monitorando."


def _resposta_combustivel(piloto):
    voltas = _num(piloto.get("fuelRemainingLaps"))
    if voltas is None:
        return "Ainda nao tenho leitura de combustivel."
    if voltas <= 1.5:
        return f"Combustivel critico: {_fmt(voltas)} voltas restantes."
    if voltas <= 3:
        return f"Combustivel baixo: {_fmt(voltas)} voltas. Economiza ou prepara a parada."
    return f"Combustivel tranquilo: {_fmt(voltas)} voltas restantes."


def _resposta_ers(piloto):
    ers = _num(piloto.get("ERS_pourcentage"))
    if ers is None:
        return "Ainda nao tenho leitura do ERS."
    if ers >= 95:
        return f"ERS cheio, {_fmt(ers, 0)}%. Pode usar na reta."
    if ers <= 15:
        return f"ERS baixo, {_fmt(ers, 0)}%. Recarrega nas frenagens."
    return f"ERS em {_fmt(ers, 0)}%."


def _resposta_gap(piloto, pilotos, pergunta):
    posicao = int(_num(piloto.get("posicao") or piloto.get("position"), 0))
    meu_delta = _num(piloto.get("delta_to_leader"))
    if meu_delta is None or not posicao:
        return "Ainda nao tenho os gaps da corrida."
    ordenados = sorted(pilotos, key=lambda p: _num(p.get("posicao") or p.get("position"), 99))
    if "lider" in pergunta:
        if posicao == 1:
            return "Voce e o lider."
        return f"Gap pro lider: {_fmt(meu_delta / 1000, 3)} segundos."
    if "atras" in pergunta:
        atras = [p for p in ordenados if int(_num(p.get("posicao") or p.get("position"), 0)) == posicao + 1]
        if not atras:
            return "Ninguem colado atras de voce."
        diferenca = (_num(atras[0].get("delta_to_leader"), meu_delta) - meu_delta) / 1000
        return f"{_nome(atras[0])} esta {_fmt(diferenca, 3)} segundos atras de voce."
    if posicao == 1:
        segundo = [p for p in ordenados if int(_num(p.get("posicao") or p.get("position"), 0)) == 2]
        if segundo:
            diferenca = (_num(segundo[0].get("delta_to_leader"), 0) - meu_delta) / 1000
            return f"Voce lidera, {_fmt(diferenca, 3)} segundos pro segundo colocado."
        return "Voce lidera a corrida."
    frente = [p for p in ordenados if int(_num(p.get("posicao") or p.get("position"), 0)) == posicao - 1]
    if not frente:
        return "Ainda nao tenho o carro da frente no retrato."
    diferenca = (meu_delta - _num(frente[0].get("delta_to_leader"), meu_delta)) / 1000
    return f"Gap pro carro da frente, {_nome(frente[0])}: {_fmt(diferenca, 3)} segundos."


def _resposta_resumo(piloto, pilotos, sessao):
    posicao = int(_num(piloto.get("posicao") or piloto.get("position"), 0))
    pior, _, _ = _desgaste(piloto)
    combustivel = _num(piloto.get("fuelRemainingLaps"))
    partes = [f"P{posicao} de {len(pilotos)}"] if posicao else [f"{len(pilotos)} pilotos na pista"]
    if pior is not None:
        partes.append(f"pior pneu com {_fmt(pior, 0)}%")
    if combustivel is not None:
        partes.append(f"combustivel pra {_fmt(combustivel)} voltas")
    if _num(piloto.get("penalties"), 0) > 0:
        partes.append(f"penalidade de {int(_num(piloto.get('penalties'), 0))} segundos")
    return ", ".join(partes) + "."


INTENCOES = (
    ("box", ("box", "janela", "parar", "parada", "pit")),
    ("pneu", ("pneu", "desgaste", "borracha")),
    ("combustivel", ("combustivel", "gasolina", "tanque")),
    ("ers", ("ers", "bateria", "energia")),
    ("gap", ("gap", "frente", "atras", "lider", "distancia", "intervalo")),
    ("posicao", ("posicao", "colocacao", "lugar")),
    ("volta", ("volta", "tempo", "ritmo", "pace")),
    ("dano", ("dano", "asa", "quebrado", "batida")),
    ("penalidade", ("penalidade", "punicao", "aviso")),
    ("clima", ("chuva", "chover", "clima", "tempo la fora")),
)


def responder_radio(pergunta="", estado=None, foco=None):
    """Resposta curta de radio para a pergunta, a partir do retrato atual."""
    estado = estado if estado is not None else montar_estado()
    pilotos = estado.get("pilotos") or []
    sessao = estado.get("sessao") or {}
    if not pilotos:
        return {"ok": False, "intencao": "sem_dados", "piloto": None,
                "resposta": "Ainda nao estou recebendo telemetria do jogo."}

    piloto = _escolher_piloto(pilotos, foco)
    if piloto is None:
        return {"ok": False, "intencao": "sem_dados", "piloto": None,
                "resposta": "Ainda nao estou recebendo telemetria do jogo."}
    texto = _normalizar(pergunta)
    intencao = next((nome for nome, palavras in INTENCOES
                     if any(p in texto for p in palavras)), "resumo")

    if intencao == "pneu":
        resposta = _resposta_pneu(piloto)
    elif intencao == "box":
        resposta = _resposta_box(piloto, sessao)
    elif intencao == "combustivel":
        resposta = _resposta_combustivel(piloto)
    elif intencao == "ers":
        resposta = _resposta_ers(piloto)
    elif intencao == "gap":
        resposta = _resposta_gap(piloto, pilotos, texto)
    elif intencao == "posicao":
        posicao = int(_num(piloto.get("posicao") or piloto.get("position"), 0))
        resposta = f"Voce esta em P{posicao} de {len(pilotos)}." if posicao else _resposta_resumo(piloto, pilotos, sessao)
    elif intencao == "volta":
        ultima, melhor = _tempo(_num(piloto.get("lastLapTime"))), _tempo(_num(piloto.get("bestLapTime")))
        if ultima and melhor:
            resposta = f"Ultima volta {ultima}, sua melhor e {melhor}."
        elif ultima:
            resposta = f"Ultima volta {ultima}."
        else:
            resposta = "Ainda nao fechou volta cronometrada."
    elif intencao == "dano":
        asa = max(_num(piloto.get("FrontLeftWingDamage"), 0) or 0,
                  _num(piloto.get("FrontRightWingDamage"), 0) or 0)
        resposta = (f"Asa dianteira com {_fmt(asa, 0)}% de dano." if asa >= 5
                    else "Sem dano relevante no carro.")
    elif intencao == "penalidade":
        penalidade = _num(piloto.get("penalties"), 0) or 0
        resposta = (f"Voce tem {int(penalidade)} segundos de penalidade."
                    if penalidade > 0 else "Sem penalidade ate agora.")
    elif intencao == "clima":
        chuva = _num(sessao.get("chance_chuva") or sessao.get("rain_percentage"))
        resposta = (f"Chance de chuva em {_fmt(chuva, 0)}%." if chuva is not None
                    else "Sem leitura de clima no momento.")
    else:
        resposta = _resposta_resumo(piloto, pilotos, sessao)

    return {"ok": True, "intencao": intencao, "piloto": _nome(piloto), "resposta": resposta}


# Apelido antigo, para nao quebrar quem ja importava responder.
responder = responder_radio
