(function () {
  const root = document.getElementById("mlimp_app");
  if (!root) return;

  const TOKEN = root.getAttribute("data-token") || "";
  const elConta = document.getElementById("mlimp_conta");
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
    elTodos.checked = false;
  }

  function setConectado(ok, conta) {
    conectado = !!ok;
    elListaSec.hidden = !conectado;
    elDesconectar.hidden = !conectado;
    if (conectado) {
      const nick = conta?.nickname || conta?.id || "";
      elConta.hidden = false;
      elConta.textContent = nick ? `Conectado: ${nick}` : "Mercado Livre conectado.";
      if (elConectar) elConectar.textContent = "Reautenticar no Mercado Livre";
    } else {
      elConta.hidden = true;
      if (elConectar) elConectar.textContent = "Autenticar no Mercado Livre";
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
      `<div style="text-align:left">` +
      `<p><strong>${proc}</strong> / ${total} processados (${pct}%)</p>` +
      `<p>Novos: ${p.importados || 0} · Atualizados: ${p.atualizados || 0} · Falhas: ${p.rejeitadas || 0}</p>` +
      `</div>`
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

  function textoErrosWhatsApp(erros, meta) {
    const linhas = [
      `DropNexo — falhas importação ML`,
      meta || "",
      "",
      ...(erros || []).slice(0, 30).map((e) => `• ${e.ml_id || "?"}: ${e.erro || e}`),
    ];
    return linhas.filter(Boolean).join("\n").slice(0, 1800);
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
    });
    if (!conf.isConfirmed) return;

    Swal.fire({
      title: "Importando…",
      html: htmlProgresso({ total: ids.length, processados: 0, importados: 0, atualizados: 0, rejeitadas: 0 }),
      allowOutsideClick: false,
      showConfirmButton: false,
      didOpen: () => Swal.showLoading(),
    });

    try {
      const j = await jsonFetch("/api/ml-importar/importar", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids }),
      });
      const prog = await pollProgresso(j.id_lote, ids.length);
      const erros = prog.erros || [];
      const icon =
        (prog.rejeitadas || 0) > 0 && (prog.importados || 0) + (prog.atualizados || 0) === 0
          ? "error"
          : (prog.rejeitadas || 0) > 0
            ? "warning"
            : "success";
      const html =
        `<p>Novos: <b>${prog.importados || 0}</b> · Atualizados: <b>${prog.atualizados || 0}</b> · Falhas: <b>${prog.rejeitadas || 0}</b></p>` +
        (erros.length
          ? `<pre style="text-align:left;max-height:160px;overflow:auto;font-size:12px;background:#f8fafc;padding:8px;border-radius:8px">${esc(
              erros.map((e) => `${e.ml_id}: ${e.erro}`).join("\n")
            )}</pre>`
          : "");

      const result = await Swal.fire({
        icon,
        title: "Importação concluída",
        html,
        showCancelButton: erros.length > 0,
        confirmButtonText: "OK",
        cancelButtonText: erros.length ? "WhatsApp do erro" : undefined,
        confirmButtonColor: "#021F81",
      });
      if (result.dismiss === Swal.DismissReason.cancel && erros.length) {
        const txt = encodeURIComponent(
          textoErrosWhatsApp(erros, `Lote ${prog.numero || j.numero || j.id_lote}`)
        );
        window.open("https://wa.me/?text=" + txt, "_blank", "noopener");
      }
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
    elTbody.querySelectorAll("input.mlimp-chk").forEach((c) => {
      c.checked = on;
    });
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
