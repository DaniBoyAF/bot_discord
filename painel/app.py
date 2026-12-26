from flask import Flask, render_template, jsonify, request
from collections import deque
import os
import json
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time
import unicodedata
# Garante que a raiz do projeto está no path para achar a pasta Bot
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))


app = Flask(__name__)
# Maior velocidade por volta de cada piloto, calculado aqui no app a
# partir da velocidade instantanea que o parser ja entrega (speed_trap).
# Chave: indice do piloto. Guarda o pico da volta atual, o arquivo por
# volta e o pico da sessao.
_VELOCIDADE_MAX = {}

def _registrar_velocidade(idx, velocidade, volta):
    if velocidade is None or velocidade <= 0:
        return _VELOCIDADE_MAX.get(idx, {})
    reg = _VELOCIDADE_MAX.setdefault(idx, {
        "volta": volta, "max_volta_atual": 0.0,
        "por_volta": {}, "max_sessao": 0.0,
    })
    if volta != reg["volta"]:
        if reg["volta"] and reg["max_volta_atual"] > 0:
            reg["por_volta"][reg["volta"]] = reg["max_volta_atual"]
        reg["volta"] = volta
        reg["max_volta_atual"] = 0.0
    if velocidade > reg["max_volta_atual"]:
        reg["max_volta_atual"] = float(velocidade)
    if volta:
        reg["por_volta"][volta] = reg["max_volta_atual"]
    if velocidade > reg["max_sessao"]:
        reg["max_sessao"] = float(velocidade)
    return reg

STATIC_PATH = os.path.join(os.path.dirname(__file__), "static")
DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "f1_telemetry.db"))
try:
    from Javes.api import javes_bp

    app.register_blueprint(javes_bp)
    print("[Javes] API ligada em /api/javes/status")
except Exception as erro:
    print(f"[Javes] nao ligou: {erro}")
def _init_database():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    finally:
        conn.close()


_init_database()

_PENALTY_CACHE = {"ts": 0.0, "session_id": None, "data": {}}
_PENALTY_LOCK = threading.Lock()
_PENALTY_TTL = 2.0

# ========== FUNÇÕES AUXILIARES ==========
def normalize_track_key(key):
    normalized = unicodedata.normalize("NFD", str(key or "").upper())
    without_marks = "".join(char for char in normalized if unicodedata.category(char) != "Mn")
    return re.sub(r"[^A-Z0-9]", "", without_marks)


def _team_info(team_name, team_id):
    from utils.dictionnaries import teams_color_dictionary, teams_name_dictionary

    try:
        normalized_id = int(team_id)
    except (TypeError, ValueError):
        normalized_id = -1

    name = str(team_name or "").strip()
    if name.lower() in {"", "?", "f1", "desconhecido"}:
        name = teams_name_dictionary.get(
            normalized_id,
            f"Team {normalized_id}" if normalized_id >= 0 else "?",
        )
    color = teams_color_dictionary.get(normalized_id, "#888888") if normalized_id >= 0 else "#888888"
    return name, color


def _penalidades_cacheadas(db_path, session_id):
    now = time.monotonic()
    with _PENALTY_LOCK:
        if (
            _PENALTY_CACHE["session_id"] == session_id
            and now - _PENALTY_CACHE["ts"] < _PENALTY_TTL
        ):
            return _PENALTY_CACHE["data"]

        conn = sqlite3.connect(db_path, timeout=2.0)
        try:
            cur = conn.cursor()
            sid = session_id
            if sid is None:
                row = cur.execute("SELECT MAX(id) FROM sessoes").fetchone()
                sid = row[0] if row else None

            result = {}
            if sid is not None:
                cur.execute(
                    "SELECT piloto_nome, tipo_str, tempo FROM penalidades WHERE sessao_id = ?",
                    (sid,),
                )
                for nome, tipo_raw, tempo_raw in cur.fetchall():
                    nome = str(nome or "").strip().lower()
                    if not nome:
                        continue
                    info = result.setdefault(nome, {"time": 0.0, "warnings": 0, "drive": 0, "stopgo": 0})
                    tipo = str(tipo_raw or "").lower().replace("_", "").replace("-", "").replace(" ", "")
                    try:
                        tempo = float(tempo_raw or 0)
                    except (TypeError, ValueError):
                        tempo = 0.0

                    is_drive = ("drive" in tipo) or (tipo == "dt")
                    is_stopgo = ("stopgo" in tipo) or (tipo == "sg")
                    is_warning = ("warn" in tipo) or ("avis" in tipo)
                    is_time = ("time" in tipo or "tempo" in tipo or "secs" in tipo or "seg" in tipo)
                    if not (is_drive or is_stopgo or is_warning) and tempo > 0:
                        is_time = True

                    unserved = ("unserv" in tipo or "naoserv" in tipo or "naocumpr" in tipo or "pendente" in tipo)
                    served = (not unserved) and (
                        "servid" in tipo or "cumprid" in tipo or "cleared" in tipo
                        or "removid" in tipo or "concluid" in tipo or "done" in tipo
                    )

                    if is_drive:
                        info["drive"] += 1
                    elif is_stopgo:
                        info["stopgo"] += 1
                    elif served:
                        continue
                    elif is_warning:
                        info["warnings"] += 1
                    elif is_time and tempo > 0:
                        info["time"] += tempo / 1000 if tempo > 100 else tempo
        finally:
            conn.close()

        _PENALTY_CACHE.update(ts=time.monotonic(), session_id=session_id, data=result)
        return result


def carregar_json(arquivo):
    caminho = os.path.join(STATIC_PATH, arquivo)
    if os.path.exists(caminho):
        with open(caminho, "r", encoding="utf-8") as f:
            return json.load(f)
    return None

def _get_columns(conn, table):
    cur = conn.cursor()
    cur.execute(f"PRAGMA table_info({table})")
    return [row[1] for row in cur.fetchall()]

def _pick(row, keys, default=None):
    for k in keys:
        if k in row and row[k] is not None:
            return row[k]
    return default

def _previsao_clima(sessao):
    amostras = getattr(sessao, "m_weather_forecast_samples", None)
    if amostras is None:
        amostras = getattr(sessao, "m_weatherForecastSamples", None)

    quantidade = getattr(sessao, "m_num_weather_forecast_samples", None)
    try:
        quantidade = int(quantidade) if quantidade is not None else len(amostras or [])
    except (TypeError, ValueError):
        quantidade = len(amostras or [])

    from utils.dictionnaries import weather_dictionary

    por_minuto = {}
    for amostra in list(amostras or [])[:max(0, quantidade)]:
        try:
            minutos = int(getattr(amostra, "m_time_offset", getattr(amostra, "time", -1)))
            if minutos < 0 or minutos in por_minuto:
                continue
            clima_id = int(getattr(amostra, "m_weather", getattr(amostra, "weather", -1)))
            chuva = int(getattr(
                amostra,
                "m_rain_percentage",
                getattr(amostra, "m_rainPercentage", getattr(amostra, "rainPercentage", 0)),
            ))
        except (TypeError, ValueError):
            continue
        clima = weather_dictionary.get(clima_id, "Desconhecido")
        icone, _, condicao = clima.partition(" ")
        por_minuto[minutos] = {
            "minutos": minutos,
            "disponivel": True,
            "codigo": clima_id,
            "chuva": max(0, min(100, chuva)),
            "clima": clima,
            "icone": icone,
            "condicao": condicao or clima,
        }

    clima_atual = weather_dictionary.get(
        int(getattr(sessao, "m_weather", -1) or 0),
        "Desconhecido",
    )
    icone_atual, _, condicao_atual = clima_atual.partition(" ")
    atual = por_minuto.get(0) or {
        "minutos": 0,
        "disponivel": True,
        "codigo": int(getattr(sessao, "m_weather", -1) or 0),
        "chuva": max(0, min(100, int(getattr(sessao, "rainPercentage", 0) or 0))),
        "clima": clima_atual,
        "icone": icone_atual,
        "condicao": condicao_atual or clima_atual,
    }

    return [atual] + [
        por_minuto.get(minutos, {
            "minutos": minutos,
            "disponivel": False,
            "chuva": None,
            "clima": None,
            "icone": "",
            "condicao": "Sem previsão",
        })
        for minutos in (5, 10, 15, 30)
    ]

def _previsao_clima_5min(previsao):
    return next(
        (amostra for amostra in previsao if amostra["minutos"] == 5 and amostra["disponivel"]),
        None,
    )

# ========== CRIAÇÃO DAS TABELAS ==========
def _garantir_tabelas_campeonato():
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        cur = conn.cursor()
        
        cur.execute('''
        CREATE TABLE IF NOT EXISTS temporadas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            data_criacao TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        ''')
        
        cur.execute('''
        CREATE TABLE IF NOT EXISTS etapas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            temporada_id INTEGER,
            nome TEXT NOT NULL,
            data_criacao TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (temporada_id) REFERENCES temporadas(id)
        )
        ''')
        
        # Garante a coluna etapa_id na tabela sessoes
        cur.execute("PRAGMA table_info(sessoes)")
        colunas = [c[1] for c in cur.fetchall()]
        if "etapa_id" not in colunas:
            cur.execute("ALTER TABLE sessoes ADD COLUMN etapa_id INTEGER")
            print("✅ Coluna 'etapa_id' adicionada em sessoes")
            
        conn.commit()
        conn.close()
        print("✅ Tabelas de Temporadas e Etapas prontas.")
    except Exception as e:
        print(f"❌ Erro ao criar tabelas de campeonato: {e}")

_garantir_tabelas_campeonato()
# ========== ROTAS DE PÁGINAS ==========
@app.route("/")
def home():
    return render_template("selecionar_sessao.html")

@app.route("/g")
def g_page():
    return render_template("Race_Pace.html")

@app.route("/graf")
def graf_page():
    return render_template("Media_lap.html")

@app.route("/pit")
def pit_page():
    return render_template("pit_stop.html")

@app.route("/surpresa")
def surpresa_page():
    return render_template("surpresa.html")

@app.route("/painel")
def painel():
    return render_template("painel.html")

@app.route("/tyres")
def tyres_page():
    return render_template("Tyre_hub.html")

@app.route("/mapa")
def mapa_page():
    return render_template("mapa.html")

@app.route('/setup_comparison')
def setup_comparison_page():
    return render_template('setup_comparison.html')

@app.route('/setup_manual')
def setup_manual_page():
    return render_template('setup_manual.html')

@app.route('/setup_editor')
def setup_editor_page():
    return render_template('setup_editor.html')

@app.route("/Comparar")
def telemetry_insights_page():
    return render_template("Comparar.html")

@app.route("/race_positions")
def race_positions_page():
    return render_template("race_positions.html")

@app.route("/ratings")
def ratings_page():
    return render_template("ratings.html")

# ========== ROTAS DE TEMPORADAS E ETAPAS ==========
@app.route("/api/temporadas", methods=["GET", "POST"])
def api_temporadas():
    if request.method == "POST":
        # Correção do erro de tipagem
        data = request.get_json(silent=True) or {}
        nome = data.get("nome")
        
        if not nome: 
            return jsonify({"ok": False, "erro": "Nome vazio"}), 400
            
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("INSERT INTO temporadas (nome) VALUES (?)", (nome,))
        conn.commit()
        conn.close()
        return jsonify({"ok": True})
    else:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT * FROM temporadas ORDER BY id DESC")
        res = [dict(r) for r in cur.fetchall()]
        conn.close()
        return jsonify(res)

@app.route("/api/etapas/<int:temporada_id>", methods=["GET", "POST"])
def api_etapas(temporada_id):
    if request.method == "POST":
        # Correção do erro de tipagem
        data = request.get_json(silent=True) or {}
        nome = data.get("nome")
        
        if not nome: 
            return jsonify({"ok": False, "erro": "Nome vazio"}), 400
            
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("INSERT INTO etapas (temporada_id, nome) VALUES (?, ?)", (temporada_id, nome))
        conn.commit()
        conn.close()
        return jsonify({"ok": True})
    else:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT * FROM etapas WHERE temporada_id = ? ORDER BY id DESC", (temporada_id,))
        res = [dict(r) for r in cur.fetchall()]
        conn.close()
        return jsonify(res)

@app.route("/api/vincular_sessao_etapa", methods=["POST"])
def vincular_sessao_etapa():
    data = request.get_json(silent=True) or {}
    sessao_id = data.get("sessao_id")
    etapa_id = data.get("etapa_id") # Pode ser None

    if not sessao_id: 
        return jsonify({"ok": False, "erro": "ID da sessão é obrigatório"}), 400

    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("UPDATE sessoes SET etapa_id = ? WHERE id = ?", (etapa_id, sessao_id))
        conn.commit()
        conn.close()
        return jsonify({"ok": True})
    except Exception as e:
        print(f"ERRO NO SQL: {e}") # Vai printar no terminal do Python
        return jsonify({"ok": False, "erro": str(e)}), 500
    
@app.route("/api/deletar_etapa/<int:etapa_id>", methods=["DELETE"])
def deletar_etapa(etapa_id):
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("UPDATE sessoes SET etapa_id = NULL WHERE etapa_id = ?", (etapa_id,))
        cur.execute("DELETE FROM etapas WHERE id = ?", (etapa_id,))
        conn.commit()
        conn.close()
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "erro": str(e)}), 500
# ========== ENDPOINTS DE DADOS ==========

@app.route("/historico_sessoes")
def historico_sessoes():
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        cur.execute("PRAGMA table_info(sessoes)")
        colunas = [col[1] for col in cur.fetchall()]

        campos = ["id", "nome_pista", "tipo_sessao", "data_hora", "total_voltas", "velocidade_maxima_geral"]
        
        if "nome_customizado" in colunas:
            campos.append("nome_customizado")
        if "clima" in colunas:
            campos.append("clima")
        if "etapa_id" in colunas:
            campos.append("etapa_id") # 🆕 Adicionado para o frontend filtrar

        campos_sql = ", ".join(campos)

        cur.execute(f"SELECT {campos_sql} FROM sessoes ORDER BY id DESC")

        sessoes = [dict(r) for r in cur.fetchall()]
        conn.close()

        return jsonify(sessoes)
    except Exception as e:
        print(f"Erro historico_sessoes: {e}")
        return jsonify([])


@app.route("/api/melhores_voltas/<int:sessao_id>")
def melhores_voltas(sessao_id):
    """Amostras da melhor volta dos 3 pilotos mais rapidos da sessao."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    existe = cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='volta_amostras'"
    ).fetchone()
    if not existe:
        conn.close()
        return jsonify({"pilotos": []})
    # Banco de antes das colunas novas: cria o que faltar.
    _cols = [r[1] for r in cur.execute("PRAGMA table_info(volta_amostras)")]
    for _col, _tipo in (("rpm", "INTEGER"), ("marcha", "INTEGER"), ("drs", "INTEGER"),
                        ("bateria", "REAL"), ("pos_x", "REAL"), ("pos_z", "REAL"), ("direcao", "REAL")):
        if _col not in _cols:
            cur.execute(f"ALTER TABLE volta_amostras ADD COLUMN {_col} {_tipo}")
    conn.commit()
    todos = cur.execute("""
        SELECT va.piloto_id, p.nome, MIN(va.tempo_volta) AS tempo,
               MAX(va.numero_volta) AS numero_volta
        FROM volta_amostras va
        JOIN pilotos p ON p.id = va.piloto_id
        WHERE va.sessao_id = ?
        GROUP BY va.piloto_id
        ORDER BY tempo ASC
    """, (sessao_id,)).fetchall()
    escolhidos = request.args.get("pilotos", "")
    if escolhidos:
        ids = [int(x) for x in escolhidos.split(",") if x.strip().isdigit()]
        tops = [t for t in todos if t["piloto_id"] in ids][:4]
    else:
        tops = todos[:3]
    pilotos = []
    for t in tops:
        amostras = cur.execute("""
            SELECT distancia, velocidade, acelerador, freio, tempo_acumulado,
                   COALESCE(rpm, 0) AS rpm, COALESCE(marcha, 0) AS marcha,
                   COALESCE(drs, 0) AS drs, COALESCE(bateria, 0) AS bateria,
                   COALESCE(pos_x, 0) AS pos_x, COALESCE(pos_z, 0) AS pos_z,
                   COALESCE(direcao, 0) AS direcao
            FROM volta_amostras
            WHERE sessao_id = ? AND piloto_id = ?
            ORDER BY distancia ASC
        """, (sessao_id, t["piloto_id"])).fetchall()
        pilotos.append({
            "id": t["piloto_id"],
            "nome": t["nome"],
            "tempo": t["tempo"],
            "numero_volta": t["numero_volta"],
            "amostras": [dict(a) for a in amostras],
        })
    # Formula da sessao: F2 mantem DRS; F1 26 usa bateria (modo
    # ultrapassagem). Sem campo salvo, assume pelo nome da sessao.
    formula = "F1"
    try:
        row = cur.execute("SELECT tipo_sessao FROM sessoes WHERE id = ?", (sessao_id,)).fetchone()
        if row and "F2" in str(row[0] or ""):
            formula = "F2"
    except Exception:
        pass
    conn.close()
    lista = [{"id": t["piloto_id"], "nome": t["nome"], "tempo": t["tempo"]}
             for t in todos]
    return jsonify({"pilotos": pilotos, "formula": formula, "todos": lista})

@app.route("/dados_voltas/<int:sessao_id>")
def dados_voltas(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        cur.execute("PRAGMA table_info(sessoes)")
        _cols_sess = [c[1] for c in cur.fetchall()]

        _campos_sess = ["total_voltas"]
        for _c in ("delta_lider", "nome_pista", "tipo_sessao", "clima"):
            if _c in _cols_sess:
                _campos_sess.append(_c)
        cur.execute(
            f"SELECT {', '.join(_campos_sess)} FROM sessoes WHERE id = ?",
            (sessao_id,)
        )
        sessao_row = cur.fetchone()
        total_voltas_sessao = sessao_row["total_voltas"] if sessao_row else 0

        sessao_extra = {}
        if sessao_row:
            for _k in sessao_row.keys():
                sessao_extra[_k] = sessao_row[_k]

        cur.execute("""
            SELECT MIN(id) as id, nome, numero, MAX(posicao) as posicao,
                   MAX(nome_equipe) as nome_equipe, MAX(team_id) as team_id
            FROM pilotos 
            WHERE sessao_id = ?
            GROUP BY nome
            ORDER BY posicao
        """, (sessao_id,))
        pilotos = [dict(r) for r in cur.fetchall()]

        dados = []
        for p in pilotos:
            piloto_id = p.get("id")
            nome = p.get("nome", "Desconhecido")
            numero = p.get("numero")
            posicao = p.get("posicao")
            equipe, team_color = _team_info(p.get("nome_equipe"), p.get("team_id"))
            team_id = p.get("team_id")
            try:
                team_id = int(team_id) if team_id is not None else -1
            except (TypeError, ValueError):
                team_id = -1

            cur.execute("PRAGMA table_info(voltas)")
            _tem_vel = 'velocidade_maxima' in [c[1] for c in cur.fetchall()]
            _vel_sql = "MAX(velocidade_maxima) as velocidade_maxima," if _tem_vel else "NULL as velocidade_maxima,"
            cur.execute(f"""
                SELECT numero_volta,
                       {_vel_sql}
                       AVG(tempo_volta) as tempo_volta,
                       AVG(setor1) as setor1, 
                       AVG(setor2) as setor2, 
                       AVG(setor3) as setor3
                FROM voltas
                WHERE sessao_id = ? AND piloto_id = ?
                GROUP BY numero_volta
                ORDER BY numero_volta
            """, (sessao_id, piloto_id))

            voltas = []
            for v in cur.fetchall():
                voltas.append({
                    "numero_volta": v["numero_volta"],
                    "tempo_total": v["tempo_volta"],
                    "setor1": v["setor1"],
                    "setor2": v["setor2"],
                    "setor3": v["setor3"],
                    "velocidade_maxima": v["velocidade_maxima"]
                })

            cur.execute("""
                SELECT MAX(numero_volta) as max_volta
                FROM voltas
                WHERE sessao_id = ? AND piloto_id = ?
            """, (sessao_id, piloto_id))
            max_row = cur.fetchone()
            total_voltas_piloto = max_row["max_volta"] if max_row and max_row["max_volta"] else len(voltas)

            dados.append({
                "nome": nome,       
                "numero": numero,
                "posicao": posicao,
                "equipe": equipe,
                "team_color": team_color,
                "team_id": team_id,
                "voltas": voltas,
                "total_voltas_piloto": total_voltas_piloto
            })

        conn.close()

        return jsonify({
            "total_voltas_sessao": total_voltas_sessao,
            "sessao": sessao_extra,  
            "pilotos": dados
        })
    except Exception as e:
        print(f"Erro ao buscar dados_voltas: {e}")
        return jsonify({"total_voltas_sessao": 0, "sessao": {}, "pilotos": []})

@app.route("/dados_pneus/<int:sessao_id>")
def dados_pneus(sessao_id):
    dados = carregar_json(f"sessao_{sessao_id}_pneus.json")
    if dados:
        return jsonify(dados.get("pilotos", []))
    return jsonify([])

@app.route("/dados_danos/<int:sessao_id>")
def dados_danos(sessao_id):
    dados = carregar_json(f"sessao_{sessao_id}_danos.json")
    if dados:
        return jsonify(dados.get("pilotos", []))
    return jsonify([])

@app.route("/dados_completos/<int:sessao_id>")
def dados_completos(sessao_id):
    voltas = carregar_json(f"sessao_{sessao_id}_voltas.json")
    pneus = carregar_json(f"sessao_{sessao_id}_pneus.json")
    danos = carregar_json(f"sessao_{sessao_id}_danos.json")

    return jsonify({
        "voltas": voltas.get("pilotos", []) if voltas else [],
        "pneus": pneus.get("pilotos", []) if pneus else [],
        "danos": danos.get("pilotos", []) if danos else [],
        "sessao": voltas.get("sessao", {}) if voltas else {}
    })

@app.route("/dados_voltas")
def dados_voltas_live():
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT id FROM sessoes ORDER BY id DESC LIMIT 1")
        row = cur.fetchone()
        conn.close()
        if not row:
            return jsonify([])
        return dados_voltas(row["id"])
    except Exception as e:
        print(f"Erro ao buscar dados_voltas_live: {e}")
        return jsonify([])

@app.route("/dados_pneus_live")
def dados_pneus_live():
    sessoes = carregar_json("sessoes.json")
    if sessoes and sessoes.get("sessoes"):
        ultimo_id = sessoes["sessoes"][0]["id"]
        return dados_pneus(ultimo_id)
    return jsonify([])

@app.route("/dados_pra_o_painel")
def dados_pra_o_painel():
    try:
        from Bot.jogadores import JOGADORES
        from utils.dictionnaries import tyres_dictionnary

        dados = []
        for idx, piloto in enumerate(JOGADORES):
            nome = getattr(piloto, 'name', '')
            if not nome or nome.strip() == '':
                continue

            pneu_stints = getattr(piloto, 'pneu_stints', [])

            stints = []
            for stint in pneu_stints:
                stints.append({
                    "tipo_pneu": stint.get("composto", "MEDIUM"),
                    "volta_inicio": stint.get("volta_inicio", 1),
                    "volta_fim": stint.get("volta_fim", 0),
                    "total_voltas": stint.get("total_voltas", 0)
                })

            tyres_code = getattr(piloto, 'tyres', 17)
            tyres_name = tyres_dictionnary.get(tyres_code, "MEDIUM")

            num_laps = getattr(piloto, 'num_laps', 0) or getattr(piloto, 'currentLapNum', 0)

            dados.append({
                "nome": nome,
                "numero": getattr(piloto, 'numero', idx),
                "position": getattr(piloto, 'position', idx + 1),
                "tyres": tyres_name,
                "num_laps": num_laps,
                "stints": stints
            })

        dados.sort(key=lambda x: x.get('position', 99))
        return jsonify(dados)
    except Exception as e:
        print(f"Erro dados_pra_o_painel: {e}")
        try:
            conn = sqlite3.connect(DB_PATH, timeout=30)
            conn.execute("PRAGMA busy_timeout=30000")
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute("SELECT id FROM sessoes ORDER BY id DESC LIMIT 1")
            row = cur.fetchone()
            if not row:
                conn.close()
                return jsonify([])
            sessao_id = row["id"]
            cur.execute("""
                SELECT MIN(id) as id, nome, numero, MAX(posicao) as posicao, pneu_atual
                FROM pilotos WHERE sessao_id = ? GROUP BY nome ORDER BY posicao
            """, (sessao_id,))
            pilotos = [dict(r) for r in cur.fetchall()]
            dados = []
            for p in pilotos:
                dados.append({
                    "nome": p.get("nome", "Desconhecido"),
                    "numero": p.get("numero"),
                    "position": p.get("posicao", 99),
                    "tyres": p.get("pneu_atual", "MEDIUM"),
                    "num_laps": 0,
                    "stints": []
                })
            conn.close()
            return jsonify(dados)
        except:
            return jsonify([])

@app.route("/apagar_sessao/<int:sessao_id>", methods=["POST"])
def apagar_sessao(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        cur = conn.cursor()

        tabelas_com_sessao = ["voltas", "pneus", "danos", "telemetria", "pneu_stints", "setups", "pilotos", "ers_por_volta"]

        for tabela in tabelas_com_sessao:
            try:
                cur.execute(f"DELETE FROM {tabela} WHERE sessao_id = ?", (sessao_id,))
            except Exception as e:
                pass

        cur.execute("DELETE FROM sessoes WHERE id = ?", (sessao_id,))
        conn.commit()
        conn.close()

        for suffix in ["_voltas.json", "_pneus.json", "_danos.json"]:
            json_path = os.path.join(STATIC_PATH, f"sessao_{sessao_id}{suffix}")
            if os.path.exists(json_path):
                try:
                    os.remove(json_path)
                except Exception:
                    pass

        return jsonify({"ok": True, "mensagem": f"Sessão {sessao_id} excluída"})
    except Exception as e:
        return jsonify({"ok": False, "erro": str(e)}), 500

@app.route("/apagar_db", methods=["POST"])
def apagar_db():
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        cur = conn.cursor()

        tabelas = ["voltas", "pneus", "danos", "telemetria", "pneu_stints", "setups", "pilotos", "sessoes", "ers_por_volta"]

        for tabela in tabelas:
            try:
                cur.execute(f"DELETE FROM {tabela}")
            except Exception:
                pass

        conn.commit()
        conn.close()

        for f in os.listdir(STATIC_PATH):
            if f.startswith("sessao_") and f.endswith(".json"):
                try:
                    os.remove(os.path.join(STATIC_PATH, f))
                except Exception:
                    pass

        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "erro": str(e)}), 500

@app.route("/dados_completos_live")
def dados_completos_live():
    live_ok = False
    pilotos_live = []
    sessao_live = {}
    lideres_live = {}
    session_bests = {"lap": None, "s1": None, "s2": None, "s3": None}

    try:
        from Bot.jogadores import JOGADORES
        from Bot.Session import SESSION
        from utils.dictionnaries import (
            tyres_dictionnary, teams_name_dictionary, teams_color_dictionary,
            session_dictionary,
        )

        def _fmt(t):
            if t is None or t == 0:
                return None
            try:
                return round(float(t), 3)
            except Exception:
                return None

        def _get_weather_sample():
            amostras = getattr(SESSION, "m_weatherForecastSamples", None)
            if amostras is None:
                amostras = getattr(SESSION, "m_weather_forecast_samples", None)
            if not amostras:
                return None
            try:
                return amostras[0]
            except (IndexError, TypeError):
                return None

        def _get_rain_percent():
            amostra = _get_weather_sample()
            if amostra is None:
                return 0
            return getattr(amostra, "m_rainPercentage",
                    getattr(amostra, "m_rain_percentage", 0)) or 0

        max_lap = 0
        for _p in JOGADORES:
            _n = getattr(_p, 'current_lap_num', 0) or 0
            if _n > max_lap:
                max_lap = _n

        _zonas = getattr(SESSION, "m_marshalZones", None)
        if _zonas is None:
            _zonas = getattr(SESSION, "m_marshal_zones", None)

        _flag_id = -1
        if _zonas:
            try:
                _zona = _zonas[0]
                _flag_id = getattr(_zona, "m_zoneFlag", getattr(_zona, "m_zone_flag", -1))
            except (IndexError, TypeError):
                _flag_id = -1

        _flag_map = {-1: "Desconhecida", 0: "Nenhuma", 1: "Verde", 2: "Azul", 3: "Amarela", 4: "Vermelha"}
        _flag_raw = _flag_map.get(_flag_id, "Verde")

        _stype_code = getattr(SESSION, 'm_session_type', None)
        if _stype_code is None:
            _stype_code = -1
        try:
            _stype_code = int(_stype_code)
        except (TypeError, ValueError):
            _stype_code = -1
        _stype_name = session_dictionary.get(_stype_code, "Sessão")

        try:
            _formula_code = int(getattr(SESSION, 'm_formula', 0) or 0)
        except Exception:
            _formula_code = 0
        _formula_name = "F2" if _formula_code == 2 else "F1"

        _track = getattr(SESSION, 'track_name', None)
        _track_norm = str(_track or '').strip().lower()
        _inv = ("", "—", "unknown", "unknown track", "desconhecida", "desconhecido", "?")
        if _track_norm in _inv:
            try:
                from utils.dictionnaries import track_dictionary as _td
                _tid = getattr(SESSION, 'm_track_id', -1)
                if _tid is not None and _tid in _td:
                    _track = str(_td[_tid][0]).replace('_', ' ').title()
                elif _tid is not None and _tid >= 0:
                    _track = f"Pista ID {_tid}"
                else:
                    _track = "—"
            except Exception:
                _track = "—"

        _total_laps = getattr(SESSION, 'm_total_laps', 0) or 0
        _amostra = _get_weather_sample()

        _temp_pista = (getattr(_amostra, 'm_track_temperature', None) if _amostra is not None else None)
        if _temp_pista in (None, 0, ""):
            _temp_pista = getattr(SESSION, 'm_track_temperature', None) or "—"

        _temp_ar = (getattr(_amostra, 'm_air_temperature', None) if _amostra is not None else None)
        if _temp_ar in (None, 0, ""):
            _temp_ar = getattr(SESSION, 'm_air_temperature', None) or "—"

        previsao_clima = _previsao_clima(SESSION)
        sessao_live = {
            "id":            getattr(SESSION, 'id', None),
            "nome_pista":    _track,
            "tipo_sessao":   _stype_name,
            "total_voltas":  _total_laps,
            "volta_atual":   max_lap,
            "session_time_left": int(getattr(SESSION, 'm_session_time_left', 0) or 0),
            "temp_pista":    _temp_pista,
            "temp_ar":       _temp_ar,
            "chance_chuva":  _get_rain_percent(),
            "previsao_clima": previsao_clima,
            "previsao_5min": _previsao_clima_5min(previsao_clima),
            "bandeira":      _flag_raw,
            "clima":         getattr(SESSION, 'weather', '—') or "—",
            "sc_status":     getattr(SESSION, 'SafetyCarStatus', 'Nenhum') or "Nenhum",
            "flag":          _flag_raw,
            "formula":       _formula_code,
            "formula_name":  _formula_name,
        }

        for idx, p in enumerate(JOGADORES):
            nome = (getattr(p, 'name', '') or '').strip()
            if not nome:
                continue

            voltas_all = getattr(p, 'todas_voltas_setores', []) or []
            validas = [v for v in voltas_all if v.get('tempo_total') and v['tempo_total'] > 10]

            best_lap_p = None
            best_s1_p = best_s2_p = best_s3_p = None
            if validas:
                best_lap_p = min(v['tempo_total'] for v in validas)
                s1s = [v['setores'][0] for v in validas if v.get('setores') and v['setores'][0] and v['setores'][0] > 5]
                s2s = [v['setores'][1] for v in validas if v.get('setores') and v['setores'][1] and v['setores'][1] > 5]
                s3s = [v['setores'][2] for v in validas if v.get('setores') and v['setores'][2] and v['setores'][2] > 5]
                best_s1_p = min(s1s) if s1s else None
                best_s2_p = min(s2s) if s2s else None
                best_s3_p = min(s3s) if s3s else None

            ultima_com_setores = None
            for v in reversed(voltas_all):
                setores = v.get('setores') or []
                if any(s is not None and s > 0 for s in setores):
                    ultima_com_setores = v
                    break

            last = validas[-1] if validas else None

            best_lap_calc = _fmt(best_lap_p) or _fmt(getattr(p, 'bestLapTime', None))
            last_lap = _fmt(last['tempo_total']) if last else _fmt(getattr(p, 'lastLapTime', None))

            last_s1 = None
            last_s2 = None
            last_s3 = None
            if ultima_com_setores and ultima_com_setores.get('setores'):
                _set = ultima_com_setores['setores']
                last_s1 = _fmt(_set[0]) if len(_set) > 0 else None
                last_s2 = _fmt(_set[1]) if len(_set) > 1 else None
                last_s3 = _fmt(_set[2]) if len(_set) > 2 else None

            tyre = getattr(p, 'tyre_type', None)
            if not tyre:
                tyre_code = getattr(p, 'tyres', 17)
                try:
                    tyre_code = int(tyre_code)
                except Exception:
                    tyre_code = 17
                tyre = tyres_dictionnary.get(tyre_code, "Médio")
            else:
                try:
                    tyre_code = int(getattr(p, 'tyres', 17))
                except Exception:
                    tyre_code = 17

            tyre_age = int(getattr(p, 'tyresAgeLaps', 0) or 0)
            team_id = getattr(p, 'm_team_id', -1)
            team_name = getattr(p, 'team_name', None) or teams_name_dictionary.get(team_id, "?")
            team_color = teams_color_dictionary.get(team_id, "#888888")

            try:
                speed = int(getattr(p, 'speed_trap', 0) or 0)
            except Exception:
                speed = 0

            delta = getattr(p, 'delta_to_leader', None)
            if isinstance(delta, str):
                delta = None

            tyre_wear_raw = getattr(p, 'tyre_wear', [0, 0, 0, 0]) or [0, 0, 0, 0]
            if isinstance(tyre_wear_raw, tuple):
                tyre_wear_raw = list(tyre_wear_raw)
            while len(tyre_wear_raw) < 4:
                tyre_wear_raw.append(0)
            tw = [float(x or 0) for x in tyre_wear_raw[:4]]

            ti = list(getattr(p, 'tyres_temp_inner', [0,0,0,0]) or [0,0,0,0])
            ts = list(getattr(p, 'tyres_temp_surface', [0,0,0,0]) or [0,0,0,0])
            while len(ti) < 4: ti.append(0)
            while len(ts) < 4: ts.append(0)

            dano_asa_e = float(getattr(p, 'FrontLeftWingDamage',  0) or 0)
            dano_asa_d = float(getattr(p, 'FrontRightWingDamage', 0) or 0)
            dano_asa_t = float(getattr(p, 'rearWingDamage',       0) or 0)
            dano_assoa = float(getattr(p, 'floorDamage',          0) or 0)
            dano_difus = float(getattr(p, 'diffuserDamage',       0) or 0)
            dano_sidep = float(getattr(p, 'sidepodDamage',        0) or 0)

            try:
                fuel_kg   = float(getattr(p, 'fuel_in_tank', 0) or 0)
                fuel_cap  = float(getattr(p, 'fuel_capacity', 0) or 0)
                fuel_laps = float(getattr(p, 'fuel_remaining_laps', 0) or 0)
            except Exception:
                fuel_kg = fuel_cap = fuel_laps = 0.0

            try:
                ers_j  = float(getattr(p, 'ers_store_energy', 0) or 0)
                ers_pct = min(100.0, max(0.0, round(ers_j / 4_000_000 * 100, 1)))
            except Exception:
                ers_pct = 0.0

            drs_ativo      = bool(getattr(p, 'drs', 0))
            drs_disponivel = bool(getattr(p, 'drs_allowed', 0))
            drs_distancia  = int(getattr(p, 'drs_activation_distance', 0) or 0)

            pilotos_live.append({
                "idx":         idx,
                "nome":        nome,
                "numero":      getattr(p, 'numero', None),
                "posicao":     getattr(p, 'position', None),
                "equipe":      team_name,
                "team_id":     team_id,
                "team_color":  team_color,
                "best_lap":    best_lap_calc,
                "last_lap":    last_lap,
                "s1":          last_s1,
                "s2":          last_s2,
                "s3":          last_s3,
                "best_s1":     _fmt(best_s1_p),
                "best_s2":     _fmt(best_s2_p),
                "best_s3":     _fmt(best_s3_p),
                "speed":       speed,
                "tyre":        tyre,
                "tyre_code":   tyre_code,
                "tyre_age":    tyre_age,
                "is_pit":      bool(getattr(p, 'pit', False)),
                "delta_to_leader": delta,
                "pneu_atual":  tyre,
                "idade_pneu":  tyre_age,
                "s1_atual":    last_s1,
                "s2_atual":    last_s2,
                "s3_atual":    last_s3,
                "tyre_wear":          tw,
                "tyre_temp_inner":    [float(x) for x in ti[:4]],
                "tyre_temp_surface":  [float(x) for x in ts[:4]],
                "dano_asa_esquerda":  dano_asa_e,
                "dano_asa_direita":   dano_asa_d,
                "dano_asa_traseira":  dano_asa_t,
                "dano_assoalho":      dano_assoa,
                "dano_difusor":       dano_difus,
                "dano_sidepods":      dano_sidep,
                "fuel":               fuel_kg,
                "fuel_capacity":      fuel_cap,
                "fuel_laps":          fuel_laps,
                "ers_pct":            ers_pct,
                "drs":                     drs_ativo,
                "drs_allowed":             drs_disponivel,
                "drs_activation_distance": drs_distancia,
                "current_lap":        int(getattr(p, 'current_lap_num', 0) or 0),
            })

        if pilotos_live:
            bl  = [x['best_lap'] for x in pilotos_live if x['best_lap']]
            bs1 = [x['best_s1']  for x in pilotos_live if x['best_s1']]
            bs2 = [x['best_s2']  for x in pilotos_live if x['best_s2']]
            bs3 = [x['best_s3']  for x in pilotos_live if x['best_s3']]
            sb_lap = min(bl)  if bl  else None
            sb_s1  = min(bs1) if bs1 else None
            sb_s2  = min(bs2) if bs2 else None
            sb_s3  = min(bs3) if bs3 else None
            session_bests = {"lap": sb_lap, "s1": sb_s1, "s2": sb_s2, "s3": sb_s3}

            pilotos_live.sort(key=lambda x: (x['posicao'] is None, x['posicao'] if x['posicao'] else 999))

            for i, x in enumerate(pilotos_live):
                d = x['delta_to_leader']
                if isinstance(d, (int, float)) and 0 < d <= 3600:
                    x['gap'] = round(float(d), 3)
                elif x['best_lap'] and sb_lap:
                    x['gap'] = round(x['best_lap'] - sb_lap, 3)
                else:
                    x['gap'] = None

                if i == 0:
                    x['interval'] = 0.0
                else:
                    prev = pilotos_live[i-1]
                    if x['gap'] is not None and prev['gap'] is not None and x['gap'] >= prev['gap']:
                        x['interval'] = round(x['gap'] - prev['gap'], 3)
                    else:
                        x['interval'] = None

            for x in pilotos_live:
                x['is_sb_lap'] = bool(sb_lap and x['best_lap'] and abs(x['best_lap'] - sb_lap) < 0.001)
                x['is_sb_s1']  = bool(sb_s1  and x['best_s1']  and abs(x['best_s1']  - sb_s1)  < 0.001)
                x['is_sb_s2']  = bool(sb_s2  and x['best_s2']  and abs(x['best_s2']  - sb_s2)  < 0.001)
                x['is_sb_s3']  = bool(sb_s3  and x['best_s3']  and abs(x['best_s3']  - sb_s3)  < 0.001)

            for key, sbest in (("s1", sb_s1), ("s2", sb_s2), ("s3", sb_s3)):
                if sbest is None:
                    continue
                for x in pilotos_live:
                    if x[f"best_{key}"] and abs(x[f"best_{key}"] - sbest) < 0.001:
                        lideres_live[key] = {
                            "nome":       x['nome'],
                            "numero":     x['numero'],
                            "pos":        x['posicao'],
                            "tempo":      x[f"best_{key}"],
                            "team_color": x['team_color'],
                        }
                        break

            live_ok = True

    except Exception as e:
        print(f"⚠️ live_timing indisponível ({e}) — caindo no banco")

    if not live_ok:
        try:
            conn = sqlite3.connect(DB_PATH, timeout=30)
            conn.execute("PRAGMA busy_timeout=30000")
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()

            cur.execute("SELECT * FROM sessoes ORDER BY id DESC LIMIT 1")
            sessao = cur.fetchone()
            if not sessao:
                conn.close()
                return jsonify({"pilotos": [], "clima": {}, "sessao": {}, "lideres_setor": lideres_live, "session_bests": session_bests, "fonte": "vazio"})

            sessao_id = sessao["id"]
            sessao_dict = dict(sessao)
            sessao_dict["formula_name"] = "F1"

            cur.execute("""
                SELECT p.id, p.nome, p.numero, p.posicao, pn.tipo_pneu AS pneu_atual, pn.idade_voltas AS idade_pneu, d.delta_to_leader, d.combustivel_restante
                FROM pilotos p
                INNER JOIN (SELECT nome, MAX(id) as max_id FROM pilotos WHERE sessao_id = ? GROUP BY nome) latest ON p.id = latest.max_id
                LEFT JOIN pneus pn ON pn.id = (SELECT id FROM pneus WHERE sessao_id = ? AND piloto_id = p.id ORDER BY timestamp DESC LIMIT 1)
                LEFT JOIN danos d ON d.id = (SELECT id FROM danos WHERE sessao_id = ? AND piloto_id = p.id ORDER BY timestamp DESC LIMIT 1)
                ORDER BY p.posicao
            """, (sessao_id, sessao_id, sessao_id))
            pilotos_db = [dict(r) for r in cur.fetchall()]

            cur.execute("SELECT MAX(numero_volta) as v FROM voltas WHERE sessao_id = ?", (sessao_id,))
            r = cur.fetchone()
            sessao_dict["volta_atual"] = r["v"] if r and r["v"] else 0

            sessao_dict["temp_pista"]   = sessao_dict.get("temperatura_pista") or sessao_dict.get("temp_pista") or "—"
            sessao_dict["temp_ar"]      = sessao_dict.get("temperatura_ar")   or sessao_dict.get("temp_ar")    or "—"
            sessao_dict["chance_chuva"] = sessao_dict.get("porcentagem_chuva") or sessao_dict.get("chance_chuva") or 0
            sessao_dict["bandeira"]     = sessao_dict.get("flag") or "Verde"

            for p in pilotos_db:
                p["best_lap"] = p["last_lap"] = None
                p["s1"] = p["s2"] = p["s3"] = None
                p["best_s1"] = p["best_s2"] = p["best_s3"] = None
                p["s1_atual"] = p["s2_atual"] = p["s3_atual"] = None
                p["speed"] = p["gap"] = p["interval"] = 0
                p["tyre"] = p.get("pneu_atual") or "Médio"
                p["tyre_age"] = p.get("idade_pneu") or 0
                p["is_sb_lap"] = p["is_sb_s1"] = p["is_sb_s2"] = p["is_sb_s3"] = p["is_pit"] = False
                p["team_color"] = "#666666"
                p["tyre_wear"] = p["tyre_temp_inner"] = p["tyre_temp_surface"] = [0, 0, 0, 0]
                p["dano_asa_esquerda"] = p["dano_asa_direita"] = p["dano_asa_traseira"] = p["dano_assoalho"] = p["dano_difusor"] = p["dano_sidepods"] = 0
                p["fuel"] = p["fuel_capacity"] = p["fuel_laps"] = p["ers_pct"] = 0
                p["drs"] = p["drs_allowed"] = False
                p["drs_activation_distance"] = 0

            clima = {}
            try:
                cur.execute("PRAGMA table_info(clima)")
                if cur.fetchall():
                    cur.execute("SELECT * FROM clima WHERE sessao_id = ? ORDER BY id DESC LIMIT 1", (sessao_id,))
                    cr = cur.fetchone()
                    if cr:
                        clima = dict(cr)
            except Exception:
                pass

            conn.close()

            return jsonify({
                "pilotos":       pilotos_db,
                "clima":         clima,
                "sessao":        sessao_dict,
                "lideres_setor": lideres_live,
                "session_bests": session_bests,
                "fonte":         "banco",
            })

        except Exception as e:
            import traceback; traceback.print_exc()
            return jsonify({"pilotos": [], "clima": {}, "sessao": {}, "lideres_setor": lideres_live, "session_bests": session_bests, "erro": str(e), "fonte": "erro"}), 500

    clima_live = {"condicao": sessao_live.get("clima", "—")}

    return jsonify({
        "pilotos":       pilotos_live,
        "clima":         clima_live,
        "sessao":        sessao_live,
        "lideres_setor": lideres_live,
        "session_bests": session_bests,
        "fonte":         "live",
    })

@app.route("/api/mapa_posicoes")
def api_mapa_posicoes():
    try:
        from Bot.jogadores import JOGADORES
        from Bot.Session import SESSION
        from utils.dictionnaries import (
            teams_color_dictionary, teams_name_dictionary,
            tyres_dictionnary, session_dictionary, track_dictionary, pit_dictionary
        )
        from dados.map_performance import carros_dados

        flag_raw = getattr(SESSION, 'flag', 'Verde')
        if isinstance(flag_raw, str) and flag_raw.startswith('#'):
            flag_map = {"#FFFFFF": "Nenhuma", "#00FF00": "Verde", "#0000FF": "Azul", "#FFD700": "Amarela", "#FF0000": "Vermelha"}
            flag_raw = flag_map.get(flag_raw.upper(), "Verde")

        sess_type_code = getattr(SESSION, 'm_session_type', None)
        sess_type_code = -1 if sess_type_code is None else sess_type_code
        try:
            sess_type_code = int(sess_type_code)
        except (TypeError, ValueError):
            sess_type_code = -1
        sess_type_name = session_dictionary.get(sess_type_code, "Sessão")

        max_lap = 0
        for p in JOGADORES:
            n = getattr(p, 'current_lap_num', 0) or 0
            if n > max_lap: max_lap = n

        total_laps = getattr(SESSION, 'm_total_laps', 0) or 0
        session_time_left = int(getattr(SESSION, 'm_session_time_left', 0) or 0)
        formula_code = int(getattr(SESSION, 'm_formula', 0) or 0)
        formula_name = "F2" if formula_code == 2 else "F1"

        track = getattr(SESSION, 'track_name', None)
        _track_norm = str(track or '').strip().lower()
        _inv = ("", "—", "unknown", "unknown track", "desconhecida", "desconhecido", "?")
        if _track_norm in _inv:
            try:
                tid = getattr(SESSION, 'm_track_id', -1)
                if tid is not None and tid in track_dictionary:
                    track = str(track_dictionary[tid][0]).replace('_', ' ').title()
                elif tid is not None and tid >= 0:
                    track = f"Pista ID {tid}"
                else:
                    track = "—"
            except Exception:
                track = "—"

        _amostra = None
        amostras = getattr(SESSION, "m_weatherForecastSamples", None)
        if amostras is None:
            amostras = getattr(SESSION, "m_weather_forecast_samples", None)
        if amostras:
            try: _amostra = amostras[0]
            except (IndexError, TypeError): _amostra = None

        def _samp(attr, fallback=None):
            if _amostra is not None:
                v = getattr(_amostra, attr, None)
                if v not in (None, ""): return v
            return fallback

        temp_pista = _samp("m_track_temperature") or getattr(SESSION, 'm_track_temperature', None) or "—"
        temp_ar    = _samp("m_air_temperature")   or getattr(SESSION, 'm_air_temperature', None)   or "—"
        clima      = getattr(SESSION, 'weather', '—') or "—"
        sc_status  = getattr(SESSION, 'SafetyCarStatus', 'Nenhum') or "Nenhum"

        def _get_rain_percent():
            rp = getattr(SESSION, 'rainPercentage', None)
            if rp is not None and rp != "":
                try: return int(rp)
                except (TypeError, ValueError): pass
            amostras2 = (getattr(SESSION, "m_weatherForecastSamples", None) or getattr(SESSION, "m_weather_forecast_samples", None))
            if amostras2:
                try:
                    amostra = amostras2[0]
                    v = (getattr(amostra, "m_rain_percentage", None) if getattr(amostra, "m_rain_percentage", None) is not None else getattr(amostra, "m_rainPercentage", None))
                    if v is not None: return int(v)
                except (IndexError, TypeError, ValueError): pass
            return 0

        try:
            pen_by_driver = _penalidades_cacheadas(DB_PATH, getattr(SESSION, 'id', None))
        except Exception as _e_pen:
            print(f"⚠️ penalties fetch falhou: {_e_pen}")
            pen_by_driver = {}

        pilotos_raw = []
        for idx, p in enumerate(JOGADORES):
            nome = (getattr(p, 'name', '') or '').strip()
            if not nome: continue

            x, z, speed_ms, has_pos = 0.0, 0.0, 0.0, False
            pos_list = carros_dados.get(idx)
            if pos_list:
                try:
                    ultimo = pos_list[-1]
                    if isinstance(ultimo, (list, tuple)) and len(ultimo) >= 3:
                        x = float(ultimo[0])
                        z = float(ultimo[1])
                        speed_ms = max(0.0, float(ultimo[2]))
                        has_pos = True
                except (TypeError, ValueError, IndexError): pass

            team_id = getattr(p, 'm_team_id', -1)

            tyre_name = getattr(p, 'tyre_type', None)
            if not tyre_name:
                code = getattr(p, 'tyres', None)
                try: code = int(code) if code is not None else None
                except Exception: code = None
                tyre_name = tyres_dictionnary.get(code, "Médio") if code is not None else "Médio"

            tw = list(getattr(p, 'tyre_wear', [0, 0, 0, 0]) or [0, 0, 0, 0])
            while len(tw) < 4: tw.append(0)
            tw = [float(v or 0) for v in tw[:4]]

            bl = list(getattr(p, 'tyre_blisters', [0, 0, 0, 0]) or [0, 0, 0, 0])
            while len(bl) < 4: bl.append(0)
            bl = [float(v or 0) for v in bl[:4]]

            ti = list(getattr(p, 'tyres_temp_inner',   [0, 0, 0, 0]) or [0, 0, 0, 0])
            ts = list(getattr(p, 'tyres_temp_surface', [0, 0, 0, 0]) or [0, 0, 0, 0])
            while len(ti) < 4: ti.append(0)
            while len(ts) < 4: ts.append(0)
            ti = [float(v or 0) for v in ti[:4]]
            ts = [float(v or 0) for v in ts[:4]]

            try:
                bt = list(getattr(p, 'brakes_temperature', [0, 0, 0, 0]) or [0, 0, 0, 0])
                while len(bt) < 4: bt.append(0)
                bt = [float(v or 0) for v in bt[:4]]
            except Exception: bt = [0, 0, 0, 0]

            dano_e = float(getattr(p, 'FrontLeftWingDamage',  0) or 0)
            dano_d = float(getattr(p, 'FrontRightWingDamage', 0) or 0)
            dano_t = float(getattr(p, 'rearWingDamage',       0) or 0)
            dano_a = float(getattr(p, 'floorDamage',          0) or 0)
            dano_f = float(getattr(p, 'diffuserDamage',       0) or 0)
            dano_s = float(getattr(p, 'sidepodDamage',        0) or 0)

            try:
                fuel_kg   = float(getattr(p, 'fuel_in_tank', 0) or 0)
                fuel_cap  = float(getattr(p, 'fuel_capacity', 0) or 0)
                fuel_laps = float(getattr(p, 'fuel_remaining_laps', 0) or 0)
            except Exception: fuel_kg = fuel_cap = fuel_laps = 0.0

            try:
                ers_j   = float(getattr(p, 'ers_store_energy', 0) or 0)
                ers_pct = min(100.0, max(0.0, round(ers_j / 4_000_000 * 100, 1)))
            except Exception: ers_pct = 0.0

            drs_ativo      = bool(getattr(p, 'drs', 0))
            drs_disponivel = bool(getattr(p, 'drs_allowed', 0))
            drs_distancia  = int(getattr(p, 'drs_activation_distance', 0) or 0)
            pit_on         = bool(getattr(p, 'pit', 0))

            voltas  = getattr(p, 'todas_voltas_setores', []) or []
            validas = [v for v in voltas if v.get('tempo_total') and v['tempo_total'] > 10]

            best_lap_p = min((v['tempo_total'] for v in validas), default=None)
            last_lap_p = getattr(p, 'lastLapTime', 0) or 0
            if not last_lap_p and validas: last_lap_p = validas[-1].get('tempo_total')

            _ultima_com_setores = None
            for _v in reversed(voltas):
                _set = _v.get('setores') or []
                if any(s is not None and s > 0 for s in _set):
                    _ultima_com_setores = _v
                    break

            _last_s1 = _last_s2 = _last_s3 = None
            if _ultima_com_setores and _ultima_com_setores.get('setores'):
                _set = _ultima_com_setores['setores']
                _last_s1 = _set[0] if len(_set) > 0 and _set[0] and _set[0] > 0 else None
                _last_s2 = _set[1] if len(_set) > 1 and _set[1] and _set[1] > 0 else None
                _last_s3 = _set[2] if len(_set) > 2 and _set[2] and _set[2] > 0 else None

            _s1s = [v['setores'][0] for v in validas if v.get('setores') and v['setores'][0] and v['setores'][0] > 5]
            _s2s = [v['setores'][1] for v in validas if v.get('setores') and v['setores'][1] and v['setores'][1] > 5]
            _s3s = [v['setores'][2] for v in validas if v.get('setores') and v['setores'][2] and v['setores'][2] > 5]

            _best_s1_p = min(_s1s) if _s1s else None
            _best_s2_p = min(_s2s) if _s2s else None
            _best_s3_p = min(_s3s) if _s3s else None

            speed = round(speed_ms * 3.6, 1)
            try: speed_trap = int(getattr(p, 'speed_trap', 0) or 0)
            except (TypeError, ValueError): speed_trap = 0
            _vel = _registrar_velocidade(
                idx, speed_trap, int(getattr(p, 'current_lap_num', 0) or 0))

            delta = getattr(p, 'delta_to_leader', None)
            if isinstance(delta, str): delta = None

            _nome_lower = nome.lower().strip()
            _pen = pen_by_driver.get(_nome_lower, {'time': 0.0, 'warnings': 0, 'drive': 0, 'stopgo': 0})

            pilotos_raw.append({
                "idx": idx, "nome": nome, "numero": getattr(p, 'numero', None), "posicao": getattr(p, 'position', None),
                "x": x, "z": z, "has_pos": has_pos, "speed": speed, "speed_trap": speed_trap,
                "velocidade_max_volta": round(_vel.get("max_volta_atual", 0.0), 1),
                "velocidade_max_sessao": round(_vel.get("max_sessao", 0.0), 1),
                "velocidade_max_por_volta": {str(k): round(v, 1) for k, v in _vel.get("por_volta", {}).items()},
                "speed_ms": speed_ms,
                "cor": teams_color_dictionary.get(team_id, "#888888"), "equipe": teams_name_dictionary.get(team_id, "?"),
                "pit_on": pit_on, "pit": pit_on, "is_pit": pit_on, "tyre": tyre_name,
                "tyre_age": int(getattr(p, 'tyresAgeLaps', 0) or 0),
                "best_lap": round(best_lap_p, 3) if best_lap_p else None, "last_lap": round(last_lap_p, 3) if last_lap_p else None,
                "s1": round(_last_s1, 3) if _last_s1 else None, "s2": round(_last_s2, 3) if _last_s2 else None, "s3": round(_last_s3, 3) if _last_s3 else None,
                "best_s1": round(_best_s1_p, 3) if _best_s1_p else None, "best_s2": round(_best_s2_p, 3) if _best_s2_p else None, "best_s3": round(_best_s3_p, 3) if _best_s3_p else None,
                "delta_to_leader": delta, "gap": None, "interval": None,
                "tyre_wear": tw, "tyre_blisters": bl, "tyre_temp_inner": ti, "tyre_temp_surface": ts, "brakes_temp": bt,
                "dano_asa_esquerda": dano_e, "dano_asa_direita": dano_d, "dano_asa_traseira": dano_t, "dano_assoalho": dano_a, "dano_difusor": dano_f, "dano_sidepods": dano_s,
                "fuel": fuel_kg, "fuel_capacity": fuel_cap, "fuel_laps": fuel_laps, "ers_pct": ers_pct,
                "drs_ativo": drs_ativo, "drs_disponivel": drs_disponivel, "drs_distancia": drs_distancia,
                "current_lap": int(getattr(p, 'current_lap_num', 0) or 0),
                "engine_damage": float(getattr(p, 'engineDamage', 0) or 0),
                "engine_ice": float(getattr(p, 'engine_icewear', 0) or 0), "engine_mguk": float(getattr(p, 'engine_mgukwear', 0) or 0),
                "engine_mguh": float(getattr(p, 'engine_mguhwear', 0) or 0), "engine_es": float(getattr(p, 'engine_eswear', 0) or 0),
                "engine_ce": float(getattr(p, 'engine_cewear', 0) or 0), "engine_tc": float(getattr(p, 'engine_tcwear', 0) or 0),
                "gearbox_damage": float(getattr(p, 'gearBoxDamage', 0) or 0), "drs_fault": float(getattr(p, 'drsFault', 0) or 0), "ers_fault": float(getattr(p, 'ersFault', 0) or 0),
                "penalties_time": round(_pen['time'], 1) if _pen['time'] > 0 else 0,
                "total_warnings": int(_pen['warnings']), "unserved_drive_through": int(_pen['drive']), "unserved_stop_go": int(_pen['stopgo']),
            })

        pilotos_raw.sort(key=lambda y: (y['posicao'] is None, y['posicao'] if y['posicao'] else 999))

        _melhores = [y['best_lap'] for y in pilotos_raw if y.get('best_lap')]
        _sb = min(_melhores) if _melhores else None
        for i, y in enumerate(pilotos_raw):
            d = y.get('delta_to_leader')
            if isinstance(d, (int, float)) and 0 <= d <= 3600:
                y['gap'] = round(float(d), 3)
            elif y.get('best_lap') and _sb:
                y['gap'] = round(y['best_lap'] - _sb, 3)
            else:
                y['gap'] = None
            if i == 0: y['interval'] = 0.0 if y.get('gap') == 0 else None
            else:
                prev = pilotos_raw[i-1]
                if y.get('gap') is not None and prev.get('gap') is not None and y['gap'] >= prev['gap']: y['interval'] = round(y['gap'] - prev['gap'], 3)
                else: y['interval'] = None

        _sb_s1  = [y['best_s1']  for y in pilotos_raw if y.get('best_s1')]
        _sb_s2  = [y['best_s2']  for y in pilotos_raw if y.get('best_s2')]
        _sb_s3  = [y['best_s3']  for y in pilotos_raw if y.get('best_s3')]
        _sb_lap = [y['best_lap'] for y in pilotos_raw if y.get('best_lap')]
        _session_bests = {
            "s1": min(_sb_s1) if _sb_s1 else None, "s2": min(_sb_s2) if _sb_s2 else None, "s3": min(_sb_s3) if _sb_s3 else None, "lap": min(_sb_lap) if _sb_lap else None,
        }

        time_of_day = int(getattr(SESSION, 'm_time_of_day', 0) or 0)
        previsao_clima = _previsao_clima(SESSION)
        return jsonify({
            "track": track,
            "sessao": {
                "nome_pista": track, "tipo_sessao": sess_type_name, "volta_atual": max_lap, "total_voltas": total_laps,
                "session_time_left": session_time_left, "bandeira": flag_raw, "sc_status": sc_status, "time_of_day": time_of_day,
                "temp_pista": temp_pista, "temp_ar": temp_ar, "chance_chuva": _get_rain_percent(),
                "previsao_clima": previsao_clima,
                "previsao_5min": _previsao_clima_5min(previsao_clima), "clima": clima,
                "formula": formula_code, "formula_name": formula_name,
                "pit_ideal_lap": int(getattr(SESSION, 'm_pit_stop_window_ideal_lap', 0) or 0),
                "pit_latest_lap": int(getattr(SESSION, 'm_pit_stop_window_latest_lap', 0) or 0),
                "pit_rejoin_pos": int(getattr(SESSION, 'm_pit_stop_rejoin_position', 0) or 0),
            },
            "pilotos": pilotos_raw,
            "session_bests": _session_bests,
        })

    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({
            "track": "—", "sessao": {"nome_pista": "—", "tipo_sessao": "—", "volta_atual": 0, "total_voltas": 0, "session_time_left": 0, "time_of_day": 0, "formula": 0, "formula_name": "F1", "bandeira": "—", "sc_status": "Nenhum", "temp_pista": "—", "temp_ar": "—", "chance_chuva": 0, "clima": "—", "pit_ideal_lap": 0, "pit_latest_lap": 0, "pit_rejoin_pos": 0},
            "pilotos": [], "session_bests": {}, "erro": str(e),
        })

SYSTEM_ENGENHEIRO_F1 = (
    "Você é um engenheiro de corrida de Fórmula 1 falando no rádio com o piloto em tempo real. "
    "Responda em português do Brasil de forma direta, técnica, calma e natural, em 1 a 3 frases curtas "
    "(máximo de 45 palavras), sem markdown, sem listas e sem emojis.\n"
    "Use piloto_foco e analise_foco quando o piloto falar de si. "
    "Gap é a diferença para o líder; intervalo é a diferença para o carro à frente. "
    "Para o carro atrás, use analise_foco.carro_atras. "
    "Compare voltas e setores com session_bests e os rivais. "
    "Use pit_ideal_lap, pit_latest_lap e pit_rejoin_pos para a janela de pit; considere pneus e ritmo ao avaliar undercut/overcut. "
    "Use saldo_combustivel_voltas (positivo = sobra; negativo = déficit) e ers_pct para recomendações de combustível e ERS. "
    "Considere pneus, temperaturas, danos, clima, bandeiras, penalidades e abandonos quando relevantes. "
    "Baseie-se exclusivamente nos dados recebidos e nunca invente valores ausentes."
)

_KEY_FILE = Path(__file__).with_name("gemini_key.txt")
_CLIENTS_CACHE = {}
_MAX_RADIO_AUDIO_BYTES = 20 * 1024 * 1024
_RADIO_HISTORICO = deque(maxlen=6)
_RADIO_HISTORICO_LOCK = threading.Lock()
_ULTIMO_PILOTO_FOCO = ""
_DISCORD_VOICE_SENDER = None
_DISCORD_VOICE_STATUS = None
_DISCORD_VOICE_ALWAYS_ON = True
_DISCORD_VOICE_ALWAYS_ON_CB = None


def _get_gemini_client(request_key: str = ""):
    key = (request_key or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        try:
            if _KEY_FILE.is_file():
                key = _KEY_FILE.read_text(encoding="utf-8").strip()
        except OSError:
            app.logger.exception("Não foi possível ler gemini_key.txt")
            raise
    if not key:
        return None

    from importlib import import_module

    genai = import_module("google.genai")

    if key not in _CLIENTS_CACHE:
        _CLIENTS_CACHE[key] = getattr(genai, "Client")(api_key=key)
    return _CLIENTS_CACHE[key]


def _extrair_json_rota(retorno_rota):
    response = retorno_rota[0] if isinstance(retorno_rota, tuple) else retorno_rota
    payload = response.get_json(silent=True) or {}
    return payload if isinstance(payload, dict) else {}


def _fmt_tempo_radio(valor):
    if valor is None or valor == "":
        return None
    if isinstance(valor, str):
        return valor
    try:
        segundos = float(valor)
        if segundos <= 0:
            return None
        minutos = int(segundos // 60)
        restante = segundos - (minutos * 60)
        return f"{minutos}:{restante:06.3f}" if minutos > 0 else f"{restante:.3f}s"
    except (TypeError, ValueError, OverflowError):
        return str(valor)


def _radio_historico_key(telemetria):
    sessao = telemetria.get("sessao") or {}
    return "|".join(
        str(valor or "").casefold()
        for valor in (
            telemetria.get("piloto_foco"),
            sessao.get("nome_pista"),
            sessao.get("tipo_sessao"),
        )
    )


def _obter_historico_radio(foco):
    with _RADIO_HISTORICO_LOCK:
        return [item for item in _RADIO_HISTORICO if item["foco"] == foco]


def _registrar_historico_radio(foco, pergunta, resposta):
    with _RADIO_HISTORICO_LOCK:
        _RADIO_HISTORICO.append({
            "foco": foco,
            "pergunta": pergunta,
            "resposta": resposta,
        })


def _coletar_telemetria_live(piloto_foco: str = "") -> dict:
    dados = _extrair_json_rota(api_mapa_posicoes())
    fonte = "live"
    penalidades_fallback = {}

    if not dados.get("pilotos"):
        dados = _extrair_json_rota(dados_completos_live())
        fonte = dados.get("fonte", "banco")
        sessao_fallback = dados.get("sessao") or {}
        session_id = sessao_fallback.get("id")
        try:
            penalidades_fallback = _penalidades_cacheadas(DB_PATH, session_id)
        except Exception:
            app.logger.exception("Não foi possível obter penalidades do banco para o rádio")

    sessao_raw = dados.get("sessao") or {}
    try:
        volta_atual = max(0, int(sessao_raw.get("volta_atual") or 0))
    except (TypeError, ValueError, OverflowError):
        volta_atual = 0
    try:
        total_voltas = max(0, int(sessao_raw.get("total_voltas") or 0))
    except (TypeError, ValueError, OverflowError):
        total_voltas = 0
    voltas_restantes = max(0, total_voltas - volta_atual) if total_voltas > 0 else None
    sessao_compacta = {
        "nome_pista": sessao_raw.get("nome_pista"),
        "tipo_sessao": sessao_raw.get("tipo_sessao"),
        "volta_atual": volta_atual,
        "total_voltas": total_voltas,
        "voltas_restantes": voltas_restantes,
        "tempo_restante_s": sessao_raw.get("session_time_left"),
        "bandeira": sessao_raw.get("bandeira"),
        "sc_status": sessao_raw.get("sc_status"),
        "clima": sessao_raw.get("clima"),
        "chance_chuva": sessao_raw.get("chance_chuva"),
        "previsao_5min": sessao_raw.get("previsao_5min"),
        "previsao_clima": sessao_raw.get("previsao_clima"),
        "temp_pista": sessao_raw.get("temp_pista"),
        "temp_ar": sessao_raw.get("temp_ar"),
        "pit_ideal_lap": sessao_raw.get("pit_ideal_lap", 0),
        "pit_latest_lap": sessao_raw.get("pit_latest_lap", 0),
        "pit_rejoin_pos": sessao_raw.get("pit_rejoin_pos", 0),
    }

    pilotos_compactos = []
    abandonos = []
    for piloto in dados.get("pilotos", []):
        nome = (piloto.get("nome") or "").strip()
        penalidade_db = penalidades_fallback.get(nome.lower(), {})
        status_corrida = str(
            piloto.get("result_status") or piloto.get("status") or ""
        ).strip()
        if status_corrida.upper() in {"DNF", "DSQ", "RETIRED", "ABANDONOU"}:
            abandonos.append({
                "nome": nome,
                "equipe": piloto.get("equipe"),
                "status": status_corrida,
            })

        tempo_penalidade = piloto.get("penalties_time")
        if tempo_penalidade is None:
            tempo_penalidade = round(float(penalidade_db.get("time", 0) or 0), 1)

        avisos = piloto.get("total_warnings")
        if avisos is None:
            avisos = int(penalidade_db.get("warnings", 0) or 0)

        drive_through = piloto.get("unserved_drive_through")
        if drive_through is None:
            drive_through = int(penalidade_db.get("drive", 0) or 0)

        stop_go = piloto.get("unserved_stop_go")
        if stop_go is None:
            stop_go = int(penalidade_db.get("stopgo", 0) or 0)

        pilotos_compactos.append({
            "pos": piloto.get("posicao"),
            "nome": nome,
            "numero": piloto.get("numero"),
            "equipe": piloto.get("equipe"),
            "status": status_corrida or "Ativo",
            "paradas_box": (
                piloto.get("pit_stops")
                if piloto.get("pit_stops") is not None
                else piloto.get("total_pits", 0)
            ),
            "pneu": piloto.get("tyre"),
            "idade_pneu": piloto.get("tyre_age"),
            "desgaste_pneu": piloto.get("tyre_wear"),
            "temp_pneu_sup": piloto.get("tyre_temp_surface"),
            "temp_pneu_int": piloto.get("tyre_temp_inner"),
            "temp_freios": piloto.get("brakes_temp", piloto.get("brake_temp")),
            "gap": piloto.get("gap"),
            "intervalo": piloto.get("interval"),
            "melhor_volta": _fmt_tempo_radio(piloto.get("best_lap")),
            "ultima_volta": _fmt_tempo_radio(piloto.get("last_lap")),
            "s1": _fmt_tempo_radio(piloto.get("s1")),
            "s2": _fmt_tempo_radio(piloto.get("s2")),
            "s3": _fmt_tempo_radio(piloto.get("s3")),
            "velocidade_kmh": piloto.get("speed"),
            "ers_pct": piloto.get("ers_pct"),
            "combustivel_kg": piloto.get("fuel"),
            "combustivel_voltas": piloto.get("fuel_laps"),
            "drs": bool(piloto.get("drs_ativo") if "drs_ativo" in piloto else piloto.get("drs")),
            "no_pit": bool(piloto.get("is_pit")),
            "penalidades": {
                "tempo_s": tempo_penalidade,
                "avisos": avisos,
                "drive_through": drive_through,
                "stop_go": stop_go,
            },
            "danos": {
                "asa_e": piloto.get("dano_asa_esquerda", 0),
                "asa_d": piloto.get("dano_asa_direita", 0),
                "asa_t": piloto.get("dano_asa_traseira", 0),
                "assoalho": piloto.get("dano_assoalho", 0),
                "difusor": piloto.get("dano_difusor", 0),
                "sidepods": piloto.get("dano_sidepods", 0),
                "motor": piloto.get("engine_damage", 0),
                "cambio": piloto.get("gearbox_damage", 0),
            },
        })

    pilotos_compactos.sort(
        key=lambda piloto: (
            piloto["pos"] is None,
            piloto["pos"] if isinstance(piloto["pos"], (int, float)) else 999,
        )
    )

    analise_foco = None
    foco_idx = next(
        (
            index
            for index, piloto in enumerate(pilotos_compactos)
            if piloto["nome"].casefold() == piloto_foco.casefold()
        ),
        0 if pilotos_compactos else None,
    )
    if foco_idx is not None:
        foco = pilotos_compactos[foco_idx]
        frente = pilotos_compactos[foco_idx - 1] if foco_idx > 0 else None
        atras = (
            pilotos_compactos[foco_idx + 1]
            if foco_idx + 1 < len(pilotos_compactos)
            else None
        )
        lider = pilotos_compactos[0]
        saldo_combustivel = None
        if foco.get("combustivel_voltas") is not None and voltas_restantes is not None:
            try:
                saldo_combustivel = round(
                    float(foco["combustivel_voltas"]) - float(voltas_restantes), 2
                )
            except (TypeError, ValueError):
                pass

        def resumo_rival(rival, intervalo):
            if rival is None:
                return None
            return {
                "pos": rival["pos"],
                "nome": rival["nome"],
                "intervalo_s": intervalo,
                "pneu": rival["pneu"],
                "idade_pneu": rival["idade_pneu"],
                "ultima_volta": rival["ultima_volta"],
                "melhor_volta": rival["melhor_volta"],
                "penalidades_s": rival["penalidades"]["tempo_s"],
                "no_pit": rival["no_pit"],
            }

        analise_foco = {
            "piloto": foco["nome"],
            "pos": foco["pos"],
            "saldo_combustivel_voltas": saldo_combustivel,
            "carro_frente": resumo_rival(frente, foco["intervalo"]),
            "carro_atras": resumo_rival(
                atras, atras["intervalo"] if atras else None
            ),
            "lider_p1": {
                "nome": lider["nome"],
                "gap_s": foco["gap"],
                "pneu": lider["pneu"],
                "idade_pneu": lider["idade_pneu"],
                "ultima_volta": lider["ultima_volta"],
                "melhor_volta": lider["melhor_volta"],
                "penalidades_s": lider["penalidades"]["tempo_s"],
            },
        }

    return {
        "fonte": fonte,
        "piloto_foco": (
            pilotos_compactos[foco_idx]["nome"] if foco_idx is not None else None
        ),
        "analise_foco": analise_foco,
        "sessao": sessao_compacta,
        "session_bests": dados.get("session_bests", {}),
        "abandonos": abandonos,
        "pilotos": pilotos_compactos,
    }


def registrar_voz_discord(enviar_fala, status_voz=None, always_on_cb=None):
    if not callable(enviar_fala):
        raise TypeError("enviar_fala deve ser chamável")
    if status_voz is not None and not callable(status_voz):
        raise TypeError("status_voz deve ser chamável")
    if always_on_cb is not None and not callable(always_on_cb):
        raise TypeError("always_on_cb deve ser chamável")
    global _DISCORD_VOICE_SENDER, _DISCORD_VOICE_STATUS, _DISCORD_VOICE_ALWAYS_ON_CB
    _DISCORD_VOICE_SENDER = enviar_fala
    _DISCORD_VOICE_STATUS = status_voz
    _DISCORD_VOICE_ALWAYS_ON_CB = always_on_cb


def _enviar_fala_discord(texto):
    if _DISCORD_VOICE_SENDER is None:
        return False
    try:
        if _DISCORD_VOICE_STATUS is not None:
            status = _DISCORD_VOICE_STATUS()
            if not isinstance(status, dict) or not status.get("conectado"):
                return False
        return bool(_DISCORD_VOICE_SENDER(texto))
    except Exception:
        app.logger.exception("Falha ao encaminhar fala para o Discord")
        return False


def processar_radio_gemini_interno(
    audio_bytes: bytes | None = None,
    mime_type: str = "audio/wav",
    texto_pergunta: str = "",
    piloto_foco: str = "",
    api_key: str = "",
    exigir_chamada: bool = False,
) -> str:
    global _ULTIMO_PILOTO_FOCO
    client = _get_gemini_client(api_key)
    if not client:
        return ""

    piloto_foco = (piloto_foco or "").strip()
    if piloto_foco:
        _ULTIMO_PILOTO_FOCO = piloto_foco
    alvo_nome = piloto_foco or _ULTIMO_PILOTO_FOCO
    telemetria = _coletar_telemetria_live(alvo_nome)
    foco_historico = _radio_historico_key(telemetria)
    contents = [
        "Telemetria ao vivo:\n"
        + json.dumps(telemetria, ensure_ascii=False, separators=(",", ":"))
    ]

    historico = _obter_historico_radio(foco_historico)
    if historico:
        historico_texto = "\n".join(
            f"- Piloto: {item['pergunta']} | Engenheiro: {item['resposta']}"
            for item in historico
        )
        contents.append(f"Histórico recente deste piloto e sessão:\n{historico_texto}")

    if exigir_chamada:
        contents.append(
            "REGRA DE MICROFONE ABERTO: O piloto está em uma call compartilhada. "
            "Só responda se ele chamar claramente por 'Rádio', 'Engenheiro' ou 'Box' no áudio. "
            "Se for conversa paralela sem chamar o rádio, responda exatamente a palavra IGNORAR."
        )

    from importlib import import_module

    types = import_module("google.genai.types")
    rotulo = texto_pergunta or "[Áudio da call Discord]"
    if audio_bytes:
        if len(audio_bytes) > _MAX_RADIO_AUDIO_BYTES:
            raise ValueError("Áudio excede o limite de 20 MB")
        contents.append(getattr(types, "Part").from_bytes(
            data=audio_bytes,
            mime_type=mime_type or "audio/wav",
        ))
        contents.append("Ouça o áudio do piloto acima e responda como engenheiro de pista.")
    elif texto_pergunta:
        contents.append(f"Pergunta do piloto: {texto_pergunta}")
    else:
        return ""

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=contents,
        config=getattr(types, "GenerateContentConfig")(
            system_instruction=SYSTEM_ENGENHEIRO_F1,
            temperature=0.35,
            max_output_tokens=280,
        ),
    )
    resposta = (response.text or "").strip()
    if not resposta or resposta.upper().startswith("IGNORAR"):
        return ""

    _registrar_historico_radio(foco_historico, rotulo, resposta)
    return resposta


@app.route("/api/discord_speak", methods=["POST"])
def api_discord_speak():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = request.form
    texto = str(payload.get("text") or "").strip()
    if not texto:
        return jsonify({"ok": False, "spoken": False, "erro": "Texto vazio"}), 400
    if len(texto) > 500:
        return jsonify({"ok": False, "spoken": False, "erro": "Texto excede 500 caracteres"}), 413
    return jsonify({"ok": True, "spoken": _enviar_fala_discord(texto)})


@app.route("/api/discord_sync", methods=["POST"])
def api_discord_sync():
    global _ULTIMO_PILOTO_FOCO
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = request.form
    piloto = str(payload.get("piloto_foco") or "").strip()
    if len(piloto) > 100:
        return jsonify({"ok": False, "erro": "Nome do piloto excede 100 caracteres"}), 413
    if piloto:
        _ULTIMO_PILOTO_FOCO = piloto
    return jsonify({"ok": True, "piloto_foco": _ULTIMO_PILOTO_FOCO})


@app.route("/api/discord_voice_config", methods=["GET", "POST"])
def api_discord_voice_config():
    global _DISCORD_VOICE_ALWAYS_ON
    if request.method == "POST":
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            payload = request.form
        value = payload.get("always_on")
        if isinstance(value, bool):
            _DISCORD_VOICE_ALWAYS_ON = value
        elif isinstance(value, str):
            _DISCORD_VOICE_ALWAYS_ON = value.strip().lower() in ("1", "true", "sim", "on")
        else:
            return jsonify({"ok": False, "erro": "Informe always_on como booleano"}), 400

        if _DISCORD_VOICE_ALWAYS_ON_CB is not None:
            _DISCORD_VOICE_ALWAYS_ON_CB(_DISCORD_VOICE_ALWAYS_ON)

    return jsonify({
        "ok": True,
        "always_on": _DISCORD_VOICE_ALWAYS_ON,
        "auto_join_configured": bool(os.environ.get("DISCORD_AUTO_JOIN_USER_ID", "").strip()),
    })


@app.route("/api/radio_gemini", methods=["POST"])
def api_radio_gemini():
    global _ULTIMO_PILOTO_FOCO
    audio_file = request.files.get("audio")
    texto_pergunta = (request.form.get("text") or "").strip()
    piloto_foco = (request.form.get("piloto_foco") or "").strip()

    audio_bytes = b""
    if audio_file:
        audio_bytes = audio_file.read(_MAX_RADIO_AUDIO_BYTES + 1)
        if len(audio_bytes) > _MAX_RADIO_AUDIO_BYTES:
            return jsonify({"ok": False, "erro": "Áudio excede o limite de 20 MB"}), 413
    if not audio_bytes and not texto_pergunta:
        return jsonify({"ok": False, "erro": "Envie áudio ou texto"}), 400

    try:
        client = _get_gemini_client(request.form.get("api_key") or "")
    except ImportError:
        app.logger.exception("SDK google-genai não está instalado")
        return jsonify({"ok": False, "erro": "Dependência google-genai não instalada"}), 503
    except OSError:
        return jsonify({"ok": False, "erro": "Não foi possível ler a configuração da chave Gemini"}), 500
    except Exception:
        app.logger.exception("Falha ao inicializar o cliente Gemini")
        return jsonify({"ok": False, "erro": "Não foi possível inicializar o cliente Gemini"}), 502

    if not client:
        return jsonify({
            "ok": False,
            "erro": "Chave Gemini não configurada (gemini_key.txt ou Configurações)",
        }), 503

    try:
        from importlib import import_module

        types = import_module("google.genai.types")
    except ImportError:
        app.logger.exception("Módulo google.genai.types não está disponível")
        return jsonify({"ok": False, "erro": "Dependência google-genai não instalada"}), 503

    telemetria = _coletar_telemetria_live(piloto_foco)
    if piloto_foco:
        _ULTIMO_PILOTO_FOCO = piloto_foco
    historico_foco = _radio_historico_key(telemetria)
    historico = _obter_historico_radio(historico_foco)

    contents = [
        "Telemetria ao vivo:\n"
        + json.dumps(telemetria, ensure_ascii=False, separators=(",", ":"))
    ]
    if historico:
        historico_texto = "\n".join(
            f"- Piloto: {item['pergunta']} | Engenheiro: {item['resposta']}"
            for item in historico
        )
        contents.append(
            f"Histórico recente deste piloto e sessão:\n{historico_texto}"
        )
    rotulo_pergunta = texto_pergunta or "[Pergunta por áudio]"

    if audio_bytes and audio_file is not None:
        mime_type = audio_file.mimetype or "audio/webm"
        part_type = getattr(types, "Part")
        contents.append(getattr(part_type, "from_bytes")(data=audio_bytes, mime_type=mime_type))
        contents.append("Ouça o áudio do piloto acima e responda como engenheiro de pista.")
    else:
        contents.append(f"Pergunta do piloto: {texto_pergunta}")

    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=contents,
            config=getattr(types, "GenerateContentConfig")(
                system_instruction=SYSTEM_ENGENHEIRO_F1,
                temperature=0.35,
                max_output_tokens=280,
            ),
        )
        resposta = (response.text or "").strip()
        if not resposta:
            app.logger.warning("Gemini retornou uma resposta vazia para o rádio")
            return jsonify({"ok": False, "erro": "Gemini não retornou uma resposta"}), 502
        _registrar_historico_radio(historico_foco, rotulo_pergunta, resposta)
        return jsonify({"ok": True, "reply": resposta})
    except Exception:
        app.logger.exception("Falha na geração da resposta do rádio Gemini")
        return jsonify({"ok": False, "erro": "Não foi possível gerar a resposta do rádio"}), 502

@app.route("/debug_map")
def debug_map():
    import dados.map_performance as m
    info = {
        "atributos": [x for x in dir(m) if not x.startswith('__')],
        "tipos":     {x: type(getattr(m, x)).__name__ for x in dir(m) if not x.startswith('__')},
    }
    for nome in ("MAP_POSITIONS", "POSICOES", "POSITIONS", "MAPA", "coordenadas", "dados"):
        if hasattr(m, nome):
            v = getattr(m, nome)
            try: info[f"preview_{nome}"] = str(v)[:500]
            except Exception: pass
    return jsonify(info)

@app.route("/dados_stints_ultimo")
def dados_stints_ultimo():
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT id, nome_pista, tipo_sessao, total_voltas FROM sessoes ORDER BY id DESC LIMIT 1")
        sessao = cur.fetchone()
        if not sessao:
            conn.close()
            return jsonify({"sessao": {}, "pilotos": []})
        sessao_id = sessao["id"]
        return _dados_stints_por_sessao(cur, sessao_id, dict(sessao))
    except Exception as e:
        print(f"Erro dados_stints_ultimo: {e}")
        return jsonify({"sessao": {}, "pilotos": []})

@app.route("/dados_stints/<int:sessao_id>")
def dados_stints(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT id, nome_pista, tipo_sessao, total_voltas FROM sessoes WHERE id = ?", (sessao_id,))
        sessao = cur.fetchone()
        if not sessao:
            conn.close()
            return jsonify({"sessao": {}, "pilotos": []})
        return _dados_stints_por_sessao(cur, sessao_id, dict(sessao))
    except Exception as e:
        print(f"Erro dados_stints/{sessao_id}: {e}")
        return jsonify({"sessao": {}, "pilotos": []})

def _dados_stints_por_sessao(cur, sessao_id, sessao_info):
    try:
        cur.execute("SELECT MIN(id) as id, nome, numero, MAX(posicao) as posicao FROM pilotos WHERE sessao_id = ? GROUP BY nome ORDER BY posicao", (sessao_id,))
        pilotos = [dict(r) for r in cur.fetchall()]

        cur.execute("PRAGMA table_info(pneu_stints)")
        _cols = [c[1] for c in cur.fetchall()]
        tem_desgaste = all(k in _cols for k in ("desgaste_inicio_rl", "desgaste_inicio_rr", "desgaste_inicio_fl", "desgaste_inicio_fr", "desgaste_fim_rl", "desgaste_fim_rr", "desgaste_fim_fl", "desgaste_fim_fr"))

        dados = []
        for p in pilotos:
            piloto_id = p.get("id")
            nome = p.get("nome", "Desconhecido")

            cur.execute("SELECT desgaste_RL, desgaste_RR, desgaste_FL, desgaste_FR FROM pneus WHERE sessao_id = ? AND piloto_id = ? ORDER BY id DESC LIMIT 1", (sessao_id, piloto_id))
            pneu_row = cur.fetchone()
            desgaste_atual = [0.0, 0.0, 0.0, 0.0]
            if pneu_row:
                desgaste_atual = [float(pneu_row[0] or 0), float(pneu_row[1] or 0), float(pneu_row[2] or 0), float(pneu_row[3] or 0)]
            desgaste_atual_med = sum(desgaste_atual) / 4.0

            if tem_desgaste:
                cur.execute("SELECT stint_numero, tipo_pneu, volta_inicio, volta_fim, total_voltas, desgaste_inicio_rl, desgaste_inicio_rr, desgaste_inicio_fl, desgaste_inicio_fr, desgaste_fim_rl, desgaste_fim_rr, desgaste_fim_fl, desgaste_fim_fr FROM pneu_stints WHERE sessao_id = ? AND piloto_id = ? ORDER BY stint_numero", (sessao_id, piloto_id))
            else:
                cur.execute("SELECT stint_numero, tipo_pneu, volta_inicio, volta_fim, total_voltas FROM pneu_stints WHERE sessao_id = ? AND piloto_id = ? ORDER BY stint_numero", (sessao_id, piloto_id))

            stints_list = [dict(s) for s in cur.fetchall()]
            stints_list.sort(key=lambda x: x.get("stint_numero", 0))
            stints = []
            total_stints = len(stints_list)

            for idx, row in enumerate(stints_list):
                if not tem_desgaste:
                    stints.append(row)
                    continue

                ini = [float(row.get("desgaste_inicio_rl") or 0), float(row.get("desgaste_inicio_rr") or 0), float(row.get("desgaste_inicio_fl") or 0), float(row.get("desgaste_inicio_fr") or 0)]
                ini_med = sum(ini) / 4.0

                fim = [float(row.get("desgaste_fim_rl") or 0), float(row.get("desgaste_fim_rr") or 0), float(row.get("desgaste_fim_fl") or 0), float(row.get("desgaste_fim_fr") or 0)]
                fim_med = sum(fim) / 4.0

                if fim_med == 0 and idx == total_stints - 1 and desgaste_atual_med > 0:
                    fim = desgaste_atual
                    fim_med = desgaste_atual_med

                total = row.get("total_voltas") or 0
                if total > 0 and fim_med > 0: por_volta = round((fim_med - ini_med) / total, 3)
                else: por_volta = 0

                row["desgaste_inicio"]        = ini
                row["desgaste_fim"]           = fim
                row["desgaste_medio_inicio"]  = round(ini_med, 2)
                row["desgaste_medio_fim"]     = round(fim_med, 2)
                row["desgaste_por_volta"]     = por_volta
                stints.append(row)

            dados.append({"nome": nome, "numero": p.get("numero"), "posicao": p.get("posicao"), "stints": stints})

        cur.connection.close()
        return jsonify({"sessao": sessao_info, "pilotos": dados})
    except Exception as e:
        import traceback; traceback.print_exc()
        print(f"Erro _dados_stints_por_sessao: {e}")
        return jsonify({"sessao": {}, "pilotos": []})

@app.route("/dados_setups/<int:sessao_id>")
def dados_setups(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        cursor.execute("SELECT * FROM sessoes WHERE id = ?", (sessao_id,))
        sessao_row = cursor.fetchone()
        sessao_info = dict(sessao_row) if sessao_row else {"id": sessao_id, "nome_pista": "Desconhecida", "tipo_sessao": "Manual"}

        cursor.execute("SELECT * FROM setups WHERE sessao_id = ? ORDER BY id", (sessao_id,))
        setups_rows = [dict(row) for row in cursor.fetchall()]

        pilotos = []
        for i, s in enumerate(setups_rows):
            piloto = {
                "nome": s.get("piloto_nome") or f"Piloto {i+1}",
                "posicao": i + 1,
                "setup": {
                    "asa_dianteira": s.get("asa_dianteira") or 0, "asa_traseira": s.get("asa_traseira") or 0,
                    "diff_on": s.get("diff_on_throttle") or 50, "diff_off": s.get("diff_off_throttle") or 50,
                    "freio_pressao": s.get("freio_pressao") or 100, "freio_balanco": s.get("freio_balanco") or 56, "freio_motor": s.get("freio_motor") or 100,
                    "suspensao_d": s.get("suspensao_diant") or 15, "suspensao_t": s.get("suspensao_tras") or 10,
                    "barra_anti_d": s.get("barra_antirrolagem_diant") or 8, "barra_anti_t": s.get("barra_antirrolagem_tras") or 7,
                    "altura_d": s.get("altura_diant") or 20, "altura_t": s.get("altura_tras") or 50,
                    "front_camber": s.get("front_camber") or -3.0, "rear_camber": s.get("rear_camber") or -1.5,
                    "front_toe": s.get("front_toe") or 0.05, "rear_toe": s.get("rear_toe") or 0.20,
                    "pressao_fl": s.get("pressao_pneu_fl") or 23.5, "pressao_fr": s.get("pressao_pneu_fr") or 23.5,
                    "pressao_rl": s.get("pressao_pneu_rl") or 22.0, "pressao_rr": s.get("pressao_pneu_rr") or 22.0,
                    "combustivel": s.get("combustivel_inicial") or 50,
                },
                "performance": {
                    "melhor_volta": s.get("melhor_volta") or 0, "media_volta": s.get("media_volta") or 0,
                    "avg_s1": s.get("avg_setor1") or 0, "avg_s2": s.get("avg_setor2") or 0, "avg_s3": s.get("avg_setor3") or 0,
                    "top_speed": s.get("top_speed") or 0, "degradacao": s.get("degradacao_media") or 0, "consistencia": s.get("consistencia") or 0,
                    "total_voltas": s.get("total_voltas") or 0, "tipo_setup": s.get("tipo_setup") or "RACE", "estilo": s.get("estilo_pilotagem") or "MANUAL",
                }
            }
            pilotos.append(piloto)
        conn.close()
        return jsonify({"sessao": sessao_info, "pilotos": pilotos})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"sessao": {}, "pilotos": [], "erro": str(e)}), 500

@app.route("/salvar_setup_manual", methods=["POST"])
def salvar_setup_manual():
    try:
        data = request.json
        if not data: return jsonify({"ok": False, "erro": "Dados inválidos"}), 400
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        cur = conn.cursor()
        
        cur.execute("PRAGMA table_info(setups)")
        colunas_existentes = [col[1] for col in cur.fetchall()]
        
        sessao_id = data.get('sessao_id')
        attach_to_session = bool(data.get('attach_to_session', False))
        if sessao_id and not attach_to_session: sessao_id = None
        pista = data.get('pista', 'Custom')
        categoria = data.get('categoria', 'F1')
        
        if sessao_id:
            cur.execute("SELECT id FROM sessoes WHERE id = ?", (sessao_id,))
            if not cur.fetchone(): sessao_id = None
        
        if not sessao_id:
            cur.execute("SELECT id FROM sessoes WHERE nome_pista = ? AND tipo_sessao = ? AND clima = 'Manual' ORDER BY id DESC LIMIT 1", (pista, categoria + ' - Setup Manual'))
            row = cur.fetchone()
            if row: sessao_id = row[0]
            else:
                cur.execute("INSERT INTO sessoes (nome_pista, tipo_sessao, total_voltas, clima) VALUES (?, ?, 0, 'Manual')", (pista, categoria + ' - Setup Manual'))
                sessao_id = cur.lastrowid
        
        cur.execute("INSERT INTO pilotos (sessao_id, nome, numero, posicao) VALUES (?, ?, ?, 1)", (sessao_id, data.get('piloto_nome', 'Piloto'), data.get('numero', 0)))
        piloto_id = cur.lastrowid
        
        todos_campos = {
            'sessao_id': sessao_id, 'piloto_id': piloto_id, 'piloto_nome': data.get('piloto_nome', 'Piloto'), 'pista': pista, 'tipo_sessao': categoria + ' - Setup Manual',
            'asa_dianteira': int(data.get('asa_dianteira', 0)), 'asa_traseira': int(data.get('asa_traseira', 0)),
            'diff_on_throttle': int(data.get('diff_on', 50)), 'diff_off_throttle': int(data.get('diff_off', 50)),
            'freio_pressao': int(data.get('freio_pressao', 100)), 'freio_balanco': int(data.get('freio_balanco', 56)), 'freio_motor': int(data.get('freio_motor', 100)),
            'suspensao_diant': int(data.get('suspensao_diant', 15)), 'suspensao_tras': int(data.get('suspensao_tras', 10)),
            'barra_antirrolagem_diant': int(data.get('barra_anti_diant', 8)), 'barra_antirrolagem_tras': int(data.get('barra_anti_tras', 7)),
            'altura_diant': int(data.get('altura_diant', 20)), 'altura_tras': int(data.get('altura_tras', 50)),
            'front_camber': float(data.get('front_camber', -3.00)), 'rear_camber': float(data.get('rear_camber', -1.50)),
            'front_toe': float(data.get('front_toe', 0.05)), 'rear_toe': float(data.get('rear_toe', 0.20)),
            'pressao_pneu_fl': float(data.get('pressao_fl', 23.5)), 'pressao_pneu_fr': float(data.get('pressao_fr', 23.5)),
            'pressao_pneu_rl': float(data.get('pressao_rl', 22.0)), 'pressao_pneu_rr': float(data.get('pressao_rr', 22.0)),
            'combustivel_inicial': float(data.get('combustivel', 50)), 'tipo_setup': data.get('tipo_setup', 'RACE'), 'estilo_pilotagem': data.get('estilo', 'MANUAL'),
        }
        
        campos_ok = {k: v for k, v in todos_campos.items() if k in colunas_existentes}
        colunas_sql = ', '.join(campos_ok.keys())
        placeholders = ', '.join(['?'] * len(campos_ok))
        valores = tuple(campos_ok.values())
        
        cur.execute(f"INSERT INTO setups ({colunas_sql}) VALUES ({placeholders})", valores)
        cur.execute("SELECT COUNT(*) FROM setups WHERE sessao_id = ?", (sessao_id,))
        total = cur.fetchone()[0]
        
        conn.commit()
        conn.close()
        return jsonify({"ok": True, "sessao_id": sessao_id, "piloto_id": piloto_id, "msg": f"Setup salvo! ({total} setups na sessão #{sessao_id})"})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"ok": False, "erro": str(e)}), 500

@app.route("/listar_setups_manuais")
def listar_setups_manuais():
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(setups)")
        colunas = [col[1] for col in cur.fetchall()]
        campos_desejados = ['id', 'sessao_id', 'piloto_nome', 'pista', 'tipo_sessao', 'asa_dianteira', 'asa_traseira', 'tipo_setup', 'suspensao_diant', 'suspensao_tras', 'combustivel_inicial', 'freio_motor', 'data_registro']
        campos_ok = [c for c in campos_desejados if c in colunas]
        campos_sql = ', '.join(campos_ok)
        cur.execute(f"SELECT {campos_sql} FROM setups WHERE tipo_sessao LIKE '%Setup Manual%' OR estilo_pilotagem = 'MANUAL' OR tipo_sessao LIKE '%F1 -%' OR tipo_sessao LIKE '%F2 -%' ORDER BY id DESC LIMIT 50")
        setups = [dict(row) for row in cur.fetchall()]
        conn.close()
        return jsonify(setups)
    except Exception as e:
        print(f"Erro listar_setups_manuais: {e}")
        return jsonify([])

@app.route("/deletar_setup/<int:setup_id>", methods=["POST"])
def deletar_setup(setup_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        cur = conn.cursor()
        cur.execute("SELECT sessao_id FROM setups WHERE id = ?", (setup_id,))
        row = cur.fetchone()
        cur.execute("DELETE FROM setups WHERE id = ?", (setup_id,))
        if row:
            sessao_id = row[0]
            cur.execute("SELECT COUNT(*) FROM setups WHERE sessao_id = ?", (sessao_id,))
            count = cur.fetchone()[0]
            if count == 0:
                cur.execute("DELETE FROM sessoes WHERE id = ? AND clima = 'Manual'", (sessao_id,))
                cur.execute("DELETE FROM pilotos WHERE sessao_id = ?", (sessao_id,))
        conn.commit()
        conn.close()
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "erro": str(e)}), 500

@app.route("/api/telemetry_insights/<int:sessao_id>")
def telemetry_insights(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        cur.execute("SELECT * FROM sessoes WHERE id = ?", (sessao_id,))
        sessao_row = cur.fetchone()
        sessao = dict(sessao_row) if sessao_row else {}

        if not sessao:
            conn.close()
            return jsonify({"erro": "Sessão não encontrada", "sessao": {}, "pilotos": []})

        cur.execute("""
            SELECT p.id, p.nome, p.numero, p.posicao FROM pilotos p
            INNER JOIN (SELECT nome, MAX(id) as max_id FROM pilotos WHERE sessao_id = ? GROUP BY nome) latest ON p.id = latest.max_id
            ORDER BY p.posicao
        """, (sessao_id,))
        pilotos_raw = [dict(r) for r in cur.fetchall()]

        if not pilotos_raw:
            conn.close()
            return jsonify({"sessao": sessao, "pilotos": []})

        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='telemetria'")
        tem_telemetria = cur.fetchone() is not None
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='danos'")
        tem_danos = cur.fetchone() is not None

        import math
        resultado = []
        for p in pilotos_raw:
            pid = p["id"]
            nome = p["nome"]

            cur.execute("SELECT numero_volta, tempo_volta, setor1, setor2, setor3 FROM voltas WHERE sessao_id = ? AND piloto_id = ? ORDER BY numero_volta", (sessao_id, pid))
            voltas_raw = [dict(r) for r in cur.fetchall()]

            if not voltas_raw:
                cur.execute("SELECT id FROM pilotos WHERE sessao_id = ? AND nome = ?", (sessao_id, nome))
                all_pids = [r[0] for r in cur.fetchall()]
                if all_pids:
                    placeholders = ",".join("?" * len(all_pids))
                    cur.execute(f"SELECT numero_volta, tempo_volta, setor1, setor2, setor3 FROM voltas WHERE sessao_id = ? AND piloto_id IN ({placeholders}) ORDER BY numero_volta", [sessao_id] + all_pids)
                    voltas_raw = [dict(r) for r in cur.fetchall()]

            voltas = [v for v in voltas_raw if v.get("tempo_volta") and v["tempo_volta"] > 10]
            tempos = [v["tempo_volta"] for v in voltas]
            s1_list = [v["setor1"] for v in voltas if v["setor1"] and v["setor1"] > 0]
            s2_list = [v["setor2"] for v in voltas if v["setor2"] and v["setor2"] > 0]
            s3_list = [v["setor3"] for v in voltas if v["setor3"] and v["setor3"] > 0]

            melhor = min(tempos) if tempos else 0
            media = sum(tempos) / len(tempos) if tempos else 0
            limpo = [t for t in tempos if t < media * 1.08] if media else tempos
            media_limpa = sum(limpo) / len(limpo) if limpo else media

            if len(limpo) > 1:
                dp = math.sqrt(sum((t - media_limpa) ** 2 for t in limpo) / len(limpo))
                consistencia = max(0, round(100 - (dp / media_limpa * 100), 1))
            else:
                consistencia = 0.0

            degradacao = 0.0
            if len(limpo) >= 3:
                n = len(limpo)
                x_mean = (n - 1) / 2
                y_mean = sum(limpo) / n
                num = sum((i - x_mean) * (limpo[i] - y_mean) for i in range(n))
                den = sum((i - x_mean) ** 2 for i in range(n))
                degradacao = round(num / den, 4) if den else 0.0

            top_speed = 0
            if tem_telemetria:
                try:
                    cur.execute("PRAGMA table_info(telemetria)")
                    tel_cols = [c[1] for c in cur.fetchall()]
                    speed_col = next((c for c in ['velocidade', 'speed', 'top_speed', 'velocidade_maxima'] if c in tel_cols), None)
                    if speed_col:
                        cur.execute(f"SELECT MAX({speed_col}) as max_speed FROM telemetria WHERE sessao_id = ? AND piloto_id = ?", (sessao_id, pid))
                        row = cur.fetchone()
                        if row and row["max_speed"]: top_speed = float(row["max_speed"])
                except Exception: pass

            if top_speed == 0 and tem_danos:
                try:
                    cur.execute("PRAGMA table_info(danos)")
                    danos_cols = [c[1] for c in cur.fetchall()]
                    for candidate in ['velocidade', 'speed', 'top_speed']:
                        if candidate in danos_cols:
                            cur.execute(f"SELECT MAX({candidate}) as max_speed FROM danos WHERE sessao_id = ? AND piloto_id = ?", (sessao_id, pid))
                            row = cur.fetchone()
                            if row and row["max_speed"]:
                                top_speed = float(row["max_speed"])
                                break
                except Exception: pass

            if top_speed == 0: top_speed = float(sessao.get("velocidade_maxima_geral") or 0)

            avg_s1 = round(sum(s1_list) / len(s1_list), 3) if s1_list else 0
            avg_s2 = round(sum(s2_list) / len(s2_list), 3) if s2_list else 0
            avg_s3 = round(sum(s3_list) / len(s3_list), 3) if s3_list else 0
            best_s1 = round(min(s1_list), 3) if s1_list else 0
            best_s2 = round(min(s2_list), 3) if s2_list else 0
            best_s3 = round(min(s3_list), 3) if s3_list else 0

            pneu = {}
            try:
                cur.execute("SELECT * FROM pneus WHERE sessao_id = ? AND piloto_id = ? ORDER BY id DESC LIMIT 1", (sessao_id, pid))
                pneu_row = cur.fetchone()
                if pneu_row: pneu = dict(pneu_row)
            except Exception: pass

            voltas_frontend = [{
                "n": v["numero_volta"], "t": v["tempo_volta"],
                "s1": v["setor1"] if v["setor1"] and v["setor1"] > 0 else None,
                "s2": v["setor2"] if v["setor2"] and v["setor2"] > 0 else None,
                "s3": v["setor3"] if v["setor3"] and v["setor3"] > 0 else None,
            } for v in voltas]

            resultado.append({
                "id": pid, "nome": nome, "numero": p["numero"], "posicao": p["posicao"],
                "melhor_volta": round(melhor, 3), "media_volta": round(media_limpa, 3),
                "consistencia": consistencia, "degradacao": degradacao, "top_speed": round(top_speed, 1),
                "avg_s1": avg_s1, "avg_s2": avg_s2, "avg_s3": avg_s3,
                "best_s1": best_s1, "best_s2": best_s2, "best_s3": best_s3,
                "total_voltas": len(tempos), "voltas": voltas_frontend, "pneu": pneu,
            })

        conn.close()
        return jsonify({"sessao": sessao, "pilotos": resultado})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"erro": str(e), "sessao": {}, "pilotos": []}), 500

@app.route("/renomear_sessao/<int:sessao_id>", methods=["POST"])
def renomear_sessao(sessao_id):
    try:
        data = request.get_json()
        novo_nome = data.get("nome", "").strip()
        if not novo_nome: return jsonify({"ok": False, "erro": "Nome vazio"}), 400
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(sessoes)")
        colunas = [col[1] for col in cur.fetchall()]
        if "nome_customizado" not in colunas:
            cur.execute("ALTER TABLE sessoes ADD COLUMN nome_customizado TEXT DEFAULT NULL")
        cur.execute("UPDATE sessoes SET nome_customizado = ? WHERE id = ?", (novo_nome, sessao_id))
        conn.commit()
        conn.close()
        return jsonify({"ok": True, "mensagem": f"Sessão #{sessao_id} renomeada para: {novo_nome}"})
    except Exception as e:
        return jsonify({"ok": False, "erro": str(e)}), 500

@app.route("/api/race_positions/<int:sessao_id>")
def race_positions(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT nome_pista, tipo_sessao, total_voltas FROM sessoes WHERE id = ?", (sessao_id,))
        row = cur.fetchone()
        sessao = dict(row) if row else {}

        cur.execute("""
            SELECT MIN(p.id) AS pid, p.nome, p.numero, p.nome_equipe, p.team_id, MAX(p.grid_position) AS grid_position, COALESCE(MAX(p.posicao_final), MIN(p.posicao)) AS pos_final
            FROM pilotos p WHERE p.sessao_id = ? GROUP BY p.nome ORDER BY COALESCE(MAX(p.posicao_final), MIN(p.posicao))
        """, (sessao_id,))
        pilotos = [dict(r) for r in cur.fetchall()]

        resultado = []
        max_volta = 0
        for p in pilotos:
            cur.execute("SELECT id FROM pilotos WHERE sessao_id = ? AND nome = ?", (sessao_id, p["nome"]))
            ids = [r[0] for r in cur.fetchall()]
            ph  = ",".join("?" * len(ids))
            cur.execute(f"SELECT numero_volta, posicao FROM voltas WHERE sessao_id = ? AND piloto_id IN ({ph}) AND numero_volta IS NOT NULL AND numero_volta > 0 ORDER BY numero_volta", (sessao_id, *ids))
            voltas = [dict(r) for r in cur.fetchall()]
            grid = p.get("grid_position")
            pos_final = p.get("pos_final")
            if not voltas and not ((grid and grid > 0) or (pos_final and pos_final > 0)):
                continue

            pos_por_volta = {}
            for v in voltas:
                pos = v["posicao"]
                nv  = int(v["numero_volta"])
                if pos and pos > 0: pos_por_volta[nv] = int(pos)
                if nv > max_volta: max_volta = nv

            if grid and grid > 0: pos_por_volta[0] = int(grid)

            equipe, team_color = _team_info(p.get("nome_equipe"), p.get("team_id"))
            resultado.append({
                "nome": p["nome"], "numero": p["numero"], "equipe": equipe,
                "team_color": team_color, "team_id": p.get("team_id"),
                "grid_position": grid, "pos_final": pos_final, "posicoes": pos_por_volta,
            })

        conn.close()
        return jsonify({"sessao": sessao, "pilotos": resultado, "max_volta": max_volta})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"erro": str(e), "pilotos": [], "max_volta": 0}), 500

@app.route("/api/race_positions/<int:sessao_id>/ultrapassagens")
def race_ultrapassagens(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT volta, ultrapassou_nome, ultrapassado_nome, pos_ultrapassou, pos_ultrapassado, timestamp FROM ultrapassagens WHERE sessao_id = ? ORDER BY volta, timestamp", (sessao_id,))
        rows = [dict(r) for r in cur.fetchall()]
        conn.close()
        return jsonify(rows)
    except Exception as e:
        return jsonify([])

@app.route("/api/pit_stops/<int:sessao_id>")
def api_pit_stops(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT nome_pista, tipo_sessao, total_voltas FROM sessoes WHERE id = ?", (sessao_id,))
        sessao_row = cur.fetchone()
        sessao = dict(sessao_row) if sessao_row else {}
        cur.execute("SELECT MIN(id) as id, nome, numero, MAX(posicao) as posicao FROM pilotos WHERE sessao_id = ? GROUP BY nome ORDER BY posicao", (sessao_id,))
        pilotos = [dict(r) for r in cur.fetchall()]

        resultado = []
        for p in pilotos:
            pid = p["id"]
            cur.execute("SELECT stint_numero, tipo_pneu, volta_inicio, volta_fim, total_voltas FROM pneu_stints WHERE sessao_id = ? AND piloto_id = ? ORDER BY stint_numero", (sessao_id, pid))
            stints = [dict(r) for r in cur.fetchall()]
            pit_stops = [{"volta": s["volta_inicio"], "pneu_novo": s["tipo_pneu"], "stint": s["stint_numero"]} for s in stints if s["stint_numero"] > 1]
            resultado.append({"nome": p["nome"], "numero": p["numero"], "posicao": p["posicao"], "total_pits": len(pit_stops), "pit_stops": pit_stops})

        conn.close()
        return jsonify({"sessao": sessao, "pilotos": resultado})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"sessao": {}, "pilotos": [], "erro": str(e)}), 500

@app.route("/api/bandeiras/<int:sessao_id>")
def api_bandeiras(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='bandeiras'")
        if not cur.fetchone():
            conn.close()
            return jsonify({"bandeiras": [], "aviso": "Tabela bandeiras ainda não existe. Reinicie o main.py."})

        cur.execute("SELECT tipo, volta_inicio, volta_fim, carro_idx, carro_nome, timestamp FROM bandeiras WHERE sessao_id = ? ORDER BY volta_inicio, timestamp", (sessao_id,))
        rows = [dict(r) for r in cur.fetchall()]
        conn.close()

        resumo = {}
        for r in rows:
            t = r["tipo"]
            if t not in resumo: resumo[t] = 0
            resumo[t] += 1
        return jsonify({"bandeiras": rows, "resumo": resumo})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"bandeiras": [], "erro": str(e)}), 500

@app.route("/api/danos_carro/<int:sessao_id>")
def api_danos_carro(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT MIN(id) as id, nome, numero, MAX(posicao) as posicao FROM pilotos WHERE sessao_id = ? GROUP BY nome ORDER BY posicao", (sessao_id,))
        pilotos = [dict(r) for r in cur.fetchall()]

        resultado = []
        for p in pilotos:
            pid = p["id"]
            cur.execute("SELECT * FROM danos WHERE sessao_id = ? AND piloto_id = ? ORDER BY timestamp DESC LIMIT 1", (sessao_id, pid))
            d = cur.fetchone()
            dano_dict = dict(d) if d else {}

            def _get(key, fallback=0): return float(dano_dict.get(key) or fallback)

            asa_e, asa_d, asa_t = _get("dano_asa_esquerda"), _get("dano_asa_direita"), _get("dano_asa_traseira")
            assoal, difus, sidep = _get("dano_assoalho"), _get("dano_difusor"), _get("dano_sidepods")

            total = (asa_e + asa_d) * 0.35 + asa_t * 0.15 + assoal * 0.2 + difus * 0.15 + sidep * 0.15
            def nivel(v):
                if v >= 67: return "vermelho"
                if v >= 34: return "amarelo"
                return "verde"

            resultado.append({
                "nome": p["nome"], "numero": p["numero"], "posicao": p["posicao"],
                "danos": {
                    "asa_esquerda": asa_e, "asa_direita": asa_d, "asa_traseira": asa_t, "assoalho": assoal, "difusor": difus, "sidepods": sidep,
                    "total": round(total, 1), "nivel": nivel(total),
                    "nivel_asa_e": nivel(asa_e), "nivel_asa_d": nivel(asa_d), "nivel_asa_t": nivel(asa_t),
                    "nivel_assoalho": nivel(assoal), "nivel_difusor": nivel(difus), "nivel_sidepods": nivel(sidep),
                }
            })
        conn.close()
        return jsonify({"pilotos": resultado})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"pilotos": [], "erro": str(e)}), 500

@app.route("/api/danos_por_volta/<int:sessao_id>")
def api_danos_por_volta(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='danos_por_volta'")
        if not cur.fetchone():
            conn.close()
            return jsonify({"pilotos": [], "aviso": "Tabela danos_por_volta ainda não existe. Reinicie o main.py."})

        cur.execute("SELECT MIN(p.id) as pid, p.nome, MAX(p.posicao) as posicao FROM pilotos p WHERE p.sessao_id = ? GROUP BY p.nome ORDER BY posicao", (sessao_id,))
        pilotos = [dict(r) for r in cur.fetchall()]

        resultado = []
        for p in pilotos:
            cur.execute("SELECT numero_volta, asa_esquerda, asa_direita, asa_traseira, assoalho, difusor, sidepods FROM danos_por_volta WHERE sessao_id = ? AND piloto_id = ? ORDER BY numero_volta", (sessao_id, p["pid"]))
            voltas = [dict(r) for r in cur.fetchall()]
            resultado.append({"nome": p["nome"], "posicao": p["posicao"], "voltas": voltas})
        conn.close()
        return jsonify({"pilotos": resultado})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"pilotos": [], "erro": str(e)}), 500

@app.route("/api/clima_por_volta/<int:sessao_id>")
def api_clima_por_volta(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        cur.execute("SELECT MAX(numero_volta) FROM voltas WHERE sessao_id = ?", (sessao_id,))
        r = cur.fetchone()
        max_lap = r[0] if r and r[0] else 0
        if not max_lap:
            conn.close()
            return jsonify({"periodos": [], "max_volta": 0})

        cur.execute("""
            SELECT p.nome AS piloto, s.stint_numero, s.tipo_pneu, s.volta_inicio, s.volta_fim
            FROM pneu_stints s INNER JOIN pilotos p ON p.id = s.piloto_id
            WHERE s.sessao_id = ? ORDER BY p.nome, s.stint_numero
        """, (sessao_id,))
        rows = [dict(x) for x in cur.fetchall()]

        def norm(t):
            t = (t or "").upper()
            if "WET" in t or "CHUVA" in t or "MOLH" in t: return "WET"
            if "INTER" in t: return "INTER"
            if "SUPER" in t or t == "SS": return "SS"
            if "SOFT" in t or "MACIO" in t: return "SOFT"
            if "HARD" in t or "DURO" in t: return "HARD"
            if "MEDIUM" in t or "MEDIO" in t: return "MEDIUM"
            return "MEDIUM"

        pneu_por_volta = {}
        for row in rows:
            pil, tipo = row["piloto"], norm(row["tipo_pneu"])
            ini, fim = int(row["volta_inicio"] or 0), int(row["volta_fim"] or 0)
            for v in range(ini, fim + 1):
                pneu_por_volta.setdefault(v, {})[pil] = tipo

        laps_tipo = {}
        for v in range(1, max_lap + 1):
            ativos = pneu_por_volta.get(v, {})
            n = len(ativos)
            if n < 2: continue
            n_wet = sum(1 for t in ativos.values() if t == "WET")
            n_inter = sum(1 for t in ativos.values() if t == "INTER")
            pct_wet, pct_chuva = n_wet / n, (n_wet + n_inter) / n
            if pct_wet >= 0.80: laps_tipo[v] = "pesada"
            elif pct_chuva >= 0.40: laps_tipo[v] = "leve"

        periodos, atual, prev_tipo = [], None, None
        for v in range(1, max_lap + 1):
            tipo = laps_tipo.get(v)
            if prev_tipo and tipo and tipo != prev_tipo:
                prox = laps_tipo.get(v + 1)
                if prox == prev_tipo: tipo = prev_tipo
            if tipo:
                if (not atual) or atual["tipo"] != tipo:
                    if atual: periodos.append(atual)
                    atual = {"tipo": tipo, "volta_inicio": v, "volta_fim": v}
                else: atual["volta_fim"] = v
            else:
                if atual:
                    periodos.append(atual)
                    atual = None
            prev_tipo = tipo
        if atual: periodos.append(atual)

        conn.close()
        return jsonify({"periodos": periodos, "max_volta": max_lap})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"periodos": [], "max_volta": 0, "erro": str(e)}), 500
@app.route("/api/performance/<int:sessao_id>")
def calcular_performance_sessao(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        cur.execute("SELECT * FROM sessoes WHERE id = ?", (sessao_id,))
        sessao_row = cur.fetchone()
        if not sessao_row:
            conn.close()
            return jsonify({"pilotos": [], "erro": "Sessao nao encontrada"}), 404

        cur.execute("""
            SELECT MIN(id) AS id, nome, numero, MAX(posicao) AS posicao
            FROM pilotos
            WHERE sessao_id = ?
            GROUP BY nome
            ORDER BY posicao
        """, (sessao_id,))
        pilotos = [dict(r) for r in cur.fetchall()]

        dados = []
        for piloto in pilotos:
            cur.execute("""
                SELECT numero_volta,
                       AVG(tempo_volta) AS tempo_volta,
                       AVG(setor1) AS setor1,
                       AVG(setor2) AS setor2,
                       AVG(setor3) AS setor3
                FROM voltas
                WHERE sessao_id = ? AND piloto_id = ?
                GROUP BY numero_volta
                ORDER BY numero_volta
            """, (sessao_id, piloto["id"]))
            voltas = [dict(r) for r in cur.fetchall()]

            tempos = [float(v["tempo_volta"]) for v in voltas
                      if v["tempo_volta"] is not None and float(v["tempo_volta"]) > 10]
            if tempos:
                mediana = sorted(tempos)[len(tempos) // 2]
                limpo = [v for v in tempos if mediana * 0.90 <= v <= mediana * 1.10]
                ritmos = limpo or tempos
                ritmo = round(sum(ritmos) / len(ritmos), 3)
            else:
                ritmo = 0.0

            setor = {}
            for campo, chave in (("setor1", "s1"), ("setor2", "s2"), ("setor3", "s3")):
                valores = [float(v[campo]) for v in voltas
                           if v[campo] is not None and 1 < float(v[campo]) < 300]
                setor[chave] = round(sum(valores) / len(valores), 3) if valores else 0.0

            dados.append({
                "nome": piloto["nome"],
                "posicao": piloto["posicao"] or 99,
                "ritmo": ritmo,
                **setor,
            })

        def score_puro(valor, melhor):
            if not valor or not melhor:
                return None
            diferenca_pct = ((valor - melhor) / melhor) * 100
            return round(max(0.0, min(10.0, 10 - diferenca_pct * 2)), 3)

        def melhores_valores(campo):
            valores = [p[campo] for p in dados if p[campo] and p[campo] > 0]
            if not valores:
                return None
            mediana = sorted(valores)[len(valores) // 2]
            sane = [v for v in valores if v >= mediana * 0.85]
            return min(sane or valores)

        melhores = {
            "tot": melhores_valores("ritmo"),
            "s1": melhores_valores("s1"),
            "s2": melhores_valores("s2"),
            "s3": melhores_valores("s3"),
        }

        resultado = []
        for piloto in dados:
            cur.execute("""
                SELECT dano_asa_esquerda, dano_asa_direita, dano_asa_traseira,
                       dano_assoalho, dano_difusor, dano_sidepods
                FROM danos
                WHERE sessao_id = ? AND piloto_id = (
                    SELECT MIN(id) FROM pilotos WHERE sessao_id = ? AND nome = ?
                )
                ORDER BY timestamp DESC
                LIMIT 1
            """, (sessao_id, sessao_id, piloto["nome"]))
            dano = cur.fetchone()

            total_dano = 0.0
            if dano:
                total_dano = (
                    float(dano["dano_asa_esquerda"] or 0) * 0.35
                    + float(dano["dano_asa_direita"] or 0) * 0.35
                    + float(dano["dano_asa_traseira"] or 0) * 0.15
                    + float(dano["dano_assoalho"] or 0) * 0.20
                    + float(dano["dano_difusor"] or 0) * 0.15
                    + float(dano["dano_sidepods"] or 0) * 0.15
                )

            posicao = int(piloto["posicao"] or 99)
            fator_posicao = 1.0 if posicao <= 3 else 0.7 if posicao <= 6 else 0.4 if posicao <= 10 else 0.1
            bonus_dano = round(min(1.5, (total_dano / 100) * fator_posicao * 1.5), 3) if total_dano >= 1 else 0.0

            score_s1 = score_puro(piloto["s1"], melhores["s1"])
            score_s2 = score_puro(piloto["s2"], melhores["s2"])
            score_s3 = score_puro(piloto["s3"], melhores["s3"])
            score_tot = score_puro(piloto["ritmo"], melhores["tot"])
            score_final = round(min(24.0, max(0.0, (score_tot or 0) + bonus_dano)), 3)

            resultado.append({
                "nome": piloto["nome"],
                "score_puro": score_tot,
                "bonus_dano": bonus_dano,
                "score_final": score_final,
                "s1": score_s1,
                "s2": score_s2,
                "s3": score_s3,
                "tot": score_tot,
                "ritmo": piloto["ritmo"],
            })

        conn.close()
        return jsonify({"pilotos": resultado})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"pilotos": [], "erro": str(e)}), 500
# ========== TRACADOS ==========
def _garantir_tabela_tracados():
    try:
        db_dir = os.path.dirname(DB_PATH)
        if db_dir and not os.path.exists(db_dir):
            os.makedirs(db_dir, exist_ok=True)
        conn = sqlite3.connect(DB_PATH, timeout=30)
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS tracados (
                track_key   TEXT PRIMARY KEY,
                nome_pista  TEXT,
                segmentos   TEXT NOT NULL,
                updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        return False

TRACADOS_OK = _garantir_tabela_tracados()

@app.route("/api/tracados", methods=["GET"])
def listar_tracados():
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT track_key, nome_pista, LENGTH(segmentos) AS tamanho, updated_at FROM tracados ORDER BY updated_at DESC")
        rows = [dict(r) for r in cur.fetchall()]
        conn.close()
        return jsonify(rows)
    except Exception as e:
        return jsonify([]), 500

@app.route("/api/tracados/<track_key>", methods=["GET"])
def carregar_tracado(track_key):
    track_key = normalize_track_key(track_key)
    if not track_key:
        return jsonify({"ok": False, "erro": "track_key inválida"}), 400
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT nome_pista, segmentos, updated_at FROM tracados WHERE track_key = ?", (track_key.upper(),))
        row = cur.fetchone()
        conn.close()
        if not row: return jsonify({"ok": False, "erro": "não encontrado"}), 404
        try: segmentos = json.loads(row["segmentos"])
        except Exception: segmentos = []
        return jsonify({"ok": True, "track_key": track_key.upper(), "nome_pista": row["nome_pista"], "segmentos": segmentos, "updated_at": row["updated_at"]})
    except Exception as e:
        return jsonify({"ok": False, "erro": str(e)}), 500

@app.route("/api/tracados/<track_key>", methods=["POST"])
def salvar_tracado(track_key):
    if not TRACADOS_OK:
        return jsonify({"ok": False, "erro": "tabela 'tracados' indisponível no backend"}), 503
    track_key = normalize_track_key(track_key)
    if not track_key:
        return jsonify({"ok": False, "erro": "track_key inválida"}), 400
    try:
        data = request.get_json(silent=True)
        if data is None: return jsonify({"ok": False, "erro": "body não é JSON válido"}), 400
        segmentos, nome_pista = data.get("segmentos"), (data.get("nome_pista") or track_key or "").strip() or track_key
        if not isinstance(segmentos, list): return jsonify({"ok": False, "erro": "segmentos deve ser uma lista"}), 400

        segmentos = [s for s in segmentos if isinstance(s, list) and len(s) > 0]
        if not segmentos: return jsonify({"ok": False, "erro": "nenhum segmento válido"}), 400
        if len(segmentos) > 300: segmentos = segmentos[-300:]

        segmentos_saneados = []
        for i, seg in enumerate(segmentos):
            pontos_ok = []
            for p in seg:
                if isinstance(p, dict) and "x" in p and "z" in p:
                    try: pontos_ok.append({"x": float(p["x"]), "z": float(p["z"]), "speed": float(p.get("speed", 0) or 0)})
                    except (TypeError, ValueError): continue
            if pontos_ok: segmentos_saneados.append(pontos_ok)

        if not segmentos_saneados: return jsonify({"ok": False, "erro": "pontos inválidos"}), 400

        blob = json.dumps(segmentos_saneados, separators=(",", ":"))
        total_pontos = sum(len(s) for s in segmentos_saneados)

        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO tracados (track_key, nome_pista, segmentos, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(track_key) DO UPDATE SET nome_pista = excluded.nome_pista, segmentos = excluded.segmentos, updated_at = CURRENT_TIMESTAMP
            """, (track_key.upper(), nome_pista, blob))
            conn.commit()
        finally: conn.close()

        return jsonify({"ok": True, "track_key": track_key.upper(), "nome_pista": nome_pista, "segmentos": len(segmentos_saneados), "pontos": total_pontos, "bytes": len(blob)})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"ok": False, "erro": str(e)}), 500

@app.route("/api/tracados/<track_key>", methods=["DELETE"])
def deletar_tracado(track_key):
    track_key = normalize_track_key(track_key)
    if not track_key:
        return jsonify({"ok": False, "erro": "track_key inválida"}), 400
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        cur = conn.cursor()
        cur.execute("DELETE FROM tracados WHERE track_key = ?", (track_key.upper(),))
        conn.commit()
        conn.close()
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "erro": str(e)}), 500

@app.route("/api/pneu_por_volta/<int:sessao_id>")
def api_pneu_por_volta(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='pneu_por_volta'")
        if not cur.fetchone():
            conn.close()
            return jsonify({"pilotos": [], "aviso": "Tabela pneu_por_volta ainda não existe. Reinicie o main.py pra criar."})

        cur.execute("SELECT MIN(p.id) as pid, p.nome, MAX(p.posicao) as posicao FROM pilotos p WHERE p.sessao_id = ? GROUP BY p.nome ORDER BY posicao", (sessao_id,))
        pilotos = [dict(r) for r in cur.fetchall()]

        resultado = []
        for p in pilotos:
            cur.execute("""
                SELECT numero_volta, stint_numero, tipo_pneu, idade_pneu, desgaste_rl, desgaste_rr, desgaste_fl, desgaste_fr, desgaste_medio
                FROM pneu_por_volta WHERE sessao_id = ? AND piloto_id = ? ORDER BY numero_volta
            """, (sessao_id, p["pid"]))
            voltas = [dict(r) for r in cur.fetchall()]
            resultado.append({"nome": p["nome"], "posicao": p["posicao"], "voltas": voltas})
        conn.close()
        return jsonify({"pilotos": resultado})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"pilotos": [], "erro": str(e)}), 500

@app.route("/api/pneu_por_volta_ultimo")
def api_pneu_por_volta_ultimo():
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        cur = conn.cursor()
        cur.execute("SELECT id FROM sessoes ORDER BY id DESC LIMIT 1")
        row = cur.fetchone()
        conn.close()
        if not row: return jsonify({"pilotos": []})
        return api_pneu_por_volta(row[0])
    except Exception as e:
        return jsonify({"pilotos": []})

@app.route("/api/penalidades/<int:sessao_id>")
def api_penalidades(sessao_id):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT piloto_nome, volta, tipo_str, tempo, timestamp FROM penalidades WHERE sessao_id = ? ORDER BY timestamp DESC", (sessao_id,))
        pen = [dict(r) for r in cur.fetchall()]
        conn.close()
        return jsonify(pen)
    except Exception as e:
        return jsonify([])

# ========== ERS RECORDER ==========
import threading as _ers_threading
import time      as _ers_time
from collections import deque as _ers_deque

ERS_MAX_J       = 4_000_000
ERS_BUFFER_S    = 180  # 3 minutos (garante voltas longas)
ERS_HZ          = 10
ERS_DOWNSAMPLE  = 3

ERS_DEPLOY_THRESHOLD  = -1.0
ERS_HARVEST_THRESHOLD = +1.0

ERS_LIVE     = {}
ERS_LOCK     = threading.Lock()
ERS_LAST_LAP = {}
ERS_ULTIMO   = {}
ERS_HIST     = {}
ERS_SID      = [None]

def _ers_garantir_tabela():
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS ers_por_volta (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                sessao_id     INTEGER NOT NULL,
                piloto_nome   TEXT NOT NULL,
                numero_volta  INTEGER NOT NULL,
                samples       TEXT NOT NULL,
                metricas      TEXT NOT NULL,
                timestamp     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(sessao_id, piloto_nome, numero_volta)
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_ers_sessao ON ers_por_volta(sessao_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_ers_piloto ON ers_por_volta(sessao_id, piloto_nome)")
        conn.commit()
        conn.close()
        print("✅ tabela 'ers_por_volta' pronta")
        return True
    except Exception as e:
        print(f"❌ _ers_garantir_tabela falhou: {e}")
        return False

ERS_DB_OK = _ers_garantir_tabela()

def _ers_pct(joules):
    try: j = float(joules or 0)
    except (TypeError, ValueError): return 0.0
    return min(100.0, max(0.0, round(j / ERS_MAX_J * 100, 1)))

def _ers_fechar_volta(sid, nome, lap):
    if sid is None or lap <= 0: return
    with ERS_LOCK:
        samples = list(ERS_LIVE.get(nome, ()))
    samples = [s for s in samples if s["lap"] == lap]
    if len(samples) < 10: return

    down = []
    for i in range(0, len(samples), ERS_DOWNSAMPLE):
        g = samples[i:i + ERS_DOWNSAMPLE]
        if not g: continue
        down.append({
            "x": g[0]["x"], "z": g[0]["z"], "ers": round(sum(s["ers"] for s in g) / len(g), 1),
            "mode": g[0]["mode"], "deploy": any(s["deploy"] for s in g), "harvest": any(s["harvest"] for s in g),
            "spd": g[0]["spd"], "t": round(g[0]["t"] - samples[0]["t"], 2),
        })

    ers_vals    = [s["ers"] for s in samples]
    mode_time   = {0: 0.0, 1: 0.0, 2: 0.0, 3: 0.0}
    deploy_s    = 0.0
    harvest_s   = 0.0
    dt = 1.0 / ERS_HZ

    for s in samples:
        mode_time[s["mode"]] = mode_time.get(s["mode"], 0) + dt
        if s["deploy"]:  deploy_s  += dt
        if s["harvest"]: harvest_s += dt

    metricas = {
        "min_ers": round(min(ers_vals), 1), "max_ers": round(max(ers_vals), 1), "avg_ers": round(sum(ers_vals) / len(ers_vals), 1),
        "deploy_s": round(deploy_s, 1), "harvest_s": round(harvest_s, 1), "dur_s": round(len(samples) * dt, 1),
        "mode_s": {str(k): round(v, 1) for k, v in mode_time.items()},
    }

    ERS_HIST.setdefault(sid, {}).setdefault(nome, {})[lap] = {"samples": down, "metricas": metricas}

    if ERS_DB_OK:
        try:
            conn = sqlite3.connect(DB_PATH, timeout=10)
            conn.execute("PRAGMA busy_timeout=10000")
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO ers_por_volta (sessao_id, piloto_nome, numero_volta, samples, metricas)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(sessao_id, piloto_nome, numero_volta) DO UPDATE SET
                    samples = excluded.samples, metricas = excluded.metricas, timestamp = CURRENT_TIMESTAMP
            """, (sid, nome, lap, json.dumps(down, separators=(",", ":")), json.dumps(metricas, separators=(",", ":"))))
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"⚠️ Erro ao gravar ERS no DB ({nome} V{lap}): {e}")

def _ers_obter_sid():
    try:
        from Bot.Session import SESSION
        _sid = getattr(SESSION, 'id', None)
        if _sid is not None: return int(_sid)
    except Exception: pass
    
    try:
        _c = sqlite3.connect(DB_PATH, timeout=5)
        _cur = _c.cursor()
        _cur.execute("SELECT MAX(id) FROM sessoes")
        _r = _cur.fetchone()
        _sid = int(_r[0]) if _r and _r[0] else None
        _c.close()
        return _sid
    except Exception as e:
        return None

def _ers_recorder_loop():
    _sid_cache = {"value": None, "ts": 0}
    _avisou_erro = False
    
    while True:
        try:
            from Bot.jogadores         import JOGADORES
            from Bot.Session           import SESSION
            from dados.map_performance import carros_dados
            
            if _avisou_erro:
                print("✅ ERS recorder: Módulos do jogo reconectados!")
                _avisou_erro = False
                
        except Exception as e:
            if not _avisou_erro:
                print(f"⚠️ ERS recorder pausado: Módulos do jogo não encontrados ({e}).")
                _avisou_erro = True
            _ers_time.sleep(5)
            continue

        try:
            if not JOGADORES:
                _ers_time.sleep(0.5)
                continue

            agora_sid = _ers_time.time()
            sid = _sid_cache["value"]
            if sid is None or (agora_sid - _sid_cache["ts"] > 5):
                sid = _ers_obter_sid()
                _sid_cache["value"] = sid
                _sid_cache["ts"] = agora_sid

            

            for idx, p in enumerate(JOGADORES):
                nome = (getattr(p, 'name', '') or '').strip()
                if not nome: continue

                x = z = speed_ms = 0.0
                pos_list = carros_dados.get(idx)
                if pos_list:
                    try:
                        ult = pos_list[-1]
                        if isinstance(ult, (list, tuple)) and len(ult) >= 3:
                            x = float(ult[0]); z = float(ult[1]); speed_ms = max(0.0, float(ult[2]))
                    except (TypeError, ValueError, IndexError): pass

                if x == 0.0 and z == 0.0: continue

                ers_j   = getattr(p, 'ers_store_energy', 0)
                ers_pct = _ers_pct(ers_j)

                mode = getattr(p, 'ers_deploy_mode', 0)
                try: mode = int(mode)
                except (TypeError, ValueError): mode = 0
                mode = max(0, min(3, mode))

                agora = _ers_time.time()
                ult   = ERS_ULTIMO.get(nome)
                deploy, harvest, d_ers = False, False, 0.0

                if ult is not None:
                    dt = agora - ult["t"]
                    if 0.01 < dt < 1.0:
                        d_ers = (ers_pct - ult["ers"]) / dt
                        if d_ers < ERS_DEPLOY_THRESHOLD: deploy = True
                        elif d_ers > ERS_HARVEST_THRESHOLD: harvest = True

                ERS_ULTIMO[nome] = {"ers": ers_pct, "t": agora}

                lap = int(getattr(p, 'current_lap_num', 0) or 0)
                speed_kmh = round(speed_ms * 3.6, 1)

                sample = {
                    "t": agora, "x": round(x, 2), "z": round(z, 2), "ers": ers_pct, "mode": mode,
                    "deploy": deploy, "harvest": harvest, "d_ers": round(d_ers, 2), "spd": speed_kmh, "lap": lap,
                }

                with ERS_LOCK:
                    if nome not in ERS_LIVE:
                        ERS_LIVE[nome] = _ers_deque(maxlen=ERS_BUFFER_S * ERS_HZ)
                    ERS_LIVE[nome].append(sample)

                anterior = ERS_LAST_LAP.get(nome, 0)
                if lap != anterior and anterior > 0 and sid is not None:
                    _ers_fechar_volta(sid, nome, anterior)
                ERS_LAST_LAP[nome] = lap

        except Exception as e:
            print(f"⚠️ ERS recorder loop error: {e}")
            
        _ers_time.sleep(1.0 / ERS_HZ)

# ─── Endpoints ERS ──────────────────────────────────────────────
@app.route("/api/ers_live/<driver>")
def api_ers_live(driver):
    try:
        since = request.args.get("since", type=float)
        lap = request.args.get("lap", type=int)
        with ERS_LOCK:
            buf = list(ERS_LIVE.get(driver, ()))
        if lap is not None:
            buf = [sample for sample in buf if sample.get("lap") == lap]
        if since is not None:
            buf = [sample for sample in buf if sample.get("t", 0) > since]
        ultimo = buf[-1] if buf else None
        return jsonify({
            "driver": driver, "samples": buf,
            "current_pct": ultimo["ers"] if ultimo else 0, "current_mode": ultimo["mode"] if ultimo else 0,
            "current_lap": ultimo["lap"] if ultimo else 0, "deploy": ultimo["deploy"] if ultimo else False,
            "harvest": ultimo["harvest"] if ultimo else False, "count": len(buf),
        })
    except Exception as e:
        return jsonify({"erro": str(e), "samples": []}), 500

@app.route("/api/ers_voltas/<int:sid>/<driver>")
def api_ers_voltas(sid, driver):
    try:
        voltas_set = set()
        if sid in ERS_HIST and driver in ERS_HIST[sid]:
            voltas_set.update(ERS_HIST[sid][driver].keys())

        if ERS_DB_OK:
            try:
                conn = sqlite3.connect(DB_PATH, timeout=10)
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute("SELECT numero_volta FROM ers_por_volta WHERE sessao_id = ? AND piloto_nome = ? ORDER BY numero_volta", (sid, driver))
                for r in cur.fetchall(): voltas_set.add(r["numero_volta"])
                conn.close()
            except Exception as e: print(f"⚠️ DB voltas: {e}")

        return jsonify({"driver": driver, "sessao_id": sid, "voltas": sorted(int(v) for v in voltas_set)})
    except Exception as e:
        return jsonify({"erro": str(e), "voltas": []}), 500

@app.route("/api/ers_volta/<int:sid>/<driver>/<int:lap>")
def api_ers_volta(sid, driver, lap):
    try:
        volta = ERS_HIST.get(sid, {}).get(driver, {}).get(lap)
        if not volta and ERS_DB_OK:
            try:
                conn = sqlite3.connect(DB_PATH, timeout=10)
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute("SELECT samples, metricas FROM ers_por_volta WHERE sessao_id = ? AND piloto_nome = ? AND numero_volta = ?", (sid, driver, lap))
                row = cur.fetchone()
                conn.close()
                if row:
                    volta = {"samples": json.loads(row["samples"]), "metricas": json.loads(row["metricas"])}
            except Exception as e: print(f"⚠️ DB volta: {e}")

        if not volta: return jsonify({"driver": driver, "lap": lap, "samples": [], "metricas": {}})
        return jsonify({"driver": driver, "lap": lap, "samples": volta.get("samples", []), "metricas": volta.get("metricas", {})})
    except Exception as e:
        return jsonify({"erro": str(e), "samples": []}), 500

@app.route("/api/ers_pilotos/<int:sid>")
def api_ers_pilotos(sid):
    try:
        pilotos = set()
        if sid in ERS_HIST: pilotos.update(ERS_HIST[sid].keys())
        if ERS_DB_OK:
            try:
                conn = sqlite3.connect(DB_PATH, timeout=10)
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute("SELECT DISTINCT piloto_nome FROM ers_por_volta WHERE sessao_id = ?", (sid,))
                for r in cur.fetchall(): pilotos.add(r["piloto_nome"])
                conn.close()
            except Exception as e: print(f"⚠️ DB pilotos: {e}")
        with ERS_LOCK:
            pilotos.update(ERS_LIVE.keys())
        return jsonify({"pilotos": sorted(pilotos)})
    except Exception as e:
        return jsonify({"erro": str(e), "pilotos": []}), 500

@app.route("/api/ers_salvar/<int:sid>", methods=["POST"])
def api_ers_salvar(sid):
    try:
        if not ERS_DB_OK: return jsonify({"ok": False, "erro": "tabela indisponível"}), 503
        conn = sqlite3.connect(DB_PATH, timeout=10)
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) as n, COUNT(DISTINCT piloto_nome) as p FROM ers_por_volta WHERE sessao_id = ?", (sid,))
        row = cur.fetchone()
        conn.close()
        return jsonify({"ok": True, "sessao_id": sid, "voltas": row[0] if row else 0, "pilotos": row[1] if row else 0})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"ok": False, "erro": str(e)}), 500

@app.route("/api/ers_resumo/<int:sid>/<driver>")
def api_ers_resumo(sid, driver):
    try:
        if not ERS_DB_OK: return jsonify({"driver": driver, "voltas": 0})
        conn = sqlite3.connect(DB_PATH, timeout=10)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT numero_volta, metricas FROM ers_por_volta WHERE sessao_id = ? AND piloto_nome = ? ORDER BY numero_volta", (sid, driver))
        rows = cur.fetchall()
        conn.close()

        total_deploy, total_harvest = 0.0, 0.0
        total_mode = {0: 0.0, 1: 0.0, 2: 0.0, 3: 0.0}

        for r in rows:
            m = json.loads(r["metricas"])
            total_deploy  += m.get("deploy_s", 0)
            total_harvest += m.get("harvest_s", 0)
            for k, v in m.get("mode_s", {}).items():
                total_mode[int(k)] = total_mode.get(int(k), 0) + v

        return jsonify({
            "driver": driver, "voltas": len(rows), "deploy_total_s": round(total_deploy, 1),
            "harvest_total_s": round(total_harvest, 1), "mode_s": {str(k): round(v, 1) for k, v in total_mode.items()},
        })
    except Exception as e:
        return jsonify({"erro": str(e)}), 500

try:
    _ers_threading.Thread(target=_ers_recorder_loop, daemon=True).start()
    print("🔋 ERS recorder iniciado (10Hz)")
except Exception as e:
    print(f"⚠️ ERS recorder não iniciou: {e}")

if __name__ == "__main__":
    print(f"[INFO] STATIC_PATH: {STATIC_PATH}")
    print("🚀 Servidor rodando!")
    print("Acesse: http://localhost:5000/mapa")
    app.run(host="0.0.0.0", port=5000, debug=False)