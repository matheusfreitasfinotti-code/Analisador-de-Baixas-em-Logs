// =====================================================
// Analisador de Baixas - Front-end integrado ao Python
// Suporta: JSON (array ou formato da API), .log e .txt
// =====================================================

const ARQUIVO_JSON = "logs.json";

const DADOS_EXEMPLO = [
  { horario: "17:56:07", valor: 40.00, situacao: "Sem retorno", referencia: "DEMO-00", diagnostico: "Retorno ausente no arquivo" },
  { horario: "17:57:51", valor: 38.00, situacao: "Sucesso",     referencia: "DEMO-01", diagnostico: "Venda gerada" },
  { horario: "17:57:53", valor: 50.00, situacao: "Falha",       referencia: "DEMO-02", diagnostico: "Vendedor não localizado" },
  { horario: "17:58:16", valor: 62.00, situacao: "Sucesso",     referencia: "DEMO-03", diagnostico: "Venda gerada" }
];

// Guarda todas as operações carregadas
let operacoes = [];

// Filtro atual: "Todos", "Falha", "Sem retorno" ou "Sucesso"
let filtroAtual = "Todos";

// ---------- Elementos da página ----------
const corpoTabela   = document.getElementById("corpoTabela");
const campoBusca    = document.getElementById("busca");
const campoArquivo  = document.getElementById("arquivo");
const horaInicio    = document.getElementById("horaInicio");
const horaFim       = document.getElementById("horaFim");
const textoPeriodo  = document.getElementById("textoPeriodo");
const mensagemVazia = document.getElementById("mensagemVazia");
const botoesFiltro  = document.querySelectorAll(".filtro");

// ---------- Funções auxiliares ----------

// 50 -> "R$ 50,00"
function formatarValor(valor) {
  return Number(valor).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
}

// "17:56:07" -> "17h56"
function horaCurta(horario) {
  if (!horario) return "--:--";
  return horario.slice(0, 5).replace(":", "h");
}

// Padroniza a situação vinda do Python (aceita "falha", "FALHA", "sem retorno"...)
function padronizarSituacao(situacao) {
  const texto = String(situacao).toLowerCase();
  if (texto.includes("falha") || texto.includes("erro") || texto.includes("rejeitad")) return "Falha";
  if (texto.includes("sem retorno") || texto.includes("sem")) return "Sem retorno";
  return "Sucesso";
}

// ---------- Montagem da tabela ----------

function obterOperacoes(dados) {
  if (Array.isArray(dados)) return dados;
  if (dados && Array.isArray(dados.operacoes)) return dados.operacoes;
  throw new Error("Formato JSON não reconhecido.");
}

function mostrarTabela() {
  const busca  = campoBusca.value.toLowerCase();
  const inicio = horaInicio.value; // ex.: "17:56:00" ou "" (vazio)
  const fim    = horaFim.value;

  // 1) Aplica período, filtro de situação e busca
  const visiveis = operacoes.filter(function (op) {
    const noPeriodo =
      (!inicio || (op.horario && op.horario >= inicio)) &&
      (!fim || (op.horario && op.horario <= fim));
    const passaFiltro = filtroAtual === "Todos" || op.situacao === filtroAtual;
    const passaBusca =
      op.referencia.toLowerCase().includes(busca) ||
      op.diagnostico.toLowerCase().includes(busca);
    return noPeriodo && passaFiltro && passaBusca;
  });

  // 2) Limpa a tabela e cria uma linha para cada operação
  corpoTabela.replaceChildren();

  visiveis.forEach(function (op) {
    const linha = document.createElement("tr");

    // Falha: linha destacada e em negrito. Sem retorno: destaque leve.
    if (op.situacao === "Falha") linha.classList.add("linha-falha");
    if (op.situacao === "Sem retorno") linha.classList.add("linha-semretorno");

    [op.horario || "—", formatarValor(op.valor), op.situacao, op.referencia, op.diagnostico]
      .forEach(function (texto) {
        const celula = document.createElement("td");
        celula.textContent = texto;
        linha.appendChild(celula);
      });

    corpoTabela.appendChild(linha);
  });

  // 3) Mostra aviso se nenhuma operação sobrou
  mensagemVazia.hidden = visiveis.length > 0;

  atualizarPeriodo(visiveis);
  atualizarResumo(visiveis);
}

// Escreve "Período selecionado (17h56 a 17h59)"
function atualizarPeriodo(lista) {
  if (lista.length === 0) {
    textoPeriodo.textContent = "Período selecionado";
    return;
  }
  const horarios = lista.map((op) => op.horario).filter(Boolean).sort();
  if (horarios.length === 0) {
    textoPeriodo.textContent = "Período selecionado";
    return;
  }
  textoPeriodo.textContent = `Período selecionado (${horaCurta(horarios[0])} a ${horaCurta(horarios[horarios.length - 1])})`;
}

// Conta as operações de cada situação
function atualizarResumo(lista) {
  const contar = (situacao) => lista.filter((op) => op.situacao === situacao).length;
  document.getElementById("totalGeral").textContent = lista.length;
  document.getElementById("totalFalha").textContent = contar("Falha");
  document.getElementById("totalSemRetorno").textContent = contar("Sem retorno");
  document.getElementById("totalSucesso").textContent = contar("Sucesso");
}

// Recebe a lista de operações (do arquivo ou do exemplo)
function carregarOperacoes(dados) {
  operacoes = obterOperacoes(dados).map(function (op) {
    return {
      horario: String(op.horario ?? ""),
      valor: Number(op.valor ?? 0),
      situacao: padronizarSituacao(op.situacao ?? ""),
      referencia: String(op.referencia ?? ""),
      diagnostico: String(op.diagnostico ?? "")
    };
  });

  // Mais recente primeiro, como no quadro
  operacoes.sort((a, b) => b.horario.localeCompare(a.horario));

  mostrarTabela();
}

// ---------- Eventos ----------

botoesFiltro.forEach(function (botao) {
  botao.addEventListener("click", function () {
    botoesFiltro.forEach((b) => b.classList.remove("ativo"));
    botao.classList.add("ativo");
    filtroAtual = botao.dataset.filtro;
    mostrarTabela();
  });
});

campoBusca.addEventListener("input", mostrarTabela);
horaInicio.addEventListener("input", mostrarTabela);
horaFim.addEventListener("input", mostrarTabela);

// Escolha de um arquivo JSON no computador
campoArquivo.addEventListener("change", async function () {
  const arquivo = campoArquivo.files[0];
  if (!arquivo) return;

  try {
    const extensao = arquivo.name.split(".").pop().toLowerCase();

    if (extensao === "log" || extensao === "txt") {
      const conteudo = await arquivo.text();
      const resposta = await fetch("/api/analisar", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nome: arquivo.name, conteudo: conteudo })
      });
      const dados = await resposta.json();
      if (!resposta.ok) throw new Error(dados.erro || "Falha ao analisar o arquivo.");
      carregarOperacoes(dados);
    } else {
      const dados = JSON.parse(await arquivo.text());
      carregarOperacoes(dados);
    }
  } catch (erro) {
    alert(erro.message || "Não foi possível processar o arquivo.");
  }
});

// ---------- Início ----------
// Tenta abrir o logs.json gerado pelo Python.
// Se não conseguir, mostra os dados de exemplo.
fetch(ARQUIVO_JSON)
  .then((resposta) => {
    if (!resposta.ok) throw new Error("logs.json não encontrado");
    return resposta.json();
  })
  .then(carregarOperacoes)
  .catch(function () {
    carregarOperacoes(DADOS_EXEMPLO);
  });
