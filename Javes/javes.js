/*
 * Javes/paginas/javes.js
 *
 * Camada da Javes por cima das paginas que ja existem (painel.html e
 * mapa.html). Nao substitui nada: as paginas continuam buscando os dados
 * do jeito delas, e este script adiciona uma caixinha de insights do
 * engenheiro no canto da tela, lendo /api/javes/stream.
 *
 * Como ligar (uma linha em cada pagina, antes do </body>):
 *   painel.html:  <script src="/javes/static/javes.js" data-pagina="painel"></script>
 *   mapa.html:    <script src="/javes/static/javes.js" data-pagina="mapa"></script>
 *
 * Pre-requisito: o blueprint da Javes registrado no painel/app.py
 * (from Javes.api import javes_bp; app.register_blueprint(javes_bp)).
 *
 * As regras de insight daqui sao a versao 1, simples e deterministicas.
 * Quando o analisador.py existir, a inteligencia muda para o servidor e
 * esta pagina passa a so mostrar o que ele mandar.
 */
(function () {
  "use strict";
  if (window.JavesInsights) return; // nao ligar duas vezes na mesma pagina

  var script = document.currentScript;
  var pagina = (script && script.dataset.pagina) || "painel";
  var apiBase = (script && script.dataset.apiBase) || "";
  var ultimoEstado = null;
  var ultimosInsights = [];
  var ultimaRenderizacao = 0;
  var assinaturaAnterior = "";

  // ------------------------------------------------------------------
  // Visual (prefixo javes- para nao colidir com o CSS das paginas)
  // ------------------------------------------------------------------
  var estilo = document.createElement("style");
  estilo.textContent = [
    ".javes-caixa{position:fixed;right:16px;bottom:16px;z-index:9999;width:min(370px,calc(100vw - 32px));",
    "background:rgba(13,13,20,.94);color:#f2f2f5;border:1px solid #2b2b3a;border-top:3px solid #e10600;",
    "border-radius:14px;box-shadow:0 18px 50px rgba(0,0,0,.55);font-family:'Titillium Web','Segoe UI',Arial,sans-serif;",
    "font-variant-numeric:tabular-nums;overflow:hidden}",
    ".javes-topo{display:flex;align-items:center;gap:9px;padding:11px 14px;border-bottom:1px solid #23232f}",
    ".javes-logo{font-weight:900;letter-spacing:2px;font-size:17px}.javes-logo span{color:#e10600}",
    ".javes-pagina{color:#9a9aad;font-size:11px;font-weight:800;letter-spacing:2px;text-transform:uppercase}",
    ".javes-status{margin-left:auto;display:flex;align-items:center;gap:7px;color:#c9c9d6;font-size:12px;font-weight:700}",
    ".javes-ponto{width:10px;height:10px;border-radius:50%;background:#ff8c00;box-shadow:0 0 9px #ff8c00}",
    ".javes-ponto.ok{background:#2ecc71;box-shadow:0 0 9px #2ecc71}",
    ".javes-ponto.erro{background:#e10600;box-shadow:0 0 9px #e10600}",
    ".javes-botao{background:#1b1b26;color:#f2f2f5;border:1px solid #2b2b3a;border-radius:7px;",
    "width:28px;height:28px;font-weight:900;cursor:pointer;line-height:1}",
    ".javes-lista{max-height:46vh;overflow:auto;padding:8px}",
    ".javes-item{border-left:4px solid #3a3a4d;background:#171722;border-radius:9px;padding:9px 11px;margin:6px 2px}",
    ".javes-item.critico{border-left-color:#e10600}.javes-item.atencao{border-left-color:#ffd400}",
    ".javes-item.info{border-left-color:#3aa0ff}",
    ".javes-titulo{font-weight:900;font-size:14px}.javes-texto{color:#c9c9d6;font-size:13px;line-height:1.45;margin-top:2px}",
    ".javes-vazio{color:#9a9aad;font-size:13px;line-height:1.55;padding:12px}",
    ".javes-caixa.fechada .javes-lista{display:none}",
    ".javes-radio{display:flex;align-items:center;gap:9px;padding:10px 14px;border-top:1px solid #23232f}",
    ".javes-radio-botao{background:#e10600;color:#fff;border:0;border-radius:999px;padding:7px 13px;",
    "font-weight:900;font-size:12px;letter-spacing:1px;cursor:pointer}",
    ".javes-radio-botao.ouvindo{background:#2ecc71;color:#07130b}",
    ".javes-radio-status{color:#c9c9d6;font-size:12px;line-height:1.35}"
  ].join("");
  document.head.appendChild(estilo);

  var caixa = document.createElement("section");
  caixa.className = "javes-caixa";
  caixa.setAttribute("aria-label", "Insights da Javes");
  caixa.innerHTML =
    '<div class="javes-topo">' +
      '<div class="javes-logo">JAVES<span>.</span></div>' +
      '<div class="javes-pagina">' + pagina + "</div>" +
      '<div class="javes-status"><span class="javes-ponto"></span><span class="javes-status-texto">Conectando...</span></div>' +
      '<button class="javes-botao" type="button" title="Mostrar/ocultar">–</button>' +
    "</div>" +
    '<div class="javes-lista"><div class="javes-vazio">Aguardando telemetria...</div></div>' +
    '<div class="javes-radio">' +
      '<button class="javes-radio-botao" type="button">RADIO</button>' +
      '<div class="javes-radio-status">Radio desligado. Clica para ativar a escuta.</div>' +
    "</div>";
  document.body.appendChild(caixa);

  var ponto = caixa.querySelector(".javes-ponto");
  var statusTexto = caixa.querySelector(".javes-status-texto");
  var lista = caixa.querySelector(".javes-lista");
  caixa.querySelector(".javes-botao").addEventListener("click", function () {
    caixa.classList.toggle("fechada");
    this.textContent = caixa.classList.contains("fechada") ? "+" : "–";
  });

  function escapar(valor) {
    return String(valor == null ? "" : valor)
      .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;").replaceAll("'", "&#039;");
  }

  function nome(piloto) {
    return piloto.nome || piloto.name || ("Carro " + (Number(piloto.indice) + 1));
  }

  // ------------------------------------------------------------------
  // Regras v1: simples, deterministicas, sem inventar numero.
  // ------------------------------------------------------------------
  function gerarInsights(estado) {
    var pilotos = (estado && estado.pilotos) || [];
    var insights = [];

    pilotos.forEach(function (p) {
      var desgaste = Array.isArray(p.tyre_wear) ? p.tyre_wear.map(Number) : [];
      var piorRoda = desgaste.length ? Math.max.apply(null, desgaste) : 0;
      var combustivel = Number(p.fuelRemainingLaps);
      var asa = Math.max(Number(p.FrontLeftWingDamage) || 0, Number(p.FrontRightWingDamage) || 0);

      if (piorRoda >= 75) {
        insights.push({ nivel: "critico", peso: 100, titulo: nome(p) + ": pneu no limite",
          texto: "Pior roda com " + Math.round(piorRoda) + "% de desgaste. Janela de box e agora." });
      } else if (piorRoda >= 60) {
        insights.push({ nivel: "atencao", peso: 70, titulo: nome(p) + ": desgaste alto",
          texto: "Pior roda com " + Math.round(piorRoda) + "%. Comecar a pensar no box." });
      }

      if (Number.isFinite(combustivel) && combustivel <= 1.5 && Number(p.pit) === 0) {
        insights.push({ nivel: "critico", peso: 95, titulo: nome(p) + ": combustivel critico",
          texto: "Restam " + combustivel.toFixed(1).replace(".", ",") + " voltas de combustivel." });
      } else if (Number.isFinite(combustivel) && combustivel <= 3 && Number(p.pit) === 0) {
        insights.push({ nivel: "atencao", peso: 60, titulo: nome(p) + ": combustivel baixo",
          texto: "Restam " + combustivel.toFixed(1).replace(".", ",") + " voltas. Economizar ou parar." });
      }

      if (asa >= 30) {
        insights.push({ nivel: "atencao", peso: 65, titulo: nome(p) + ": dano na asa",
          texto: "Asa dianteira com " + Math.round(asa) + "% de dano." });
      }
      if (Number(p.penalties) > 0) {
        insights.push({ nivel: "info", peso: 40, titulo: nome(p) + ": penalidade",
          texto: "+" + p.penalties + "s para cumprir." });
      }
      if (Number(p.pit) > 0) {
        insights.push({ nivel: "info", peso: 30, titulo: nome(p) + " no box",
          texto: "Parada em andamento." });
      }
    });

    // Batalha: dois carros consecutivos a menos de 1s um do outro.
    for (var i = 1; i < pilotos.length; i++) {
      var frente = pilotos[i - 1], tras = pilotos[i];
      var diferenca = Number(tras.delta_to_leader) - Number(frente.delta_to_leader);
      if (diferenca > 0 && diferenca < 1000 && Number(tras.pit) === 0) {
        insights.push({ nivel: "info", peso: 50,
          titulo: "Batalha P" + frente.posicao + " x P" + tras.posicao,
          texto: nome(tras) + " a " + (diferenca / 1000).toFixed(3).replace(".", ",") +
                 "s de " + nome(frente) + "." });
      }
    }

    return insights
      .sort(function (a, b) { return b.peso - a.peso; })
      .slice(0, 5);
  }

  function mostrar(estado) {
    ultimoEstado = estado;
    verificarAlertas(estado);
    ultimosInsights = gerarInsights(estado);
    var pilotos = (estado && estado.pilotos) || [];

    ponto.className = "javes-ponto" + (pilotos.length ? " ok" : "");
    statusTexto.textContent = pilotos.length
      ? pilotos.length + (pilotos.length === 1 ? " piloto" : " pilotos")
      : "Aguardando o jogo";

    var assinatura = JSON.stringify(ultimosInsights) + "|" + pilotos.length;
    var agora = Date.now();
    if (assinatura === assinaturaAnterior && agora - ultimaRenderizacao < 1000) return;
    assinaturaAnterior = assinatura;
    ultimaRenderizacao = agora;

    if (!pilotos.length) {
      lista.innerHTML = '<div class="javes-vazio">API ligada, mas ainda sem piloto no retrato. ' +
        "Abre o jogo com a telemetria UDP na porta 20777.</div>";
      return;
    }
    if (!ultimosInsights.length) {
      lista.innerHTML = '<div class="javes-vazio">Sem alerta agora. Pneus, combustivel e ' +
        "dano dentro do normal.</div>";
      return;
    }
    lista.innerHTML = ultimosInsights.map(function (item) {
      return '<div class="javes-item ' + item.nivel + '">' +
        '<div class="javes-titulo">' + escapar(item.titulo) + "</div>" +
        '<div class="javes-texto">' + escapar(item.texto) + "</div></div>";
    }).join("");
  }


  // ------------------------------------------------------------------
  // Radio ocioso: escuta continua esperando a palavra de ativacao
  // ("radio", "engenheiro" ou "javes"), manda a pergunta para
  // /api/javes/radio e fala a resposta com o TTS do navegador.
  // Depois de responder, fica 15s em conversa: pode perguntar de novo
  // sem repetir a palavra de ativacao.
  // ------------------------------------------------------------------
  var radioBotao = caixa.querySelector(".javes-radio-botao");
  var radioStatus = caixa.querySelector(".javes-radio-status");
  var Reconhecimento = window.SpeechRecognition || window.webkitSpeechRecognition;
  var reconhecimento = null;
  var radioLigado = false;
  var falando = false;
  var processando = false;
  var conversaAte = 0;
  var PALAVRAS_ATIVACAO = ["radio", "engenheiro", "javes"];


  // ------------------------------------------------------------------
  // Alertas proativos: a Javes fala sozinha, so no critico e com
  // cooldown por tipo de alerta, para nao virar tagarela. So fala com
  // o radio ligado (clique inicial libera o audio do navegador).
  // ------------------------------------------------------------------
  var ultimoAlerta = {};
  var COOLDOWN_ALERTA_MS = 90000;

  function alertar(chave, texto) {
    var agora = Date.now();
    if (ultimoAlerta[chave] && agora - ultimoAlerta[chave] < COOLDOWN_ALERTA_MS) return;
    ultimoAlerta[chave] = agora;
    falar(texto);
  }

  function verificarAlertas(estado) {
    if (!radioLigado || falando || processando) return;
    var pilotos = (estado && estado.pilotos) || [];
    var eu = pilotos.find(function (p) { return Number(p.m_ai_controlled) === 0; }) || pilotos[0];
    if (!eu) return;

    var desgaste = Array.isArray(eu.tyre_wear) ? eu.tyre_wear.map(Number) : [];
    var piorRoda = desgaste.length ? Math.max.apply(null, desgaste) : 0;
    if (piorRoda >= 75 && Number(eu.pit) === 0) {
      alertar("pneu", "Box agora. Pneu no limite, " + Math.round(piorRoda) + " por cento de desgaste.");
      return;
    }

    var combustivel = Number(eu.fuelRemainingLaps);
    if (Number.isFinite(combustivel) && combustivel <= 1.5 && Number(eu.pit) === 0) {
      alertar("combustivel", "Combustível crítico. Restam " +
        combustivel.toFixed(1).replace(".", ",") + " voltas.");
      return;
    }

    var asa = Math.max(Number(eu.FrontLeftWingDamage) || 0, Number(eu.FrontRightWingDamage) || 0);
    if (asa >= 30) {
      alertar("asa", "Dano na asa dianteira, " + Math.round(asa) + " por cento. Considera parar.");
      return;
    }

    var sessao = (estado && estado.sessao) || {};
    var chuva = Number(sessao.chance_chuva);
    if (Number.isFinite(chuva) && chuva >= 50) {
      alertar("chuva", "Chuva chegando. Chance de " + Math.round(chuva) + " por cento.");
      return;
    }

    // Carro atras a menos de 0,5s: ameaca de ultrapassagem.
    var idx = pilotos.indexOf(eu);
    var tras = pilotos[idx + 1];
    if (tras && Number(eu.pit) === 0 && Number(tras.pit) === 0) {
      var diferenca = Number(tras.delta_to_leader) - Number(eu.delta_to_leader);
      if (diferenca > 0 && diferenca < 500) {
        alertar("tras", nome(tras) + " atrás, a " +
          (diferenca / 1000).toFixed(1).replace(".", ",") + " segundos.");
      }
    }
  }

  function normalizarTexto(texto) {
    return String(texto || "").toLowerCase()
      .normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  }

  function statusRadio(texto) { radioStatus.textContent = texto; }

  function falar(texto) {
    if (!("speechSynthesis" in window)) { statusRadio(texto); return; }
    falando = true;
    if (reconhecimento) { try { reconhecimento.stop(); } catch (_) {} }
    window.speechSynthesis.cancel();
    var fala = new SpeechSynthesisUtterance(texto);
    fala.lang = "pt-BR";
    fala.rate = 1.05;
    fala.pitch = 0.9;
    var voz = window.speechSynthesis.getVoices()
      .find(function (v) { return v.lang && v.lang.toLowerCase().indexOf("pt") === 0; });
    if (voz) fala.voice = voz;
    fala.onend = fala.onerror = function () {
      falando = false;
      conversaAte = Date.now() + 15000;
      statusRadio("Pode perguntar de novo, sem falar radio.");
      reiniciarEscuta();
    };
    statusRadio(texto);
    window.speechSynthesis.speak(fala);
  }

  async function perguntar(pergunta) {
    if (processando || !pergunta) return;
    processando = true;
    statusRadio("Voce: " + pergunta);
    try {
      var respostaHttp = await fetch(apiBase + "/api/javes/radio", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pergunta: pergunta })
      });
      var dados = await respostaHttp.json();
      falar(dados.resposta || "Nao consegui responder agora.");
    } catch (_) {
      falar("Sem conexao com a Javes agora.");
    } finally {
      processando = false;
    }
  }

  function tratarFala(transcricao) {
    if (falando || processando) return;
    var texto = normalizarTexto(transcricao).trim();
    if (!texto) return;

    if (Date.now() < conversaAte) { void perguntar(texto); return; }

    for (var i = 0; i < PALAVRAS_ATIVACAO.length; i++) {
      var palavra = PALAVRAS_ATIVACAO[i];
      var posicao = texto.indexOf(palavra);
      if (posicao >= 0) {
        var resto = texto.slice(posicao + palavra.length).replace(/^[\s,.:;-]+/, "").trim();
        if (resto.length >= 3) { void perguntar(resto); }
        else {
          conversaAte = Date.now() + 15000;
          falar("Pode falar.");
        }
        return;
      }
    }
    // Sem palavra de ativacao: continua ocioso, ignorando a conversa.
  }

  function reiniciarEscuta() {
    if (!radioLigado || falando || !reconhecimento) return;
    try { reconhecimento.start(); } catch (_) { /* ja estava escutando */ }
  }

  function ligarRadio() {
    if (!Reconhecimento) {
      statusRadio("Este navegador nao tem reconhecimento de voz. Usa o Chrome ou o Edge.");
      return;
    }
    reconhecimento = new Reconhecimento();
    reconhecimento.lang = "pt-BR";
    reconhecimento.continuous = true;
    reconhecimento.interimResults = false;
    reconhecimento.onresult = function (evento) {
      for (var i = evento.resultIndex; i < evento.results.length; i++) {
        if (evento.results[i].isFinal) tratarFala(evento.results[i][0].transcript);
      }
    };
    reconhecimento.onerror = function (evento) {
      if (evento.error === "not-allowed" || evento.error === "service-not-allowed") {
        radioLigado = false;
        radioBotao.classList.remove("ouvindo");
        radioBotao.textContent = "RADIO";
        statusRadio("Microfone bloqueado. Libera a permissao no navegador e clica de novo.");
      }
    };
    reconhecimento.onend = function () {
      if (radioLigado && !falando) setTimeout(reiniciarEscuta, 300);
    };
    radioLigado = true;
    radioBotao.classList.add("ouvindo");
    radioBotao.textContent = "OUVINDO";
    statusRadio('Radio ocioso. Fala "radio" e a pergunta. Ex.: "radio, como ta meu pneu?"');
    reiniciarEscuta();
  }

  function desligarRadio() {
    radioLigado = false;
    conversaAte = 0;
    if (reconhecimento) { try { reconhecimento.stop(); } catch (_) {} }
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    falando = false;
    radioBotao.classList.remove("ouvindo");
    radioBotao.textContent = "RADIO";
    statusRadio("Radio desligado. Clica para ativar a escuta.");
  }

  radioBotao.addEventListener("click", function () {
    if (radioLigado) desligarRadio(); else ligarRadio();
  });

  // ------------------------------------------------------------------
  // Conexao com a API (mesma origem: painel na 5000 ou API sozinha na 5050)
  // ------------------------------------------------------------------
  var fonte = new EventSource(apiBase + "/api/javes/stream");
  fonte.onmessage = function (evento) {
    try { mostrar(JSON.parse(evento.data)); } catch (_) { /* ignora parcial */ }
  };
  fonte.onerror = function () {
    ponto.className = "javes-ponto erro";
    statusTexto.textContent = "Sem conexao com a Javes";
  };

  // Para o mapa/painel usarem depois (ex.: destacar carro no canvas).
  window.JavesInsights = {
    pagina: pagina,
    gerarInsights: gerarInsights,
    ultimoEstado: function () { return ultimoEstado; },
    insights: function () { return ultimosInsights; },
    perguntar: perguntar,
    falar: falar
  };
})();
