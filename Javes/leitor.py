"""
Javes/leitor.py

Escuta os pacotes UDP que o jogo envia, numa thread separada, sem travar
o resto do programa. Pacote curto/invalido e descartado e contado como
erro -- nunca derruba o leitor.

Este arquivo NAO decodifica a telemetria inteira. Quem decodifica continua
sendo o Bot/parser2025.py. O leitor so:
  1. recebe o pacote bruto;
  2. confere se ele tem pelo menos o tamanho do cabecalho;
  3. entrega os bytes para a funcao `ao_receber`, se uma for passada;
  4. mantem contadores para a rota /api/javes/status usar depois.

IMPORTANTE: so um programa pode escutar a porta 20777 por vez.
Se o main.py (que ja roda o start_udp_listener) estiver aberto, este
leitor nao consegue abrir a porta -- e isso e de proposito, para um nao
roubar pacote do outro.

Teste sozinho, com o main.py FECHADO, a partir da raiz do projeto:
    python -m Javes.leitor

Uso dentro de outro programa:
    from Javes.leitor import LeitorUDP

    def processar(dados, cabecalho, endereco):
        print(cabecalho["packet_id"], len(dados))

    leitor = LeitorUDP(ao_receber=processar)
    leitor.iniciar()
    print(leitor.status())
    leitor.parar()
"""

import socket
import struct
import threading
import time
from collections import deque

# Reaproveita o cabecalho que o seu parser ja define. Se o import falhar
# (por exemplo, rodando o arquivo solto fora do projeto), usa o tamanho
# conhecido do cabecalho e le os campos basicos na mao.
try:
    import ctypes

    from Bot.parser2025 import PacketHeader

    TAMANHO_CABECALHO = ctypes.sizeof(PacketHeader)
except Exception:  # pragma: no cover - caminho de reserva
    PacketHeader = None
    TAMANHO_CABECALHO = 29


def _ler_cabecalho(dados):
    """Extrai os campos basicos do cabecalho, ou None se for curto demais."""
    if len(dados) < TAMANHO_CABECALHO:
        return None

    if PacketHeader is not None:
        cabecalho = PacketHeader.from_buffer_copy(dados)
        return {
            "packet_format": cabecalho.m_packet_format,
            "packet_id": cabecalho.m_packet_id,
            "session_uid": cabecalho.m_session_uid,
            "session_time": cabecalho.m_session_time,
            "player_car_index": cabecalho.m_player_car_index,
        }

    # Reserva: formato (2 bytes) no inicio, packet_id no byte 6.
    return {
        "packet_format": struct.unpack_from("<H", dados, 0)[0],
        "packet_id": dados[6],
        "session_uid": struct.unpack_from("<Q", dados, 7)[0],
        "session_time": struct.unpack_from("<f", dados, 15)[0],
        "player_car_index": dados[27],
    }


class LeitorUDP:
    """Escuta UDP em thread separada e conta o que chega."""

    def __init__(self, host="0.0.0.0", porta=20777, ao_receber=None):
        self.host = host
        self.porta = porta
        self.ao_receber = ao_receber

        self._socket: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._parar = threading.Event()
        self._trava = threading.Lock()

        self._recebidos = 0
        self._invalidos = 0
        self._erros_callback = 0
        self._bytes_recebidos = 0
        self._ultimo_pacote_em = None  # time.monotonic()
        self._ultimo_packet_id = None
        self._ultimo_formato = None
        self._ultimo_erro = None
        self._horarios = deque()  # horarios dos ultimos pacotes (para pacotes/s)

    # ------------------------------------------------------------------
    def iniciar(self):
        """Abre a porta e comeca a escutar. Retorna False se ja estava rodando."""
        if self._thread is not None and self._thread.is_alive():
            return False

        self._parar.clear()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind((self.host, self.porta))
        except OSError as erro:
            sock.close()
            raise OSError(
                f"Nao consegui abrir a porta UDP {self.porta}: {erro}. "
                "Provavelmente outro programa ja esta escutando nela "
                "(o main.py, por exemplo). Feche ele ou use outra porta."
            ) from erro

        # Timeout curto para a thread perceber o pedido de parada.
        sock.settimeout(0.5)
        self._socket = sock
        self._thread = threading.Thread(
            target=self._escutar, name="javes-leitor-udp", daemon=True
        )
        self._thread.start()
        return True

    def parar(self):
        """Para de escutar e libera a porta."""
        self._parar.set()
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
            self._socket = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    # ------------------------------------------------------------------
    def _escutar(self):
        sock = self._socket
        if sock is None:
            return
        while not self._parar.is_set():
            try:
                dados, endereco = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError as erro:
                if self._parar.is_set():
                    break
                with self._trava:
                    self._invalidos += 1
                    self._ultimo_erro = f"erro de socket: {erro}"
                time.sleep(0.1)  # evita loop girando sem parar
                continue

            cabecalho = _ler_cabecalho(dados)
            agora = time.monotonic()

            with self._trava:
                if cabecalho is None:
                    self._invalidos += 1
                    self._ultimo_erro = (
                        f"pacote curto demais: {len(dados)} bytes "
                        f"(minimo {TAMANHO_CABECALHO})"
                    )
                    continue

                self._recebidos += 1
                self._bytes_recebidos += len(dados)
                self._ultimo_pacote_em = agora
                self._ultimo_packet_id = cabecalho["packet_id"]
                self._ultimo_formato = cabecalho["packet_format"]
                self._horarios.append(agora)
                while self._horarios and agora - self._horarios[0] > 5:
                    self._horarios.popleft()

            # O callback roda NESTA thread: ele precisa ser rapido.
            # Se a analise for pesada, coloque o pacote numa fila e
            # processe em outra thread, senao pacotes se perdem.
            if self.ao_receber is not None:
                try:
                    self.ao_receber(dados, cabecalho, endereco)
                except Exception as erro:  # erro do callback nao mata o leitor
                    with self._trava:
                        self._erros_callback += 1
                        self._ultimo_erro = f"erro no callback: {erro!r}"

    # ------------------------------------------------------------------
    def status(self):
        """Retrato do leitor, pronto para virar JSON na API."""
        agora = time.monotonic()
        with self._trava:
            if self._ultimo_pacote_em is None:
                desde_ultimo = None
            else:
                desde_ultimo = round(agora - self._ultimo_pacote_em, 3)

            recentes = [t for t in self._horarios if agora - t <= 5]
            if len(recentes) >= 2:
                janela = max(1.0, min(5.0, agora - recentes[0]))
                pacotes_por_segundo = round(len(recentes) / janela, 1)
            else:
                pacotes_por_segundo = 0.0

            return {
                "rodando": self._thread is not None and self._thread.is_alive(),
                "host": self.host,
                "porta": self.porta,
                # "conectado" = chegou pacote nos ultimos 2 segundos
                "conectado": desde_ultimo is not None and desde_ultimo <= 2,
                "pacotes_recebidos": self._recebidos,
                "pacotes_invalidos": self._invalidos,
                "erros_callback": self._erros_callback,
                "bytes_recebidos": self._bytes_recebidos,
                "pacotes_por_segundo": pacotes_por_segundo,
                "segundos_desde_ultimo_pacote": desde_ultimo,
                "ultimo_packet_id": self._ultimo_packet_id,
                "ultimo_formato": self._ultimo_formato,
                "ultimo_erro": self._ultimo_erro,
            }


if __name__ == "__main__":
    leitor = LeitorUDP()
    try:
        leitor.iniciar()
    except OSError as erro:
        print(erro)
        raise SystemExit(1)

    print(f"Escutando UDP em {leitor.host}:{leitor.porta} (Ctrl+C para parar)")
    print("Se nada chegar: confira no jogo se a telemetria UDP esta ligada,")
    print("apontando para o IP deste PC, nesta porta, e com o main.py fechado.")

    try:
        while True:
            time.sleep(1)
            s = leitor.status()
            print(
                f"conectado={s['conectado']} "
                f"pacotes={s['pacotes_recebidos']} "
                f"invalidos={s['pacotes_invalidos']} "
                f"pacotes/s={s['pacotes_por_segundo']} "
                f"ultimo_packet_id={s['ultimo_packet_id']} "
                f"formato={s['ultimo_formato']}"
            )
    except KeyboardInterrupt:
        print("\nParando...")
    finally:
        leitor.parar()
