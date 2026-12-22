"""
Javes/estado.py

Transforma o que o parser ja sabe (a lista JOGADORES e a SESSION) num
retrato limpo da corrida, pronto para virar JSON na API.

Este arquivo NAO escuta UDP e NAO decodifica pacote. Ele so le a memoria
do programa: os objetos Player que o Bot/parser2025.py ja atualiza e a
sessao global de Bot/Session.py.

IMPORTANTE: por ler a memoria, ele precisa rodar no MESMO processo que
o parser. Se voce rodar `python -m Javes.estado` sozinho, a lista de
pilotos vem vazia, porque nenhum listener esta alimentando os JOGADORES
naquele processo. Isso e esperado -- quem junta tudo e o api.py.

Uso:
    from Javes.estado import montar_estado

    estado = montar_estado()
    # {"gerado_em": ..., "total_pilotos": 20, "sessao": {...}, "pilotos": [...]}
"""

import json
import math
import sys
import time
from collections.abc import Callable
from typing import Any

# Tipos declarados para o VS Code nao inferir "None" a partir do except.
get_jogadores: Callable[[], list] | None
SESSION: Any
try:
    from Bot.jogadores import get_jogadores as _get_jogadores
    from Bot.Session import SESSION as _SESSION

    get_jogadores = _get_jogadores
    SESSION = _SESSION
    _ERRO_IMPORTACAO = None
except Exception as erro:  # rodando fora da raiz do projeto, por exemplo
    get_jogadores = None
    SESSION = None
    _ERRO_IMPORTACAO = repr(erro)


# Campos do Player que entram no retrato normal, nesta ordem.
# Se um campo nao existir no seu Player, ele e simplesmente ignorado --
# assim o estado nao quebra quando o parser muda.
CAMPOS_PILOTO = (
    # identidade e posicao
    "position",
    "name",
    "team_name",
    "m_team_id",
    "teamId",
    "numero",
    "m_ai_controlled",
    "hasRetired",
    # volta e tempos
    "currentLap",
    "laps_max",
    "currentLapTime",
    "lastLapTime",
    "bestLapTime",
    "currentSectors",
    "lastLapSectors",
    "bestLapSectors",
    "currentLapInvalid",
    "delta_to_leader",
    "m_lap_delta_time",
    "penalties",
    "pit",
    # velocidade e posicao na pista
    "speed",
    "speed_trap",
    "worldPositionX",
    "worldPositionY",
    "worldPositionZ",
    # pneus
    "tyres",
    "tyresAgeLaps",
    "tyre_wear",
    "tyre_damage",
    "tyre_blisters",
    "tyres_pressure",
    "brakes_temperature",
    "brakes_damage",
    # combustivel, ERS e DRS
    "fuelRemainingLaps",
    "fuelMix",
    "ERS_mode",
    "ERS_pourcentage",
    "drs",
    "drs_allowed",
    "drs_activation_distance",
    # danos
    "FrontLeftWingDamage",
    "FrontRightWingDamage",
    "rearWingDamage",
    "sidepodDamage",
    "gearBoxDamage",
    "engineDamage",
    "ersFault",
)

# Historicos e listas grandes ficam fora do retrato ao vivo.
# Eles pertencem a relatorio pos-corrida, nao a tela que atualiza 4x/s.
CAMPOS_FORA = {
    "laps_info",
    "lap_history",
    "historico_voltas",
    "tyre_set_data",
    "m_weather_forecast_samples",
    "weather_forecast_samples",
}


def _seguro(valor: Any, profundidade: int = 0) -> Any:
    """Converte um valor para algo que o json.dumps aceita, copiando listas.

    Copiar importa: a thread do parser continua atualizando os objetos
    enquanto a API monta o JSON. Sem copia, uma lista poderia mudar no
    meio da conversao.
    """
    if valor is None or isinstance(valor, (bool, int, str)):
        return valor[:500] if isinstance(valor, str) else valor
    if isinstance(valor, float):
        return round(valor, 4) if math.isfinite(valor) else None
    if isinstance(valor, bytes):
        return valor.decode("utf-8", errors="ignore").strip("\x00 ").strip()
    if profundidade >= 3:
        return str(valor)
    if isinstance(valor, (list, tuple, set)):
        return [_seguro(item, profundidade + 1) for item in list(valor)[:100]]
    if isinstance(valor, dict):
        return {
            str(chave): _seguro(item, profundidade + 1)
            for chave, item in list(valor.items())[:100]
        }
    if hasattr(valor, "__dict__"):
        return _atributos_publicos(valor, profundidade + 1)
    return str(valor)


def _atributos_publicos(objeto: Any, profundidade: int = 0) -> dict:
    """Copia os atributos publicos de um objeto, ja convertidos p/ JSON."""
    dados = {}
    # list(...) congela a lista de itens: a thread do parser pode estar
    # escrevendo neste objeto agora mesmo.
    for nome, valor in list(vars(objeto).items()):
        if nome.startswith("_") or nome in CAMPOS_FORA or callable(valor):
            continue
        try:
            dados[nome] = _seguro(valor, profundidade)
        except Exception:
            continue  # um atributo estranho nao derruba o retrato inteiro
    return dados


def piloto_para_dict(piloto: Any, indice: int, completo: bool = False) -> dict:
    """Um piloto em dicionario limpo. `completo=True` traz todos os campos."""
    dados: dict[str, Any] = {"indice": indice}

    for campo in CAMPOS_PILOTO:
        if hasattr(piloto, campo):
            try:
                dados[campo] = _seguro(getattr(piloto, campo))
            except Exception:
                continue

    if completo:
        for nome, valor in _atributos_publicos(piloto).items():
            dados.setdefault(nome, valor)

    # Apelidos em portugues para o painel nao precisar conhecer o Player.
    nome = str(dados.get("name") or "").strip()
    dados["nome"] = nome or None
    dados["posicao"] = dados.get("position") or None
    return dados


def sessao_para_dict(sessao: Any, completo: bool = False) -> dict | None:
    """A sessao atual em dicionario limpo, ou None se nao houver sessao."""
    if sessao is None:
        return None

    dados = _atributos_publicos(sessao)
    if not completo:
        # No retrato ao vivo, so o que a tela mostra.
        uteis = (
            "track_name",
            "m_track_name",
            "m_track_id",
            "currentLap",
            "weather",
            "m_weather",
            "airTemp",
            "m_air_temperature",
            "trackTemp",
            "m_track_temperature",
            "rainPercentage",
            "m_rain_percentage",
            "sessionType",
            "m_session_type",
            "m_total_laps",
            "m_session_time_left",
            "m_safety_car_status",
        )
        dados = {campo: dados[campo] for campo in uteis if campo in dados}

    dados["pista"] = dados.get("track_name") or dados.get("m_track_name")
    dados["volta_atual"] = dados.get("currentLap")
    return dados


def montar_estado(
    jogadores: list | None = None,
    sessao: Any = None,
    completo: bool = False,
    incluir_vazios: bool = False,
) -> dict:
    """Monta o retrato atual da corrida, pronto para a API entregar.

    Sem argumentos, le os JOGADORES e a SESSION do seu projeto.
    Os parametros existem para teste: da para passar pilotos falsos e
    conferir a saida sem abrir o jogo.
    """
    if jogadores is None:
        jogadores = get_jogadores() if get_jogadores is not None else []
    if sessao is None:
        sessao = SESSION

    pilotos = []
    for indice, piloto in enumerate(list(jogadores)):
        posicao = getattr(piloto, "position", 0) or 0
        if not incluir_vazios and posicao <= 0:
            continue  # vaga vazia da lista de 22, nao e um piloto na corrida
        pilotos.append(piloto_para_dict(piloto, indice, completo=completo))

    pilotos.sort(key=lambda p: (p.get("posicao") or 99, p["indice"]))

    estado = {
        "gerado_em": round(time.time(), 3),
        "total_pilotos": len(pilotos),
        "sessao": sessao_para_dict(sessao, completo=completo),
        "pilotos": pilotos,
    }
    if _ERRO_IMPORTACAO is not None and not pilotos:
        estado["erro_importacao"] = _ERRO_IMPORTACAO
    return estado


if __name__ == "__main__":
    estado = montar_estado()
    print(json.dumps(estado, ensure_ascii=False, indent=2))
    if estado["total_pilotos"] == 0:
        print(
            "\nNenhum piloto no retrato. Isso e esperado rodando sozinho: "
            "o estado.py le a memoria, e quem alimenta os JOGADORES e o "
            "parser rodando no mesmo processo (main.py ou o futuro api.py).",
            file=sys.stderr,
        )
