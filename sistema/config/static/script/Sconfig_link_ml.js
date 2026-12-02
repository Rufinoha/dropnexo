(function () {
  const BASE = "/configuracoes/link-mercado-livre";
  const elQ = document.getElementById("cfgml_tenant_q");
  const elTenant = document.getElementById("cfgml_tenant");
  const elHoras = document.getElementById("cfgml_horas");
  const elGerar = document.getElementById("cfgml_gerar");
  const elResult = document.getElementById("cfgml_resultado");
  const elLink = document.getElementById("cfgml_link");
  const elMeta = document.getElementById("cfgml_meta");
  const elLista = document.getElementById("cfgml_lista");
  const elCopiar = document.getElementById("cfgml_copiar");

  function esc(s) {
    const d = document.createElement("div");
    d.textContent = s == null ? "" : String(s);
    return d.innerHTML;
  }

  function fmtData(iso) {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleString("pt-BR");
    } catch (_) {
      return iso;
    }
  }

  async function jsonFetch(url, opts) {
    const r = await fetch(url, Object.assign({ credentials: "same-origin" }, opts || {}));
    const j = await r.json().catch(() => ({}));
    if (!j.success) throw new Error(j.message || "Falha.");
    return j;
  }

  function aviso(texto, icone) {
    if (window.Swal) {
      Swal.fire({ icon: icone || "info", title: "Link Mercado Livre", text: texto, confirmButtonColor: "#021F81" });
    } else {
      alert(texto);
    }
  }

  async function buscarTenants() {
    const q = (elQ.value || "").trim();
    const j = await jsonFetch(BASE + "/tenants?q=" + encodeURIComponent(q));
    const rows = j.tenants || [];
    elTenant.innerHTML = rows.length
      ? rows
          .map(
            (t) =>
              `<option value="${t.id}">${esc(t.nome)} · ${esc(t.tipo)} · #${t.id}${t.ativo ? "" : " · inativo"}</option>`
          )
          .join("")
      : `<option value="">Nenhum fornecedor</option>`;
    if (rows.length) await carregarConvites();
    else elLista.innerHTML = "<li class='muted'>Selecione um tenant.</li>";
  }

  async function carregarConvites() {
    const id = elTenant.value;
    if (!id) {
      elLista.innerHTML = "";
      return;
    }
    try {
      const j = await jsonFetch(BASE + "/convites?id_tenant=" + encodeURIComponent(id));
      const rows = j.convites || [];
      if (!rows.length) {
        elLista.innerHTML = "<li class='muted'>Nenhum link ainda.</li>";
        return;
      }
      elLista.innerHTML = rows
        .map((c) => {
          const flags = [];
          if (c.revogado) flags.push("revogado");
          else if (c.expirado) flags.push("expirado");
          else flags.push("ativo");
          flags.push(c.status_sessao || "pendente");
          return (
            `<li data-id="${c.id}">` +
            `<span class="hint">${esc(c.token_hint)}</span>` +
            `<span class="muted">até ${esc(fmtData(c.valido_ate))}</span>` +
            `<span class="muted">${esc(flags.join(" · "))}</span>` +
            (c.revogado || c.expirado
              ? ""
              : `<button type="button" class="Cl_botaoFiltro cfgml-revogar" data-id="${c.id}">Revogar</button>`) +
            `</li>`
          );
        })
        .join("");
    } catch (e) {
      elLista.innerHTML = `<li class="muted">${esc(e.message)}</li>`;
    }
  }

  async function gerar() {
    const id = elTenant.value;
    if (!id) {
      aviso("Selecione o tenant fornecedor.", "warning");
      return;
    }
    const horas = parseInt(elHoras.value, 10) || 24;
    try {
      elGerar.disabled = true;
      const j = await jsonFetch(BASE + "/gerar", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id_tenant: Number(id), horas }),
      });
      elLink.value = j.link || "";
      elMeta.textContent =
        `Válido por ${j.horas}h · até ${fmtData(j.valido_ate)} · hint ${j.token_hint || ""}`;
      elResult.hidden = false;
      await carregarConvites();
      if (navigator.clipboard && j.link) {
        try {
          await navigator.clipboard.writeText(j.link);
          aviso("Link gerado e copiado.", "success");
        } catch (_) {
          aviso("Link gerado. Use Copiar se precisar.", "success");
        }
      } else {
        aviso("Link gerado.", "success");
      }
    } catch (e) {
      aviso(e.message, "error");
    } finally {
      elGerar.disabled = false;
    }
  }

  async function revogar(id) {
    const idTenant = elTenant.value;
    if (!id || !idTenant) return;
    const ok = window.Swal
      ? (
          await Swal.fire({
            icon: "warning",
            title: "Revogar link?",
            text: "Quem ainda tiver o link não conseguirá mais usá-lo.",
            showCancelButton: true,
            confirmButtonText: "Revogar",
            cancelButtonText: "Cancelar",
            confirmButtonColor: "#021F81",
          })
        ).isConfirmed
      : confirm("Revogar link?");
    if (!ok) return;
    try {
      await jsonFetch(BASE + "/revogar", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: Number(id), id_tenant: Number(idTenant) }),
      });
      await carregarConvites();
      aviso("Link revogado.", "success");
    } catch (e) {
      aviso(e.message, "error");
    }
  }

  document.getElementById("cfgml_tenant_buscar")?.addEventListener("click", () => {
    buscarTenants().catch((e) => aviso(e.message, "error"));
  });
  elQ?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      buscarTenants().catch((err) => aviso(err.message, "error"));
    }
  });
  elTenant?.addEventListener("change", () => {
    carregarConvites().catch(() => {});
  });
  elGerar?.addEventListener("click", gerar);
  elCopiar?.addEventListener("click", async () => {
    const v = elLink.value || "";
    if (!v) return;
    try {
      await navigator.clipboard.writeText(v);
      aviso("Copiado.", "success");
    } catch (_) {
      elLink.select();
      aviso("Selecione e copie manualmente (Ctrl+C).", "info");
    }
  });
  elLista?.addEventListener("click", (e) => {
    const btn = e.target.closest(".cfgml-revogar");
    if (!btn) return;
    revogar(btn.getAttribute("data-id"));
  });

  buscarTenants().catch((e) => aviso(e.message, "error"));
})();
