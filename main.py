import discord
from discord.ext import commands
import asyncio
import threading
import time as _time
import time
import sqlite3
import threading
from comandos.pneusv import comando_pneusv
from comandos.delta import comando_delta  # se o nome correto for esse
from Bot.parser2025 import start_udp_listener
from comandos.clima import comando_clima
from comandos.pilotos import commando_piloto
from comandos.danos import danos as comandos_danos
from comandos.media import comando_media 
from dados.voltas import gerar_boxplot
from comandos.listar_sessoes import listar_sessoe
from comandos.setups import setups
from comandos.desgaste import desgaste
from comandos.ers import ers
from comandos.fuel import fuel

                 
from threading import Thread
import subprocess
import os
import shutil
import re
import json
from painel.app import app
from datetime import datetime, timedelta


DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "f1_telemetry.db"))

def db_connect():
    """Conecta ao SQLite com WAL + busy_timeout para reduzir locks"""
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
    except Exception:
        pass
    conn.row_factory = sqlite3.Row
    return conn

def execute_with_retry(func, retries=6, backoff=0.15):
    """Executa func() com retry se 'database is locked'"""
    last_exc = None
    for i in range(retries):
        try:
            return func()
        except sqlite3.OperationalError as e:
            last_exc = e
            if "database is locked" not in str(e).lower():
                raise
            _time.sleep(backoff * (1 + i))
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("database operation failed after retries")

TEMPO_INICIO = False
TEMPO_INICIO_TABELA = False
TEMPO_INICIO_VOLTAS = False
TEMPO_INICIO_TABELA_Q = False
sessao_id_atual = None
session_type_atual = None
public_url = None
_cloudflared_proc = None
inicio= time.time()
tempo_maximo = 600 * 60 

# 🆕 CACHE para evitar duplicatas
voltas_ja_salvas = {}
ultimo_pneu_salvo = {}
ultimo_dano_salvo = {}
ultimo_pneu_por_piloto = {}

intents =discord.Intents.default()
intents.message_content=True
intents.members = True

bot =commands.Bot(command_prefix=".", intents=intents)
@bot.event
async def on_ready():
    global TEMPO_INICIO_VOLTAS
    TEMPO_INICIO_VOLTAS = True
    print("Bot on")
    bot.loop.create_task(volta_salvar(bot))


@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        await ctx.send("❌ Comando não encontrado. Use `.comando` para ver a lista de comandos.")
    elif isinstance(error, commands.MissingRequiredArgument):
        await ctx.send("❌ Argumento obrigatório ausente. Verifique o comando e tente novamente.")
    elif isinstance(error, commands.CommandOnCooldown):
        await ctx.send(f"⏳ Este comando está em cooldown. Tente novamente em {error.retry_after:.2f} segundos.")
    else:
        await ctx.send(f"❌ Ocorreu um erro: {error}")

async def get_text_channel(channel_id: int) -> discord.abc.Messageable | None:
    canal = bot.get_channel(channel_id)
    if canal is None:
        canal = await bot.fetch_channel(channel_id)
    if isinstance(canal, (discord.TextChannel, discord.Thread, discord.DMChannel)):
        return canal
    return None

@bot.event
async def on_member_join(membro: discord.Member):
    canal = await get_text_channel(1375265281630539846) and await get_text_channel(1474877964142379053)
    if canal:
        await canal.send(f"{membro.mention} entrou no servidor !!")

@bot.event
async def on_member_remove(membro: discord.Member):
    canal = await get_text_channel(1375265281630539846) and await get_text_channel(1474877964142379053)
    if canal:
        await canal.send(f"{membro.mention} Saiu do servidor !!")
    elif membro.guild and membro.guild.system_channel:
        await membro.guild.system_channel.send(f"{membro.mention} Saiu do servidor !!")

@bot.command()
async def ola(ctx: commands.Context):
    nome= ctx.author.name
    await ctx.reply(f"Olá, {nome}! tudo bem?")
@bot.command()
async def bem(ctx: commands.Context):
    nome=ctx.author.name
    await ctx.reply(f"Que bom {nome}! Digite '.comando' pra mais informações")
@bot.command()
async def comando(ctx: commands.Context):
    await ctx.reply("""📋 **Lista de Comandos:**

**Básicos:**
.ola            - O bot cumprimenta você
.bem            - Responde positivamente
.sobre          - Informações sobre o bot

**Telemetria Avançada:**
.ver_fuel       - Combustível em tempo real de todos os pilotos
.desgastes      - Desgaste físico dos pneus (0-100%) de todos
.ver_ers        - Status da bateria e DRS de todos
.status         - Status consolidado de um piloto
.clima          - Informações do clima
.delta          - Delta de tempo entre os pilotos
.pneusv         - Composto e idade dos pneus
.danos          - Danos detalhados do carro
.velocidade     - Piloto mais rápido (Speed Trap)
.ranking        - Top 10 da corrida

**Voltas & Análise:**
.voltas         - Tempos de volta de um piloto
.setor          - Gráfico comparativo de setores
.grafico        - Gráfico de evolução de tempos
.corrida        - Boxplot de consistência da corrida
.media_lap      - Média de tempo de volta

**Pilotos & Sessões:**
.pilotos        - Lista pilotos ativos na sessão
.historico      - Últimas 10 sessões salvas no banco
.listar_sessoes - Lista sessões para consulta de ID

**Automação & Web:**
.salvar_dados   - Inicia gravação no banco de dados
.parar_salvar   - Para gravação no banco
.tabela         - Tabela de posições ao vivo no Discord
.painel         - Link do Painel Web principal
.pit_stop       - Análise de estratégia e desgaste web
.live_painel    - Link da telemetria em tempo real
.drive_compare      - Comparação detalhada entre dois pilotos
.setup_compare - Comparação de setups entre pilotos
💡 Use `.comando` para ver esta lista novamente.""")
@bot.command()
async def sobre(ctx:commands.Context):
 await ctx.reply("Sou um bot que pode falar com radio e criar pdf.")
@bot.command()
async def voltas(ctx, *, piloto: str):
    """Mostra os tempos de todas as voltas de um piloto em colunas organizadas"""
    from Bot.jogadores import get_jogadores
    
    jogadores = get_jogadores()
    piloto_busca = piloto.lower()
    
    def formatar_tempo(segundos):
        if not segundos or segundos <= 0:
            return "—"
        minutos = int(segundos // 60)
        segs = int(segundos % 60)
        milissegundos = int(round((segundos - int(segundos)) * 1000))
        return f"{minutos}:{segs:02d}.{milissegundos:03d}"

    for j in jogadores:
        nome_piloto = getattr(j, 'name', 'Unknown')
        
        if piloto_busca in nome_piloto.lower():
            todas_voltas = getattr(j, "todas_voltas_setores", [])
            
            if not todas_voltas:
                await ctx.send(f"❌ Não há dados de voltas registradas para **{nome_piloto}**.")
                return

            voltas_formatadas = []
            for v in todas_voltas:
                num_volta = v.get('volta', 0)
                tempo_raw = v.get('tempo_total', 0)
                tempo_limpo = formatar_tempo(tempo_raw)
                voltas_formatadas.append(f"V{num_volta:02d}: {tempo_limpo}")

            linhas_tabela = []
            num_colunas = 3
            
            for i in range(0, len(voltas_formatadas), num_colunas):
                grupo = voltas_formatadas[i:i + num_colunas]
                linha = "".join(f"{volta:<18}" for volta in grupo)
                linhas_tabela.append(linha)

            texto = "\n".join(linhas_tabela)
            
            await ctx.send(f"📊 **Tempos de volta de {nome_piloto}:**\n```text\n{texto}\n```")
            return
            
    await ctx.send("❌ Piloto não encontrado.")
@bot.command()
async def velocidade(ctx):
    """Comando para mostrar o piloto mais rápido no speed trap."""
    from Bot.jogadores import get_jogadores
    
    jogadores = get_jogadores()
    jogadores_validos = [j for j in jogadores if (getattr(j, 'speed_trap', 0) or 0) > 0]

    if not jogadores_validos:
        await ctx.send("❌ Nenhum dado de speed trap disponível no momento.")
        return

    m_rapido = max(jogadores_validos, key=lambda j: getattr(j, 'speed_trap', 0))
    
    nome = getattr(m_rapido, 'name', 'Unknown')
    velocidade = getattr(m_rapido, 'speed_trap', 0)

    await ctx.send(f"🚀 **{nome}** foi o mais rápido no speed trap: {velocidade:.2f} km/h")
@bot.command()
async def setor(ctx):
    conn = sqlite3.connect('f1_telemetry.db')
    cursor = conn.cursor()
    
    cursor.execute('SELECT MAX(id) FROM sessoes')
    sessao_id = cursor.fetchone()[0]
    
    if not sessao_id:
        await ctx.send("❌ Nenhuma sessão encontrada.")
        conn.close()
        return
    
    cursor.execute('''
    SELECT p.nome, v.numero_volta, v.tempo_volta, v.setor1, v.setor2, v.setor3
    FROM pilotos p
    JOIN voltas v ON p.id = v.piloto_id
    WHERE p.sessao_id = ?
    ORDER BY p.nome, v.numero_volta
    ''', (sessao_id,))
    
    dados = cursor.fetchall()
    conn.close()
    
    if not dados:
        await ctx.send("❌ Nenhum dado de voltas encontrado.")
        return
    
    pilotos_dict = {}
    for nome, volta, tempo, s1, s2, s3 in dados:
        if nome not in pilotos_dict:
            pilotos_dict[nome] = {
                'nome': nome,
                'voltas': [],
                'todas_voltas_setores': []
            }
        pilotos_dict[nome]['todas_voltas_setores'].append({
            'volta': volta,
            'tempo_total': tempo,
            'setor1': s1,
            'setor2': s2,
            'setor3': s3
        })
    
    pilotos = list(pilotos_dict.values())
    
    class PilotoTemp:
        def __init__(self, d):
            self.__dict__ = d
    
    pilotos_obj = [PilotoTemp(p) for p in pilotos]
    
    from dados.setor import melhor_setor_gap
    melhor_setor_gap(pilotos_obj, nome_arquivo="grafico_melhor_setor.png")
    await ctx.send(file=discord.File("grafico_melhor_setor.png"))
@bot.command()
async def ranking(ctx):
    """Mostra o Top 10 atual e as velocidades no Speed Trap"""
    from Bot.jogadores import get_jogadores
    
    jogadores = get_jogadores()
    jogadores_validos = [j for j in jogadores if getattr(j, 'position', 0) > 0]
    
    if not jogadores_validos:
        await ctx.send("❌ Nenhum piloto registrado na sessão ainda.")
        return

    top10 = sorted(jogadores_validos, key=lambda j: getattr(j, 'position', 99))[:10]
    
    linhas = []
    for j in top10:
        pos = getattr(j, 'position', 0)
        nome = getattr(j, 'name', 'Unknown')[:15].ljust(15)
        velocidade = getattr(j, 'speed_trap', 0) or 0
        
        linhas.append(f"{pos:>2}º | {nome} | {velocidade:>3.0f} km/h")
        
    texto = "\n".join(linhas)
    await ctx.send(f"🏆 **Top 10 da sessão:**\n```\n{texto}\n```")
@bot.command()
async def grafico(ctx):
    conn = sqlite3.connect('f1_telemetry.db')
    cursor = conn.cursor()
    
    cursor.execute('SELECT MAX(id) FROM sessoes')
    sessao_id = cursor.fetchone()[0]
    
    if not sessao_id:
        await ctx.send("❌ Nenhuma sessão encontrada.")
        return
    
    cursor.execute('SELECT total_voltas FROM sessoes WHERE id = ?', (sessao_id,))
    total_voltas = cursor.fetchone()[0]
    
    cursor.execute('''
    SELECT p.nome, v.numero_volta, v.tempo_volta, v.setor1, v.setor2, v.setor3
    FROM pilotos p
    JOIN voltas v ON p.id = v.piloto_id
    WHERE p.sessao_id = ?
    ORDER BY p.nome, v.numero_volta
    ''', (sessao_id,))
    
    dados = cursor.fetchall()
    conn.close()
    
    pilotos_dict = {}
    for nome, volta, tempo, s1, s2, s3 in dados:
        if nome not in pilotos_dict:
            pilotos_dict[nome] = {'nome': nome, 'voltas': []}
        pilotos_dict[nome]['voltas'].append({
            'volta': volta,
            'tempo_total': tempo,
            'setor1': s1,
            'setor2': s2,
            'setor3': s3
        })
    
    pilotos = list(pilotos_dict.values())
    
    class PilotoTemp:
        def __init__(self, d):
            self.__dict__ = d
    
    pilotos_obj = [PilotoTemp(p) for p in pilotos]
    
    from dados.telemetria_pdf import mostra_graficos_geral
    mostra_graficos_geral(pilotos_obj, total_voltas=total_voltas, nome_arquivo="grafico_tempos.png")
    await ctx.send(file=discord.File("grafico_tempos.png"))
@bot.command()
async def corrida(ctx):
    conn = sqlite3.connect('f1_telemetry.db')
    cursor = conn.cursor()
    
    cursor.execute('SELECT MAX(id) FROM sessoes')
    sessao_id = cursor.fetchone()[0]
    
    if not sessao_id:
        await ctx.send("❌ Nenhuma sessão encontrada.")
        conn.close()
        return
    
    cursor.execute('SELECT total_voltas, nome_pista FROM sessoes WHERE id = ?', (sessao_id,))
    resultado = cursor.fetchone()
    total_voltas, nome_pista = resultado
    
    cursor.execute('''
    SELECT p.nome, v.numero_volta, v.tempo_volta, v.setor1, v.setor2, v.setor3
    FROM pilotos p
    JOIN voltas v ON p.id = v.piloto_id
    WHERE p.sessao_id = ?
    ORDER BY p.nome, v.numero_volta
    ''', (sessao_id,))
    
    dados = cursor.fetchall()
    conn.close()
    
    if not dados:
        await ctx.send("❌ Nenhum dado de voltas encontrado.")
        return
    
    pilotos_dict = {}
    for nome, volta, tempo, s1, s2, s3 in dados:
        if nome not in pilotos_dict:
            pilotos_dict[nome] = {
                'nome': nome,
                'voltas': []
            }
        pilotos_dict[nome]['voltas'].append({
            'volta': volta,
            'tempo_total': tempo,
            'setor1': s1,
            'setor2': s2,
            'setor3': s3
        })
    
    pilotos = list(pilotos_dict.values())
    
    class PilotoTemp:
        def __init__(self, d):
            self.__dict__ = d
    
    pilotos_obj = [PilotoTemp(p) for p in pilotos]
    
    gerar_boxplot(pilotos_obj, nome_pista=nome_pista or "Unknown Track", 
                 total_voltas=total_voltas or 0, nome_arquivo="corrida.png")
    await ctx.send(file=discord.File("corrida.png"))
@bot.command()
async def tabela(ctx):
    global TEMPO_INICIO_TABELA
    TEMPO_INICIO_TABELA = True
    from Bot.jogadores import get_jogadores
    from utils.dictionnaries import tyres_dictionnary
    canal_id = 1381831375006601328
    canal = bot.get_channel(canal_id)
    if canal is None:
        canal = await bot.fetch_channel(canal_id)

    if not isinstance(canal, (discord.TextChannel, discord.Thread)):
        await ctx.send("❌ Configure um canal de texto válido para a tabela.")
        return

    mensagem = await canal.send("🔄 Iniciando o envio de mensagens da tabela ao vivo...")
    while TEMPO_INICIO_TABELA:
        jogador = get_jogadores()
        tyres_nomes = tyres_dictionnary
        jogador = sorted(jogador, key=lambda j: j.position)

        linhas = ["P  #  NAME           GAP      TYRES       TYRES_AGE PIT   "]
        for j in jogador:
            delta_to_leader = getattr(j, "delta_to_leader", "—")
            current_lap = getattr(j, "current_lap", 0)
            if isinstance(current_lap, (int, float)) and current_lap > 0:
                delta_to_leader = f"+{int(current_lap)}L"

            nome = str(getattr(j, "name", "SemNome"))[:14]
            linhas.append(
                f"{j.position:<2} {getattr(j, 'numero', '--'):<2} {nome:<14} "
                f"{str(delta_to_leader):<8} "
            f"{tyres_nomes.get(j.tyres, 'Desconhecido'):<12}{j.tyresAgeLaps}         {'Sim' if j.pit else 'Não':<3}"
            )

        tabela = "```\n" + "\n".join(linhas) + "\n```"
        try:
            await mensagem.edit(content=tabela)
        except Exception as e:
            print(f"Erro ao atualizar tabela: {e}")
            break

        await asyncio.sleep(0.5)
@bot.command()
async def parar_tabela(ctx):
    global TEMPO_INICIO_TABELA
    TEMPO_INICIO_TABELA = False
    await ctx.send("🛑 Envio automático da tabela parado.")
def get_track_name(track_id):
    """Retorna o nome da pista baseado no ID"""
    tracks = {
        0: "Melbourne", 1: "Paul Ricard", 2: "Shanghai",
        3: "Sakhir (Bahrain)", 4: "Catalunya", 5: "Monaco",
        6: "Montreal", 7: "Silverstone", 8: "Hockenheim",
        9: "Hungaroring", 10: "Spa", 11: "Monza",
        12: "Singapore", 13: "Suzuka", 14: "Abu Dhabi",
        15: "Texas", 16: "Brazil", 17: "Austria",
        18: "Sochi", 19: "Mexico", 20: "Baku (Azerbaijan)",
        21: "Sakhir Short", 22: "Silverstone Short",
        23: "Texas Short", 24: "Suzuka Short", 25: "Hanoi",
        26: "Zandvoort", 27: "Imola", 28: "Portimão",
        29: "Jeddah", 30: "Miami", 31: "Las Vegas",
        32: "Losail (Qatar)",41: "Zandvoort R",42:"Madrid"
    }
    return tracks.get(track_id)

@bot.command()
async def salvar_dados(ctx):
    global TEMPO_INICIO_VOLTAS, sessao_id_atual

    if TEMPO_INICIO_VOLTAS:
        await ctx.send("⚠️ Coleta já está ativa! Use `.parar_salvar` para parar.")
        return

    sessao_id_atual = None
    TEMPO_INICIO_VOLTAS = True
    await ctx.send("✅ Coleta iniciada! Aguardando dados do jogo...")
    bot.loop.create_task(volta_salvar(bot))

# A funcao e grande por historico; o aviso de complexidade do editor
# fica silenciado aqui ate a refatoracao em subrotinas.
async def volta_salvar(bot):  # pyright: ignore
    global TEMPO_INICIO_VOLTAS, sessao_id_atual, voltas_ja_salvas, ultimo_pneu_por_piloto, session_type_atual
    from Bot.jogadores import get_jogadores
    from utils.dictionnaries import tyres_dictionnary, weather_dictionary, safetyCarStatusDict, session_dictionary
    from Bot.Session import SESSION

    async def send_or_edit(msg, text):
        try:
            if msg:
                await msg.edit(content=text)
        except Exception:
            try:
                await canal.send(text)
            except Exception:
                pass

    canal_id = 1382050740922482892
    canal = bot.get_channel(canal_id) or await bot.fetch_channel(canal_id)
    if not canal:
        print("❌ Canal não encontrado.")
        return

    mensagem = await canal.send("🔄 Iniciando salvamento no banco de dados...")

    def _norm(v):
        try:
            if v is None:
                return None
            fv = float(v)
            if fv > 1000:
                return fv / 1000.0
            return fv
        except Exception:
            return None

    if sessao_id_atual is None:
        voltas_ja_salvas.clear()
        ultimo_pneu_por_piloto.clear()

        waited = 0
        while waited < 60:
            nome_pista_raw = getattr(SESSION, "track_name", None) or getattr(SESSION, "m_track_name", None)
            track_id = getattr(SESSION, "m_track_id", -1)
            total_laps = getattr(SESSION, "m_total_laps", 0)
            if (track_id not in (-1, None)) or (nome_pista_raw not in (None, "", "Unknown Track")) or (total_laps and total_laps > 0):
                break
            await asyncio.sleep(0.5)
            waited += 0.5
            if int(waited) % 5 == 0:
                await send_or_edit(mensagem, f"🔄 Aguardando dados do jogo... {int(waited)}s")

        _tid = getattr(SESSION, "m_track_id", -1)
        nome_pista = get_track_name(_tid)
        if not nome_pista or str(nome_pista).strip() in ("", "Unknown Track", "Desconhecida"):
            nome_pista = getattr(SESSION, "track_name", None) or getattr(SESSION, "m_track_name", None)
        if not nome_pista or str(nome_pista).strip() in ("", "Unknown Track"):
            nome_pista = f"Pista ID {_tid}"

        tipo_sessao = session_dictionary.get(getattr(SESSION, "m_session_type", 0), "Desconhecido")
        total_voltas = getattr(SESSION, "m_total_laps", 0) or 0
        clima = weather_dictionary.get(getattr(SESSION, "m_weather", 0), "Desconhecido")
        temp_ar = getattr(SESSION, "m_air_temperature", 0)
        temp_pista = getattr(SESSION, "m_track_temperature", 0)
        safety = safetyCarStatusDict.get(getattr(SESSION, "m_safety_car_status", 0), "Desconhecido")
        flag = obter_bandeira_atual(SESSION)
        chuva = 0
        amostras_clima = getattr(SESSION, "m_weatherForecastSamples", getattr(SESSION, "m_weather_forecast_samples", []))
        if len(amostras_clima) > 0:
            amostra_atual = amostras_clima[0]
            chuva = getattr(amostra_atual, "m_rainPercentage", getattr(amostra_atual, "m_rain_percentage", 0))

        conn = db_connect()
        cur = conn.cursor()
        try:
            cur.execute('''
                INSERT INTO sessoes (nome_pista, tipo_sessao, total_voltas, clima, 
                                    temperatura_ar, temperatura_pista, porcentagem_chuva,
                                    safety_car_status, flag, velocidade_maxima_geral)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (nome_pista, tipo_sessao, total_voltas, clima, temp_ar, temp_pista, chuva, safety, flag, 0))
            sessao_id_atual = cur.lastrowid
            session_type_atual = getattr(SESSION, "m_session_type", 0)
            execute_with_retry(lambda: conn.commit())
            print(f"✅ Sessão criada: #{sessao_id_atual} | {nome_pista} | {tipo_sessao}")
            await send_or_edit(mensagem, f"✅ Sessão criada: **{nome_pista}** (#{sessao_id_atual})")
        except Exception as e:
            print("❌ Erro ao criar sessão:", e)
        finally:
            conn.close()
        try:
            asyncio.create_task(_monitorar_e_atualizar_nome_sessao(sessao_id_atual, timeout=300, intervalo=1.0))
        except Exception:
            pass

    pit_quant = {}
    tyres_nomes = tyres_dictionnary

    def _norm_tyre(raw):
        if raw is None: return "DESCONHECIDO"
        if isinstance(raw, str):
            s = raw.strip().upper()
            if "SUPER" in s or s == "SS" or "SUPERSOFT" in s: return "SUPERSOFT"
            if "SOFT" in s and "SUPER" not in s: return "SOFT"
            if "MEDIUM" in s or "MEDIO" in s: return "MEDIUM"
            if "HARD" in s: return "HARD"
            if "INTER" in s or "INT" in s: return "INTERMEDIÁRIO"
            if "WET" in s or "CHUVA" in s: return "CHUVA"
            return s
        try:
            return tyres_nomes.get(int(raw), str(raw)).upper()
        except Exception:
            return str(raw)

    while TEMPO_INICIO_VOLTAS:
        try:
            novo_session_type = getattr(SESSION, "m_session_type", 0)
            
            if session_type_atual is not None and novo_session_type != session_type_atual and novo_session_type != 0:
                tipo_antigo = session_dictionary.get(session_type_atual, "Desconhecido")
                tipo_novo = session_dictionary.get(novo_session_type, "Desconhecido")
                print(f"🔄 TROCA DE SESSÃO DETECTADA: {tipo_antigo} → {tipo_novo}")
                
                _tid = getattr(SESSION, "m_track_id", -1)
                nome_pista = get_track_name(_tid)
                if not nome_pista or str(nome_pista).strip() in ("", "Unknown Track", "Desconhecida"):
                    nome_pista = getattr(SESSION, "track_name", None) or getattr(SESSION, "m_track_name", None)
                if not nome_pista or str(nome_pista).strip() in ("", "Unknown Track"):
                    nome_pista = f"Pista ID {_tid}"

                tipo_sessao = tipo_novo
                total_voltas = getattr(SESSION, "m_total_laps", 0) or 0
                clima_val = weather_dictionary.get(getattr(SESSION, "m_weather", 0), "Desconhecido")
                temp_ar = getattr(SESSION, "m_air_temperature", 0)
                temp_pista = getattr(SESSION, "m_track_temperature", 0)
                safety_val = safetyCarStatusDict.get(getattr(SESSION, "m_safety_car_status", 0), "Desconhecido")
                flag_val = obter_bandeira_atual(SESSION)
                chuva_val = 0
                amostras_clima = getattr(SESSION, "m_weatherForecastSamples", getattr(SESSION, "m_weather_forecast_samples", []))
                if len(amostras_clima) > 0:
                    amostra_atual = amostras_clima[0]
                    chuva_val = getattr(amostra_atual, "m_rainPercentage", getattr(amostra_atual, "m_rain_percentage", 0))
                conn_new = db_connect()
                cur_new = conn_new.cursor()
                try:
                    cur_new.execute('''
                        INSERT INTO sessoes (nome_pista, tipo_sessao, total_voltas, clima,
                                            temperatura_ar, temperatura_pista, porcentagem_chuva,
                                            safety_car_status, flag, velocidade_maxima_geral)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ''', (nome_pista, tipo_sessao, total_voltas, clima_val, temp_ar, temp_pista, chuva_val, safety_val, flag_val, 0))
                    sessao_id_atual = cur_new.lastrowid
                    execute_with_retry(lambda: conn_new.commit())
                    print(f"✅ Nova sessão criada: #{sessao_id_atual} | {nome_pista} | {tipo_sessao}")
                    
                    voltas_ja_salvas.clear()
                    ultimo_pneu_por_piloto.clear()
                    pit_quant.clear()
                    
                    try:
                        await send_or_edit(mensagem, f"🔄 Nova sessão detectada: **{tipo_sessao}** em {nome_pista} (#{sessao_id_atual})")
                    except Exception:
                        pass
                except Exception as e:
                    print(f"❌ Erro ao criar nova sessão na troca: {e}")
                finally:
                    conn_new.close()
            
            if novo_session_type != 0:
                session_type_atual = novo_session_type

            jogadores = get_jogadores()
            if not jogadores:
                await asyncio.sleep(1)
                continue

            conn = db_connect()
            cursor = conn.cursor()

            maior_speed_geral = 0
            for j in jogadores:
                speed = getattr(j, 'speed_trap', 0)
                if isinstance(speed, list) and speed:
                    speed = max(speed)
                if isinstance(speed, (int, float)) and speed > maior_speed_geral:
                    maior_speed_geral = speed
            try:
                cursor.execute("UPDATE sessoes SET velocidade_maxima_geral = ? WHERE id = ?", (maior_speed_geral, sessao_id_atual))
            except Exception as e:
                print("Erro update velocidade_maxima_geral:", e)

            try:
                lider = next((j for j in jogadores if getattr(j, "position", None) == 1), jogadores[0])
                volta_referencia = int(
                    getattr(lider, "current_lap_num", getattr(lider, "current_lap", 1)) or 1
                )
            except Exception:
                volta_referencia = 1

            try:
                bandeira_agora = obter_bandeira_atual(SESSION)
                _registrar_evento_bandeira(cursor, conn, sessao_id_atual, bandeira_agora, volta_referencia, estado_bandeira_atual)
            except Exception as e:
                print("Erro no monitor de bandeira:", e)

            try:
                safety_agora = obter_safety_status_atual(SESSION, safetyCarStatusDict)
                _registrar_evento_bandeira(cursor, conn, sessao_id_atual, safety_agora, volta_referencia, estado_safety_atual)
            except Exception as e:
                print("Erro no monitor de safety car:", e)

            for _idx_j, j in enumerate(jogadores):
                nome = getattr(j, 'name', None)
                if not nome:
                    continue
                nome = nome.strip()
                try:
                    if nome not in pit_quant:
                        pit_quant[nome] = 0
                    if getattr(j, 'pit', False):
                        pit_quant[nome] += 1

                    try:
                        _team_name = getattr(j, 'team_name', None) or 'Desconhecido'
                        _team_id   = getattr(j, 'm_team_id', None)
                        cursor.execute(
                            'INSERT OR IGNORE INTO pilotos (sessao_id, nome, numero, posicao, nome_equipe, team_id) VALUES (?, ?, ?, ?, ?, ?)',
                            (sessao_id_atual, nome, getattr(j, 'numero', 0), getattr(j, 'position', 0), _team_name, _team_id)
                        )
                        _grid_pos    = getattr(j, 'grid_position', None)
                        _pos_final   = getattr(j, 'posicao_final', None)
                        cursor.execute(
                            'UPDATE pilotos SET numero = ?, posicao = ?, nome_equipe = ?, team_id = ?, grid_position = ?, posicao_final = ? WHERE sessao_id = ? AND nome = ?',
                            (getattr(j, 'numero', 0), getattr(j, 'position', 0), _team_name, _team_id, _grid_pos, _pos_final, sessao_id_atual, nome)
                        )
                    except Exception as e:
                        print("Erro upsert pilotos:", e)

                    piloto_id = None
                    try:
                        cursor.execute('SELECT id FROM pilotos WHERE sessao_id = ? AND nome = ?', (sessao_id_atual, nome))
                        row = cursor.fetchone()
                        if row:
                            piloto_id = row[0]
                        else:
                            print(f"⚠️ piloto_id não encontrado para {nome}, pulando.")
                            continue
                    except Exception as e:
                        print("Erro ao obter piloto_id:", e)
                        continue

                    todas_voltas = getattr(j, "todas_voltas_setores", []) or []
                    Gas = getattr(j, "fuelRemainingLaps", 0)
                    delta = getattr(j, "delta_to_leader", "—")
                    # velocidade da telemetria = maior velocidade do piloto
                    # na sessao, calculada no app. Sem o app novo, cai para
                    # a velocidade instantanea que o parser entrega.
                    maior_speed = 0
                    try:
                        from painel.app import _VELOCIDADE_MAX as _VM_T
                        maior_speed = _VM_T.get(_idx_j, {}).get('max_sessao', 0) or 0
                    except Exception:
                        maior_speed = 0
                    if not maior_speed:
                        maior_speed = getattr(j, 'speed_trap', 0)
                        if isinstance(maior_speed, list) and maior_speed:
                            maior_speed = max(maior_speed)
                    maior_speed = maior_speed if isinstance(maior_speed, (int, float)) else 0

                    for volta in todas_voltas:
                        num_volta = volta.get('volta') or volta.get('lap') or volta.get('lap_number')
                        if not num_volta or num_volta <= 0:
                            continue
                        chave_volta = (sessao_id_atual, piloto_id, int(num_volta))
                        if voltas_ja_salvas.get(chave_volta) == "complete":
                            continue

                        tempo_raw = (volta.get('tempo_total') or volta.get('tempo') or volta.get('tempo_volta') or volta.get('lap_time'))
                        tempo_total_val = _norm(tempo_raw)

                        s1_val = s2_val = s3_val = None

                        s1 = volta.get('setor1') or volta.get('sector1') or volta.get('sector_1') or volta.get('sectorOne')
                        s2 = volta.get('setor2') or volta.get('sector2') or volta.get('sector_2') or volta.get('sectorTwo')
                        s3 = volta.get('setor3') or volta.get('sector3') or volta.get('sector_3') or volta.get('sectorThree')

                        setores = volta.get('setores') or volta.get('sectors') or volta.get('sector_times') or volta.get('sectors_list')
                        if isinstance(setores, (list, tuple)) and len(setores) >= 3:
                            s1, s2, s3 = setores[0], setores[1], setores[2]

                        sec1_cum = volta.get('sector1_cum') or volta.get('setor1_acum') or volta.get('sector_1_cum')
                        sec2_cum = volta.get('sector2_cum') or volta.get('setor2_acum') or volta.get('sector_2_cum')

                        _maybe_norm = lambda v: _norm(v) if v is not None else None

                        s1_n = _maybe_norm(s1)
                        s2_n = _maybe_norm(s2)
                        s3_n = _maybe_norm(s3)
                        sec1_n = _maybe_norm(sec1_cum)
                        sec2_n = _maybe_norm(sec2_cum)
                        total_n = _norm(volta.get('tempo_total') or volta.get('tempo') or volta.get('lap_time') or volta.get('tempo_volta'))

                        if s1_n is not None and s2_n is not None and s3_n is not None:
                            s1_val, s2_val, s3_val = s1_n, s2_n, s3_n
                        elif sec1_n is not None and sec2_n is not None and total_n is not None:
                            s1_val = sec1_n
                            s2_val = max(0.0, sec2_n - sec1_n)
                            s3_val = max(0.0, total_n - sec2_n)
                        elif sec1_n is not None and total_n is not None and s2_n is None and s3_n is None:
                            remaining = max(0.0, total_n - sec1_n)
                            s1_val = sec1_n
                            s2_val = remaining * 0.5
                            s3_val = remaining * 0.5
                        else:
                            s1_val = s1_n
                            s2_val = s2_n
                            s3_val = s3_n

                        if (tempo_total_val is None
                                and s1_n is None and s2_n is None and s3_n is None
                                and sec1_n is None and sec2_n is None):
                            continue

                        try:
                            try:
                                nv = int(num_volta)
                            except Exception:
                                nv = int(volta.get('volta') or volta.get('lap') or volta.get('lap_number') or 0)

                            cursor.execute(
                                "SELECT id, tempo_volta, setor1, setor2, setor3 FROM voltas WHERE sessao_id=? AND piloto_id=? AND numero_volta=?",
                                (sessao_id_atual, piloto_id, nv)
                            )
                            row = cursor.fetchone()

                            # Maior velocidade da volta, calculada no app
                            _vel_max = None
                            try:
                                from painel.app import _VELOCIDADE_MAX as _VM
                                _reg = _VM.get(_idx_j, {})
                                _vel_max = _reg.get('por_volta', {}).get(nv)
                                if _vel_max is None and _reg.get('volta') == nv:
                                    _vel_max = _reg.get('max_volta_atual')
                            except Exception:
                                _vel_max = None

                            _coalesce = lambda new, old: new if new is not None else old

                            if row:
                                vid, old_tempo, old_s1, old_s2, old_s3 = row
                                merged_s1 = _coalesce(s1_val, old_s1)
                                merged_s2 = _coalesce(s2_val, old_s2)
                                merged_s3 = _coalesce(s3_val, old_s3)
                                merged_tempo = _coalesce(tempo_total_val, old_tempo)
                                if merged_tempo is None and merged_s1 is not None and merged_s2 is not None and merged_s3 is not None:
                                    merged_tempo = merged_s1 + merged_s2 + merged_s3

                                try:
                                    cursor.execute('''
                                        UPDATE voltas
                                        SET tempo_volta = ?, setor1 = ?, setor2 = ?, setor3 = ?,
                                            velocidade_maxima = MAX(COALESCE(velocidade_maxima, 0), COALESCE(?, 0))
                                        WHERE id = ?
                                    ''', (merged_tempo, merged_s1, merged_s2, merged_s3, _vel_max, vid))
                                except Exception as e:
                                    print("Erro update volta:", e)
                            else:
                                try:
                                    cursor.execute('''
                                        INSERT INTO voltas (sessao_id, piloto_id, numero_volta, tempo_volta, setor1, setor2, setor3, posicao, velocidade_maxima)
                                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                                    ''', (sessao_id_atual, piloto_id, nv, tempo_total_val, s1_val, s2_val, s3_val, getattr(j, 'position', None), _vel_max))
                                except Exception as e:
                                    print("Erro insert volta:", e)

                            try:
                                execute_with_retry(lambda: conn.commit())
                                chave_volta = (sessao_id_atual, piloto_id, int(nv))
                                if s1_val is not None and s2_val is not None and s3_val is not None:
                                    voltas_ja_salvas[chave_volta] = "complete"
                                else:
                                    voltas_ja_salvas[chave_volta] = "partial"
                                print("✅ volta salva/atualizada:", chave_volta)
                            except Exception as e:
                                print("commit erro ao salvar volta:", e)
                        except Exception as e:
                            print("Erro ao processar salvar/atualizar volta:", e)

                    # pneus (foto atual)
                    tyre_wear = getattr(j, 'tyre_wear', [0, 0, 0, 0]) or [0, 0, 0, 0]
                    if isinstance(tyre_wear, tuple): tyre_wear = list(tyre_wear)
                    while len(tyre_wear) < 4: tyre_wear.append(0)
                    
                    temp_inner = getattr(j, 'tyres_temp_inner', [0, 0, 0, 0]) or [0, 0, 0, 0]
                    if isinstance(temp_inner, tuple): temp_inner = list(temp_inner)
                    while len(temp_inner) < 4: temp_inner.append(0)
                    
                    temp_surface = getattr(j, 'tyres_temp_surface', [0, 0, 0, 0]) or [0, 0, 0, 0]
                    if isinstance(temp_surface, tuple): temp_surface = list(temp_surface)
                    while len(temp_surface) < 4: temp_surface.append(0)
                    
                    pit_count = pit_quant.get(nome, 0)
                    _composto_raw = getattr(j, 'tyres', 0)
                    
                    if _composto_raw and _composto_raw != 0:
                        # 🆕 Pega os blisters DENTRO do if
                        blisters = getattr(j, 'tyre_blisters', [0, 0, 0, 0]) or [0, 0, 0, 0]
                        if isinstance(blisters, tuple): blisters = list(blisters)
                        while len(blisters) < 4: blisters.append(0)

                        try:
                            cursor.execute('''
                                INSERT OR REPLACE INTO pneus (sessao_id, piloto_id, tipo_pneu, idade_voltas,
                                            desgaste_RL, desgaste_RR, desgaste_FL, desgaste_FR,
                                            blister_rl, blister_rr, blister_fl, blister_fr,
                                            temp_interna_RL, temp_interna_RR, temp_interna_FL, temp_interna_FR,
                                            temp_superficie_RL, temp_superficie_RR, temp_superficie_FL, temp_superficie_FR,
                                            vida_util, tyre_set_data, lap_delta_time, pit_stops, timestamp)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ''', (sessao_id_atual, piloto_id,
                                  tyres_nomes.get(_composto_raw, 'Desconhecido'),
                                  getattr(j, 'tyresAgeLaps', 0),
                                  tyre_wear[0], tyre_wear[1], tyre_wear[2], tyre_wear[3],
                                  blisters[0], blisters[1], blisters[2], blisters[3],
                                  temp_inner[0], temp_inner[1], temp_inner[2], temp_inner[3],
                                  temp_surface[0], temp_surface[1], temp_surface[2], temp_surface[3],
                                  getattr(j, 'tyre_life', 100),
                                  getattr(j, 'tyre_set_data', 0),
                                  getattr(j, 'm_lap_delta_time', 0),
                                  pit_count, time.time()))
                        except Exception as e:
                            print("Erro insert pneus:", e)

                    # danos — snapshot geral
                    try:
                        cursor.execute('''
                            INSERT OR REPLACE INTO danos (sessao_id, piloto_id, delta_to_leader, combustivel_restante,
                                         dano_asa_esquerda, dano_asa_direita, dano_asa_traseira,
                                         dano_assoalho, dano_difusor, dano_sidepods, timestamp)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ''', (sessao_id_atual, piloto_id, str(delta), Gas,
                              getattr(j, 'FrontLeftWingDamage', 0),
                              getattr(j, 'FrontRightWingDamage', 0),
                              getattr(j, 'rearWingDamage', 0),
                              getattr(j, 'floorDamage', 0),
                              getattr(j, 'diffuserDamage', 0),
                              getattr(j, 'sidepodDamage', 0),
                              time.time()))
                    except Exception as e:
                        print("Erro insert danos:", e)

                    # danos_por_volta
                    try:
                        _volta_atual = getattr(j, 'current_lap_num', 0) or 0
                        _volta_dano  = max(1, _volta_atual - 1)
                        _asa_e  = float(getattr(j, 'FrontLeftWingDamage',  0) or 0)
                        _asa_d  = float(getattr(j, 'FrontRightWingDamage', 0) or 0)
                        _asa_t  = float(getattr(j, 'rearWingDamage',       0) or 0)
                        _assoa  = float(getattr(j, 'floorDamage',          0) or 0)
                        _difus  = float(getattr(j, 'diffuserDamage',       0) or 0)
                        _sidep  = float(getattr(j, 'sidepodDamage',        0) or 0)
                        cursor.execute('''
                            INSERT OR REPLACE INTO danos_por_volta
                            (sessao_id, piloto_id, numero_volta,
                             asa_esquerda, asa_direita, asa_traseira,
                             assoalho, difusor, sidepods, timestamp)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ''', (sessao_id_atual, piloto_id, _volta_dano,
                              _asa_e, _asa_d, _asa_t,
                              _assoa, _difus, _sidep,
                              time.time()))
                    except Exception as e:
                        print("Erro insert danos_por_volta:", e)

                    # ultrapassagens
                    try:
                        from Bot.jogadores import JOGADORES as _JOG_U
                        hist = getattr(_JOG_U[0], "historico_ultrapassagens", [])
                        for ev in hist:
                            cursor.execute('''
                                INSERT OR IGNORE INTO ultrapassagens
                                (sessao_id, volta, ultrapassou_nome, ultrapassou_idx,
                                 ultrapassado_nome, ultrapassado_idx,
                                 pos_ultrapassou, pos_ultrapassado, timestamp)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ''', (
                                sessao_id_atual,
                                ev.get("volta", 0),
                                ev.get("ultrapassou_nome", ""),
                                ev.get("ultrapassou_idx", -1),
                                ev.get("ultrapassado_nome", ""),
                                ev.get("ultrapassado_idx", -1),
                                ev.get("pos_ultrapassou", 0),
                                ev.get("pos_ultrapassado", 0),
                                ev.get("timestamp", 0),
                            ))
                        if hist:
                           setattr(_JOG_U[0], "historico_ultrapassagens", [])
                    except Exception as e:
                        print("Erro salvar ultrapassagens:", e)

                    # amostras da melhor volta (grafico de volta comparada)
                    try:
                        _amostras = getattr(j, 'melhor_volta_amostras', None)
                        _tempo_amostra = getattr(j, 'melhor_volta_amostras_tempo', 0)
                        if _amostras and _tempo_amostra:
                            cursor.execute("""CREATE TABLE IF NOT EXISTS volta_amostras (
                                sessao_id INTEGER, piloto_id INTEGER,
                                numero_volta INTEGER, tempo_volta REAL,
                                distancia REAL, velocidade REAL,
                                acelerador REAL, freio REAL, tempo_acumulado REAL,
                                rpm INTEGER, marcha INTEGER, drs INTEGER,
                                bateria REAL, pos_x REAL, pos_z REAL, direcao REAL,
                                UNIQUE(sessao_id, piloto_id, distancia))""")
                            for _col, _tipo in (("rpm", "INTEGER"), ("marcha", "INTEGER"), ("drs", "INTEGER"),
                                 ("bateria", "REAL"), ("pos_x", "REAL"), ("pos_z", "REAL"), ("direcao", "REAL")):
                                _cols = [r[1] for r in cursor.execute("PRAGMA table_info(volta_amostras)")]
                                if _col not in _cols:
                                    cursor.execute(f"ALTER TABLE volta_amostras ADD COLUMN {_col} {_tipo}")
                            _ja = cursor.execute(
                                "SELECT MIN(tempo_volta) FROM volta_amostras WHERE sessao_id=? AND piloto_id=?",
                                (sessao_id_atual, piloto_id)).fetchone()[0]
                            if _ja is None or _tempo_amostra < _ja:
                                cursor.execute(
                                    "DELETE FROM volta_amostras WHERE sessao_id=? AND piloto_id=?",
                                    (sessao_id_atual, piloto_id))
                                cursor.executemany(
                                    """INSERT OR IGNORE INTO volta_amostras
                                       (sessao_id, piloto_id, numero_volta, tempo_volta,
                                        distancia, velocidade, acelerador, freio, tempo_acumulado,
                                        rpm, marcha, drs, bateria, pos_x, pos_z, direcao)
                                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                    [(sessao_id_atual, piloto_id,
                                      getattr(j, 'melhor_volta_amostras_numero', 0),
                                      _tempo_amostra, *a) for a in _amostras])
                    except Exception as e:
                        print("Erro salvar amostras da melhor volta:", e)

                    # telemetria
                    try:
                        _cols = {r[1] for r in cursor.execute("PRAGMA table_info(telemetria)")}
                        _extra = {
                            'rpm': getattr(j, 'rpm', None),
                            'marcha': getattr(j, 'gear', None),
                            'acelerador': getattr(j, 'throttle', None),
                            'freio': getattr(j, 'brake', None),
                        }
                        _extra = {k: v for k, v in _extra.items() if k in _cols}
                        _nomes = ['sessao_id', 'piloto_id', 'velocidade', 'delta_to_leader', 'timestamp'] + list(_extra)
                        _vals = [sessao_id_atual, piloto_id, maior_speed, delta, time.time()] + list(_extra.values())
                        cursor.execute(
                            f"INSERT OR REPLACE INTO telemetria ({', '.join(_nomes)}) "
                            f"VALUES ({', '.join('?' * len(_nomes))})", _vals)
                    except Exception as e:
                        print("Erro insert telemetria:", e)

                    # stints
                    pneu_atual = None
                    desgaste_rl = desgaste_rr = desgaste_fl = desgaste_fr = 0.0
                    current_stint_num = 1
                    idade_volta_atual = 0
                    try:
                        volta_atual = None
                        for a in ("currentLapNum","current_lap","current_lap_num","lap","lap_number"):
                            v = getattr(j, a, None)
                            if v is not None and int(v) > 0:
                                volta_atual = int(v); break
                        if volta_atual is None:
                            ult = getattr(j, "todas_voltas_setores", []) or []
                            if ult:
                                last = ult[-1].get("volta") or ult[-1].get("lap")
                                try: volta_atual = int(last)
                                except: volta_atual = None
                        if volta_atual is None: volta_atual = 1

                        tyre_wear = getattr(j, "tyre_wear", None)
                        if not tyre_wear:
                            tyre_wear = [0, 0, 0, 0]
                        if isinstance(tyre_wear, tuple): tyre_wear = list(tyre_wear)
                        while len(tyre_wear) < 4: tyre_wear.append(0)
                        desgaste_rl, desgaste_rr, desgaste_fl, desgaste_fr = map(float, tyre_wear[:4])
                        idade_volta_atual = int(getattr(j, "tyresAgeLaps", 0) or 0)

                        pneu_atual = _norm_tyre(getattr(j, "tyres", None))

                        if pneu_atual in ("DESCONHECIDO", None, ""):
                            pass
                        else:
                            chave_stint = (sessao_id_atual, piloto_id)

                            cursor.execute('SELECT MAX(stint_numero) FROM pneu_stints WHERE sessao_id = ? AND piloto_id = ?', (sessao_id_atual, piloto_id))
                            row_max = cursor.fetchone()
                            next_stint = (row_max[0] or 0) + 1

                            if chave_stint in ultimo_pneu_por_piloto:
                                current_stint_num = ultimo_pneu_por_piloto[chave_stint]['stint']
                            else:
                                current_stint_num = next_stint

                            piloto_no_pit = getattr(j, 'pit', False)
                            pit_count_atual = getattr(j, 'pit_stops', 0)
                            
                            pneu_mudou = (
                                chave_stint in ultimo_pneu_por_piloto
                                and (
                                    pneu_atual != ultimo_pneu_por_piloto[chave_stint]['pneu']
                                    or pit_count_atual > ultimo_pneu_por_piloto[chave_stint].get('pit_count', 0)
                                )
                                and pneu_atual != "DESCONHECIDO"
                                and not piloto_no_pit
                            )

                            _primeiro_stint_do_piloto = (
                                current_stint_num == 1
                                and chave_stint not in ultimo_pneu_por_piloto
                            )
                            _volta_inicio_stint = 1 if _primeiro_stint_do_piloto else volta_atual

                            if pneu_mudou:
                                prev = ultimo_pneu_por_piloto[chave_stint]
                                fim = max(0, volta_atual - 1)
                                total_prev = max(0, fim - prev['volta_inicio'] + 1)

                                deg_fim = prev.get('desgaste_atual', prev.get('desgaste_inicio', (0,0,0,0)))

                                cursor.execute('SELECT id FROM pneu_stints WHERE sessao_id=? AND piloto_id=? AND stint_numero=?', (sessao_id_atual, piloto_id, prev['stint']))
                                r = cursor.fetchone()
                                if r:
                                    try:
                                        cursor.execute('''
                                            UPDATE pneu_stints
                                            SET volta_fim = ?, total_voltas = ?,
                                                desgaste_fim_rl = ?, desgaste_fim_rr = ?,
                                                desgaste_fim_fl = ?, desgaste_fim_fr = ?
                                            WHERE id = ?
                                        ''', (fim, total_prev, deg_fim[0], deg_fim[1], deg_fim[2], deg_fim[3], r[0]))
                                    except Exception as e:
                                        print("Erro update fechar stint anterior:", e)

                                novo = prev['stint'] + 1
                                try:
                                    cursor.execute('''
                                        INSERT INTO pneu_stints
                                        (sessao_id,piloto_id,piloto_nome,stint_numero,tipo_pneu,volta_inicio,volta_fim,total_voltas,
                                         idade_volta_inicio,desgaste_inicio_rl,desgaste_inicio_rr,desgaste_inicio_fl,desgaste_inicio_fr,
                                         desgaste_fim_rl,desgaste_fim_rr,desgaste_fim_fl,desgaste_fim_fr)
                                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                                    ''', (sessao_id_atual, piloto_id, nome, novo, pneu_atual, volta_atual, volta_atual, 1,
                                          idade_volta_atual, desgaste_rl, desgaste_rr, desgaste_fl, desgaste_fr,
                                          desgaste_rl, desgaste_rr, desgaste_fl, desgaste_fr))
                                    ultimo_pneu_por_piloto[chave_stint] = {
                                        'pneu': pneu_atual,
                                        'volta_inicio': volta_atual,
                                        'stint': novo,
                                        'idade_inicio': idade_volta_atual,
                                        'desgaste_inicio': (desgaste_rl, desgaste_rr, desgaste_fl, desgaste_fr),
                                        'desgaste_atual': (desgaste_rl, desgaste_rr, desgaste_fl, desgaste_fr),
                                        'pit_count': pit_count_atual
                                    }
                                except Exception as e:
                                    print("Erro insert novo stint:", e)

                            else:
                                _pneu_stint_atual = ultimo_pneu_por_piloto.get(chave_stint, {}).get('pneu', None)
                                _pneu_ja_trocou_no_pit = (
                                    _pneu_stint_atual is not None
                                    and pneu_atual != _pneu_stint_atual
                                    and pneu_atual != "DESCONHECIDO"
                                )

                                if _pneu_ja_trocou_no_pit:
                                    pass
                                else:
                                    if chave_stint in ultimo_pneu_por_piloto:
                                        ultimo_pneu_por_piloto[chave_stint]['desgaste_atual'] = (desgaste_rl, desgaste_rr, desgaste_fl, desgaste_fr)

                                    cursor.execute('SELECT id FROM pneu_stints WHERE sessao_id=? AND piloto_id=? AND stint_numero=?', (sessao_id_atual, piloto_id, current_stint_num))
                                    existing = cursor.fetchone()
                                    if existing:
                                        try:
                                            cur_total = max(1, volta_atual - (ultimo_pneu_por_piloto.get(chave_stint, {}).get('volta_inicio', volta_atual)) + 1)
                                        except Exception:
                                            cur_total = 1
                                        try:
                                            cursor.execute('''
                                                UPDATE pneu_stints
                                                SET volta_fim = ?, total_voltas = ?,
                                                    desgaste_fim_rl = ?, desgaste_fim_rr = ?,
                                                    desgaste_fim_fl = ?, desgaste_fim_fr = ?
                                                WHERE id = ?
                                            ''', (volta_atual, cur_total, desgaste_rl, desgaste_rr, desgaste_fl, desgaste_fr, existing[0]))
                                        except Exception as e:
                                            print("Erro update stint existente:", e)
                                    else:
                                        try:
                                            cursor.execute('''
                                                INSERT INTO pneu_stints
                                                (sessao_id,piloto_id,piloto_nome,stint_numero,tipo_pneu,volta_inicio,volta_fim,total_voltas,
                                                 idade_volta_inicio,desgaste_inicio_rl,desgaste_inicio_rr,desgaste_inicio_fl,desgaste_inicio_fr,
                                                 desgaste_fim_rl,desgaste_fim_rr,desgaste_fim_fl,desgaste_fim_fr)
                                                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                                            ''', (sessao_id_atual, piloto_id, nome, current_stint_num, pneu_atual, 
                                                  _volta_inicio_stint, volta_atual, max(1, volta_atual - _volta_inicio_stint + 1),
                                                  idade_volta_atual, desgaste_rl, desgaste_rr, desgaste_fl, desgaste_fr,
                                                  desgaste_rl, desgaste_rr, desgaste_fl, desgaste_fr))
                                        except Exception as e:
                                            print("Erro insert stint:", e)

                                    if chave_stint not in ultimo_pneu_por_piloto:
                                        ultimo_pneu_por_piloto[chave_stint] = {
                                            'pneu': pneu_atual,
                                            'volta_inicio': _volta_inicio_stint,
                                            'stint': current_stint_num,
                                            'idade_inicio': idade_volta_atual,
                                            'desgaste_inicio': (desgaste_rl, desgaste_rr, desgaste_fl, desgaste_fr),
                                            'desgaste_atual': (desgaste_rl, desgaste_rr, desgaste_fl, desgaste_fr),
                                        }
                    except Exception as e:
                        print("Erro stints:", e)

                    # ── pneu_por_volta — desgaste a cada volta concluída ─────────────
                    try:
                        _volta_atual_pv = getattr(j, 'current_lap_num', 0) or 0
                        _volta_pneu  = max(1, _volta_atual_pv - 1)

                        if _volta_pneu > 0 and pneu_atual not in ("DESCONHECIDO", None, ""):
                            _desg_medio = (desgaste_rl + desgaste_rr + desgaste_fl + desgaste_fr) / 4.0

                            cursor.execute('''
                                INSERT OR REPLACE INTO pneu_por_volta
                                (sessao_id, piloto_id, numero_volta, stint_numero, tipo_pneu,
                                 idade_pneu, desgaste_rl, desgaste_rr, desgaste_fl, desgaste_fr,
                                 desgaste_medio, timestamp)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ''', (sessao_id_atual, piloto_id, _volta_pneu,
                                  current_stint_num, pneu_atual,
                                  idade_volta_atual,
                                  desgaste_rl, desgaste_rr, desgaste_fl, desgaste_fr,
                                  _desg_medio, time.time()))
                    except Exception as e:
                        print("Erro insert pneu_por_volta:", e)

                    # 🆕 Salvar Punições (DENTRO DO LOOP DOS PILOTOS)
                    try:
                        hist_pen = getattr(j, "historico_penalidades", [])
                        for p_ev in hist_pen:
                            cursor.execute('''
                                INSERT INTO penalidades
                                (sessao_id, piloto_id, piloto_nome, volta, tipo_id, tipo_str, tempo, timestamp)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ''', (sessao_id_atual, piloto_id, nome,
                                  p_ev.get('volta', 0), p_ev.get('tipo_id', 0),
                                  p_ev.get('tipo_str', '—'), p_ev.get('tempo', 0),
                                  p_ev.get('timestamp', 0)))
                        
                        if hist_pen:
                            j.historico_penalidades = []
                    except Exception as e:
                        print("Erro salvar penalidades:", e)

                except Exception as e:
                    print(f"❌ Erro ao processar piloto {nome}: {e}")
                    continue

            try:
                execute_with_retry(lambda: conn.commit())
            except Exception as e:
                print("❌ Erro ao commitar (após retries):", e)
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

            if len(voltas_ja_salvas) > 20000:
                keys = list(voltas_ja_salvas.keys())
                removed = 0
                for k in keys:
                    if k[0] != sessao_id_atual:
                        del voltas_ja_salvas[k]
                        removed += 1
                        if removed >= 5000:
                            break

            await asyncio.sleep(0.5)

        except Exception as e:
            print("❌ Erro crítico no salvamento:", e)
            import traceback
            traceback.print_exc()
            await asyncio.sleep(2)
            continue

    await send_or_edit(mensagem, f"🏁 Salvamento finalizado! Sessão #{sessao_id_atual}")

@bot.command()
async def parar_salvar(ctx):
    global TEMPO_INICIO_VOLTAS
    TEMPO_INICIO_VOLTAS = False
    await ctx.send("🛑 Envio automático de voltas parado.")
@bot.command()
async def delta(ctx):
    await comando_delta(ctx)
@bot.command()
async def pneusv(ctx,*, piloto: str | None=None):
    await comando_pneusv(ctx, piloto=piloto)
@bot.command()
async def clima(ctx):
    await comando_clima(ctx)
@bot.command()
async def pilotos(ctx):
    await commando_piloto(ctx)
@bot.command()
async def danos(ctx, piloto: str | None=None):
    await comandos_danos(ctx, piloto=piloto)
@bot.command()
async def setup(ctx, piloto: str | None=None):
    await setups(ctx, piloto=piloto)
@bot.command()
async def desgastes(ctx):
    await desgaste(ctx)
@bot.command()
async def ver_fuel(ctx):
    await fuel(ctx)
@bot.command()
async def ver_ers(ctx):
    await ers(ctx)
@bot.command()
async def media_lap(ctx, sessao_id: int | None = None):
   """.media_lap -> usa última sessão
       .media_lap <id> -> usa sessão específica"""
   await comando_media(ctx, sessao_id)
@bot.command(name="listar_sessoes")
async def listar_sessoes(ctx, limit: int = 10):
    """Lista sessões recentes com id para uso no comando .media <id>"""
    await listar_sessoe(ctx, limit=limit)

def salvar_sessao_no_banco(pacote_session):
    import sqlite3
    
    track_id = pacote_session.m_track_id
    nome_pista = get_track_name(track_id)
    total_laps = pacote_session.m_total_laps
    clima = pacote_session.m_weather
    
    conn = sqlite3.connect('f1_telemetry.db')
    cursor = conn.cursor()
    
    cursor.execute('''
    INSERT INTO sessoes (nome_pista, total_voltas, clima, temperatura_ar, temperatura_pista)
    VALUES (?, ?, ?, ?, ?)
    ''', (nome_pista, total_laps, clima, pacote_session.m_air_temperature, pacote_session.m_track_temperature))
    
    conn.commit()
    conn.close()
    
    print(f"✅ Sessão salva: {nome_pista} ({total_laps} voltas)")
def criar_tabela_regras():
    conn = sqlite3.connect('f1_telemetry.db')
    cursor = conn.cursor()
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS regras (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome_arquivo TEXT,
        conteudo TEXT,
        data_upload TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    conn.commit()
    conn.close()

criar_tabela_regras()
def criar_tabela_clips():
    conn = sqlite3.connect('f1_telemetry.db')
    cursor = conn.cursor()
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS clips (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome_arquivo TEXT,
        tamanho_bytes INTEGER,
        duracao_segundos REAL,
        resolucao TEXT,
        formato TEXT,
        caminho_arquivo TEXT,
        analise_ia TEXT,
        data_upload TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    conn.commit()
    conn.close()

criar_tabela_clips()
def criar_tabelas():
    """Cria todas as tabelas necessárias no banco"""
    conn = sqlite3.connect('f1_telemetry.db')
    cursor = conn.cursor()
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS sessoes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome_pista TEXT,
        tipo_sessao TEXT,
        total_voltas INTEGER,
        clima TEXT,
        temperatura_ar REAL,
        temperatura_pista REAL,
        porcentagem_chuva REAL,
        safety_car_status TEXT,
        flag TEXT,
        velocidade_maxima_geral REAL,
        data_hora TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS pilotos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sessao_id INTEGER,
        nome TEXT,
        numero INTEGER,
        posicao INTEGER,
        pneu_atual TEXT,
        idade_pneu INTEGER,
        delta_to_leader TEXT,
        nome_equipe TEXT,
        team_id INTEGER,
        grid_position INTEGER,
        posicao_final INTEGER,
        FOREIGN KEY (sessao_id) REFERENCES sessoes(id),
        UNIQUE(sessao_id, nome)
    )
    ''')
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS voltas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sessao_id INTEGER,
        piloto_id INTEGER,
        numero_volta INTEGER,
        tempo_volta REAL,
        setor1 REAL,
        setor2 REAL,
        setor3 REAL,
        FOREIGN KEY (sessao_id) REFERENCES sessoes(id),
        FOREIGN KEY (piloto_id) REFERENCES pilotos(id),
        UNIQUE(sessao_id, piloto_id, numero_volta)
    )
    ''')
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS pneus (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sessao_id INTEGER,
        piloto_id INTEGER,
        tipo_pneu TEXT,
        idade_voltas INTEGER,
        desgaste_RL REAL,
        desgaste_RR REAL,
        desgaste_FL REAL,
        desgaste_FR REAL,
        temp_interna_RL REAL,
        temp_interna_RR REAL,
        temp_interna_FL REAL,
        temp_interna_FR REAL,
        temp_superficie_RL REAL,
        temp_superficie_RR REAL,
        temp_superficie_FL REAL,
        temp_superficie_FR REAL,
        vida_util REAL,
        tyre_set_data INTEGER,
        lap_delta_time REAL,
        pit_stops INTEGER,
        timestamp REAL,
        FOREIGN KEY (sessao_id) REFERENCES sessoes(id),
        FOREIGN KEY (piloto_id) REFERENCES pilotos(id),
        UNIQUE(sessao_id, piloto_id)
    )
    ''')
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS danos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sessao_id INTEGER,
        piloto_id INTEGER,
        delta_to_leader TEXT,
        combustivel_restante REAL,
        dano_asa_esquerda REAL,
        dano_asa_direita REAL,
        dano_asa_traseira REAL,
        dano_assoalho REAL,
        dano_difusor REAL,
        dano_sidepods REAL,
        timestamp REAL,
        FOREIGN KEY (sessao_id) REFERENCES sessoes(id),
        FOREIGN KEY (piloto_id) REFERENCES pilotos(id),
        UNIQUE(sessao_id, piloto_id)
    )
    ''')
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS telemetria (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sessao_id INTEGER,
        piloto_id INTEGER,
        velocidade REAL,
        delta_to_leader REAL,
        timestamp REAL,
        FOREIGN KEY (sessao_id) REFERENCES sessoes(id),
        FOREIGN KEY (piloto_id) REFERENCES pilotos(id),
        UNIQUE(sessao_id, piloto_id)
    )
    ''')
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS pneu_stints (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sessao_id INTEGER,
        piloto_id INTEGER,
        piloto_nome TEXT,
        stint_numero INTEGER,
        tipo_pneu TEXT,
        composto_real INTEGER,
        volta_inicio INTEGER,
        volta_fim INTEGER,
        total_voltas INTEGER,
        idade_volta_inicio INTEGER,
        desgaste_inicio_rl REAL, desgaste_inicio_rr REAL,
        desgaste_inicio_fl REAL, desgaste_inicio_fr REAL,
        desgaste_fim_rl REAL, desgaste_fim_rr REAL,
        desgaste_fim_fl REAL, desgaste_fim_fr REAL,
        FOREIGN KEY (sessao_id) REFERENCES sessoes(id),
        FOREIGN KEY (piloto_id) REFERENCES pilotos(id),
        UNIQUE(sessao_id, piloto_id, stint_numero)
    )
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS ultrapassagens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sessao_id INTEGER,
        volta INTEGER,
        ultrapassou_nome TEXT,
        ultrapassou_idx INTEGER,
        ultrapassado_nome TEXT,
        ultrapassado_idx INTEGER,
        pos_ultrapassou INTEGER,
        pos_ultrapassado INTEGER,
        timestamp REAL,
        FOREIGN KEY (sessao_id) REFERENCES sessoes(id)
    )
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS danos_por_volta (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sessao_id INTEGER NOT NULL,
        piloto_id INTEGER NOT NULL,
        numero_volta INTEGER NOT NULL,
        asa_esquerda REAL DEFAULT 0,
        asa_direita  REAL DEFAULT 0,
        asa_traseira REAL DEFAULT 0,
        assoalho     REAL DEFAULT 0,
        difusor      REAL DEFAULT 0,
        sidepods     REAL DEFAULT 0,
        timestamp    REAL,
        FOREIGN KEY (sessao_id) REFERENCES sessoes(id),
        FOREIGN KEY (piloto_id) REFERENCES pilotos(id),
        UNIQUE(sessao_id, piloto_id, numero_volta)
    )
    ''')

    # 🆕 pneu_por_volta — desgaste do pneu a cada volta concluída
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS pneu_por_volta (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sessao_id    INTEGER NOT NULL,
        piloto_id    INTEGER NOT NULL,
        numero_volta INTEGER NOT NULL,
        stint_numero INTEGER,
        tipo_pneu    TEXT,
        idade_pneu   INTEGER,
        desgaste_rl  REAL DEFAULT 0,
        desgaste_rr  REAL DEFAULT 0,
        desgaste_fl  REAL DEFAULT 0,
        desgaste_fr  REAL DEFAULT 0,
        desgaste_medio REAL DEFAULT 0,
        timestamp    REAL,
        FOREIGN KEY (sessao_id) REFERENCES sessoes(id),
        FOREIGN KEY (piloto_id) REFERENCES pilotos(id),
        UNIQUE(sessao_id, piloto_id, numero_volta)
    )
    ''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS penalidades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sessao_id INTEGER,
        piloto_id INTEGER,
        piloto_nome TEXT,
        volta INTEGER,
        tipo_id INTEGER,
        tipo_str TEXT,
        tempo REAL,
        timestamp REAL,
        FOREIGN KEY (sessao_id) REFERENCES sessoes(id)
    )
    ''')
    conn.commit()
    conn.close()

def migrar_voltas_posicao():
    """Adiciona coluna posicao em voltas se nao existir."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute('PRAGMA table_info(voltas)')
        cols = [r[1] for r in cur.fetchall()]
        if 'posicao' not in cols:
            cur.execute('ALTER TABLE voltas ADD COLUMN posicao INTEGER')
            print('Migration: posicao adicionada em voltas')
        if 'velocidade_maxima' not in cols:
            cur.execute('ALTER TABLE voltas ADD COLUMN velocidade_maxima REAL')
            print('Migration: velocidade_maxima adicionada em voltas')
        conn.commit(); conn.close()
    except Exception as e:
        print(f'Erro migrar_voltas_posicao: {e}')

def migrar_pilotos_campos():
    """Adiciona grid_position, posicao_final e colunas de equipe em pilotos se nao existirem."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute('PRAGMA table_info(pilotos)')
        cols = [r[1] for r in cur.fetchall()]
        novos = {
            'nome_equipe':   'TEXT',
            'team_id':       'INTEGER',
            'grid_position': 'INTEGER',
            'posicao_final': 'INTEGER',
        }
        for col, tipo in novos.items():
            if col not in cols:
                cur.execute(f'ALTER TABLE pilotos ADD COLUMN {col} {tipo}')
                print(f'Migration: {col} adicionada em pilotos')
        conn.commit(); conn.close()
    except Exception as e:
        print(f'Erro migrar_pilotos_campos: {e}')

def migrar_pilotos_equipe():
    """Adiciona nome_equipe e team_id em pilotos se nao existirem."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute('PRAGMA table_info(pilotos)')
        cols = [r[1] for r in cur.fetchall()]
        if 'nome_equipe' not in cols:
            cur.execute('ALTER TABLE pilotos ADD COLUMN nome_equipe TEXT')
            print('Migration: nome_equipe adicionada')
        if 'team_id' not in cols:
            cur.execute('ALTER TABLE pilotos ADD COLUMN team_id INTEGER')
            print('Migration: team_id adicionada')
        conn.commit(); conn.close()
    except Exception as e:
        print(f'Erro migrar_pilotos_equipe: {e}')

criar_tabelas()
migrar_voltas_posicao()
migrar_pilotos_campos()

def migrar_ultrapassagens():
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='ultrapassagens'")
        if not cur.fetchone():
            cur.execute('''CREATE TABLE ultrapassagens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sessao_id INTEGER, volta INTEGER,
                ultrapassou_nome TEXT, ultrapassou_idx INTEGER,
                ultrapassado_nome TEXT, ultrapassado_idx INTEGER,
                pos_ultrapassou INTEGER, pos_ultrapassado INTEGER,
                timestamp REAL)''')
            print("Migration: tabela ultrapassagens criada")
        conn.commit(); conn.close()
    except Exception as e:
        print(f'Erro migrar_ultrapassagens: {e}')

migrar_ultrapassagens()
criar_tabela_regras()
criar_tabela_clips()

def migrar_danos_por_volta():
    """Cria tabela danos_por_volta se não existir."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute('''
            CREATE TABLE IF NOT EXISTS danos_por_volta (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sessao_id INTEGER NOT NULL,
                piloto_id INTEGER NOT NULL,
                numero_volta INTEGER NOT NULL,
                asa_esquerda REAL DEFAULT 0,
                asa_direita  REAL DEFAULT 0,
                asa_traseira REAL DEFAULT 0,
                assoalho     REAL DEFAULT 0,
                difusor      REAL DEFAULT 0,
                sidepods     REAL DEFAULT 0,
                timestamp    REAL,
                FOREIGN KEY (sessao_id) REFERENCES sessoes(id),
                FOREIGN KEY (piloto_id) REFERENCES pilotos(id),
                UNIQUE(sessao_id, piloto_id, numero_volta)
            )
        ''')
        conn.commit(); conn.close()
        print("✅ Tabela danos_por_volta pronta.")
    except Exception as e:
        print(f"Erro migrar_danos_por_volta: {e}")

migrar_danos_por_volta()

def migrar_bandeiras():
    """
    Cria a tabela 'bandeiras' se não existir.
    """
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute('''
            CREATE TABLE IF NOT EXISTS bandeiras (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sessao_id INTEGER NOT NULL,
                tipo TEXT NOT NULL,
                volta_inicio INTEGER NOT NULL,
                volta_fim INTEGER,
                carro_idx INTEGER,
                carro_nome TEXT,
                timestamp REAL,
                FOREIGN KEY (sessao_id) REFERENCES sessoes(id)
            )
        ''')
        conn.commit(); conn.close()
        print("✅ Tabela bandeiras pronta.")
    except Exception as e:
        print(f"Erro migrar_bandeiras: {e}")

migrar_bandeiras()
def migrar_blisters():
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute('PRAGMA table_info(pneus)')
        cols = [r[1] for r in cur.fetchall()]
        
        novos = {
            'blister_rl': 'REAL DEFAULT 0',
            'blister_rr': 'REAL DEFAULT 0',
            'blister_fl': 'REAL DEFAULT 0',
            'blister_fr': 'REAL DEFAULT 0'
        }
        for col, tipo in novos.items():
            if col not in cols:
                cur.execute(f'ALTER TABLE pneus ADD COLUMN {col} {tipo}')
                print(f'Migration: {col} adicionada em pneus')
        conn.commit(); conn.close()
    except Exception as e:
        print(f'Erro migrar_blisters: {e}')

migrar_blisters() # Chame essa função logo após criar_tabelas()
# 🆕 Controle de estado atual de bandeira/safety car por sessão
estado_bandeira_atual = {}
estado_safety_atual = {}

def obter_bandeira_atual(session):
    zonas = getattr(session, "m_marshalZones", getattr(session, "m_marshal_zones", []))
    if len(zonas) > 0:
        zona_atual = zonas[0]
        flag_id = getattr(zona_atual, "m_zoneFlag", getattr(zona_atual, "m_zone_flag", -1))
        return {1: "Verde", 2: "Azul", 3: "Amarela", 4: "Vermelha"}.get(flag_id, "Verde")
    return "Verde"

def obter_safety_status_atual(session, safety_dict):
    status_id = getattr(session, "m_safety_car_status", getattr(session, "m_safetyCarStatus", 0))
    return safety_dict.get(status_id, "Nenhum")

def _registrar_evento_bandeira(cursor, conn, sessao_id, tipo_novo, volta_referencia, estado_dict):
    estado_ant = estado_dict.get(sessao_id)
    if estado_ant is not None and estado_ant["tipo"] == tipo_novo:
        return

    if estado_ant is not None:
        try:
            volta_fim = max(volta_referencia - 1, estado_ant["volta_inicio"])
            cursor.execute("UPDATE bandeiras SET volta_fim = ? WHERE id = ?", (volta_fim, estado_ant["registro_id"]))
        except Exception as e:
            print(f"Erro ao fechar registro de bandeira ({tipo_novo}):", e)

    try:
        cursor.execute(
            '''INSERT INTO bandeiras (sessao_id, tipo, volta_inicio, volta_fim, carro_idx, carro_nome, timestamp)
               VALUES (?, ?, ?, ?, ?, ?, ?)''',
            (sessao_id, tipo_novo, volta_referencia, None, None, None, time.time())
        )
        novo_id = cursor.lastrowid
        estado_dict[sessao_id] = {"tipo": tipo_novo, "registro_id": novo_id, "volta_inicio": volta_referencia}
        execute_with_retry(lambda: conn.commit())
    except Exception as e:
        print(f"Erro ao inserir registro de bandeira ({tipo_novo}):", e)

async def _monitorar_e_atualizar_nome_sessao(sessao_id, timeout=300, intervalo=1.0):
    """Aguarda SESSION.track_name / m_track_id e atualiza sessoes.nome_pista quando disponível."""
    from Bot.Session import SESSION
    waited = 0
    last_written = None
    while waited < timeout:
        nome_pista_raw = getattr(SESSION, "track_name", None) or getattr(SESSION, "m_track_name", None)
        track_id = getattr(SESSION, "m_track_id", -1)
        nome = None
        if track_id not in (None, -1):
            nome = get_track_name(track_id)
        if not nome:
            nome = nome_pista_raw
        if nome and nome not in ("", "Unknown Track", "Desconhecido"):
            if nome != last_written:
                try:
                    conn = sqlite3.connect('f1_telemetry.db')
                    cur = conn.cursor()
                    cur.execute("UPDATE sessoes SET nome_pista = ? WHERE id = ?", (nome, sessao_id))
                    conn.commit()
                    conn.close()
                    print(f"✅ Sessão #{sessao_id} atualizada para: {nome}")
                    last_written = nome
                except Exception as e:
                    print("Erro ao atualizar nome de sessão:", e)
            break
        await asyncio.sleep(intervalo)
        waited += intervalo


_cloudflared_proc = None
url = None

def _start_cloudflared(port=5000, cloudflared_path="cloudflared"):
    global _cloudflared_proc

    if not shutil.which(cloudflared_path):
        raise FileNotFoundError(f"cloudflared não encontrado em: {cloudflared_path}")

    cmd = [cloudflared_path, "tunnel", "--url", f"http://localhost:{port}"]
    _cloudflared_proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1
    )

    public = None
    logs = []
    start = time.time()
    url_regex = r"https://[a-zA-Z0-9\-]+\.trycloudflare\.com"

    while True:
        if _cloudflared_proc.stdout is None:
            break
        line = _cloudflared_proc.stdout.readline()
        if line:
            logs.append(line)
            print("[cloudflared]", line.strip())
            match = re.search(url_regex, line)
            if match:
                public = match.group(0)
                break

        if public or (time.time() - start) > 10:
            break

    if not public:
        print("⚠️ Não detectei o URL público automaticamente. Verifique manualmente o output do cloudflared acima.")
        print("🔍 Logs completos:")
        print("".join(logs))

    return _cloudflared_proc, public

def _stop_cloudflared():
    global _cloudflared_proc
    try:
        if _cloudflared_proc:
            print("Encerrando cloudflared...")
            _cloudflared_proc.terminate()
            try:
                _cloudflared_proc.wait(timeout=3)
            except Exception:
                _cloudflared_proc.kill()
    except Exception as e:
        print("Erro ao encerrar cloudflared:", e)
    finally:
        _cloudflared_proc = None

def iniciar_painel_e_cloudflared():
    from painel.app import app
    global url

    cloudflared_path = "cloudflared"

    try:
        proc, url = _start_cloudflared(port=5000, cloudflared_path=cloudflared_path)
        if url:
            print(f"✅ Tunnel criado: {url}")
        else:
            print("⚠️ Não foi possível detectar URL do cloudflared automaticamente.")
        app.run(host="0.0.0.0", port=5000, use_reloader=False)
    except Exception as e:
        print("❌ Erro ao iniciar painel/cloudflared:", e)
    finally:
        _stop_cloudflared()

@bot.command()
async def painel(ctx):
    if not url:
        await ctx.send("❌ O painel ainda não está disponível. Tente novamente em alguns segundos.")
        return
    await ctx.send(f"🔗 Painel disponível dos graficos estão em: {url}/")
try:
    import Server_20 as ws_server
except Exception :
    ws_server = None
@bot.command()
async def live_painel(ctx):
     if not url:
        await ctx.send("❌ O painel ainda não está disponível. Tente novamente em alguns segundos.")
        return
     await ctx.send(f"🔗 Painel disponível ver a corrida: {url}/painel")
try:
    import Server_20 as ws_server
except Exception :
    ws_server = None
@bot.command()
async def live_pneus(ctx):
     if not url:
        await ctx.send("❌ O painel ainda não está disponível. Tente novamente em alguns segundos.")
        return
     await ctx.send(f"🔗 Painel disponível ver a corrida: {url}/tyres")
try:
    import Server_20 as ws_server
except Exception :
    ws_server = None
@bot.command()
async def live_mapa(ctx):
     if not url:
        await ctx.send("❌ O painel ainda não está disponível. Tente novamente em alguns segundos.")
        return
     await ctx.send(f"🔗 Painel disponível ver a corrida: {url}/mapa")
try:
    import Server_20 as ws_server
except Exception :
    ws_server = None
@bot.command()
async def setup_compare(ctx):
    if not url:
        await ctx.send("❌ O painel ainda não está disponível. Tente novamente em alguns segundos.")
        return
    await ctx.send(f"🔗 Painel disponível ver a corrida: {url}/setup_comparison")
try:
    import Server_20 as ws_server
except Exception :
    ws_server = None
@bot.command()
async def drive_compare(ctx):
    if not url:
        await ctx.send("❌ O painel ainda não está disponível. Tente novamente em alguns segundos.")
        return
    await ctx.send(f"🔗 Painel disponível ver a corrida: {url}/Comparar")
try:
    import Server_20 as ws_server
except Exception :
    ws_server = None
@bot.command()
async def painel2(ctx):
    if not url:
        await ctx.send("❌ O painel ainda não está disponível. Tente novamente em alguns segundos.")
        return
    await ctx.send(f"🔗 Painel disponível dos graficos estão em: {url}/race_positions")
try:
    import Server_20 as ws_server
except Exception :
    ws_server = None
@bot.command()
async def painel3(ctx):
    if not url:
        await ctx.send("❌ O painel ainda não está disponível. Tente novamente em alguns segundos.")
        return
    await ctx.send(f"🔗 Painel disponível dos graficos estão em: {url}/surpresa")
try:
    import Server_20 as ws_server
except Exception :
    ws_server = None

# ═══════════════════════════════════════════════════════════════
# 🔍 MONITOR DE PISTAS
# ═══════════════════════════════════════════════════════════════
_PISTAS_JSON = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "track_ids_descobertos.json")

def _carregar_pistas_descobertas():
    if os.path.exists(_PISTAS_JSON):
        try:
            with open(_PISTAS_JSON, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def _salvar_pistas_descobertas(dados):
    try:
        with open(_PISTAS_JSON, "w", encoding="utf-8") as f:
            json.dump(dados, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"⚠️ não consegui salvar track_ids_descobertos.json: {e}")

def monitor_de_pistas():
    pistas_descobertas = _carregar_pistas_descobertas()
    ultimo_id = None
    ja_avisou_espera = False

    print(f"🔍 Monitor de pistas iniciado ({len(pistas_descobertas)} já conhecidas)")

    while True:
        try:
            from Bot.Session import SESSION
            from utils.dictionnaries import track_dictionary

            tid   = getattr(SESSION, 'm_track_id', None)
            tname = getattr(SESSION, 'track_name', None)
            tlen  = getattr(SESSION, 'm_track_length', None)

            if tid is None or tid == -1 or (not tname and not tlen):
                if not ja_avisou_espera:
                    print("🔍 Monitor de pistas: aguardando SESSION (abre o jogo pra começar)...")
                    ja_avisou_espera = True
                time.sleep(3)
                continue
            ja_avisou_espera = False

            if tid != ultimo_id:
                ultimo_id = tid
                dict_entry = track_dictionary.get(tid)
                dict_nome  = dict_entry[0] if dict_entry else "?"
                bate = "✅" if dict_nome.lower() in str(tname or "").lower() else "⚠️"

                print(f"🏁 PISTA DETECTADA:")
                print(f"   ID do jogo:    {tid}")
                print(f"   Nome do jogo:  {tname}")
                print(f"   Nome no dict:  {dict_nome}  {bate}")
                print(f"   Comprimento:   {tlen} m")

                pistas_descobertas[str(tid)] = {
                    "id":            tid,
                    "nome_jogo":     tname,
                    "nome_dict":     dict_nome,
                    "comprimento":   tlen,
                    "bate_com_dict": bate == "✅",
                }
                _salvar_pistas_descobertas(pistas_descobertas)

        except Exception:
            pass

        time.sleep(3)


if __name__ == "__main__":
    import threading

    if ws_server:
        threading.Thread(
            target=ws_server.run,
            kwargs={"host": "0.0.0.0", "port": 6789},
            daemon=True
        ).start()

    from Bot.parser2025 import start_udp_listener
    threading.Thread(target=start_udp_listener, daemon=True).start()

    threading.Thread(target=iniciar_painel_e_cloudflared, daemon=True).start()

    threading.Thread(target=monitor_de_pistas, daemon=True).start()

