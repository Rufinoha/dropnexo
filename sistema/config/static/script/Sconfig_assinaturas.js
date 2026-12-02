(function () {
  "use strict";

  const cfg = JSON.parse(document.getElementById("asf_cfg")?.textContent || "{}");
  let cache = null;
  let tabAtual = "faturamento";
  const hoje = new Date();
  let filtroMes = hoje.getMonth() + 1;
  let filtroAno = hoje.getFullYear();
  let filtroAtivasBusca = "";
  let filtroCobBusca = "";
  let filtroFatBusca = "";
  let filtroNfBusca = "";
  let filtroNfStatus = "sem";
  let nfUploadAlvo = null;

  function el(id) {
    return document.getElementById(id);
  }

  function esc(s) {
    return String(s ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function setStatus(msg, err) {
    const n = el("asf_status");
    if (!n) return;
    n.textContent = msg || "";
    n.classList.toggle("is-err", !!err);
  }

  function setTab(tab) {
    tabAtual = tab || "faturamento";
    document.querySelectorAll(".Asf_Tab").forEach((btn) => {
      const on = btn.getAttribute("data-tab") === tabAtual;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", on ? "true" : "false");
    });
    document.querySelectorAll(".Asf_Panel").forEach((pane) => {
      const on = pane.getAttribute("data-tab-panel") === tabAtual;
      pane.classList.toggle("is-active", on);
      pane.hidden = !on;
    });
  }

  function linhaAtivaHtml(a) {
    const benef =
      a.beneficio && a.beneficio !== "—"
        ? `<div>${esc(a.beneficio)}</div>${
            a.beneficio_prazo && a.beneficio_prazo !== "—"
              ? `<div class="Asf_Muted">${esc(a.beneficio_prazo)}</div>`
              : ""
          }`
        : "—";
    const valor = a.cobrado_beneficio || a.ciclo || "—";
    const efiTag = a.recorrencia_efi
      ? `<div class="Asf_Muted">Efí · recorrente</div>`
      : `<div class="Asf_Muted">Sem Efí (legado)</div>`;
    return `<tr>
        <td><strong>${esc(a.nome)}</strong><div class="Asf_Muted">#${esc(a.id_tenant)} · ${esc(a.slug || "—")}</div>${efiTag}</td>
        <td>${esc(a.plano_label)}</td>
        <td>${esc(a.periodicidade_label)}</td>
        <td>${esc(a.forma_label)}</td>
        <td><strong>${esc(valor)}</strong></td>
        <td>${benef}</td>
        <td>${esc(a.inicio_cobranca_br || "—")}</td>
        <td>${esc(a.proxima_cobranca_br || "—")}</td>
        <td class="Asf_ColAcoes">${btnMenuAtiva(a)}</td>
      </tr>`;
  }

  function kpisHtml(items) {
    return (items || [])
      .map((k) => {
        const cls = k.cls ? ` Asf_Kpi ${k.cls}` : " Asf_Kpi";
        return `<div class="${cls.trim()}"><span>${esc(k.label)}</span><strong>${esc(k.value)}</strong></div>`;
      })
      .join("");
  }

  function emptyRow(cols, msg) {
    return `<tr><td colspan="${cols}" class="Asf_Empty">${esc(msg)}</td></tr>`;
  }

  function btnMenuFatura(a) {
    const pista = a.lembrete_rotulo
      ? `<div class="Asf_Muted">${esc(a.lembrete_rotulo)}</div>`
      : "";
    const grupo = String(a.status_grupo || a.status || "").toLowerCase();
    return `<div class="Asf_Acoes"><button type="button" class="Asf_MenuBtn" data-asf-menu="1" aria-label="Ações da cobrança" aria-haspopup="menu" title="Ações" data-id="${esc(a.id_fatura)}" data-tenant="${esc(a.id_tenant)}" data-nome="${esc(a.nome)}" data-ref="${esc(a.referencia || a.id_fatura)}" data-valor="${esc(a.valor)}" data-status-grupo="${esc(grupo)}">⋮</button>${pista}</div>`;
  }

  function btnMenuAtiva(a) {
    const efi = a.recorrencia_efi ? "1" : "0";
    const criar = a.pode_criar_efi ? "1" : "0";
    const cancelar = a.pode_cancelar !== false ? "1" : "0";
    return `<div class="Asf_Acoes"><button type="button" class="Asf_MenuBtn" data-asf-menu-ativa="1" aria-label="Ações da assinatura" aria-haspopup="menu" title="Ações" data-tenant="${esc(a.id_tenant)}" data-nome="${esc(a.nome)}" data-slug="${esc(a.slug || "")}" data-efi="${efi}" data-criar-efi="${criar}" data-cancelar="${cancelar}">⋮</button></div>`;
  }

  function badgeStatus(a) {
    const grupo = String(a.status_grupo || "").toLowerCase();
    const st = String(a.status || "").toLowerCase();
    let cls = "is-pendente";
    if (grupo === "pago" || st === "pago") cls = "is-pago";
    else if (grupo === "bloqueado" || st === "bloqueado") cls = "is-bloqueado";
    else if (grupo === "cancelado" || st === "cancelado") cls = "is-cancelado";
    else if (st === "vencido") cls = "is-vencido";
    return `<span class="Asf_Badge ${cls}">${esc(a.status_label || a.status || "—")}</span>`;
  }

  function preencherAnos() {
    const y0 = hoje.getFullYear();
    ["asf_ano", "asf_ano_cob", "asf_ano_cx", "asf_ano_nf", "asf_ano_cancel"].forEach((id) => {
      const sel = el(id);
      if (!sel || sel.options.length) return;
      for (let y = y0 + 1; y >= y0 - 5; y--) {
        const opt = document.createElement("option");
        opt.value = String(y);
        opt.textContent = String(y);
        sel.appendChild(opt);
      }
      sel.value = String(filtroAno);
    });
    ["asf_mes", "asf_mes_cob", "asf_mes_cx", "asf_mes_nf", "asf_mes_cancel"].forEach((id) => {
      const mes = el(id);
      if (mes) mes.value = String(filtroMes);
    });
  }

  function syncFiltroSelects() {
    ["asf_mes", "asf_mes_cob", "asf_mes_cx", "asf_mes_nf", "asf_mes_cancel"].forEach((id) => {
      const n = el(id);
      if (n) n.value = String(filtroMes);
    });
    ["asf_ano", "asf_ano_cob", "asf_ano_cx", "asf_ano_nf", "asf_ano_cancel"].forEach((id) => {
      const n = el(id);
      if (n) n.value = String(filtroAno);
    });
  }

  function lerFiltros() {
    let mesSrc = el("asf_mes")?.value || el("asf_mes_cob")?.value || el("asf_mes_cx")?.value || el("asf_mes_nf")?.value;
    let anoSrc = el("asf_ano")?.value || el("asf_ano_cob")?.value || el("asf_ano_cx")?.value || el("asf_ano_nf")?.value;
    if (tabAtual === "conciliacao") {
      mesSrc = el("asf_mes_cx")?.value || mesSrc;
      anoSrc = el("asf_ano_cx")?.value || anoSrc;
    } else if (tabAtual === "nota-fiscal") {
      mesSrc = el("asf_mes_nf")?.value || mesSrc;
      anoSrc = el("asf_ano_nf")?.value || anoSrc;
    } else if (tabAtual === "faturamento") {
      mesSrc = el("asf_mes")?.value || mesSrc;
      anoSrc = el("asf_ano")?.value || anoSrc;
    } else if (tabAtual === "cobrancas") {
      mesSrc = el("asf_mes_cob")?.value || mesSrc;
      anoSrc = el("asf_ano_cob")?.value || anoSrc;
    } else if (tabAtual === "cancelados") {
      mesSrc = el("asf_mes_cancel")?.value || mesSrc;
      anoSrc = el("asf_ano_cancel")?.value || anoSrc;
    }
    filtroMes = parseInt(mesSrc || filtroMes, 10) || filtroMes;
    filtroAno = parseInt(anoSrc || filtroAno, 10) || filtroAno;
    syncFiltroSelects();
    filtroAtivasBusca = (el("asf_ativas_busca")?.value || "").trim().toLowerCase();
    filtroCobBusca = (el("asf_cob_busca")?.value || "").trim().toLowerCase();
    filtroFatBusca = (el("asf_fat_busca")?.value || "").trim().toLowerCase();
    filtroNfBusca = (el("asf_nf_busca")?.value || "").trim().toLowerCase();
    filtroNfStatus = (el("asf_nf_status")?.value || "").trim().toLowerCase();
  }

  function matchBusca(item, q) {
    if (!q) return true;
    const nome = String(item.nome || "").toLowerCase();
    const slug = String(item.slug || "").toLowerCase();
    const id = String(item.id_tenant || "");
    return nome.includes(q) || slug.includes(q) || id === q;
  }

  function renderCobrancas(data) {
    const f = data?.filtros || {};
    if (f.mes) filtroMes = Number(f.mes);
    if (f.ano) filtroAno = Number(f.ano);
    syncFiltroSelects();
    const mesLbl = f.mes_label || `${String(filtroMes).padStart(2, "0")}/${filtroAno}`;
    const r = data?.resumo || {};
    const sync = data?.sync || {};
    const syncEl = el("asf_cob_sync");
    if (syncEl) {
      if (sync.ok || sync.consultadas) {
        syncEl.hidden = false;
        syncEl.classList.remove("is-err");
        syncEl.textContent = `Sync Efí: ${sync.consultadas ?? 0} consultada(s) · ${sync.alterados ?? 0} alterada(s) · ${sync.pagos ?? 0} paga(s).`;
      } else if (sync.message) {
        syncEl.hidden = false;
        syncEl.classList.add("is-err");
        syncEl.textContent = `Sync Efí: ${sync.message}`;
      } else {
        syncEl.hidden = true;
      }
    }
    const boxKpi = el("asf_cob_kpis");
    if (boxKpi) {
      boxKpi.innerHTML = kpisHtml([
        { label: "Planos ativos", value: String(r.qtd_ativos ?? 0) },
        { label: "Cobrança do mês", value: String(r.qtd_enviadas ?? 0), cls: "is-ok" },
        {
          label: "Ciclo vigente / aguardando",
          value: String((r.qtd_ciclo_vigente ?? 0) + (r.qtd_aguardando ?? 0)),
        },
        { label: "Falta emitir", value: String(r.qtd_sem_cobranca ?? 0), cls: "is-warn" },
      ]);
    }
    const all = data?.itens || [];
    const itens = all.filter((a) => matchBusca(a, filtroCobBusca));
    const hint = el("asf_cob_hint");
    if (hint) {
      hint.textContent = all.length
        ? filtroCobBusca
          ? `${itens.length} de ${all.length} · competência ${mesLbl}`
          : `${all.length} ativo(s) · ${r.qtd_enviadas ?? 0} com cobrança em ${mesLbl}`
        : `Nenhum plano ativo · ${mesLbl}`;
    }
    const tb = el("asf_cob_tbody");
    if (!tb) return;
    if (!itens.length) {
      tb.innerHTML = emptyRow(
        11,
        filtroCobBusca ? "Nenhum tenant encontrado com essa busca." : "Nenhum plano ativo para cruzar cobranças."
      );
      return;
    }
    tb.innerHTML = itens
      .map((a) => {
        const envLabel = a.cobranca_enviada_label || (a.cobranca_enviada ? "Sim" : "Não");
        const stGrupo = String(a.status_grupo || a.status || "").toLowerCase();
        let envCls = "is-pendente";
        if (envLabel === "Sim" || stGrupo === "pago") envCls = "is-pago";
        else if (envLabel === "Ciclo vigente" || stGrupo === "ciclo_vigente") envCls = "is-pago";
        else if (envLabel === "Aguardando" || envLabel === "N/A" || stGrupo === "aguardando") envCls = "is-starter";
        else if (envLabel === "Não") envCls = "is-vencido";
        let stCls = "is-pendente";
        if (stGrupo === "pago" || stGrupo === "ciclo_vigente") stCls = "is-pago";
        else if (stGrupo === "bloqueado") stCls = "is-bloqueado";
        else if (stGrupo === "cancelado") stCls = "is-cancelado";
        else if (stGrupo === "vencido" || stGrupo === "nao_emitida") stCls = "is-vencido";
        else if (stGrupo === "aguardando" || stGrupo === "cortesia") stCls = "is-starter";
        const menu =
          a.id_fatura != null
            ? btnMenuFatura({
                ...a,
                lembrete_rotulo: "",
                status_grupo: a.status_grupo || a.status,
                status_label: a.status_label,
              })
            : "—";
        const formaExtra =
          a.forma_pagamento === "cartao" || a.forma_pagamento === "credit_card"
            ? a.recorrencia_efi
              ? `<div class="Asf_Muted">Efí recorrente</div>`
              : `<div class="Asf_Muted">Cartão</div>`
            : "";
        const motivo = a.motivo_nao_emitida
          ? `<div class="Asf_Muted Asf_MotivoCob">${esc(a.motivo_nao_emitida)}</div>`
          : "";
        return `<tr>
          <td><strong>${esc(a.nome)}</strong><div class="Asf_Muted">#${esc(a.id_tenant)}${a.slug ? " · " + esc(a.slug) : ""}</div></td>
          <td>${esc(a.plano_label)}${a.periodicidade_label ? `<div class="Asf_Muted">${esc(a.periodicidade_label)}</div>` : ""}</td>
          <td>${esc(a.inicio_cobranca_br || "—")}</td>
          <td>${esc(a.forma_label || "—")}${formaExtra}</td>
          <td><strong>${esc(a.valor_plano || "—")}</strong></td>
          <td>${esc(a.cupom_validade || "—")}</td>
          <td><span class="Asf_Badge ${envCls}">${esc(envLabel)}</span>${motivo}</td>
          <td>${esc(a.valor_cobrado || "—")}</td>
          <td>${esc(a.vencimento_br || "—")}</td>
          <td><span class="Asf_Badge ${stCls}">${esc(a.status_label || "—")}</span></td>
          <td class="Asf_ColAcoes">${menu}</td>
        </tr>`;
      })
      .join("");
  }

  function renderAtivas(data) {
    const r = data?.resumo || {};
    const boxKpi = el("asf_ativas_kpis");
    if (boxKpi) {
      boxKpi.innerHTML = kpisHtml([
        { label: "Pagantes (MRR)", value: String(r.qtd ?? 0) },
        { label: "Cortesia / 100%", value: String(r.qtd_cortesia ?? 0) },
        { label: "MRR (provisão)", value: r.mrr || "R$ 0,00", cls: "is-ok" },
        { label: "ARR", value: r.arr || "R$ 0,00" },
      ]);
    }
    const itens = (data?.itens || []).filter((a) => matchBusca(a, filtroAtivasBusca));
    const total = (data?.itens || []).length;
    const hint = el("asf_ativas_hint");
    if (hint) {
      hint.textContent = total
        ? filtroAtivasBusca
          ? `${itens.length} de ${total} pagante(s)`
          : `${total} plano(s) que contam no MRR`
        : "Nenhum plano pago ativo";
    }
    const tb = el("asf_ativas_tbody");
    if (tb) {
      if (!itens.length) {
        tb.innerHTML = emptyRow(
          9,
          filtroAtivasBusca ? "Nenhum tenant encontrado com essa busca." : "Nenhum plano ativo com cobrança."
        );
      } else {
        tb.innerHTML = itens.map(linhaAtivaHtml).join("");
      }
    }

    const cortesiaAll = data?.cortesia || [];
    const cortesia = cortesiaAll.filter((a) => matchBusca(a, filtroAtivasBusca));
    const hintC = el("asf_cortesia_hint");
    if (hintC) {
      hintC.textContent = cortesiaAll.length
        ? filtroAtivasBusca
          ? `${cortesia.length} de ${cortesiaAll.length} · não entram no MRR`
          : `${cortesiaAll.length} cortesia / cupom 100% · não entram no MRR`
        : "Nenhuma cortesia ativa";
    }
    const tbc = el("asf_cortesia_tbody");
    if (tbc) {
      tbc.innerHTML = cortesia.length
        ? cortesia.map(linhaAtivaHtml).join("")
        : emptyRow(
            9,
            filtroAtivasBusca ? "Nenhum tenant encontrado com essa busca." : "Nenhuma cortesia / cupom 100%."
          );
    }
  }

  function renderInad(data) {
    const r = data?.resumo || {};
    el("asf_inad_kpis").innerHTML = kpisHtml([
      { label: "Em atraso", value: String(r.qtd_atraso ?? 0), cls: "is-danger" },
      { label: "Valor em atraso", value: r.valor_atraso || "R$ 0,00", cls: "is-warn" },
      { label: "Rebaixamentos", value: String(r.qtd_rebaixados ?? 0) },
      { label: "Ainda no Explorar", value: String(r.qtd_ainda_starter ?? 0) },
    ]);

    const atraso = data?.em_atraso || [];
    el("asf_atraso_hint").textContent = atraso.length
      ? `${atraso.length} com fatura vencida/pendente`
      : "Nenhum em atraso";
    const tba = el("asf_atraso_tbody");
    if (!atraso.length) {
      tba.innerHTML = emptyRow(8, "Nenhuma assinatura paga em atraso.");
    } else {
      tba.innerHTML = atraso
        .map((a) => {
          const st = String(a.status || "").toLowerCase();
          const badge = st === "vencido" ? "is-vencido" : "is-pendente";
          return `<tr>
          <td><strong>${esc(a.nome)}</strong><div class="Asf_Muted">#${esc(a.id_tenant)}</div></td>
          <td>${esc(a.plano_label)}</td>
          <td>${esc(a.referencia || a.id_fatura)}</td>
          <td><span class="Asf_Badge ${badge}">${esc(a.status)}</span></td>
          <td>${esc(a.vencimento_br)}</td>
          <td><strong>${esc(a.valor)}</strong></td>
          <td>${esc(a.forma_label)}</td>
          <td>${btnMenuFatura(a)}</td>
        </tr>`;
        })
        .join("");
    }

    const rebaix = data?.rebaixados || [];
    el("asf_rebaix_hint").textContent = rebaix.length
      ? `${rebaix.length} registro(s) · ${r.qtd_ainda_starter || 0} ainda no Explorar`
      : "Nenhum rebaixamento registrado";
    const tbr = el("asf_rebaix_tbody");
    if (!rebaix.length) {
      tbr.innerHTML = emptyRow(6, "Nenhum rebaixamento por inadimplência.");
      return;
    }
    tbr.innerHTML = rebaix
      .map((a) => {
        const atual = a.ainda_starter
          ? `<span class="Asf_Badge is-starter">${esc(a.plano_atual_label)}</span>`
          : esc(a.plano_atual_label);
        return `<tr>
        <td><strong>${esc(a.nome)}</strong><div class="Asf_Muted">#${esc(a.id_tenant)}</div></td>
        <td>${atual}</td>
        <td>${esc(a.plano_origem_label)}</td>
        <td>${esc(a.rebaixado_br)}</td>
        <td>${esc(a.referencia || a.id_fatura)}</td>
        <td>${esc(a.valor)}</td>
      </tr>`;
      })
      .join("");
  }

  function renderChart(serie) {
    const box = el("asf_chart");
    if (!box) return;
    const meses = serie?.meses || [];
    const ano = serie?.ano || filtroAno;
    const grafAno = el("asf_graf_ano");
    const grafHint = el("asf_graf_hint");
    if (grafAno) grafAno.textContent = String(ano);
    if (grafHint) {
      grafHint.textContent = `Ano ${ano} · ${serie?.pago_ano || "R$ 0,00"} pagos`;
    }

    let max = 0;
    meses.forEach((m) => {
      max = Math.max(max, Number(m.pago_centavos || 0));
    });
    if (max <= 0) max = 1;

    box.innerHTML = meses
      .map((m) => {
        const pago = Number(m.pago_centavos || 0);
        const hPago = Math.max(pago > 0 ? 8 : 0, Math.round((pago / max) * 100));
        const on = Number(m.mes) === filtroMes ? " is-sel" : "";
        const valorTopo =
          pago > 0
            ? `<span class="Asf_BarValor">${esc(m.pago)}</span>`
            : `<span class="Asf_BarValor is-zero">—</span>`;
        return `<button type="button" class="Asf_BarGroup${on}" data-mes="${esc(m.mes)}" title="${esc(m.mes_label)}: ${esc(m.pago)}">
          ${valorTopo}
          <div class="Asf_Bars">
            <div class="Asf_Bar Asf_Bar--pago" style="height:${hPago}%"></div>
          </div>
          <span class="Asf_BarLabel">${esc(m.mes_label)}</span>
        </button>`;
      })
      .join("");

    box.querySelectorAll(".Asf_BarGroup").forEach((btn) => {
      btn.addEventListener("click", () => {
        const m = parseInt(btn.getAttribute("data-mes") || "0", 10);
        if (!m) return;
        const mesSel = el("asf_mes");
        if (mesSel) mesSel.value = String(m);
        carregar();
      });
    });
  }

  function renderBloq(data) {
    const r = data?.resumo || {};
    const sync = data?.sync || {};
    const boxKpi = el("asf_bloq_kpis");
    if (boxKpi) {
      boxKpi.innerHTML = kpisHtml([
        { label: "Itens", value: String(r.qtd ?? 0), cls: "is-warn" },
        { label: "Bloqueado (lista)", value: r.valor || "R$ 0,00", cls: "is-danger" },
        { label: "MED na Efí", value: r.bloqueio_med_efi || "R$ 0,00", cls: "is-danger" },
        { label: "Saldo Efí", value: r.saldo_efi || "R$ 0,00" },
      ]);
    }
    const hint = el("asf_bloq_hint");
    const itens = data?.itens || [];
    if (hint) {
      hint.textContent = itens.length
        ? `${itens.length} bloqueio(s) — MED / saldo contestado`
        : "Nenhum bloqueio listado. Confira o sync abaixo.";
    }
    const syncEl = el("asf_bloq_sync");
    if (syncEl) {
      if (sync.ok) {
        syncEl.textContent = `Sync Efí: ${sync.total_med ?? 0} MED · ${sync.abertos ?? 0} aberto(s) · ${sync.atualizados ?? 0} fatura(s) · ${sync.sem_fatura ?? 0} sem vínculo. Bloqueio MED conta: ${r.bloqueio_med_efi || "R$ 0,00"}.`;
        syncEl.classList.remove("is-err");
      } else {
        syncEl.textContent = sync.message
          ? `Sync Efí falhou: ${sync.message}`
          : "Sync Efí falhou. Ative gn.infractions.read e gn.balance.read na aplicação Efí (API Pix) e atualize.";
        syncEl.classList.add("is-err");
      }
    }
    const tb = el("asf_bloq_tbody");
    if (!tb) return;
    if (!itens.length) {
      const extra =
        Number(sync.bloqueio_med_centavos || 0) > 0
          ? ` Há ${r.bloqueio_med_efi || "valor"} bloqueado na conta Efí, mas a API de infrações não trouxe itens (escopo ou período).`
          : "";
      tb.innerHTML = emptyRow(8, `Nenhum item. Ao atualizar consultamos a Efí.${extra}`);
      return;
    }
    tb.innerHTML = itens
      .map((a) => {
        const med = `<span class="Asf_Badge is-bloqueado">${esc(a.med_status_label || a.med_status || "Bloqueio")}</span>`;
        const proto = a.protocolo ? `<div class="Asf_Muted">Prot. ${esc(a.protocolo)}</div>` : "";
        const tenantId = a.id_tenant ? `#${esc(a.id_tenant)}` : "—";
        const vinculo = a.vinculado
          ? ""
          : `<div class="Asf_Muted">Só na Efí (sem fatura local)</div>`;
        const acoes = a.id_fatura
          ? btnMenuFatura({ ...a, status_grupo: "bloqueado", lembrete_rotulo: "" })
          : "—";
        return `<tr>
          <td><strong>${esc(a.nome)}</strong><div class="Asf_Muted">${tenantId}</div>${vinculo}</td>
          <td>${esc(a.plano_label || "—")}</td>
          <td>${esc(a.referencia || a.id_fatura || "—")}${proto}</td>
          <td><strong>${esc(a.valor)}</strong></td>
          <td>${esc(a.pago_br || "—")}</td>
          <td>${med}<div class="Asf_Muted">${esc(a.med_atualizado_br || "")}</div></td>
          <td>${esc(a.med_razao || "—")}</td>
          <td class="Asf_ColAcoes">${acoes}</td>
        </tr>`;
      })
      .join("");
  }

  function renderConciliacao(data) {
    const r = data?.resumo || {};
    const f = data?.filtros || {};
    if (f.mes) filtroMes = Number(f.mes);
    if (f.ano) filtroAno = Number(f.ano);
    syncFiltroSelects();

    const mesLbl = f.mes_label || `${String(filtroMes).padStart(2, "0")}/${filtroAno}`;
    const box = el("asf_cx_kpis");
    if (box) {
      box.innerHTML = kpisHtml([
        { label: `Recebido ${mesLbl}`, value: r.recebido_mes || "R$ 0,00", cls: "is-ok" },
        { label: `Pagos (qtd)`, value: String(r.pago_mes_qtd ?? 0), cls: "is-ok" },
        { label: `Bloqueado ${mesLbl}`, value: r.bloqueado_mes || "R$ 0,00", cls: "is-danger" },
        {
          label: "Pendentes c/ charge",
          value: `${r.divergencias_qtd ?? 0} · ${r.divergencias || "R$ 0,00"}`,
          cls: Number(r.divergencias_qtd || 0) > 0 ? "is-warn" : "",
        },
      ]);
    }

    const recebidos = data?.recebidos_mes || [];
    const hintR = el("asf_cx_recebidos_hint");
    if (hintR) {
      hintR.textContent = recebidos.length
        ? `${recebidos.length} charge(s) · ${r.recebido_mes || "R$ 0,00"} (só Efí, por data de pagamento)`
        : `Nenhum recebimento Efí em ${mesLbl}`;
    }
    const tbr = el("asf_cx_recebidos_tbody");
    if (tbr) {
      if (!recebidos.length) {
        tbr.innerHTML = emptyRow(7, "Nenhuma cobrança Efí paga neste mês de caixa.");
      } else {
        tbr.innerHTML = recebidos
          .map((a) => {
            return `<tr>
              <td><strong>${esc(a.pago_br)}</strong><div class="Asf_Muted">venc. ${esc(a.vencimento_br || "—")}</div></td>
              <td><strong>${esc(a.nome)}</strong><div class="Asf_Muted">#${esc(a.id_tenant)} · ${esc(a.referencia || a.id_fatura)}</div></td>
              <td><code>${esc(a.efi_charge_id)}</code></td>
              <td>${esc(a.forma_label)}</td>
              <td>${badgeStatus(a)}</td>
              <td><strong>${esc(a.valor)}</strong></td>
              <td class="Asf_ColAcoes">${btnMenuFatura({ ...a, lembrete_rotulo: "" })}</td>
            </tr>`;
          })
          .join("");
      }
    }

    const divs = data?.divergencias || [];
    const hintD = el("asf_cx_div_hint");
    if (hintD) {
      hintD.textContent = divs.length
        ? `${divs.length} charge(s) ainda pendente(s) no Drop — rode “Sincronizar com Efí”`
        : "Nenhuma pendência com charge Efí";
    }
    const tbd = el("asf_cx_div_tbody");
    if (tbd) {
      if (!divs.length) {
        tbd.innerHTML = emptyRow(7, "Nenhuma divergência potencial.");
      } else {
        tbd.innerHTML = divs
          .map((a) => {
            return `<tr>
              <td><strong>${esc(a.vencimento_br)}</strong></td>
              <td><strong>${esc(a.nome)}</strong><div class="Asf_Muted">#${esc(a.id_tenant)} · ${esc(a.referencia || a.id_fatura)}</div></td>
              <td><code>${esc(a.efi_charge_id)}</code></td>
              <td>${esc(a.forma_label)}</td>
              <td><span class="Asf_Badge is-pendente">${esc(a.status_label)}</span></td>
              <td><strong>${esc(a.valor)}</strong></td>
              <td class="Asf_ColAcoes">${btnMenuFatura({ ...a, status_grupo: "aberto", lembrete_rotulo: "" })}</td>
            </tr>`;
          })
          .join("");
      }
    }
  }

  function renderFat(data) {
    const r = data?.resumo || {};
    const f = data?.filtros || {};
    if (f.mes) filtroMes = Number(f.mes);
    if (f.ano) filtroAno = Number(f.ano);
    syncFiltroSelects();

    const mesLbl = f.mes_label || `${String(filtroMes).padStart(2, "0")}/${filtroAno}`;
    const boxKpi = el("asf_fat_kpis");
    if (boxKpi) {
      boxKpi.innerHTML = kpisHtml([
        { label: `Pago ${mesLbl}`, value: r.pago_mes || "R$ 0,00", cls: "is-ok" },
        { label: `Pagamentos`, value: String(r.pago_mes_qtd ?? 0), cls: "is-ok" },
        { label: "Ticket médio", value: r.ticket_medio || "R$ 0,00" },
        { label: `Pago no ano`, value: r.pago_ano || "R$ 0,00" },
      ]);
    }

    renderChart(data?.serie_ano);

    const todas = data?.emitidas_mes || [];
    const filtradas = todas.filter((a) => matchBusca(a, filtroFatBusca));
    const hint = el("asf_emitidas_hint");
    if (hint) {
      hint.textContent = todas.length
        ? filtroFatBusca
          ? `${filtradas.length} de ${todas.length} pagamento(s) em ${mesLbl}`
          : `${todas.length} pagamento(s) em ${mesLbl}`
        : `Nenhum pagamento em ${mesLbl}`;
    }
    const tba = el("asf_emitidas_tbody");
    if (!tba) return;
    if (!filtradas.length) {
      tba.innerHTML = emptyRow(
        8,
        todas.length ? "Nenhum pagamento com essa busca." : "Nenhum pagamento neste mês."
      );
      return;
    }
    tba.innerHTML = filtradas
      .map((a) => {
        const menu = btnMenuFatura({ ...a, lembrete_rotulo: "" });
        return `<tr>
          <td><strong>${esc(a.pago_br || "—")}</strong><div class="Asf_Muted">venc. ${esc(a.vencimento_br || "—")}</div></td>
          <td><strong>${esc(a.nome)}</strong><div class="Asf_Muted">#${esc(a.id_tenant)}</div></td>
          <td>${esc(a.plano_label)}</td>
          <td>${esc(a.referencia || a.id_fatura)}</td>
          <td>${badgeStatus(a)}</td>
          <td>${esc(a.forma_label)}</td>
          <td><strong>${esc(a.valor)}</strong></td>
          <td class="Asf_ColAcoes">${menu}</td>
        </tr>`;
      })
      .join("");
  }

  function renderCancelados(data) {
    const r = data?.resumo || {};
    const f = data?.filtros || {};
    if (f.mes) filtroMes = Number(f.mes);
    if (f.ano) filtroAno = Number(f.ano);
    syncFiltroSelects();
    const mesLbl = f.mes_label || `${String(filtroMes).padStart(2, "0")}/${filtroAno}`;
    const box = el("asf_cancel_kpis");
    if (box) {
      box.innerHTML = kpisHtml([
        { label: `Planos ${mesLbl}`, value: String(r.qtd_planos ?? 0), cls: "is-warn" },
        { label: `Cobranças ${mesLbl}`, value: String(r.qtd_cobrancas ?? 0), cls: "is-danger" },
        { label: "Valor cancelado", value: r.valor_cobrancas || "R$ 0,00", cls: "is-danger" },
      ]);
    }
    const planos = data?.planos || [];
    const hintP = el("asf_cancel_planos_hint");
    if (hintP) {
      hintP.textContent = planos.length
        ? `${planos.length} plano(s) cancelado(s) em ${mesLbl}`
        : `Nenhum plano cancelado em ${mesLbl}`;
    }
    const tbp = el("asf_cancel_planos_tbody");
    if (tbp) {
      tbp.innerHTML = planos.length
        ? planos
            .map(
              (a) => `<tr>
          <td><strong>${esc(a.nome)}</strong><div class="Asf_Muted">#${esc(a.id_tenant)}</div></td>
          <td>${esc(a.plano_label)}</td>
          <td>${esc(a.cancelado_br || "—")}</td>
          <td>${esc(a.efi || "—")}</td>
        </tr>`
            )
            .join("")
        : emptyRow(4, "Nenhum plano cancelado neste mês.");
    }
    const cob = data?.cobrancas || [];
    const hintC = el("asf_cancel_cob_hint");
    if (hintC) {
      hintC.textContent = cob.length
        ? `${cob.length} cobrança(s) · ${r.valor_cobrancas || "R$ 0,00"}`
        : `Nenhuma cobrança cancelada em ${mesLbl}`;
    }
    const tbc = el("asf_cancel_cob_tbody");
    if (tbc) {
      tbc.innerHTML = cob.length
        ? cob
            .map(
              (a) => `<tr>
          <td><strong>${esc(a.cancelado_br || "—")}</strong></td>
          <td><strong>${esc(a.nome)}</strong><div class="Asf_Muted">#${esc(a.id_tenant)}</div></td>
          <td>${esc(a.plano_label)}</td>
          <td>${esc(a.referencia || a.id_fatura || "—")}</td>
          <td>${esc(a.forma_label || "—")}</td>
          <td><strong>${esc(a.valor)}</strong></td>
        </tr>`
            )
            .join("")
        : emptyRow(6, "Nenhuma cobrança cancelada neste mês.");
    }
  }

  function renderNotaFiscal(data) {
    const r = data?.resumo || {};
    const mesLbl = data?.filtros?.mes_label || `${String(filtroMes).padStart(2, "0")}/${filtroAno}`;
    const qtd = Number(r.qtd || 0);
    const com = Number(r.com_nf || 0);
    const sem = Number(r.sem_nf || 0);
    const box = el("asf_nf_kpis");
    if (box) {
      box.innerHTML = kpisHtml([
        { label: "A emitir", value: String(sem), cls: "is-warn" },
        { label: "Anexadas", value: String(com), cls: "is-ok" },
        { label: "Pagas (com valor)", value: String(qtd) },
        { label: "Valor pendente", value: r.valor_sem_nf || "R$ 0,00", cls: "is-warn" },
      ]);
    }
    const prog = el("asf_nf_progress");
    const bar = el("asf_nf_progress_bar");
    const progTxt = el("asf_nf_progress_txt");
    if (prog && bar && progTxt) {
      if (qtd > 0) {
        const pct = Math.round((com / qtd) * 100);
        prog.hidden = false;
        bar.style.width = `${pct}%`;
        progTxt.textContent =
          pct >= 100
            ? `Mês ${mesLbl} concluído — todas as notas anexadas`
            : `${com} de ${qtd} anexada(s) · ${pct}% do mês ${mesLbl}`;
      } else {
        prog.hidden = true;
      }
    }
    const todas = data?.itens || [];
    const filtradas = todas.filter((a) => {
      if (!matchBusca(a, filtroNfBusca)) return false;
      if (filtroNfStatus === "sem" && a.tem_nf) return false;
      if (filtroNfStatus === "com" && !a.tem_nf) return false;
      return true;
    });
    const hint = el("asf_nf_hint");
    if (hint) {
      hint.textContent = todas.length
        ? filtroNfBusca || filtroNfStatus
          ? `${filtradas.length} de ${todas.length} · ${mesLbl}`
          : `${todas.length} cobrança(s) · ${mesLbl}`
        : `Nada a emitir em ${mesLbl}`;
    }
    const tb = el("asf_nf_tbody");
    if (!tb) return;
    if (!filtradas.length) {
      tb.innerHTML = emptyRow(
        9,
        todas.length
          ? "Nenhuma cobrança com esses filtros."
          : "Nenhuma cobrança paga com valor neste mês."
      );
      return;
    }
    tb.innerHTML = filtradas
      .map((a) => {
        const badge = a.tem_nf
          ? `<span class="Asf_NfStatus is-ok"><i></i>Anexada<span class="Asf_NfStatusMeta">${esc(a.nf_anexado_br || "")}</span></span>`
          : `<span class="Asf_NfStatus is-pend"><i></i>Pendente</span>`;
        const dados = `<button type="button" class="Asf_ChipBtn" data-nf-dados="${esc(a.id_fatura)}" title="Abrir dados para emissão na H74">
            <span class="Asf_ChipIco" aria-hidden="true">⧉</span>
            <span>Dados NF</span>
          </button>`;
        const pdf = a.tem_nf
          ? `<div class="Asf_Acoes Asf_Acoes--nf">
              <button type="button" class="Asf_ChipBtn" data-nf-ver="${esc(a.id_fatura)}" title="Abrir PDF anexado">
                <span class="Asf_ChipIco" aria-hidden="true">▣</span><span>Ver PDF</span>
              </button>
              <button type="button" class="Asf_ChipBtn is-ghost" data-nf-anexar="${esc(a.id_fatura)}" data-nf-nome="${esc(a.nome)}" title="Substituir PDF">
                <span>Trocar</span>
              </button>
            </div>`
          : `<div class="Asf_Acoes Asf_Acoes--nf">
              <button type="button" class="Asf_ChipBtn" data-nf-anexar="${esc(a.id_fatura)}" data-nf-nome="${esc(a.nome)}" title="Anexar PDF da NFS-e">
                <span class="Asf_ChipIco" aria-hidden="true">↑</span><span>Anexar PDF</span>
              </button>
            </div>`;
        const inicial = esc(String(a.nome || "?").trim().charAt(0).toUpperCase() || "?");
        return `<tr class="${a.tem_nf ? "is-nf-ok" : "is-nf-pend"}">
          <td><strong>${esc(a.pago_br || "—")}</strong></td>
          <td>
            <div class="Asf_NfTenant">
              <span class="Asf_NfAvatar" aria-hidden="true">${inicial}</span>
              <span>
                <strong>${esc(a.nome)}</strong>
                <span class="Asf_Muted">#${esc(a.id_tenant)}</span>
              </span>
            </div>
          </td>
          <td>${esc(a.plano_label)}</td>
          <td><span class="Asf_RefPill">${esc(a.referencia || a.id_fatura)}</span></td>
          <td>${esc(a.forma_label)}</td>
          <td><strong class="Asf_NfValor">${esc(a.valor)}</strong></td>
          <td>${badge}</td>
          <td class="Asf_ColDados">${dados}</td>
          <td class="Asf_ColAcoes">${pdf}</td>
        </tr>`;
      })
      .join("");
  }

  function campoCopia(label, valor, obrigatorio) {
    const v = String(valor ?? "");
    const vazio = !v.trim();
    const star = obrigatorio ? " *" : "";
    const show = vazio ? "—" : v;
    return `<label class="Asf_CopyField${vazio ? " is-empty" : ""}">
      <span class="Asf_CopyLabel">${esc(label)}${star}</span>
      <span class="Asf_CopyRow">
        <input type="text" readonly value="${esc(show)}" data-copy-val="${esc(v)}" />
        <button type="button" class="Asf_CopyBtn" data-copy-btn title="Copiar ${esc(label)}" aria-label="Copiar ${esc(label)}" ${vazio ? "disabled" : ""}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2" stroke="currentColor" stroke-width="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>
        </button>
      </span>
    </label>`;
  }

  function htmlDadosNf(item) {
    const t = item?.tomador || {};
    const s = item?.servico || {};
    const faltando = ["documento", "nome", "cep", "endereco", "numero", "bairro", "cidade", "uf"]
      .filter((k) => !String(t[k] || "").trim()).length;
    const aviso = faltando
      ? `<p class="Asf_NfAviso">Faltam ${faltando} dado(s) no cadastro do tenant — complete antes de emitir.</p>`
      : `<p class="Asf_NfOk">Cadastro completo para colar na H74.</p>`;
    return `<div class="Asf_NfModalTop">
        <div>
          <p class="Asf_NfEyebrow">Tomador · NFS-e</p>
          <p class="Asf_NfModalSub">${esc(item.plano_label || "")} · ${esc(item.referencia || "")} · ${esc(item.valor || "")}</p>
        </div>
        ${aviso}
      </div>
      <div class="Asf_CopyGrid">
        ${campoCopia("CPF / CNPJ", t.documento, true)}
        ${campoCopia("Nome / Razão social", t.nome, true)}
        ${campoCopia("CEP", t.cep, false)}
        ${campoCopia("Telefone", t.telefone, false)}
        ${campoCopia("Endereço", t.endereco, false)}
        ${campoCopia("Número", t.numero, false)}
        ${campoCopia("Complemento", t.complemento, false)}
        ${campoCopia("Bairro", t.bairro, false)}
        ${campoCopia("Cidade", t.cidade, false)}
        ${campoCopia("UF", t.uf, false)}
      </div>
      <div class="Asf_Bloco Asf_Bloco--nf">
        <h4>Serviço</h4>
        <div class="Asf_CopyGrid">
          ${campoCopia("Discriminação", s.discriminacao || "", false)}
          ${campoCopia("Valor", s.valor || item.valor || "", true)}
        </div>
      </div>`;
  }

  function abrirDadosNf(idFatura) {
    const id = parseInt(idFatura || "0", 10);
    const item = (cache?.nota_fiscal?.itens || []).find((x) => Number(x.id_fatura) === id);
    if (!item) {
      if (window.Swal) Swal.fire("Atenção", "Cobrança não encontrada na lista.", "warning");
      return;
    }
    const modal = el("asf_modal");
    const body = el("asf_modal_body");
    const titulo = el("asf_modal_titulo");
    if (!modal || !body) return;
    if (titulo) titulo.textContent = `Dados NF · ${item.nome || "Tenant"}`;
    body.innerHTML = htmlDadosNf(item);
    if (typeof modal.showModal === "function") modal.showModal();
    else modal.hidden = false;
  }

  async function copiarTexto(texto, btn) {
    const val = String(texto ?? "");
    if (!val.trim()) return;
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(val);
      else {
        const ta = document.createElement("textarea");
        ta.value = val;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.left = "-9999px";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      if (btn) {
        btn.classList.add("is-ok");
        const prev = btn.getAttribute("data-label-html") || btn.innerHTML;
        btn.setAttribute("data-label-html", prev);
        btn.innerHTML = "✓";
        setTimeout(() => {
          btn.innerHTML = btn.getAttribute("data-label-html") || prev;
          btn.classList.remove("is-ok");
        }, 900);
      }
    } catch (e) {
      if (window.Swal) Swal.fire("Copiar", e.message || "Não foi possível copiar.", "error");
    }
  }

  async function anexarNfFatura(idFatura, arquivo) {
    const base = cfg.apiAnexarNf || "/configuracoes/assinaturas-faturamento/fatura/";
    const fd = new FormData();
    fd.append("nf", arquivo, arquivo.name || "nota-fiscal.pdf");
    const r = await fetch(`${base}${idFatura}/anexar-nf`, {
      method: "POST",
      credentials: "same-origin",
      body: fd,
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.success) throw new Error(j.message || "Falha ao anexar a nota.");
    return j;
  }

  function verNfFatura(idFatura) {
    const base = cfg.apiBaixarNf || "/configuracoes/assinaturas-faturamento/fatura/";
    window.open(`${base}${idFatura}/nf`, "_blank", "noopener");
  }

  function renderAll(j) {
    cache = j;
    lerFiltros();
    renderCobrancas(j.cobrancas);
    renderAtivas(j.ativas);
    renderInad(j.inadimplencia);
    renderBloq(j.bloqueados);
    renderConciliacao(j.conciliacao);
    renderFat(j.faturamento);
    renderNotaFiscal(j.nota_fiscal);
    renderCancelados(j.cancelados);
    setStatus(`Atualizado agora · mês ${filtroMes.toString().padStart(2, "0")}/${filtroAno}.`);
  }

  function rerenderLocal() {
    if (!cache) return;
    lerFiltros();
    renderCobrancas(cache.cobrancas);
    renderAtivas(cache.ativas);
    renderConciliacao(cache.conciliacao);
    renderFat(cache.faturamento);
    renderNotaFiscal(cache.nota_fiscal);
    renderCancelados(cache.cancelados);
  }

  function mostrarInventario(titulo, texto) {
    const card = el("asf_inv_card");
    const body = el("asf_inv_body");
    const tit = el("asf_inv_titulo");
    if (tit) tit.textContent = titulo || "Inventário / migração";
    if (body) body.textContent = texto || "";
    if (card) card.hidden = false;
  }

  function formatarInventario(j) {
    const c = j.contagem || {};
    const linhas = [
      "FONTE: Efí (assinaturas recorrentes) × match DropNexo",
      j.periodo_efi ? `Período listagem: ${j.periodo_efi.begin} → ${j.periodo_efi.end}` : "",
      "CONTAGEM",
      ...Object.keys(c).map((k) => `  ${k}: ${c[k]}`),
      "",
      "ITENS QUE PRECISAM AÇÃO",
    ];
    const acao = (j.itens || []).filter(
      (it) => it.acao_sugerida && it.acao_sugerida !== "nenhuma"
    );
    (acao.length ? acao : j.itens || []).forEach((it) => {
      linhas.push(
        `sub=${it.efi_subscription_id || "-"} | Efí=${it.forma_efi || "?"} ${it.status_efi || ""} | ` +
          `#${it.id_tenant ?? "?"} ${it.nome || ""} | local=${it.forma_local || "-"} | ` +
          `${it.classe} → ${it.acao_sugerida}`
      );
    });
    if (j.list_erros && j.list_erros.length) {
      linhas.push("", "ERROS LISTAGEM EFI:");
      j.list_erros.forEach((e) => linhas.push(`  ${e}`));
    }
    return linhas.join("\n");
  }

  function formatarMigracao(j) {
    const r = j.resumo_efi || {};
    const linhas = [
      j.dry_run ? "DRY-RUN (nada gravado)" : "EXECUÇÃO",
      j.message || "",
      `previstos: ${j.previstos ?? 0} · migrados: ${j.migrados ?? 0} · subs_efi_vistas: ${j.efi_total_subs ?? "?"}`,
      `resumo: cartão_ativo=${r.ativas_cartao ?? "?"} · boleto_ativo=${r.ativas_boleto ?? "?"} · forma_vazia=${r.ativas_forma_vazia ?? "?"} · inativas=${r.inativas ?? "?"}`,
      "",
    ];
    if (!(j.itens || []).length) {
      linhas.push("Nada a migrar. Amostra das assinaturas vistas na Efí:");
      (r.amostra || []).forEach((a) => {
        linhas.push(
          `  sub=${a.sub} status=${a.status} forma_efi=${a.forma_efi} #${a.id_tenant ?? "?"} ${a.nome || ""} local=${a.forma_local || "-"}`
        );
      });
    }
    (j.itens || []).forEach((it) => {
      if (it.limpar_sub_local || it.acao === "limpar_sub_cancelada_efi") {
        linhas.push(
          `#${it.id_tenant} ${it.nome || ""} | LIMPAR sub local ${it.efi_subscription_id || "-"} ` +
            `(Efí já canceled) | dia=${it.dia_vencimento}`
        );
      } else {
        linhas.push(
          `#${it.id_tenant} ${it.nome || ""} | sub=${it.efi_subscription_id || "-"} | ` +
            `dia=${it.dia_vencimento} venc=${it.proximo_vencimento} emissao=${it.proxima_emissao} | ` +
            `cancelar_sub=${it.cancelar_sub} emitir_agora=${it.emitir_agora}`
        );
      }
    });
    if (j.erros && j.erros.length) {
      linhas.push("", "ERROS/AVISOS:");
      j.erros.forEach((e) =>
        linhas.push(`#${e.id_tenant ?? "?"} sub=${e.efi_subscription_id || "-"}: ${e.erro}`)
      );
    }
    if (j.efi_list_erros && j.efi_list_erros.length) {
      linhas.push("", "ERROS LISTAGEM EFI:");
      j.efi_list_erros.forEach((e) => linhas.push(`  ${e}`));
    }
    return linhas.join("\n");
  }

  async function carregarInventario() {
    setStatus("Carregando inventário…");
    try {
      const resp = await fetch(cfg.apiInventario, {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      });
      const j = await resp.json().catch(() => ({}));
      if (!resp.ok || !j.success) throw new Error(j.message || "Falha no inventário");
      mostrarInventario("Inventário Efí (assinaturas × DropNexo)", formatarInventario(j));
      const tot = j.contagem?.total_efi ?? j.contagem?.total ?? 0;
      setStatus(`Inventário Efí: ${tot} assinatura(s).`);
      setTab("cobrancas");
    } catch (e) {
      setStatus(e.message || String(e), true);
      if (window.Swal) Swal.fire("Erro", e.message || "Falha no inventário.", "error");
    }
  }

  async function migrarBoleto(dryRun) {
    const rotulo = dryRun ? "Dry-run migração boleto" : "Executar migração boleto";
    if (!dryRun && window.Swal) {
      const conf = await Swal.fire({
        title: "Executar migração?",
        text: "Cancela sub Efí de boleto/Pix e assume calendário local (D-15). Só continue se o dry-run estiver ok.",
        icon: "warning",
        showCancelButton: true,
        confirmButtonText: "Executar",
        cancelButtonText: "Cancelar",
      });
      if (!conf.isConfirmed) return;
    }
    setStatus(`${rotulo}…`);
    try {
      const resp = await fetch(cfg.apiMigrarBoleto, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ dry_run: !!dryRun }),
      });
      const raw = await resp.text();
      let j = {};
      try {
        j = raw ? JSON.parse(raw) : {};
      } catch {
        j = { message: raw.slice(0, 300) || `HTTP ${resp.status}` };
      }
      if (!resp.ok || !j.success) {
        throw new Error(j.message || `Falha na migração (HTTP ${resp.status}).`);
      }
      mostrarInventario(rotulo, formatarMigracao(j));
      setStatus(
        dryRun
          ? `Dry-run: ${j.previstos ?? 0} previsto(s).`
          : `Migração: ${j.migrados ?? 0} migrado(s).`
      );
      setTab("cobrancas");
      if (!dryRun) await carregar();
    } catch (e) {
      setStatus(e.message || String(e), true);
      if (window.Swal) Swal.fire("Erro", e.message || "Falha na migração.", "error");
    }
  }

  async function sincronizarEfi() {
    const btn = el("asf_btnSyncEfi");
    const syncEl = el("asf_cx_sync") || el("asf_cob_sync");
    if (btn) btn.disabled = true;
    if (syncEl) {
      syncEl.hidden = false;
      syncEl.textContent = "Consultando charges abertas na Efí…";
      syncEl.classList.remove("is-err");
    }
    setStatus("Sincronizando com Efí…");
    try {
      const resp = await fetch(cfg.apiSyncEfi, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        credentials: "same-origin",
        body: "{}",
      });
      const j = await resp.json().catch(() => ({}));
      if (!resp.ok || !j.success) {
        throw new Error(j.message || "Falha no sync Efí");
      }
      const sync = j.sync || j;
      const msg = `Sync: ${sync.consultadas ?? j.consultadas ?? 0} consultada(s) · ${sync.alterados ?? j.alterados ?? 0} alterada(s) · ${sync.pagos ?? j.pagos ?? 0} paga(s) · assinaturas ${j.assinaturas_consultadas ?? 0}.`;
      if (syncEl) syncEl.textContent = msg;
      setStatus(msg);
      await carregar();
    } catch (e) {
      if (syncEl) {
        syncEl.textContent = e.message || String(e);
        syncEl.classList.add("is-err");
      }
      setStatus(e.message || String(e), true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function carregar() {
    setStatus("Carregando…");
    lerFiltros();
    try {
      const url = new URL(cfg.apiDados || "/configuracoes/assinaturas-faturamento/dados", window.location.origin);
      url.searchParams.set("ano", String(filtroAno));
      url.searchParams.set("mes", String(filtroMes));
      const r = await fetch(url.toString(), {
        credentials: "include",
        headers: { Accept: "application/json" },
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || !j.success) {
        throw new Error(j.message || `Falha ao carregar (${r.status}).`);
      }
      renderAll(j);
    } catch (e) {
      setStatus(e.message || "Erro ao carregar.", true);
      if (window.Swal) Swal.fire("Erro", e.message || "Falha ao carregar painel.", "error");
    }
  }

  let cancelando = false;
  let menuAlvo = null;
  let menuTipo = null;
  let menuAbertoEm = 0;

  function fecharMenus() {
    ["asf_menu", "asf_menu_ativa"].forEach((id) => {
      const menu = el(id);
      if (menu) menu.hidden = true;
    });
    menuAlvo = null;
    menuTipo = null;
  }

  function posicionarMenu(menu, btn) {
    menu.hidden = false;
    menuAbertoEm = Date.now();
    const rect = btn.getBoundingClientRect();
    const largura = menu.offsetWidth || 196;
    const altura = menu.offsetHeight || 140;
    let left = rect.right - largura;
    let top = rect.bottom + 6;
    if (left < 8) left = 8;
    if (left + largura > window.innerWidth - 8) left = window.innerWidth - largura - 8;
    if (top + altura > window.innerHeight - 8) top = Math.max(8, rect.top - altura - 6);
    menu.style.top = `${top}px`;
    menu.style.left = `${left}px`;
  }

  function abrirMenuFatura(btn) {
    const menu = el("asf_menu");
    if (!menu) return;
    el("asf_menu_ativa") && (el("asf_menu_ativa").hidden = true);
    const grupo = String(btn.getAttribute("data-status-grupo") || "aberto").toLowerCase();
    const btnLembrete = menu.querySelector('[data-acao="lembrete"]');
    const btnCancelar = menu.querySelector('[data-acao="cancelar"]');
    if (btnLembrete) btnLembrete.hidden = grupo !== "aberto";
    if (btnCancelar) btnCancelar.hidden = grupo !== "aberto";
    // bloqueado / pago / cancelado: só detalhe
    menuAlvo = btn;
    menuTipo = "fatura";
    posicionarMenu(menu, btn);
  }

  function abrirMenuAtiva(btn) {
    const menu = el("asf_menu_ativa");
    if (!menu) return;
    el("asf_menu") && (el("asf_menu").hidden = true);
    const btnCriar = menu.querySelector('[data-acao-ativa="criar_efi"]');
    const btnCancelar = menu.querySelector('[data-acao-ativa="cancelar_assinatura"]');
    if (btnCriar) btnCriar.hidden = btn.getAttribute("data-criar-efi") !== "1";
    if (btnCancelar) btnCancelar.hidden = btn.getAttribute("data-cancelar") !== "1";
    menuAlvo = btn;
    menuTipo = "ativa";
    posicionarMenu(menu, btn);
  }

  function linhaDetalhe(rotulo, valor) {
    if (!valor) return "";
    return `<dt>${esc(rotulo)}</dt><dd>${esc(valor)}</dd>`;
  }

  function htmlDetalhe(f) {
    const lembretes = f.lembretes || [];
    const hist = lembretes.length
      ? lembretes
          .map((l) => {
            const evs = (l.eventos || [])
              .map((ev) => `<div class="Asf_Evento">${esc(ev.quando)} · ${esc(ev.tipo)}</div>`)
              .join("");
            return `<article class="Asf_Lembrete"><strong>${esc(l.enviado_em)} · ${esc(l.status)}</strong><div class="Asf_Muted">${esc(l.email)}</div>${evs}</article>`;
          })
          .join("")
      : `<p class="Asf_Hint">Nenhum lembrete enviado ainda.</p>`;
    const boleto = f.link_boleto
      ? `<p><a class="Cl_BtnLink" href="${esc(f.link_boleto)}" target="_blank" rel="noopener">Abrir boleto</a></p>`
      : "";
    const barras = f.codigo_barras ? `<p class="Asf_Codigo">${esc(f.codigo_barras)}</p>` : "";
    const pix = f.pix_copia_cola ? `<p class="Asf_Codigo">${esc(f.pix_copia_cola)}</p>` : "";
    const pago = f.link_pagamento && !f.link_boleto
      ? `<p><a class="Cl_BtnLink" href="${esc(f.link_pagamento)}" target="_blank" rel="noopener">Link de pagamento</a></p>`
      : "";
    return `
      <dl class="Asf_Detalhe">
        ${linhaDetalhe("Tenant", `${f.nome || ""} #${f.id_tenant || ""}`)}
        ${linhaDetalhe("Plano", f.plano_label)}
        ${linhaDetalhe("Ciclo", f.periodicidade)}
        ${linhaDetalhe("Fatura", f.referencia)}
        ${linhaDetalhe("Status", f.status_label)}
        ${linhaDetalhe("Valor", f.valor)}
        ${linhaDetalhe("Valor cheio", f.valor_cheio)}
        ${linhaDetalhe("Desconto do ciclo", f.desconto_periodo)}
        ${linhaDetalhe("Desconto do cupom", f.desconto_cupom ? `${f.desconto_cupom}${f.cupom_codigo ? ` · ${f.cupom_codigo}` : ""}` : "")}
        ${linhaDetalhe("Vencimento", f.vencimento)}
        ${linhaDetalhe("Emitida em", f.criado_em)}
        ${linhaDetalhe("Paga em", f.pago_em)}
        ${linhaDetalhe("Forma", f.forma_label)}
        ${linhaDetalhe("Cobrança na Efí", f.efi)}
      </dl>
      <div class="Asf_Bloco">
        <h4>Pagamento</h4>
        ${boleto || barras || pix || pago || `<p class="Asf_Hint">Sem link ou código de pagamento nesta fatura.</p>`}
        ${boleto && barras ? barras : ""}
        ${pix && (boleto || barras) ? pix : ""}
      </div>
      <div class="Asf_Bloco">
        <h4>Lembretes</h4>
        <p class="Asf_Hint">O status (entregue, aberto, clique) chega pelo Brevo.</p>
        ${hist}
      </div>`;
  }

  async function verDetalhe(btn) {
    const id = parseInt(btn.getAttribute("data-id") || "0", 10);
    const idTenant = parseInt(btn.getAttribute("data-tenant") || "0", 10);
    if (!id) return;
    const modal = el("asf_modal");
    const body = el("asf_modal_body");
    const titulo = el("asf_modal_titulo");
    if (!modal || !body) return;
    if (titulo) titulo.textContent = "Cobrança";
    body.innerHTML = `<p class="Asf_Hint">Carregando…</p>`;
    if (typeof modal.showModal === "function") modal.showModal();
    else modal.hidden = false;
    const url = new URL(`${cfg.apiDetalhe || ""}${id}`, window.location.origin);
    if (idTenant) url.searchParams.set("id_tenant", String(idTenant));
    const r = await fetch(url.toString(), { credentials: "include", headers: { Accept: "application/json" } });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.success) throw new Error(j.message || "Não foi possível abrir o detalhe.");
    const f = j.fatura || {};
    if (titulo) titulo.textContent = `Fatura ${f.referencia || id}`;
    body.innerHTML = htmlDetalhe(f);
  }

  async function enviarLembrete(btn) {
    const id = parseInt(btn.getAttribute("data-id") || "0", 10);
    const idTenant = parseInt(btn.getAttribute("data-tenant") || "0", 10);
    const nome = btn.getAttribute("data-nome") || "esta conta";
    const ref = btn.getAttribute("data-ref") || String(id);
    const valor = btn.getAttribute("data-valor") || "";
    if (!id || !window.Swal) return;
    const c = await Swal.fire({
      title: "Enviar lembrete?",
      html: `<p style="margin:0 0 8px"><strong>${esc(nome)}</strong></p><p style="margin:0">Fatura ${esc(ref)}${valor ? ` · ${esc(valor)}` : ""}</p><p style="margin:8px 0 0">O e-mail vai para o contato de cobrança e fica registrado, com abertura pelo Brevo.</p>`,
      icon: "question",
      showCancelButton: true,
      confirmButtonText: "Enviar lembrete",
      cancelButtonText: "Voltar",
      confirmButtonColor: "#021F81",
    });
    if (!c.isConfirmed) return;
    Swal.fire({ title: "Enviando…", allowOutsideClick: false, didOpen: () => Swal.showLoading() });
    const r = await fetch(cfg.apiLembrete, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ id_fatura: id, id_tenant: idTenant }),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.success) throw new Error(j.message || "Não foi possível enviar o lembrete.");
    await Swal.fire({
      icon: "success",
      title: "Lembrete enviado",
      text: j.message || "Enviado.",
      confirmButtonColor: "#021F81",
    });
    await carregar();
  }

  async function cancelarCobranca(btn) {
    if (cancelando) return;
    const id = parseInt(btn.getAttribute("data-id") || "0", 10);
    const idTenant = parseInt(btn.getAttribute("data-tenant") || "0", 10);
    const nome = btn.getAttribute("data-nome") || "este tenant";
    const ref = btn.getAttribute("data-ref") || String(id);
    const valor = btn.getAttribute("data-valor") || "";
    if (!id || !window.Swal) return;
    const c = await Swal.fire({
      title: "Cancelar esta cobrança?",
      html: `<p style="margin:0 0 8px"><strong>${esc(nome)}</strong></p><p style="margin:0">Fatura ${esc(ref)}${valor ? ` · ${esc(valor)}` : ""}</p><p style="margin:8px 0 0">Sai desta lista e é cancelada na Efí. O plano do tenant permanece.</p>`,
      icon: "warning",
      showCancelButton: true,
      confirmButtonText: "Sim, cancelar cobrança",
      cancelButtonText: "Voltar",
      confirmButtonColor: "#E53935",
    });
    if (!c.isConfirmed) return;
    cancelando = true;
    Swal.fire({ title: "Cancelando…", allowOutsideClick: false, didOpen: () => Swal.showLoading() });
    try {
      const r = await fetch(cfg.apiCancelar, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ id_fatura: id, id_tenant: idTenant }),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || !j.success) throw new Error(j.message || "Não foi possível cancelar a cobrança.");
      await Swal.fire({ icon: "success", title: "Cobrança cancelada", text: j.message || "Cancelada.", confirmButtonColor: "#021F81" });
      await carregar();
    } finally {
      cancelando = false;
    }
  }

  function htmlDetalheTenant(t) {
    const fat = t.ultima_fatura || null;
    const fatHtml = fat
      ? `${esc(fat.referencia)} · ${esc(fat.status_label)} · ${esc(fat.valor)}`
      : "—";
    return `
      <dl class="Asf_Detalhe">
        ${linhaDetalhe("Tenant", `${t.nome || ""} #${t.id_tenant || ""}`)}
        ${linhaDetalhe("Slug", t.slug)}
        ${linhaDetalhe("Plano", t.plano_label)}
        ${linhaDetalhe("Ciclo", t.periodicidade_label)}
        ${linhaDetalhe("Forma", t.forma_label)}
        ${linhaDetalhe("E-mail cobrança", t.email_cobranca)}
        ${linhaDetalhe("Adesão", t.inicio_cobranca_br)}
        ${linhaDetalhe("Próx. cobrança", t.proxima_cobranca_br)}
        ${linhaDetalhe("Recorrência Efí", t.assinatura_status_label)}
        ${linhaDetalhe("Subscription Efí", t.efi_subscription_id || "—")}
        ${linhaDetalhe("Última fatura", fatHtml)}
      </dl>`;
  }

  async function verDetalheTenant(btn) {
    const idTenant = parseInt(btn.getAttribute("data-tenant") || "0", 10);
    if (!idTenant) return;
    const modal = el("asf_modal");
    const body = el("asf_modal_body");
    const titulo = el("asf_modal_titulo");
    if (!modal || !body) return;
    if (titulo) titulo.textContent = "Assinatura";
    body.innerHTML = `<p class="Asf_Hint">Carregando…</p>`;
    if (typeof modal.showModal === "function") modal.showModal();
    else modal.hidden = false;
    const url = new URL(`${cfg.apiTenant || ""}${idTenant}`, window.location.origin);
    const r = await fetch(url.toString(), { credentials: "include", headers: { Accept: "application/json" } });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.success) throw new Error(j.message || "Não foi possível abrir o detalhe.");
    const t = j.tenant || {};
    if (titulo) titulo.textContent = t.nome || `Tenant #${idTenant}`;
    body.innerHTML = htmlDetalheTenant(t);
  }

  async function criarAssinaturaEfi(btn) {
    const idTenant = parseInt(btn.getAttribute("data-tenant") || "0", 10);
    const nome = btn.getAttribute("data-nome") || "este tenant";
    if (!idTenant || !window.Swal) return;
    const c = await Swal.fire({
      title: "Criar assinatura na Efí?",
      html: `<p style="margin:0 0 8px"><strong>${esc(nome)}</strong></p><p style="margin:0">Gera a recorrência na Efí. A 1ª cobrança fica para o <strong>próximo ciclo</strong> (boleto) — o período já pago não é re-cobrado.</p><p style="margin:8px 0 0;color:#64748b;font-size:0.9rem">Se a forma for cartão, não dá para criar aqui (falta o token).</p>`,
      icon: "question",
      showCancelButton: true,
      confirmButtonText: "Criar na Efí",
      cancelButtonText: "Voltar",
      confirmButtonColor: "#021F81",
    });
    if (!c.isConfirmed) return;
    Swal.fire({ title: "Criando…", allowOutsideClick: false, didOpen: () => Swal.showLoading() });
    const r = await fetch(cfg.apiCriarEfi, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ id_tenant: idTenant }),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.success) throw new Error(j.message || "Não foi possível criar a assinatura.");
    await Swal.fire({
      icon: "success",
      title: "Assinatura na Efí",
      text: j.message || j.mensagem || "Criada.",
      confirmButtonColor: "#021F81",
    });
    await carregar();
  }

  async function cancelarAgoraTenant(btn) {
    const idTenant = parseInt(btn.getAttribute("data-tenant") || "0", 10);
    const nome = btn.getAttribute("data-nome") || "este tenant";
    if (!idTenant || !window.Swal) return;
    const c = await Swal.fire({
      title: "Cancelar agora?",
      html: `<p style="margin:0 0 8px"><strong>${esc(nome)}</strong></p><p style="margin:0">Volta ao Explorar neste instante. Todas as cobranças em aberto são canceladas na Efí. O cliente não recebe e-mail.</p>`,
      icon: "warning",
      showCancelButton: true,
      confirmButtonText: "Cancelar agora",
      cancelButtonText: "Voltar",
      confirmButtonColor: "#E53935",
    });
    if (!c.isConfirmed) return;
    Swal.fire({ title: "Rebaixando…", allowOutsideClick: false, didOpen: () => Swal.showLoading() });
    const r = await fetch(cfg.apiRebaixarAgora, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ id_tenant: idTenant }),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.success) throw new Error(j.message || "Não foi possível rebaixar.");
    await Swal.fire({
      icon: "success",
      title: "Plano rebaixado",
      text: j.message || "Voltou ao Explorar.",
      confirmButtonColor: "#021F81",
    });
    await carregar();
  }

  async function cancelarAssinaturaTenant(btn) {
    const idTenant = parseInt(btn.getAttribute("data-tenant") || "0", 10);
    const nome = btn.getAttribute("data-nome") || "este tenant";
    if (!idTenant || !window.Swal) return;
    const c = await Swal.fire({
      title: "Cancelar assinatura?",
      html: `<p style="margin:0 0 8px"><strong>${esc(nome)}</strong></p><p style="margin:0">Encerra a recorrência (Efí e local). O período já pago continua até o fim; depois a conta volta ao Explorar.</p>`,
      icon: "warning",
      showCancelButton: true,
      confirmButtonText: "Sim, cancelar",
      cancelButtonText: "Voltar",
      confirmButtonColor: "#E53935",
    });
    if (!c.isConfirmed) return;
    Swal.fire({ title: "Cancelando…", allowOutsideClick: false, didOpen: () => Swal.showLoading() });
    const r = await fetch(cfg.apiCancelarAssinatura, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ id_tenant: idTenant }),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.success) throw new Error(j.message || "Não foi possível cancelar.");
    await Swal.fire({
      icon: "success",
      title: "Assinatura cancelada",
      text: j.message || "Cancelada.",
      confirmButtonColor: "#021F81",
    });
    await carregar();
  }

  function acaoAtiva(acao, btn) {
    const falha = (e) => {
      if (window.Swal) Swal.fire("Erro", e.message || "Não foi possível concluir.", "error");
    };
    if (acao === "detalhe") verDetalheTenant(btn).catch(falha);
    else if (acao === "criar_efi") criarAssinaturaEfi(btn).catch(falha);
    else if (acao === "cancelar_assinatura") cancelarAssinaturaTenant(btn).catch(falha);
    else if (acao === "cancelar_agora") cancelarAgoraTenant(btn).catch(falha);
  }

  document.addEventListener("DOMContentLoaded", () => {
    preencherAnos();
    document.querySelectorAll(".Asf_Tab").forEach((btn) => {
      btn.addEventListener("click", () => setTab(btn.getAttribute("data-tab")));
    });
    el("asf_btnAtualizar")?.addEventListener("click", carregar);
    el("asf_modal_fechar")?.addEventListener("click", () => el("asf_modal")?.close());
    el("asf_modal")?.addEventListener("click", (ev) => {
      if (ev.target === el("asf_modal")) el("asf_modal").close();
    });
    document.addEventListener("click", (ev) => {
      const menuBtnFat = ev.target.closest("[data-asf-menu]");
      if (menuBtnFat) {
        ev.stopPropagation();
        if (menuAlvo === menuBtnFat && menuTipo === "fatura" && el("asf_menu") && !el("asf_menu").hidden) {
          fecharMenus();
        } else {
          abrirMenuFatura(menuBtnFat);
        }
        return;
      }
      const menuBtnAtiva = ev.target.closest("[data-asf-menu-ativa]");
      if (menuBtnAtiva) {
        ev.stopPropagation();
        if (menuAlvo === menuBtnAtiva && menuTipo === "ativa" && el("asf_menu_ativa") && !el("asf_menu_ativa").hidden) {
          fecharMenus();
        } else {
          abrirMenuAtiva(menuBtnAtiva);
        }
        return;
      }
      const acaoFat = ev.target.closest("#asf_menu [data-acao]");
      if (acaoFat && menuAlvo && menuTipo === "fatura") {
        const alvo = menuAlvo;
        const acao = acaoFat.getAttribute("data-acao");
        fecharMenus();
        const falha = (e) => {
          if (window.Swal) Swal.fire("Erro", e.message || "Não foi possível concluir.", "error");
        };
        if (acao === "lembrete") enviarLembrete(alvo).catch(falha);
        else if (acao === "detalhe") verDetalhe(alvo).catch(falha);
        else if (acao === "cancelar") cancelarCobranca(alvo).catch(falha);
        return;
      }
      const acaoAt = ev.target.closest("#asf_menu_ativa [data-acao-ativa]");
      if (acaoAt && menuAlvo && menuTipo === "ativa") {
        const alvo = menuAlvo;
        const acao = acaoAt.getAttribute("data-acao-ativa");
        fecharMenus();
        acaoAtiva(acao, alvo);
        return;
      }
      if (!ev.target.closest("#asf_menu") && !ev.target.closest("#asf_menu_ativa")) fecharMenus();
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") fecharMenus();
    });
    window.addEventListener(
      "scroll",
      () => {
        if (Date.now() - menuAbertoEm < 250) return;
        fecharMenus();
      },
      true
    );
    el("asf_mes")?.addEventListener("change", carregar);
    el("asf_ano")?.addEventListener("change", carregar);
    el("asf_mes_cob")?.addEventListener("change", carregar);
    el("asf_ano_cob")?.addEventListener("change", carregar);
    el("asf_mes_cx")?.addEventListener("change", carregar);
    el("asf_ano_cx")?.addEventListener("change", carregar);
    el("asf_mes_nf")?.addEventListener("change", carregar);
    el("asf_ano_nf")?.addEventListener("change", carregar);
    el("asf_mes_cancel")?.addEventListener("change", carregar);
    el("asf_ano_cancel")?.addEventListener("change", carregar);
    el("asf_btnSyncEfi")?.addEventListener("click", sincronizarEfi);
    el("asf_btnSyncCob")?.addEventListener("click", sincronizarEfi);
    el("asf_btnInventario")?.addEventListener("click", carregarInventario);
    el("asf_btnMigrarDry")?.addEventListener("click", () => migrarBoleto(true));
    el("asf_btnMigrarExec")?.addEventListener("click", () => migrarBoleto(false));
    el("asf_inv_fechar")?.addEventListener("click", () => {
      const card = el("asf_inv_card");
      if (card) card.hidden = true;
    });
    el("asf_cob_busca")?.addEventListener("input", () => {
      filtroCobBusca = (el("asf_cob_busca")?.value || "").trim().toLowerCase();
      if (cache) renderCobrancas(cache.cobrancas);
    });
    el("asf_ativas_busca")?.addEventListener("input", () => {
      filtroAtivasBusca = (el("asf_ativas_busca")?.value || "").trim().toLowerCase();
      if (cache) renderAtivas(cache.ativas);
    });
    el("asf_fat_busca")?.addEventListener("input", () => {
      filtroFatBusca = (el("asf_fat_busca")?.value || "").trim().toLowerCase();
      if (cache) renderFat(cache.faturamento);
    });
    el("asf_nf_busca")?.addEventListener("input", () => {
      filtroNfBusca = (el("asf_nf_busca")?.value || "").trim().toLowerCase();
      if (cache) renderNotaFiscal(cache.nota_fiscal);
    });
    el("asf_nf_status")?.addEventListener("change", () => {
      filtroNfStatus = (el("asf_nf_status")?.value || "").trim().toLowerCase();
      if (cache) renderNotaFiscal(cache.nota_fiscal);
    });
    el("asf_nf_file")?.addEventListener("change", async () => {
      const input = el("asf_nf_file");
      const file = input?.files?.[0];
      const idFatura = nfUploadAlvo;
      nfUploadAlvo = null;
      if (input) input.value = "";
      if (!file || !idFatura) return;
      if (!String(file.name || "").toLowerCase().endsWith(".pdf")) {
        if (window.Swal) Swal.fire("Atenção", "Envie um arquivo PDF.", "warning");
        return;
      }
      try {
        if (window.Swal) {
          Swal.fire({
            title: "Anexando…",
            text: "Enviando a nota fiscal.",
            allowOutsideClick: false,
            didOpen: () => Swal.showLoading(),
          });
        }
        await anexarNfFatura(idFatura, file);
        if (window.Swal) {
          await Swal.fire("Pronto", "Nota fiscal anexada à cobrança.", "success");
        }
        await carregar();
      } catch (e) {
        if (window.Swal) Swal.fire("Erro", e.message || "Falha ao anexar.", "error");
      }
    });
    document.addEventListener("click", (ev) => {
      const copyBtn = ev.target.closest("[data-copy-btn]");
      if (copyBtn) {
        ev.preventDefault();
        const input = copyBtn.closest(".Asf_CopyRow")?.querySelector("input");
        const val = input?.getAttribute("data-copy-val") ?? input?.value ?? "";
        copiarTexto(val, copyBtn);
        return;
      }
      const dados = ev.target.closest("[data-nf-dados]");
      if (dados) {
        ev.preventDefault();
        abrirDadosNf(dados.getAttribute("data-nf-dados"));
        return;
      }
      const ver = ev.target.closest("[data-nf-ver]");
      if (ver) {
        ev.preventDefault();
        verNfFatura(ver.getAttribute("data-nf-ver"));
        return;
      }
      const anexar = ev.target.closest("[data-nf-anexar]");
      if (anexar) {
        ev.preventDefault();
        nfUploadAlvo = anexar.getAttribute("data-nf-anexar");
        el("asf_nf_file")?.click();
      }
    });
    setTab("faturamento");
    carregar();
  });
})();
