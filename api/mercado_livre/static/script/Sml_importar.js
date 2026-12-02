(function () {
  const root = document.getElementById("mlimp_app");
  if (!root) return;

  const TOKEN = root.getAttribute("data-token") || "";
  const elAuth = document.getElementById("mlimp_auth");
  const elConta = document.getElementById("mlimp_conta");
  const elSessao = document.getElementById("mlimp_sessao");
  const elConectar = document.getElementById("mlimp_conectar");
  const elDesconectar = document.getElementById("mlimp_desconectar");
  const elListaSec = document.getElementById("mlimp_lista_sec");
  const elBusca = document.getElementById("mlimp_busca");
  const elStatus = document.getElementById("mlimp_status");
  const elCarregar = document.getElementById("mlimp_carregar");
  const elTodos = document.getElementById("mlimp_todos");
  const elTbody = document.querySelector("#mlimp_tabela tbody");
  const elResumo = document.getElementById("mlimp_resumo");
  const elImportar = document.getElementById("mlimp_importar");

  let itens = [];
  let conectado = root.getAttribute("data-conectado") === "1";
  let desconectando = false;

  function esc(s) {
    const d = document.createElement("div");
    d.textContent = s == null ? "" : String(s);
    return d.innerHTML;
  }

  function money(v) {
    const n = Number(v);
    if (!Number.isFinite(n)) return "—";
    return n.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
  }

  async function jsonFetch(url, opts) {
    const r = await fetch(url, Object.assign({ credentials: "same-origin" }, opts || {}));
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.success) throw new Error(j.message || "Falha na requisição.");
    return j;
  }

  function filtrados() {
    const q = (elBusca.value || "").trim().toLowerCase();
    const st = elStatus.value || "todos";
    return itens.filter((it) => {
      if (st !== "todos" && String(it.status || "").toLowerCase() !== st) return false;
      if (!q) return true;
      const blob = `${it.titulo || ""} ${it.sku || ""} ${it.id || ""}`.toLowerCase();
      return blob.includes(q);
    });
  }

  function selecionadosIds() {
    return Array.from(elTbody.querySelectorAll("input.mlimp-chk:checked")).map((el) => el.value);
  }

  function pintar() {
    const rows = filtrados();
    elTbody.innerHTML = rows
      .map((it) => {
        const st = String(it.status || "").toLowerCase();
        return (
          `<tr>` +
          `<td><input type="checkbox" class="mlimp-chk" value="${esc(it.id)}" /></td>` +
          `<td><div class="Mlimp_Item">` +
          (it.thumbnail
            ? `<img src="${esc(it.thumbnail)}" alt="" loading="lazy" />`
            : `<span style="width:40px;height:40px;background:#f1f5f9;border-radius:6px;display:inline-block"></span>`) +
          `<div><div>${esc(it.titulo || it.id)}</div><small style="color:#64748b">${esc(it.id)}</small></div>` +
          `</div></td>` +
          `<td><span class="Mlimp_Badge ${esc(st)}">${esc(it.status || "—")}</span></td>` +
          `<td>${esc(it.sku || "—")}</td>` +
          `<td>${esc(it.estoque == null ? "—" : it.estoque)}</td>` +
          `<td>${esc(it.qtd_variacoes || 0)}</td>` +
          `<td>${esc(money(it.preco))}</td>` +
          `</tr>`
        );
      })
      .join("");
    elResumo.textContent = `${rows.length} anúncio(s) na lista · ${itens.length} no total`;
    elImportar.disabled = !conectado || !rows.length;
    if (elTodos) {
      elTodos.checked = false;
      elTodos.indeterminate = false;
    }
  }

  function setConectado(ok, conta) {
    conectado = !!ok;
    if (elAuth) elAuth.hidden = conectado;
    elListaSec.hidden = !conectado;
    if (elSessao) elSessao.hidden = !conectado;
    if (conectado) {
      const nick = conta?.nickname || conta?.id || "";
      if (elConta) elConta.textContent = nick ? `Conectado: ${nick}` : "Mercado Livre conectado.";
    } else if (elConta) {
      elConta.textContent = "";
    }
  }

  async function refreshEstado() {
    const j = await jsonFetch("/api/ml-importar/estado");
    setConectado(j.conectado, j.conta || {});
    if (j.conectado) await carregarProdutos();
  }

  async function carregarProdutos() {
    Swal.fire({
      title: "Carregando anúncios…",
      allowOutsideClick: false,
      didOpen: () => Swal.showLoading(),
    });
    try {
      const j = await jsonFetch("/api/ml-importar/produtos");
      itens = j.itens || [];
      pintar();
      Swal.close();
    } catch (e) {
      Swal.fire({ icon: "error", title: "Erro", text: e.message, confirmButtonColor: "#021F81" });
    }
  }

  function htmlProgresso(p) {
    const total = p.total || 0;
    const proc = p.processados || 0;
    const pct = total ? Math.min(100, Math.round((proc / total) * 100)) : 0;
    return (
      `<div class="Mlimp_SwalBody">` +
      `<div class="Mlimp_SwalBar"><span style="width:${pct}%"></span></div>` +
      `<p class="Mlimp_SwalMeta"><strong>${proc}</strong> de ${total} · ${pct}%</p>` +
      `<div class="Mlimp_SwalStats">` +
      `<span><b>${p.importados || 0}</b> novos</span>` +
      `<span><b>${p.atualizados || 0}</b> atualizados</span>` +
      `<span><b>${p.rejeitadas || 0}</b> falhas</span>` +
      `</div></div>`
    );
  }

  async function pollProgresso(idLote, totalPrevisto) {
    for (;;) {
      await new Promise((r) => setTimeout(r, 900));
      const j = await jsonFetch(`/api/ml-importar/progresso/${idLote}`);
      Swal.update({ html: htmlProgresso(j) });
      if (j.concluido) return j;
    }
  }

  function textoLogErros(erros, meta) {
    const linhas = [
      `DropNexo — falhas na importação Mercado Livre`,
      meta || "",
      "",
      ...(erros || []).slice(0, 40).map((e) => `• ${e.ml_id || "?"}: ${e.erro || e}`),
    ];
    return linhas.filter(Boolean).join("\n").slice(0, 3500);
  }

  function htmlResultado(prog, erros) {
    const novos = prog.importados || 0;
    const atus = prog.atualizados || 0;
    const falhas = prog.rejeitadas || 0;
    const ok = falhas === 0;
    const parcial = falhas > 0 && novos + atus > 0;
    const titulo = ok ? "Tudo certo" : parcial ? "Concluído com avisos" : "Importação com falhas";
    const sub = ok
      ? "Os anúncios selecionados foram gravados no catálogo."
      : parcial
        ? "Parte dos anúncios entrou; veja o detalhe das falhas abaixo."
        : "Nenhum anúncio foi importado. Confira o log para corrigir.";
    const chip = ok ? "ok" : parcial ? "warn" : "err";
    return (
      `<div class="Mlimp_SwalBody">` +
      `<p class="Mlimp_SwalLead">${esc(titulo)}</p>` +
      `<p class="Mlimp_SwalSub">${esc(sub)}</p>` +
      `<div class="Mlimp_SwalStats">` +
      `<span class="Mlimp_SwalChip Mlimp_SwalChip--ok"><b>${novos}</b> novos</span>` +
      `<span class="Mlimp_SwalChip Mlimp_SwalChip--info"><b>${atus}</b> atualizados</span>` +
      `<span class="Mlimp_SwalChip Mlimp_SwalChip--${chip === "ok" ? "ok" : "err"}"><b>${falhas}</b> falhas</span>` +
      `</div>` +
      (erros.length
        ? `<div class="Mlimp_SwalLog"><div class="Mlimp_SwalLogTit">Detalhe das falhas</div><pre>${esc(
            erros.map((e) => `${e.ml_id || "?"}\n${e.erro || e}`).join("\n\n")
          )}</pre></div>`
        : "") +
      `</div>`
    );
  }

  function abrirViaEncaminhar(via, erros, meta) {
    const corpo = textoLogErros(erros, meta);
    if (via === "whatsapp") {
      window.open("https://wa.me/?text=" + encodeURIComponent(corpo), "_blank", "noopener");
      return;
    }
    const assunto = encodeURIComponent("DropNexo — falhas importação Mercado Livre");
    const body = encodeURIComponent(corpo);
    window.location.href = `mailto:?subject=${assunto}&body=${body}`;
  }

  async function oferecerEncaminhar(erros, meta) {
    await Swal.fire({
      title: "Encaminhar log",
      html:
        `<div class="Mlimp_SwalBody">` +
        `<p class="Mlimp_SwalSub">Escolha como enviar o detalhe das falhas para análise.</p>` +
        `<div class="Mlimp_Encaminhar">` +
        `<button type="button" class="Mlimp_EncBtn Mlimp_EncBtn--wa" data-via="whatsapp">WhatsApp</button>` +
        `<button type="button" class="Mlimp_EncBtn Mlimp_EncBtn--mail" data-via="email">E-mail</button>` +
        `</div></div>`,
      showConfirmButton: false,
      showCancelButton: true,
      cancelButtonText: "Fechar",
      customClass: { popup: "Mlimp_SwalPopup", cancelButton: "Mlimp_SwalBtnGhost" },
      didOpen: (popup) => {
        popup.querySelectorAll("[data-via]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const via = btn.getAttribute("data-via");
            Swal.close();
            setTimeout(() => abrirViaEncaminhar(via, erros, meta), 80);
          });
        });
      },
    });
  }

  async function mostrarResultado(prog, j) {
    const erros = prog.erros || [];
    const soFalha =
      (prog.rejeitadas || 0) > 0 && (prog.importados || 0) + (prog.atualizados || 0) === 0;
    const icon = soFalha ? "error" : (prog.rejeitadas || 0) > 0 ? "warning" : "success";
    const result = await Swal.fire({
      icon,
      title: "Importação",
      html: htmlResultado(prog, erros),
      showCancelButton: erros.length > 0,
      confirmButtonText: "OK",
      cancelButtonText: erros.length ? "Encaminhar" : undefined,
      reverseButtons: true,
      confirmButtonColor: "#021F81",
      cancelButtonColor: "#64748b",
      customClass: {
        popup: "Mlimp_SwalPopup",
        confirmButton: "Mlimp_SwalBtnPrim",
        cancelButton: "Mlimp_SwalBtnSec",
      },
      width: 520,
    });
    if (result.dismiss === Swal.DismissReason.cancel && erros.length) {
      await oferecerEncaminhar(erros, `Lote ${prog.numero || j.numero || j.id_lote}`);
    }
  }

  async function importar() {
    const ids = selecionadosIds();
    if (!ids.length) {
      Swal.fire({ icon: "warning", title: "Selecione ao menos um anúncio.", confirmButtonColor: "#021F81" });
      return;
    }
    const conf = await Swal.fire({
      icon: "question",
      title: `Importar ${ids.length} anúncio(s)?`,
      text: "Pais, variações, fotos, categorias e estoque serão gravados no catálogo do fornecedor.",
      showCancelButton: true,
      confirmButtonText: "Importar",
      cancelButtonText: "Cancelar",
      confirmButtonColor: "#021F81",
      customClass: { popup: "Mlimp_SwalPopup" },
    });
    if (!conf.isConfirmed) return;

    Swal.fire({
      title: "Importando…",
      html: htmlProgresso({ total: ids.length, processados: 0, importados: 0, atualizados: 0, rejeitadas: 0 }),
      allowOutsideClick: false,
      showConfirmButton: false,
      customClass: { popup: "Mlimp_SwalPopup" },
      didOpen: () => Swal.showLoading(),
    });

    try {
      const j = await jsonFetch("/api/ml-importar/importar", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids }),
      });
      const prog = await pollProgresso(j.id_lote, ids.length);
      await mostrarResultado(prog, j);
    } catch (e) {
      Swal.fire({ icon: "error", title: "Erro", text: e.message, confirmButtonColor: "#021F81" });
    }
  }

  async function desconectar(silencioso) {
    if (desconectando) return;
    desconectando = true;
    try {
      if (navigator.sendBeacon) {
        navigator.sendBeacon("/api/ml-importar/desconectar", new Blob([], { type: "application/json" }));
      } else {
        await fetch("/api/ml-importar/desconectar", {
          method: "POST",
          credentials: "same-origin",
          keepalive: true,
          headers: { "Content-Type": "application/json" },
          body: "{}",
        });
      }
    } catch (_) {
      /* ignore */
    }
    if (!silencioso) {
      setConectado(false);
      itens = [];
      pintar();
    }
  }

  elCarregar?.addEventListener("click", () => carregarProdutos());
  elBusca?.addEventListener("input", pintar);
  elStatus?.addEventListener("change", pintar);
  elTodos?.addEventListener("change", () => {
    const on = elTodos.checked;
    elTodos.indeterminate = false;
    elTbody.querySelectorAll("input.mlimp-chk").forEach((c) => {
      c.checked = on;
    });
  });

  elTbody?.addEventListener("change", (e) => {
    if (!e.target.classList.contains("mlimp-chk") || !elTodos) return;
    const checks = Array.from(elTbody.querySelectorAll("input.mlimp-chk"));
    const n = checks.filter((c) => c.checked).length;
    elTodos.checked = checks.length > 0 && n === checks.length;
    elTodos.indeterminate = n > 0 && n < checks.length;
  });
  elImportar?.addEventListener("click", importar);
  elDesconectar?.addEventListener("click", () => {
    desconectar(false).then(() => {
      Swal.fire({ icon: "info", title: "Desconectado", text: "Tokens Mercado Livre apagados.", confirmButtonColor: "#021F81" });
    });
  });

  // Não beacon em navegação para OAuth (evita matar state pendente).
  elConectar?.addEventListener("click", () => {
    root.setAttribute("data-indo-oauth", "1");
  });

  window.addEventListener("pagehide", () => {
    if (root.getAttribute("data-indo-oauth") === "1") return;
    if (conectado) desconectar(true);
  });
  window.addEventListener("beforeunload", (e) => {
    if (root.getAttribute("data-indo-oauth") === "1") return;
    if (!conectado) return;
    desconectar(true);
    e.preventDefault();
    e.returnValue = "A conexão Mercado Livre será encerrada ao sair.";
  });

  const params = new URLSearchParams(location.search);
  if (params.get("erro")) {
    Swal.fire({
      icon: "error",
      title: "Falha no OAuth",
      text: params.get("erro"),
      confirmButtonColor: "#021F81",
    });
  }

  if (root.getAttribute("data-ml-ok") !== "1") {
    Swal.fire({
      icon: "warning",
      title: "ML não configurado",
      text: "O servidor não tem credenciais Mercado Livre no .env.",
      confirmButtonColor: "#021F81",
    });
  }

  refreshEstado().catch((e) => {
    Swal.fire({ icon: "error", title: "Link inválido", text: e.message, confirmButtonColor: "#021F81" });
  });
})();
