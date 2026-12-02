# sistema/financeiro/assinaturas_painel.py — painel SaaS (ativas / inadimplência / faturamento)
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from sistema.financeiro.cobranca import PLANOS_PAGOS, data_emissao_boleto, proximo_vencimento
from sistema.financeiro.cupom import PERIODOS, calcular_preco

# Fallback genérico (sem tipo). Preferir nome_plano_comercial().
PLANO_LABEL = {
    "starter": "Explorar",
    "professional": "Crescer / Conectar",
    "scale": "Escalar / Expandir",
    "enterprise": "Pro / Hub",
}


def nome_plano_comercial(slug: str | None, tipo_negocio: str | None = None) -> str:
    from sistema.planos.limites import limites_plano

    s = (slug or "").strip().lower()
    tipo = (tipo_negocio or "").strip().lower()
    if tipo in ("vendedor", "fornecedor"):
        return limites_plano(plano=s, tipo_negocio=tipo).get("nome") or PLANO_LABEL.get(s, s or "—")
    return PLANO_LABEL.get(s, s or "—")
PERIODO_LABEL = {k: v["rotulo"] for k, v in PERIODOS.items()}
FORMA_LABEL = {
    "boleto": "Boleto",
    "pix": "Pix",
    "cartao": "Cartão",
    "credit_card": "Cartão",
}


def _fmt_reais(centavos: int | None) -> str:
    v = int(centavos or 0) / 100.0
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _fmt_data(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return str(v)[:10]


def _fmt_data_br(v) -> str:
    iso = _fmt_data(v)
    if not iso or len(iso) < 10:
        return "—"
    y, m, d = iso[:10].split("-")
    return f"{d}/{m}/{y}"


def _periodo_ok(raw: str | None) -> str:
    p = (raw or "mensal").strip().lower()
    return p if p in PERIODOS else "mensal"


def _anexar_lembretes(cur, linhas: list[dict]) -> None:
    ids = [int(x["id_fatura"]) for x in linhas if x.get("id_fatura")]
    mapa: dict[int, dict] = {}
    if ids:
        try:
            cur.execute("SAVEPOINT sp_asf_lemb")
            from sistema.financeiro.cobranca import resumo_lembretes

            mapa = resumo_lembretes(cur, ids)
            cur.execute("RELEASE SAVEPOINT sp_asf_lemb")
        except Exception:
            _rollback_sp(cur, "sp_asf_lemb")
            mapa = {}
    for linha in linhas:
        info = mapa.get(int(linha["id_fatura"])) or {}
        linha["lembrete_qtd"] = int(info.get("qtd") or 0)
        linha["lembrete_rotulo"] = info.get("rotulo") or ""


def _rollback_sp(cur, nome: str) -> None:
    try:
        cur.execute(f"ROLLBACK TO SAVEPOINT {nome}")
    except Exception:
        pass


def _rotulo_desconto_cupom(cupom: dict) -> str:
    tipo = (cupom.get("tipo_desconto") or "").lower()
    valor = float(cupom.get("valor_desconto") or 0)
    if tipo == "percentual":
        txt = f"{valor:g}".replace(".", ",")
        return f"{txt}%"
    if tipo == "fixo":
        return _fmt_reais(int(round(valor * 100)))
    return ""


def _prazo_beneficio(cupom: dict | None, restantes, periodo: str) -> str:
    if not cupom:
        return "—"
    meta = PERIODOS.get((cupom.get("periodo") or periodo or "mensal"), PERIODOS["mensal"])
    if cupom.get("beneficio_vitalicio") or restantes is None:
        return "Vitalício"
    n = max(0, int(restantes or 0))
    if n <= 0:
        return "Esgotado"
    und = meta["unidade"] if n == 1 else meta["unidade_plural"]
    return f"{n} {und} restante" if n == 1 else f"{n} {und} restantes"


STATUS_COBRANCA_LABEL = {
    "pendente": "Pendente",
    "vencido": "Vencido",
    "pago": "Pago",
    "bloqueado": "Bloqueado (MED)",
    "cancelado": "Cancelado",
}


def _score_fatura_mes(row: tuple, ref_prefix: str) -> tuple:
    """Prioriza fatura do mês: ref exata > vencimento > criação; evita cancelada."""
    referencia = str(row[2] or "")
    status = str(row[3] or "").lower()
    venc = row[6]
    criado = row[8]
    efi = str(row[9] or "").strip()
    score = 0
    if status == "cancelado":
        score -= 100
    if referencia.startswith(ref_prefix):
        score += 50
    if venc is not None:
        score += 20
    if criado is not None:
        score += 5
    if efi:
        score += 10
    if status == "pago":
        score += 3
    elif status in ("pendente", "vencido", "bloqueado"):
        score += 2
    fid = int(row[1] or 0)
    return (score, fid)


def _parse_iso_date(v) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v)[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _adicionar_meses(d: date, meses: int) -> date:
    y = d.year + (d.month - 1 + meses) // 12
    m = (d.month - 1 + meses) % 12 + 1
    dia = min(d.day, 28)
    try:
        return date(y, m, dia)
    except ValueError:
        return date(y, m, 28)


def _situacao_sem_fatura_mes(
    a: dict,
    *,
    ano: int,
    mes: int,
    cobertura: dict | None,
) -> dict[str, Any]:
    """Situação quando não há fatura do mês: ciclo vigente, aguardando ou problema."""
    hoje = date.today()
    try:
        mes_ini = date(ano, mes, 1)
    except ValueError:
        return {
            "tipo": "problema",
            "cobranca_enviada_label": "Não",
            "status_label": "Não emitida",
            "status_grupo": "nao_emitida",
            "motivo": "Mês inválido.",
        }
    if mes == 12:
        mes_fim = date(ano + 1, 1, 1)
    else:
        mes_fim = date(ano, mes + 1, 1)

    inicio = _parse_iso_date(a.get("inicio_cobranca"))
    if inicio and inicio >= mes_fim:
        return {
            "tipo": "aguardando",
            "cobranca_enviada_label": "N/A",
            "status_label": "Fora do período",
            "status_grupo": "aguardando",
            "motivo": f"Adesão em {_fmt_data_br(inicio)} — depois deste mês.",
        }

    forma = (a.get("forma_pagamento") or "").strip().lower()
    dia = a.get("dia_vencimento")
    try:
        dia_i = int(dia) if dia not in (None, "") else None
    except (TypeError, ValueError):
        dia_i = None
    if dia_i:
        dia_i = max(1, min(31, dia_i))

    mes_atual = hoje.year == ano and hoje.month == mes
    mes_futuro = (ano, mes) > (hoje.year, hoje.month)
    cob = cobertura or {}
    fim_cob = cob.get("cobertura_ate") if isinstance(cob.get("cobertura_ate"), date) else None

    # Ciclo pago anterior ainda cobre → próxima cobrança só na data fim (cartão Efí liquida aí)
    if fim_cob and fim_cob > mes_ini and hoje < fim_cob:
        ref = cob.get("referencia") or "anterior"
        return {
            "tipo": "ciclo_vigente",
            "cobranca_enviada_label": "Ciclo vigente",
            "status_label": "Coberto",
            "status_grupo": "ciclo_vigente",
            "motivo": (
                f"Pago no ciclo {ref}. Próxima cobrança automática em "
                f"{_fmt_data_br(fim_cob)} (cartão liquida no vencimento)."
                if forma in ("cartao", "credit_card")
                else f"Pago no ciclo {ref}. Coberto até {_fmt_data_br(fim_cob)}."
            ),
            "proxima_em": fim_cob,
            "id_fatura": cob.get("id_fatura"),
            "referencia": cob.get("referencia") or "",
            "valor_cobrado_centavos": cob.get("valor_centavos"),
            "pago_em": cob.get("pago_em"),
            "efi_charge_id": cob.get("efi_charge_id") or "",
        }

    # Cobertura encerrou e ainda não há fatura do novo ciclo
    if fim_cob and hoje >= fim_cob:
        if forma in ("boleto", "pix"):
            motivo = (
                f"Ciclo {cob.get('referencia') or ''} encerrou em {_fmt_data_br(fim_cob)}; "
                "boleto do novo ciclo ainda não foi emitido (job D-15 ou botão Emitir)."
            )
        else:
            motivo = (
                f"Ciclo {cob.get('referencia') or ''} encerrou em {_fmt_data_br(fim_cob)}; "
                "nova cobrança ainda não apareceu (Efí/webhook — use Sincronizar)."
            )
        return {
            "tipo": "problema",
            "cobranca_enviada_label": "Não",
            "status_label": "Não emitida",
            "status_grupo": "nao_emitida",
            "motivo": motivo,
            "proxima_em": fim_cob,
        }

    if mes_futuro:
        return {
            "tipo": "aguardando",
            "cobranca_enviada_label": "Aguardando",
            "status_label": "Mês futuro",
            "status_grupo": "aguardando",
            "motivo": (
                f"Cobrança prevista no dia {dia_i}."
                if dia_i
                else "Cobrança ainda não deve ter sido emitida."
            ),
        }

    if not forma:
        return {
            "tipo": "problema",
            "cobranca_enviada_label": "Não",
            "status_label": "Não emitida",
            "status_grupo": "nao_emitida",
            "motivo": "Forma de pagamento não configurada no tenant.",
        }

    if forma in ("cartao", "credit_card"):
        if a.get("recorrencia_efi"):
            if mes_atual and dia_i and hoje.day < dia_i:
                return {
                    "tipo": "aguardando",
                    "cobranca_enviada_label": "Aguardando",
                    "status_label": "Aguardando vencimento",
                    "status_grupo": "aguardando",
                    "motivo": (
                        f"Cartão Efí — debita automaticamente no dia {dia_i} "
                        "(ainda não chegou)."
                    ),
                    "proxima_em": date(ano, mes, dia_i),
                }
            return {
                "tipo": "problema",
                "cobranca_enviada_label": "Não",
                "status_label": "Não emitida",
                "status_grupo": "nao_emitida",
                "motivo": (
                    f"Cartão Efí — vencimento dia {dia_i or '?'} já passou sem fatura local "
                    "(verifique Efí / sync)."
                    if dia_i
                    else "Cartão Efí — sem fatura local neste mês (verifique Efí / sync)."
                ),
            }
        return {
            "tipo": "problema",
            "cobranca_enviada_label": "Não",
            "status_label": "Não emitida",
            "status_grupo": "nao_emitida",
            "motivo": "Cartão sem assinatura Efí vinculada — renovação automática indisponível.",
        }

    if a.get("recorrencia_efi") and forma not in ("boleto", "pix"):
        if mes_atual and dia_i and hoje.day < dia_i:
            return {
                "tipo": "aguardando",
                "cobranca_enviada_label": "Aguardando",
                "status_label": "Aguardando vencimento",
                "status_grupo": "aguardando",
                "motivo": f"Assinatura Efí — ciclo previsto no dia {dia_i}.",
                "proxima_em": date(ano, mes, dia_i),
            }
        return {
            "tipo": "problema",
            "cobranca_enviada_label": "Não",
            "status_label": "Não emitida",
            "status_grupo": "nao_emitida",
            "motivo": "Assinatura Efí — sem fatura local neste mês (verifique Efí / sync).",
        }

    # Boleto local: emissão em D-15 do aniversário
    if dia_i:
        from sistema.financeiro.cobranca import vencimento_no_mes

        venc_mes = vencimento_no_mes(dia_i, ano, mes)
        emissao = data_emissao_boleto(venc_mes)
        if mes_futuro or (mes_atual and hoje < emissao):
            return {
                "tipo": "aguardando",
                "cobranca_enviada_label": "Aguardando",
                "status_label": "Aguardando emissão",
                "status_grupo": "aguardando",
                "motivo": (
                    f"Boleto — emissão prevista em {_fmt_data_br(emissao)} "
                    f"(15 dias antes do vencimento {_fmt_data_br(venc_mes)})."
                ),
                "proxima_em": emissao,
            }
        if mes_atual and hoje == emissao:
            return {
                "tipo": "aguardando",
                "cobranca_enviada_label": "Aguardando",
                "status_label": "Emitindo hoje",
                "status_grupo": "aguardando",
                "motivo": f"D-15 ({_fmt_data_br(emissao)}) — job ainda não gerou a fatura.",
                "proxima_em": venc_mes,
            }

    return {
        "tipo": "problema",
        "cobranca_enviada_label": "Não",
        "status_label": "Não emitida",
        "status_grupo": "nao_emitida",
        "motivo": (
            f"Renovação boleto (D-15 do dia {dia_i}) não gerou fatura neste mês."
            if dia_i
            else "Sem fatura neste mês e sem dia de vencimento configurado."
        ),
    }


def _montar_cobrancas_mes(
    cur,
    ativas: list[dict],
    *,
    ano: int,
    mes: int,
) -> dict[str, Any]:
    """Planos ativos pagantes (sem vitalício) × cobrança do mês."""
    # Só quem paga de fato — fora cortesia / fundador / cupom vitalício
    base = []
    for a in ativas:
        if a.get("eh_cortesia") or a.get("eh_fundador"):
            continue
        if int(a.get("cobrado_beneficio_centavos") or a.get("ciclo_centavos") or 0) <= 0:
            continue
        prazo = str(a.get("beneficio_prazo") or "").strip().lower()
        if prazo == "vitalício" or prazo == "vitalicio":
            continue
        base.append(a)

    ref_prefix = f"{ano:04d}-{mes:02d}"
    ids = [int(a["id_tenant"]) for a in base]
    por_tenant: dict[int, tuple] = {}
    cobertura_por_tenant: dict[int, dict] = {}
    if ids:
        try:
            cur.execute("SAVEPOINT sp_asf_cobrancas")
            cur.execute(
                """
                SELECT
                  f.id_tenant, f.id, f.referencia, f.status, f.forma_pagamento,
                  f.valor_centavos, f.vencimento_em, f.pago_em, f.criado_em,
                  COALESCE(f.efi_charge_id, ''), COALESCE(f.efi_txid, ''),
                  COALESCE(f.cupom_codigo, '')
                FROM tbl_fatura f
                WHERE f.id_tenant = ANY(%s)
                  AND f.status IS DISTINCT FROM 'cancelado'
                  AND (
                    f.referencia LIKE %s
                    OR (
                      f.vencimento_em IS NOT NULL
                      AND EXTRACT(YEAR FROM f.vencimento_em)::int = %s
                      AND EXTRACT(MONTH FROM f.vencimento_em)::int = %s
                    )
                    OR (
                      f.criado_em IS NOT NULL
                      AND EXTRACT(YEAR FROM f.criado_em)::int = %s
                      AND EXTRACT(MONTH FROM f.criado_em)::int = %s
                    )
                  )
                ORDER BY f.id_tenant ASC, f.id DESC
                """,
                (ids, f"{ref_prefix}%", ano, mes, ano, mes),
            )
            for row in cur.fetchall():
                tid = int(row[0])
                atual = por_tenant.get(tid)
                if atual is None or _score_fatura_mes(row, ref_prefix) > _score_fatura_mes(
                    atual, ref_prefix
                ):
                    por_tenant[tid] = row

            # última paga → cobertura do ciclo (mensal/semestral/anual)
            cur.execute(
                """
                SELECT DISTINCT ON (f.id_tenant)
                  f.id_tenant, f.id, f.referencia, COALESCE(f.meses_cobertos, 1),
                  COALESCE(f.pago_em, f.criado_em)::date, f.valor_centavos,
                  COALESCE(f.efi_charge_id, '')
                FROM tbl_fatura f
                WHERE f.id_tenant = ANY(%s)
                  AND f.status = 'pago'
                ORDER BY f.id_tenant, COALESCE(f.pago_em, f.criado_em) DESC NULLS LAST, f.id DESC
                """,
                (ids,),
            )
            for row in cur.fetchall():
                base_dt = row[4]
                meses_c = max(1, int(row[3] or 1))
                if not base_dt:
                    continue
                cobertura_por_tenant[int(row[0])] = {
                    "id_fatura": int(row[1]),
                    "referencia": row[2] or "",
                    "meses": meses_c,
                    "cobertura_ate": _adicionar_meses(base_dt, meses_c),
                    "pago_em": base_dt,
                    "valor_centavos": int(row[5] or 0),
                    "efi_charge_id": str(row[6] or ""),
                }
            cur.execute("RELEASE SAVEPOINT sp_asf_cobrancas")
        except Exception:
            _rollback_sp(cur, "sp_asf_cobrancas")
            por_tenant = {}
            cobertura_por_tenant = {}

    itens: list[dict] = []
    qtd_enviadas = 0
    qtd_pendentes = 0
    qtd_pagas = 0
    qtd_sem = 0
    qtd_ciclo_vigente = 0
    qtd_aguardando = 0
    valor_cobrado = 0
    valor_pago = 0

    for a in base:
        tid = int(a["id_tenant"])
        row = por_tenant.get(tid)
        esperado = int(a.get("cobrado_beneficio_centavos") or a.get("ciclo_centavos") or 0)
        cupom_txt = a.get("beneficio") or "—"
        prazo = a.get("beneficio_prazo") or "—"
        if cupom_txt == "—" and prazo == "—":
            cupom_validade = "—"
        elif prazo and prazo != "—":
            cupom_validade = f"{cupom_txt} · {prazo}" if cupom_txt != "—" else prazo
        else:
            cupom_validade = cupom_txt

        item = {
            "id_tenant": tid,
            "nome": a.get("nome") or f"Tenant #{tid}",
            "slug": a.get("slug") or "",
            "plano": a.get("plano") or "",
            "plano_label": a.get("plano_label") or a.get("plano") or "—",
            "inicio_cobranca": a.get("inicio_cobranca"),
            "inicio_cobranca_br": a.get("inicio_cobranca_br") or "—",
            "dia_vencimento": a.get("dia_vencimento"),
            "forma_pagamento": a.get("forma_pagamento") or "",
            "forma_label": a.get("forma_label") or "—",
            "valor_plano_centavos": esperado,
            "valor_plano": a.get("cobrado_beneficio") or a.get("ciclo") or _fmt_reais(esperado),
            "cupom_validade": cupom_validade,
            "beneficio": cupom_txt,
            "beneficio_prazo": prazo,
            "recorrencia_efi": bool(a.get("recorrencia_efi")),
            "efi_subscription_id": a.get("efi_subscription_id") or "",
            "periodicidade": a.get("periodicidade") or "mensal",
            "periodicidade_label": a.get("periodicidade_label") or "",
            "cobranca_enviada": False,
            "cobranca_enviada_label": "Não",
            "motivo_nao_emitida": "",
            "id_fatura": None,
            "referencia": "",
            "valor_cobrado_centavos": None,
            "valor_cobrado": "—",
            "vencimento_em": None,
            "vencimento_br": "—",
            "pago_em": None,
            "pago_br": "—",
            "status": "",
            "status_label": "—",
            "status_grupo": "",
            "efi_charge_id": "",
        }

        if row:
            status = str(row[3] or "").lower()
            valor = int(row[5] or 0)
            forma_f = (row[4] or "").strip().lower()
            efi_charge = str(row[9] or "").strip()
            item.update(
                {
                    "cobranca_enviada": True,
                    "cobranca_enviada_label": "Sim",
                    "motivo_nao_emitida": "",
                    "id_fatura": int(row[1]),
                    "referencia": str(row[2] or ""),
                    "valor_cobrado_centavos": valor,
                    "valor_cobrado": _fmt_reais(valor),
                    "vencimento_em": _fmt_data(row[6]),
                    "vencimento_br": _fmt_data_br(row[6]),
                    "pago_em": _fmt_data(row[7]),
                    "pago_br": _fmt_data_br(row[7]),
                    "status": status,
                    "status_label": STATUS_COBRANCA_LABEL.get(status, status or "—"),
                    "status_grupo": status,
                    "efi_charge_id": efi_charge,
                    "forma_pagamento": forma_f or item["forma_pagamento"],
                    "forma_label": FORMA_LABEL.get(forma_f, item["forma_label"])
                    if forma_f
                    else item["forma_label"],
                }
            )
            qtd_enviadas += 1
            valor_cobrado += valor
            if status == "pago":
                qtd_pagas += 1
                valor_pago += valor
            elif status in ("pendente", "vencido", "bloqueado"):
                qtd_pendentes += 1
        else:
            sit = _situacao_sem_fatura_mes(
                a, ano=ano, mes=mes, cobertura=cobertura_por_tenant.get(tid)
            )
            tipo = sit.get("tipo") or "problema"
            item["cobranca_enviada"] = tipo == "ciclo_vigente"
            item["cobranca_enviada_label"] = sit.get("cobranca_enviada_label") or "Não"
            item["motivo_nao_emitida"] = sit.get("motivo") or ""
            item["status_label"] = sit.get("status_label") or "—"
            item["status_grupo"] = sit.get("status_grupo") or ""
            item["status"] = sit.get("status_grupo") or ""
            prox = sit.get("proxima_em")
            if isinstance(prox, date):
                item["vencimento_em"] = prox.isoformat()
                item["vencimento_br"] = _fmt_data_br(prox)
            if sit.get("id_fatura"):
                item["id_fatura"] = int(sit["id_fatura"])
            if sit.get("referencia"):
                item["referencia"] = str(sit["referencia"])
            if sit.get("efi_charge_id"):
                item["efi_charge_id"] = str(sit["efi_charge_id"])
            if sit.get("valor_cobrado_centavos") is not None:
                vc = int(sit["valor_cobrado_centavos"] or 0)
                item["valor_cobrado_centavos"] = vc
                item["valor_cobrado"] = _fmt_reais(vc)
            if sit.get("pago_em"):
                item["pago_em"] = _fmt_data(sit["pago_em"])
                item["pago_br"] = _fmt_data_br(sit["pago_em"])

            if tipo == "ciclo_vigente":
                qtd_ciclo_vigente += 1
                if item.get("valor_cobrado_centavos"):
                    valor_pago += int(item["valor_cobrado_centavos"])
            elif tipo == "aguardando":
                qtd_aguardando += 1
            else:
                qtd_sem += 1

        itens.append(item)

    return {
        "filtros": {
            "ano": ano,
            "mes": mes,
            "mes_label": f"{mes:02d}/{ano}",
        },
        "resumo": {
            "qtd_ativos": len(itens),
            "qtd_enviadas": qtd_enviadas,
            "qtd_ciclo_vigente": qtd_ciclo_vigente,
            "qtd_aguardando": qtd_aguardando,
            "qtd_sem_cobranca": qtd_sem,
            "qtd_pagas": qtd_pagas,
            "qtd_abertas": qtd_pendentes,
            "valor_cobrado_centavos": valor_cobrado,
            "valor_cobrado": _fmt_reais(valor_cobrado),
            "valor_pago_centavos": valor_pago,
            "valor_pago": _fmt_reais(valor_pago),
        },
        "itens": itens,
    }


def _enriquecer_beneficios(cur, ativas: list[dict]) -> None:
    """Cupom, Fornecedor Fundador, valor a cobrar e se a Efí já gerou cobrança."""
    if not ativas:
        return
    ids = [int(a["id_tenant"]) for a in ativas]
    fundador: dict[int, bool] = {}
    cupom_vinc: dict[int, tuple] = {}
    cupons: dict[int, dict] = {}
    efi: dict[int, dict] = {}

    try:
        cur.execute("SAVEPOINT sp_asf_benef")
        cur.execute(
            """
            SELECT t.id,
                   COALESCE(t.eh_fornecedor_fundador, FALSE),
                   COALESCE(t.fornecedor_fundador_ativo, FALSE),
                   tc.id_cupom_beneficio,
                   tc.cupom_ciclos_restantes
            FROM tbl_tenant t
            LEFT JOIN tbl_tenant_cobranca tc ON tc.id_tenant = t.id
            WHERE t.id = ANY(%s)
            """,
            (ids,),
        )
        for row in cur.fetchall():
            fundador[int(row[0])] = bool(row[1]) and bool(row[2])
            cupom_vinc[int(row[0])] = (row[3], row[4])
        cur.execute("RELEASE SAVEPOINT sp_asf_benef")
    except Exception:
        _rollback_sp(cur, "sp_asf_benef")

    cupom_ids = [int(v[0]) for v in cupom_vinc.values() if v and v[0]]
    if cupom_ids:
        try:
            cur.execute("SAVEPOINT sp_asf_cupom")
            cur.execute(
                """
                SELECT id, codigo, tipo_desconto, valor_desconto, periodo,
                       COALESCE(beneficio_vitalicio, FALSE),
                       COALESCE(ciclos_beneficio, 1)
                FROM tbl_cupom_desconto
                WHERE id = ANY(%s)
                """,
                (cupom_ids,),
            )
            for row in cur.fetchall():
                cupons[int(row[0])] = {
                    "id": int(row[0]),
                    "codigo": row[1] or "",
                    "tipo_desconto": row[2],
                    "valor_desconto": float(row[3] or 0),
                    "periodo": row[4],
                    "beneficio_vitalicio": bool(row[5]),
                    "ciclos_beneficio": int(row[6] or 1),
                }
            cur.execute("RELEASE SAVEPOINT sp_asf_cupom")
        except Exception:
            _rollback_sp(cur, "sp_asf_cupom")

    try:
        cur.execute("SAVEPOINT sp_asf_efi")
        cur.execute(
            """
            SELECT DISTINCT ON (f.id_tenant)
                   f.id_tenant, f.referencia, f.status
            FROM tbl_fatura f
            WHERE f.id_tenant = ANY(%s)
              AND (
                NULLIF(TRIM(COALESCE(f.efi_charge_id, '')), '') IS NOT NULL
                OR NULLIF(TRIM(COALESCE(f.efi_txid, '')), '') IS NOT NULL
              )
            ORDER BY f.id_tenant, f.id DESC
            """,
            (ids,),
        )
        for row in cur.fetchall():
            efi[int(row[0])] = {
                "referencia": row[1] or "",
                "status": row[2] or "",
            }
        cur.execute("RELEASE SAVEPOINT sp_asf_efi")
    except Exception:
        _rollback_sp(cur, "sp_asf_efi")

    for item in ativas:
        tid = int(item["id_tenant"])
        eh_fund = fundador.get(tid, False)
        vinc = cupom_vinc.get(tid) or (None, None)
        cupom = cupons.get(int(vinc[0])) if vinc[0] else None
        partes = []
        item["eh_fundador"] = eh_fund
        if eh_fund:
            partes.append("Fornecedor Fundador")
        if cupom:
            desc = _rotulo_desconto_cupom(cupom)
            partes.append(f"Cupom {cupom['codigo']}" + (f" · {desc}" if desc else ""))
        item["beneficio"] = " · ".join(partes) if partes else "—"
        if eh_fund:
            item["beneficio_prazo"] = "Vitalício"
            cobrado = 0
        elif cupom:
            item["beneficio_prazo"] = _prazo_beneficio(cupom, vinc[1], item.get("periodicidade") or "mensal")
            preco = calcular_preco(
                int(item.get("catalogo_mensal_centavos") or 0),
                item.get("periodicidade") or "mensal",
                cupom=cupom,
            )
            cobrado = int(preco["valor_final_centavos"])
        else:
            item["beneficio_prazo"] = "—"
            cobrado = int(item.get("ciclo_centavos") or 0)
        item["cobrado_beneficio_centavos"] = cobrado
        item["cobrado_beneficio"] = _fmt_reais(cobrado)
        info = efi.get(tid)
        item["efi_gerada"] = bool(info)
        item["efi_rotulo"] = "Sim" if info else "Não"
        if info:
            ref = info["referencia"] or "fatura"
            st = info["status"] or ""
            item["efi_detalhe"] = f"{ref} · {st}" if st else ref
        else:
            item["efi_detalhe"] = ""


def _mrr_de_catalogo(valor_mensal_centavos: int, periodo: str) -> dict[str, int]:
    """Provisão sem cupom: valor do ciclo com desconto de período, normalizado /mês."""
    preco = calcular_preco(int(valor_mensal_centavos or 0), periodo, cupom=None)
    meses = max(1, int(preco["meses_cobertos"]))
    ciclo = int(preco["valor_final_centavos"])
    return {
        "ciclo_centavos": ciclo,
        "mrr_centavos": int(round(ciclo / meses)),
        "meses_cobertos": meses,
    }


def _proxima_cobranca_estimada(dia_vencimento: int | None, hoje: date | None = None) -> date | None:
    if not dia_vencimento:
        return None
    return proximo_vencimento(int(dia_vencimento), (hoje or date.today()) - timedelta(days=1))


_MESES_CURTOS = (
    "Jan",
    "Fev",
    "Mar",
    "Abr",
    "Mai",
    "Jun",
    "Jul",
    "Ago",
    "Set",
    "Out",
    "Nov",
    "Dez",
)

# Competência do mês = vencimento (fallback: emissão)
_SQL_MES_COMPETENCIA = "date_trunc('month', COALESCE(f.vencimento_em, f.criado_em))::date"
# Caixa / conciliação Efí = mês em que o dinheiro entrou (pago_em)
_SQL_MES_CAIXA = "date_trunc('month', f.pago_em)::date"
_SQL_CHARGE_REAL = (
    "NULLIF(TRIM(COALESCE(f.efi_charge_id, '')), '') IS NOT NULL "
    "AND COALESCE(f.valor_centavos, 0) > 0"
)


def _montar_conciliacao(cur, ano_sel: int, mes_sel: int) -> dict[str, Any]:
    """Espelho de cobranças Efí por data de pagamento (caixa), sem cortesia R$ 0."""
    mes_ref = date(ano_sel, mes_sel, 1)

    cur.execute(
        f"""
        SELECT
          COALESCE(SUM(f.valor_centavos), 0)::bigint,
          COUNT(*)::int,
          COALESCE(SUM(CASE WHEN f.status = 'pago' THEN f.valor_centavos ELSE 0 END), 0)::bigint,
          COUNT(*) FILTER (WHERE f.status = 'pago')::int,
          COALESCE(SUM(CASE WHEN f.status = 'bloqueado' THEN f.valor_centavos ELSE 0 END), 0)::bigint,
          COUNT(*) FILTER (WHERE f.status = 'bloqueado')::int
        FROM tbl_fatura f
        WHERE f.status IN ('pago', 'bloqueado')
          AND f.pago_em IS NOT NULL
          AND {_SQL_MES_CAIXA} = %s
          AND {_SQL_CHARGE_REAL}
        """,
        (mes_ref,),
    )
    row = cur.fetchone() or (0, 0, 0, 0, 0, 0)
    recebido_centavos = int(row[0] or 0)
    recebido_qtd = int(row[1] or 0)
    pago_centavos = int(row[2] or 0)
    pago_qtd = int(row[3] or 0)
    bloq_centavos = int(row[4] or 0)
    bloq_qtd = int(row[5] or 0)

    cur.execute(
        f"""
        SELECT
          f.id, f.id_tenant, t.nome, f.referencia, f.plano_slug, f.valor_centavos,
          f.status, f.forma_pagamento, f.pago_em, f.vencimento_em, f.efi_charge_id,
          t.tipo_negocio
        FROM tbl_fatura f
        JOIN tbl_tenant t ON t.id = f.id_tenant
        WHERE f.status IN ('pago', 'bloqueado')
          AND f.pago_em IS NOT NULL
          AND {_SQL_MES_CAIXA} = %s
          AND {_SQL_CHARGE_REAL}
        ORDER BY f.pago_em DESC, f.id DESC
        LIMIT 500
        """,
        (mes_ref,),
    )
    recebidos = []
    for r in cur.fetchall():
        st = (r[6] or "").strip().lower()
        forma = (r[7] or "").strip().lower()
        recebidos.append(
            {
                "id_fatura": int(r[0]),
                "id_tenant": int(r[1]),
                "nome": (r[2] or "").strip() or f"Tenant #{r[1]}",
                "referencia": r[3] or "",
                "plano": str(r[4] or ""),
                "plano_label": nome_plano_comercial(r[4], r[11]),
                "valor_centavos": int(r[5] or 0),
                "valor": _fmt_reais(r[5]),
                "status": st,
                "status_grupo": "bloqueado" if st == "bloqueado" else "pago",
                "status_label": "Bloqueado" if st == "bloqueado" else "Pago",
                "forma_pagamento": forma,
                "forma_label": FORMA_LABEL.get(forma, forma or "—"),
                "pago_em": _fmt_data(r[8]),
                "pago_br": _fmt_data_br(r[8]),
                "vencimento_br": _fmt_data_br(r[9]),
                "efi_charge_id": str(r[10] or ""),
            }
        )

    # Pendentes com charge real = possíveis buracos (paid na Efí ainda não baixado)
    cur.execute(
        f"""
        SELECT
          f.id, f.id_tenant, t.nome, f.referencia, f.plano_slug, f.valor_centavos,
          f.status, f.forma_pagamento, f.vencimento_em, f.efi_charge_id, t.tipo_negocio
        FROM tbl_fatura f
        JOIN tbl_tenant t ON t.id = f.id_tenant
        WHERE f.status IN ('pendente', 'vencido')
          AND {_SQL_CHARGE_REAL}
        ORDER BY f.vencimento_em ASC NULLS LAST, f.id ASC
        LIMIT 200
        """
    )
    divergencias = []
    for r in cur.fetchall():
        st = (r[6] or "").strip().lower()
        forma = (r[7] or "").strip().lower()
        divergencias.append(
            {
                "id_fatura": int(r[0]),
                "id_tenant": int(r[1]),
                "nome": (r[2] or "").strip() or f"Tenant #{r[1]}",
                "referencia": r[3] or "",
                "plano_label": nome_plano_comercial(r[4], r[10]),
                "valor_centavos": int(r[5] or 0),
                "valor": _fmt_reais(r[5]),
                "status": st,
                "status_label": "Vencida" if st == "vencido" else "Pendente",
                "forma_label": FORMA_LABEL.get(forma, forma or "—"),
                "vencimento_br": _fmt_data_br(r[8]),
                "efi_charge_id": str(r[9] or ""),
            }
        )

    # Série anual por caixa (pago_em)
    cur.execute(
        f"""
        SELECT
          {_SQL_MES_CAIXA} AS mes,
          COALESCE(SUM(f.valor_centavos), 0)::bigint AS total,
          COUNT(*)::int AS qtd
        FROM tbl_fatura f
        WHERE f.status IN ('pago', 'bloqueado')
          AND f.pago_em IS NOT NULL
          AND EXTRACT(YEAR FROM f.pago_em) = %s
          AND {_SQL_CHARGE_REAL}
        GROUP BY 1
        ORDER BY 1
        """,
        (ano_sel,),
    )
    mapa: dict[int, dict] = {}
    for r in cur.fetchall():
        mdate = r[0]
        if isinstance(mdate, date):
            mapa[mdate.month] = {
                "recebido_centavos": int(r[1] or 0),
                "qtd": int(r[2] or 0),
            }

    _MESES = (
        "Jan", "Fev", "Mar", "Abr", "Mai", "Jun",
        "Jul", "Ago", "Set", "Out", "Nov", "Dez",
    )
    serie = []
    for m in range(1, 13):
        d = mapa.get(m) or {"recebido_centavos": 0, "qtd": 0}
        serie.append(
            {
                "mes": m,
                "mes_label": _MESES[m - 1],
                "recebido_centavos": d["recebido_centavos"],
                "recebido": _fmt_reais(d["recebido_centavos"]),
                "qtd": d["qtd"],
            }
        )

    return {
        "filtros": {
            "ano": ano_sel,
            "mes": mes_sel,
            "mes_label": f"{mes_sel:02d}/{ano_sel}",
            "criterio": "pago_em",
            "criterio_label": "Data de pagamento (caixa / Efí paid_at)",
        },
        "resumo": {
            "recebido_mes_centavos": recebido_centavos,
            "recebido_mes": _fmt_reais(recebido_centavos),
            "recebido_mes_qtd": recebido_qtd,
            "pago_mes_centavos": pago_centavos,
            "pago_mes": _fmt_reais(pago_centavos),
            "pago_mes_qtd": pago_qtd,
            "bloqueado_mes_centavos": bloq_centavos,
            "bloqueado_mes": _fmt_reais(bloq_centavos),
            "bloqueado_mes_qtd": bloq_qtd,
            "divergencias_qtd": len(divergencias),
            "divergencias_centavos": sum(int(x["valor_centavos"]) for x in divergencias),
            "divergencias": _fmt_reais(sum(int(x["valor_centavos"]) for x in divergencias)),
        },
        "recebidos_mes": recebidos,
        "divergencias": divergencias,
        "serie_ano": {
            "ano": ano_sel,
            "meses": serie,
            "recebido_ano_centavos": sum(x["recebido_centavos"] for x in serie),
            "recebido_ano": _fmt_reais(sum(x["recebido_centavos"] for x in serie)),
        },
    }


def _so_digitos(valor: Any) -> str:
    return "".join(ch for ch in str(valor or "") if ch.isdigit())


def _fmt_doc_br(doc: Any) -> str:
    d = _so_digitos(doc)
    if len(d) == 11:
        return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"
    if len(d) == 14:
        return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"
    return (str(doc or "")).strip()


def _fmt_cep_br(cep: Any) -> str:
    d = _so_digitos(cep)
    if len(d) == 8:
        return f"{d[:5]}-{d[5:]}"
    return (str(cep or "")).strip()


def _montar_nota_fiscal(cur, ano_sel: int, mes_sel: int) -> dict[str, Any]:
    """Cobranças pagas no mês (por pago_em) para anexar NFS-e emitida na H74."""
    itens: list[dict[str, Any]] = []
    try:
        cur.execute("SAVEPOINT sp_asf_nf")
        cur.execute(
            """
            SELECT f.id, f.id_tenant,
                   COALESCE(NULLIF(t.nome_fantasia, ''), NULLIF(t.nome, ''), ''),
                   f.referencia, f.plano_slug, f.valor_centavos, f.pago_em,
                   f.forma_pagamento, t.tipo_negocio,
                   COALESCE(NULLIF(TRIM(f.nf_caminho), ''), '') <> '',
                   f.nf_nome, f.nf_anexado_em,
                   COALESCE(NULLIF(TRIM(t.documento), ''), ''),
                   COALESCE(
                     NULLIF(TRIM(t.razao_social), ''),
                     NULLIF(TRIM(t.nome_completo), ''),
                     NULLIF(TRIM(t.nome_fantasia), ''),
                     NULLIF(TRIM(t.nome), ''),
                     ''
                   ),
                   COALESCE(NULLIF(TRIM(t.cep), ''), ''),
                   COALESCE(
                     NULLIF(TRIM(t.celular_comercial), ''),
                     NULLIF(TRIM(t.telefone_comercial), ''),
                     ''
                   ),
                   COALESCE(NULLIF(TRIM(t.logradouro), ''), ''),
                   COALESCE(NULLIF(TRIM(t.numero), ''), ''),
                   COALESCE(NULLIF(TRIM(t.complemento), ''), ''),
                   COALESCE(NULLIF(TRIM(t.bairro), ''), ''),
                   COALESCE(NULLIF(TRIM(t.cidade), ''), ''),
                   COALESCE(NULLIF(TRIM(t.uf), ''), '')
            FROM tbl_fatura f
            JOIN tbl_tenant t ON t.id = f.id_tenant
            WHERE f.status = 'pago'
              AND f.pago_em IS NOT NULL
              AND COALESCE(f.valor_centavos, 0) > 0
              AND EXTRACT(YEAR FROM f.pago_em) = %s
              AND EXTRACT(MONTH FROM f.pago_em) = %s
            ORDER BY
              CASE WHEN COALESCE(NULLIF(TRIM(f.nf_caminho), ''), '') = '' THEN 0 ELSE 1 END,
              f.pago_em DESC, f.id DESC
            LIMIT 300
            """,
            (ano_sel, mes_sel),
        )
        for row in cur.fetchall():
            forma = (row[7] or "").strip().lower()
            tem_nf = bool(row[9])
            plano_label = nome_plano_comercial(row[4], row[8])
            ref = row[3] or ""
            telefone_digits = _so_digitos(row[15])
            itens.append(
                {
                    "id_fatura": int(row[0]),
                    "id_tenant": int(row[1]),
                    "nome": (row[2] or "").strip() or f"Tenant #{row[1]}",
                    "referencia": ref,
                    "plano": str(row[4] or ""),
                    "plano_label": plano_label,
                    "valor_centavos": int(row[5] or 0),
                    "valor": _fmt_reais(row[5]),
                    "pago_em": _fmt_data(row[6]),
                    "pago_br": _fmt_data_br(row[6]),
                    "forma_label": FORMA_LABEL.get(forma, forma or "—"),
                    "tem_nf": tem_nf,
                    "nf_nome": (row[10] or "").strip() if tem_nf else "",
                    "nf_anexado_br": _fmt_data_br(row[11]) if tem_nf else "",
                    "tomador": {
                        "documento": _fmt_doc_br(row[12]),
                        "nome": (row[13] or "").strip() or (row[2] or "").strip() or f"Tenant #{row[1]}",
                        "cep": _fmt_cep_br(row[14]),
                        "telefone": telefone_digits,
                        "endereco": (row[16] or "").strip(),
                        "numero": (row[17] or "").strip(),
                        "complemento": (row[18] or "").strip(),
                        "bairro": (row[19] or "").strip(),
                        "cidade": (row[20] or "").strip(),
                        "uf": (row[21] or "").strip().upper()[:2],
                    },
                    "servico": {
                        "discriminacao": (
                            f"Mensalidade DropNexo — plano {plano_label}"
                            + (f" — ref. {ref}" if ref else "")
                        ),
                        "valor": _fmt_reais(row[5]),
                        "valor_centavos": int(row[5] or 0),
                    },
                }
            )
        cur.execute("RELEASE SAVEPOINT sp_asf_nf")
    except Exception:
        _rollback_sp(cur, "sp_asf_nf")
        itens = []

    sem_nf = sum(1 for i in itens if not i.get("tem_nf"))
    com_nf = sum(1 for i in itens if i.get("tem_nf"))
    valor_sem = sum(int(i.get("valor_centavos") or 0) for i in itens if not i.get("tem_nf"))
    return {
        "filtros": {
            "ano": ano_sel,
            "mes": mes_sel,
            "mes_label": f"{mes_sel:02d}/{ano_sel}",
        },
        "resumo": {
            "qtd": len(itens),
            "sem_nf": sem_nf,
            "com_nf": com_nf,
            "valor_sem_nf": _fmt_reais(valor_sem),
            "valor_sem_nf_centavos": valor_sem,
        },
        "itens": itens,
    }


def painel_assinaturas(
    conn,
    *,
    ano: int | None = None,
    mes: int | None = None,
) -> dict[str, Any]:
    cur = conn.cursor()
    try:
        from sistema.financeiro.cobranca import garantir_colunas_assinatura

        cur.execute("SAVEPOINT sp_asf_cols")
        garantir_colunas_assinatura(cur)
        cur.execute("RELEASE SAVEPOINT sp_asf_cols")
    except Exception:
        _rollback_sp(cur, "sp_asf_cols")
    hoje = date.today()
    ano_sel = int(ano or hoje.year)
    if ano_sel < 2000 or ano_sel > 2100:
        ano_sel = hoje.year
    mes_sel = int(mes or hoje.month)
    if mes_sel < 1 or mes_sel > 12:
        mes_sel = hoje.month
    mes_ref = date(ano_sel, mes_sel, 1)

    # ── Ativas ──────────────────────────────────────────────────────────
    cur.execute(
        """
        SELECT
          t.id, t.nome, t.slug, t.plano, t.tipo_negocio, t.ativo,
          COALESCE(NULLIF(tc.periodicidade, ''), 'mensal'),
          tc.dia_vencimento, tc.forma_pagamento, tc.inicio_cobranca,
          COALESCE(p.valor_centavos, 0), COALESCE(p.nome, t.plano),
          COALESCE(tc.efi_subscription_id, ''), COALESCE(tc.assinatura_status, '')
        FROM tbl_tenant t
        LEFT JOIN tbl_tenant_cobranca tc ON tc.id_tenant = t.id
        LEFT JOIN tbl_plano p ON p.slug = t.plano
        WHERE COALESCE(t.ativo, TRUE) = TRUE
          AND t.plano = ANY(%s)
        ORDER BY t.nome ASC NULLS LAST, t.id ASC
        """,
        (list(PLANOS_PAGOS),),
    )
    ativas = []
    mrr_total = 0
    ciclo_mes_estimado = 0
    por_plano: dict[str, dict] = {}
    por_periodo: dict[str, dict] = {}

    for row in cur.fetchall():
        periodo = _periodo_ok(row[6])
        catalogo = int(row[10] or 0)
        meta = _mrr_de_catalogo(catalogo, periodo)
        plano = str(row[3] or "")
        forma = (row[8] or "").strip().lower()
        prox = _proxima_cobranca_estimada(row[7])
        efi_sub = str(row[12] or "").strip() if len(row) > 12 else ""
        efi_st = str(row[13] or "").strip() if len(row) > 13 else ""
        recorrencia_efi = bool(efi_sub) and efi_st != "cancelada"
        item = {
            "id_tenant": int(row[0]),
            "nome": (row[1] or "").strip() or f"Tenant #{row[0]}",
            "slug": row[2] or "",
            "plano": plano,
            "plano_label": nome_plano_comercial(plano, row[4]),
            "tipo_negocio": row[4] or "",
            "periodicidade": periodo,
            "periodicidade_label": PERIODO_LABEL.get(periodo, periodo),
            "dia_vencimento": int(row[7]) if row[7] else None,
            "forma_pagamento": forma,
            "forma_label": FORMA_LABEL.get(forma, forma or "—"),
            "inicio_cobranca": _fmt_data(row[9]),
            "inicio_cobranca_br": _fmt_data_br(row[9]),
            "catalogo_mensal_centavos": catalogo,
            "catalogo_mensal": _fmt_reais(catalogo),
            "ciclo_centavos": meta["ciclo_centavos"],
            "ciclo": _fmt_reais(meta["ciclo_centavos"]),
            "mrr_centavos": meta["mrr_centavos"],
            "mrr": _fmt_reais(meta["mrr_centavos"]),
            "proxima_cobranca": _fmt_data(prox),
            "proxima_cobranca_br": _fmt_data_br(prox),
            "efi_subscription_id": efi_sub,
            "assinatura_status": efi_st,
            "recorrencia_efi": recorrencia_efi,
            "pode_criar_efi": not recorrencia_efi,
            "pode_cancelar": efi_st != "cancelada",
        }
        ativas.append(item)

    _enriquecer_beneficios(cur, ativas)

    mrr_total = 0
    ciclo_mes_estimado = 0
    ativas_pagantes: list[dict] = []
    ativas_cortesia: list[dict] = []
    for item in ativas:
        cobrado = int(item.get("cobrado_beneficio_centavos") or 0)
        periodo = item["periodicidade"]
        meses = max(1, int(PERIODOS.get(periodo, PERIODOS["mensal"])["meses"]))
        if item.get("eh_fundador"):
            cobrado = 0
            item["cobrado_beneficio_centavos"] = 0
            item["cobrado_beneficio"] = _fmt_reais(0)
            item["ciclo_centavos"] = 0
            item["ciclo"] = _fmt_reais(0)
            item["proxima_cobranca"] = None
            item["proxima_cobranca_br"] = "—"
        # Cupom 100% / fundador / R$ 0 não entram no MRR nem na tabela de cima
        eh_cortesia = cobrado <= 0
        item["eh_cortesia"] = eh_cortesia
        if eh_cortesia:
            item["mrr_centavos"] = 0
            item["mrr"] = _fmt_reais(0)
            ativas_cortesia.append(item)
            continue
        mrr_item = int(round(cobrado / meses))
        item["mrr_centavos"] = mrr_item
        item["mrr"] = _fmt_reais(mrr_item)
        item["ciclo_centavos"] = cobrado
        item["ciclo"] = _fmt_reais(cobrado)
        mrr_total += mrr_item
        ciclo_mes_estimado += mrr_item
        ativas_pagantes.append(item)
        plano = item["plano"]
        bp = por_plano.setdefault(
            plano,
            {"plano": plano, "plano_label": item["plano_label"], "qtd": 0, "mrr_centavos": 0},
        )
        bp["qtd"] += 1
        bp["mrr_centavos"] += mrr_item

        pp = por_periodo.setdefault(
            periodo,
            {
                "periodicidade": periodo,
                "periodicidade_label": item["periodicidade_label"],
                "qtd": 0,
                "mrr_centavos": 0,
            },
        )
        pp["qtd"] += 1
        pp["mrr_centavos"] += mrr_item

    for d in (por_plano, por_periodo):
        for v in d.values():
            v["mrr"] = _fmt_reais(v["mrr_centavos"])

    # ── Inadimplência: atraso (ainda em plano pago) ─────────────────────
    cur.execute(
        """
        SELECT DISTINCT ON (t.id)
          t.id, t.nome, t.slug, t.plano, t.tipo_negocio,
          f.id, f.referencia, f.status, f.forma_pagamento, f.valor_centavos,
          f.vencimento_em, f.avisado_em, f.criado_em,
          COALESCE(NULLIF(f.periodicidade, ''), NULLIF(tc.periodicidade, ''), 'mensal')
        FROM tbl_tenant t
        JOIN tbl_fatura f ON f.id_tenant = t.id
        LEFT JOIN tbl_tenant_cobranca tc ON tc.id_tenant = t.id
        WHERE t.plano = ANY(%s)
          AND f.status IN ('pendente', 'vencido')
          AND f.rebaixado_em IS NULL
          AND (
            f.status = 'vencido'
            OR f.vencimento_em < CURRENT_DATE
          )
        ORDER BY t.id, f.vencimento_em ASC NULLS LAST, f.id ASC
        """,
        (list(PLANOS_PAGOS),),
    )
    em_atraso = []
    atraso_total = 0
    for row in cur.fetchall():
        valor = int(row[9] or 0)
        atraso_total += valor
        forma = (row[8] or "").strip().lower()
        periodo = _periodo_ok(row[13])
        em_atraso.append(
            {
                "id_tenant": int(row[0]),
                "nome": (row[1] or "").strip() or f"Tenant #{row[0]}",
                "slug": row[2] or "",
                "plano": row[3] or "",
                "plano_label": nome_plano_comercial(row[3], row[4]),
                "id_fatura": int(row[5]),
                "referencia": row[6] or "",
                "status": row[7] or "",
                "forma_pagamento": forma,
                "forma_label": FORMA_LABEL.get(forma, forma or "—"),
                "valor_centavos": valor,
                "valor": _fmt_reais(valor),
                "vencimento_em": _fmt_data(row[10]),
                "vencimento_br": _fmt_data_br(row[10]),
                "avisado_em": _fmt_data(row[11]),
                "periodicidade": periodo,
                "periodicidade_label": PERIODO_LABEL.get(periodo, periodo),
            }
        )

    # ── Rebaixados ao gratuito (histórico recente) ──────────────────────
    cur.execute(
        """
        SELECT
          t.id, t.nome, t.slug, t.plano, t.tipo_negocio,
          f.id, f.referencia, f.valor_centavos, f.rebaixado_em,
          f.plano_slug, f.status, f.forma_pagamento
        FROM tbl_fatura f
        JOIN tbl_tenant t ON t.id = f.id_tenant
        WHERE f.rebaixado_em IS NOT NULL
        ORDER BY f.rebaixado_em DESC
        LIMIT 200
        """
    )
    rebaixados = []
    for row in cur.fetchall():
        forma = (row[11] or "").strip().lower()
        tipo = row[4]
        plano_orig = str(row[9] or "")
        rebaixados.append(
            {
                "id_tenant": int(row[0]),
                "nome": (row[1] or "").strip() or f"Tenant #{row[0]}",
                "slug": row[2] or "",
                "plano_atual": row[3] or "",
                "plano_atual_label": nome_plano_comercial(row[3], tipo),
                "id_fatura": int(row[5]),
                "referencia": row[6] or "",
                "valor_centavos": int(row[7] or 0),
                "valor": _fmt_reais(row[7]),
                "rebaixado_em": _fmt_data(row[8]),
                "rebaixado_br": _fmt_data_br(row[8]),
                "plano_origem": plano_orig,
                "plano_origem_label": nome_plano_comercial(plano_orig, tipo),
                "status_fatura": row[10] or "",
                "forma_label": FORMA_LABEL.get(forma, forma or "—"),
                "ainda_starter": str(row[3] or "").lower() == "starter",
            }
        )

    # ── Faturamento: só pagamentos (competência = mês do vencimento) ────
    cur.execute(
        f"""
        SELECT
          COALESCE(SUM(f.valor_centavos), 0)::bigint,
          COUNT(*)::int
        FROM tbl_fatura f
        WHERE f.status = 'pago'
          AND {_SQL_MES_COMPETENCIA} = %s
        """,
        (mes_ref,),
    )
    row_comp = cur.fetchone() or (0, 0)
    pago_mes_centavos = int(row_comp[0] or 0)
    pago_mes_qtd = int(row_comp[1] or 0)

    cur.execute(
        f"""
        SELECT
          f.id, f.id_tenant, t.nome, f.referencia, f.plano_slug, f.valor_centavos,
          f.status, f.forma_pagamento, f.vencimento_em, f.criado_em, f.pago_em,
          COALESCE(NULLIF(f.periodicidade, ''), 'mensal'), t.tipo_negocio
        FROM tbl_fatura f
        JOIN tbl_tenant t ON t.id = f.id_tenant
        WHERE f.status = 'pago'
          AND {_SQL_MES_COMPETENCIA} = %s
        ORDER BY f.pago_em DESC NULLS LAST, f.vencimento_em DESC NULLS LAST, f.id DESC
        LIMIT 500
        """,
        (mes_ref,),
    )
    emitidas_mes = []
    for row in cur.fetchall():
        forma = (row[7] or "").strip().lower()
        periodo = _periodo_ok(row[11])
        plano = str(row[4] or "")
        emitidas_mes.append(
            {
                "id_fatura": int(row[0]),
                "id_tenant": int(row[1]),
                "nome": (row[2] or "").strip() or f"Tenant #{row[1]}",
                "referencia": row[3] or "",
                "plano": plano,
                "plano_label": nome_plano_comercial(plano, row[12] if len(row) > 12 else None),
                "valor_centavos": int(row[5] or 0),
                "valor": _fmt_reais(row[5]),
                "status": "pago",
                "status_grupo": "pago",
                "status_label": "Pago",
                "forma_pagamento": forma,
                "forma_label": FORMA_LABEL.get(forma, forma or "—"),
                "vencimento_em": _fmt_data(row[8]),
                "vencimento_br": _fmt_data_br(row[8]),
                "criado_em": _fmt_data(row[9]),
                "criado_br": _fmt_data_br(row[9]),
                "pago_em": _fmt_data(row[10]),
                "pago_br": _fmt_data_br(row[10]),
                "periodicidade_label": PERIODO_LABEL.get(periodo, periodo),
            }
        )

    # Série anual: só pagos por competência
    cur.execute(
        f"""
        SELECT
          {_SQL_MES_COMPETENCIA} AS mes,
          COALESCE(SUM(f.valor_centavos), 0)::bigint AS pago,
          COUNT(*)::int AS qtd_pago
        FROM tbl_fatura f
        WHERE f.status = 'pago'
          AND EXTRACT(YEAR FROM COALESCE(f.vencimento_em, f.criado_em)) = %s
        GROUP BY 1
        ORDER BY 1
        """,
        (ano_sel,),
    )
    mapa_ano: dict[int, dict] = {}
    for row in cur.fetchall():
        mdate = row[0]
        if not isinstance(mdate, date):
            continue
        mapa_ano[mdate.month] = {
            "pago_centavos": int(row[1] or 0),
            "qtd_pago": int(row[2] or 0),
        }

    serie_ano = []
    for m in range(1, 13):
        d = mapa_ano.get(m) or {"pago_centavos": 0, "qtd_pago": 0}
        serie_ano.append(
            {
                "mes": m,
                "mes_label": _MESES_CURTOS[m - 1],
                "mes_ref": f"{ano_sel}-{m:02d}-01",
                "faturado_centavos": d["pago_centavos"],
                "faturado": _fmt_reais(d["pago_centavos"]),
                "pago_centavos": d["pago_centavos"],
                "pago": _fmt_reais(d["pago_centavos"]),
                "qtd_faturado": d["qtd_pago"],
                "qtd_pago": d["qtd_pago"],
            }
        )

    cur.execute(
        """
        SELECT
          f.id, f.id_tenant, t.nome, f.referencia, f.plano_slug, f.valor_centavos,
          f.pago_em, f.forma_pagamento,
          COALESCE(NULLIF(f.periodicidade, ''), 'mensal'), t.tipo_negocio
        FROM tbl_fatura f
        JOIN tbl_tenant t ON t.id = f.id_tenant
        WHERE f.status = 'pago'
          AND f.pago_em IS NOT NULL
        ORDER BY f.pago_em DESC, f.id DESC
        LIMIT 80
        """
    )
    pagos_recentes = []
    for row in cur.fetchall():
        forma = (row[7] or "").strip().lower()
        periodo = _periodo_ok(row[8])
        plano = str(row[4] or "")
        pagos_recentes.append(
            {
                "id_fatura": int(row[0]),
                "id_tenant": int(row[1]),
                "nome": (row[2] or "").strip() or f"Tenant #{row[1]}",
                "referencia": row[3] or "",
                "plano": plano,
                "plano_label": nome_plano_comercial(plano, row[9] if len(row) > 9 else None),
                "valor_centavos": int(row[5] or 0),
                "valor": _fmt_reais(row[5]),
                "pago_em": _fmt_data(row[6]),
                "pago_br": _fmt_data_br(row[6]),
                "forma_label": FORMA_LABEL.get(forma, forma or "—"),
                "periodicidade_label": PERIODO_LABEL.get(periodo, periodo),
            }
        )

    _anexar_lembretes(cur, em_atraso)
    _anexar_lembretes(cur, emitidas_mes)

    # ── Cancelados no mês (planos + cobranças) ──────────────────────────
    planos_cancelados_mes: list[dict] = []
    cobrancas_canceladas_mes: list[dict] = []
    try:
        cur.execute("SAVEPOINT sp_asf_cancel")
        cur.execute(
            """
            SELECT t.id,
                   COALESCE(NULLIF(t.nome_fantasia, ''), NULLIF(t.nome, ''), ''),
                   tc.plano_slug, tc.cancelado_em, tc.efi_subscription_id, t.tipo_negocio,
                   t.plano
            FROM tbl_tenant_cobranca tc
            JOIN tbl_tenant t ON t.id = tc.id_tenant
            WHERE tc.assinatura_status = 'cancelada'
              AND tc.cancelado_em IS NOT NULL
              AND date_trunc('month', tc.cancelado_em)::date = %s
            ORDER BY tc.cancelado_em DESC
            LIMIT 200
            """,
            (mes_ref,),
        )
        for row in cur.fetchall():
            planos_cancelados_mes.append(
                {
                    "tipo": "plano",
                    "id_tenant": int(row[0]),
                    "nome": (row[1] or "").strip() or f"Tenant #{row[0]}",
                    "plano": str(row[2] or row[6] or ""),
                    "plano_label": nome_plano_comercial(row[2] or row[6], row[5]),
                    "cancelado_em": _fmt_data(row[3]),
                    "cancelado_br": _fmt_data_br(row[3]),
                    "efi": "Sim" if row[4] else "Não",
                    "referencia": "",
                    "valor_centavos": 0,
                    "valor": "—",
                    "status_label": "Plano cancelado",
                }
            )
        cur.execute(
            """
            SELECT
              f.id, f.id_tenant, t.nome, f.referencia, f.plano_slug, f.valor_centavos,
              f.status, f.forma_pagamento, f.atualizado_em, f.criado_em, t.tipo_negocio
            FROM tbl_fatura f
            JOIN tbl_tenant t ON t.id = f.id_tenant
            WHERE f.status = 'cancelado'
              AND date_trunc('month', COALESCE(f.atualizado_em, f.criado_em))::date = %s
            ORDER BY COALESCE(f.atualizado_em, f.criado_em) DESC NULLS LAST, f.id DESC
            LIMIT 300
            """,
            (mes_ref,),
        )
        for row in cur.fetchall():
            forma = (row[7] or "").strip().lower()
            cobrancas_canceladas_mes.append(
                {
                    "tipo": "cobranca",
                    "id_fatura": int(row[0]),
                    "id_tenant": int(row[1]),
                    "nome": (row[2] or "").strip() or f"Tenant #{row[1]}",
                    "referencia": row[3] or "",
                    "plano": str(row[4] or ""),
                    "plano_label": nome_plano_comercial(row[4], row[10]),
                    "valor_centavos": int(row[5] or 0),
                    "valor": _fmt_reais(row[5]),
                    "status": "cancelado",
                    "status_label": "Cobrança cancelada",
                    "forma_label": FORMA_LABEL.get(forma, forma or "—"),
                    "cancelado_em": _fmt_data(row[8] or row[9]),
                    "cancelado_br": _fmt_data_br(row[8] or row[9]),
                    "efi": "—",
                }
            )
        cur.execute("RELEASE SAVEPOINT sp_asf_cancel")
    except Exception:
        _rollback_sp(cur, "sp_asf_cancel")
        planos_cancelados_mes = []
        cobrancas_canceladas_mes = []
    cancelados_valor = sum(int(x["valor_centavos"]) for x in cobrancas_canceladas_mes)

    # ── Bloqueados (MED / pago contestado na Efí) ───────────────────────
    # Sync chama API externa: não usar SAVEPOINT em volta (DDL + rollback apagava colunas).
    sync_med: dict[str, Any] = {
        "ok": False,
        "message": "não sincronizado",
        "atualizados": 0,
        "abertos": 0,
        "infracoes_abertas": [],
        "bloqueio_med_centavos": 0,
        "bloqueio_total_centavos": 0,
        "saldo_centavos": 0,
    }
    try:
        from sistema.financeiro.med_bloqueios import garantir_colunas_med_fatura, sincronizar_bloqueios_med

        garantir_colunas_med_fatura(cur)
        sync_med = sincronizar_bloqueios_med(cur, dias=180) or sync_med
    except Exception as e:
        sync_med = {
            **sync_med,
            "ok": False,
            "message": str(e),
            "atualizados": 0,
            "abertos": 0,
            "infracoes_abertas": [],
        }

    bloqueados: list[dict] = []
    try:
        from sistema.financeiro.med_bloqueios import listar_faturas_bloqueadas, rotulo_med_status

        vistos_med: set[str] = set()
        vistos_fat: set[int] = set()
        for row in listar_faturas_bloqueadas(cur):
            forma = (row[7] or "").strip().lower()
            med_st = str(row[14] or "").strip().upper()
            med_id = str(row[13] or "").strip()
            if med_id:
                vistos_med.add(med_id)
            vistos_fat.add(int(row[0]))
            bloqueados.append(
                {
                    "id_fatura": int(row[0]),
                    "id_tenant": int(row[1]),
                    "nome": (row[2] or "").strip() or f"Tenant #{row[1]}",
                    "referencia": row[3] or "",
                    "plano": str(row[4] or ""),
                    "plano_label": nome_plano_comercial(row[4], row[17]),
                    "valor_centavos": int(row[5] or 0),
                    "valor": _fmt_reais(row[5]),
                    "status": (row[6] or "").strip().lower(),
                    "status_label": "Bloqueado",
                    "status_grupo": "bloqueado",
                    "forma_pagamento": forma,
                    "forma_label": FORMA_LABEL.get(forma, forma or "—"),
                    "vencimento_br": _fmt_data_br(row[8]),
                    "pago_br": _fmt_data_br(row[9]),
                    "criado_br": _fmt_data_br(row[10]),
                    "efi_txid": row[11] or "",
                    "efi_e2e": row[12] or "",
                    "med_id": med_id,
                    "protocolo": "",
                    "med_status": med_st,
                    "med_status_label": rotulo_med_status(med_st),
                    "med_razao": (row[15] or "").strip() or "—",
                    "med_atualizado_br": _fmt_data_br(row[16]),
                    "vinculado": True,
                    "origem": "fatura",
                }
            )

        # MEDs abertos na Efí sem fatura local (ou ainda não sincronizados na tbl)
        for med in sync_med.get("infracoes_abertas") or []:
            mid = str(med.get("med_id") or "").strip()
            fid = med.get("id_fatura")
            if mid and mid in vistos_med:
                continue
            if fid and int(fid) in vistos_fat:
                continue
            tid = med.get("id_tenant")
            nome = "Sem vínculo no DropNexo"
            plano_label = "—"
            if tid:
                cur.execute(
                    "SELECT nome, plano, tipo_negocio FROM tbl_tenant WHERE id = %s",
                    (int(tid),),
                )
                tr = cur.fetchone()
                if tr:
                    nome = (tr[0] or "").strip() or f"Tenant #{tid}"
                    plano_label = nome_plano_comercial(tr[1], tr[2])
            protocolo = str(med.get("protocolo") or "").strip()
            bloqueados.append(
                {
                    "id_fatura": int(fid) if fid else None,
                    "id_tenant": int(tid) if tid else None,
                    "nome": nome,
                    "referencia": f"MED {protocolo}" if protocolo else (mid[:12] or "MED"),
                    "plano": "",
                    "plano_label": plano_label,
                    "valor_centavos": int(med.get("valor_centavos") or 0),
                    "valor": _fmt_reais(med.get("valor_centavos")),
                    "status": "bloqueado",
                    "status_label": "Bloqueado",
                    "status_grupo": "bloqueado",
                    "forma_pagamento": "pix",
                    "forma_label": "Pix",
                    "vencimento_br": "—",
                    "pago_br": med.get("data_tx_br") or "—",
                    "criado_br": med.get("data_tx_br") or "—",
                    "efi_txid": med.get("efi_txid") or "",
                    "efi_e2e": med.get("efi_e2e") or "",
                    "med_id": mid,
                    "protocolo": protocolo,
                    "med_status": med.get("med_status") or "",
                    "med_status_label": med.get("med_status_label") or rotulo_med_status(med.get("med_status")),
                    "med_razao": med.get("med_razao") or "MED Pix",
                    "med_atualizado_br": med.get("data_tx_br") or "—",
                    "vinculado": bool(med.get("vinculado")),
                    "origem": "efi_med",
                }
            )
    except Exception as e:
        # Mantém o que veio da Efí mesmo se a query local falhar
        if not bloqueados:
            for med in sync_med.get("infracoes_abertas") or []:
                bloqueados.append(
                    {
                        "id_fatura": None,
                        "id_tenant": None,
                        "nome": "Sem vínculo no DropNexo",
                        "referencia": f"MED {med.get('protocolo') or med.get('med_id') or ''}".strip(),
                        "plano_label": "—",
                        "valor_centavos": int(med.get("valor_centavos") or 0),
                        "valor": _fmt_reais(med.get("valor_centavos")),
                        "status": "bloqueado",
                        "status_label": "Bloqueado",
                        "status_grupo": "bloqueado",
                        "forma_label": "Pix",
                        "pago_br": med.get("data_tx_br") or "—",
                        "med_id": med.get("med_id") or "",
                        "protocolo": str(med.get("protocolo") or ""),
                        "med_status": med.get("med_status") or "",
                        "med_status_label": med.get("med_status_label") or "Bloqueado",
                        "med_razao": med.get("med_razao") or "MED Pix",
                        "med_atualizado_br": med.get("data_tx_br") or "—",
                        "vinculado": False,
                        "origem": "efi_med",
                    }
                )
        sync_med["message"] = (
            (sync_med.get("message") or "") + f" | lista local: {e}"
        ).strip(" |")

    valor_bloq = sum(int(x["valor_centavos"]) for x in bloqueados)
    # Preferir total da Efí (saldo bloqueado) quando disponível
    valor_efi = int(sync_med.get("bloqueio_total_centavos") or 0)
    if valor_efi > valor_bloq:
        valor_bloq = valor_efi

    pago_ano_centavos = sum(x["pago_centavos"] for x in serie_ano)
    # Pendentes com charge_id: reconcilia com Efí (ex.: cartão pago sem webhook)
    sync_cobrancas: dict[str, Any] = {
        "ok": False,
        "consultadas": 0,
        "alterados": 0,
        "pagos": 0,
        "message": "",
    }
    try:
        from sistema.financeiro.cobranca import sincronizar_cobrancas_efi_abertas

        sync_cobrancas = sincronizar_cobrancas_efi_abertas(cur, limite=60) or sync_cobrancas
        sync_cobrancas["ok"] = bool(sync_cobrancas.get("ok", True))
        if sync_cobrancas.get("pagos") or sync_cobrancas.get("alterados"):
            try:
                cur.connection.commit()
            except Exception:
                pass
    except Exception as e:
        sync_cobrancas = {
            "ok": False,
            "consultadas": 0,
            "alterados": 0,
            "pagos": 0,
            "message": str(e),
        }

    cobrancas_mes = _montar_cobrancas_mes(
        cur,
        ativas_pagantes,
        ano=ano_sel,
        mes=mes_sel,
    )
    cobrancas_mes["sync"] = sync_cobrancas
    return {
        "cobrancas": cobrancas_mes,
        "ativas": {
            "resumo": {
                "qtd": len(ativas_pagantes),
                "qtd_cortesia": len(ativas_cortesia),
                "qtd_total": len(ativas_pagantes) + len(ativas_cortesia),
                "mrr_centavos": mrr_total,
                "mrr": _fmt_reais(mrr_total),
                "arr_centavos": mrr_total * 12,
                "arr": _fmt_reais(mrr_total * 12),
                "provisao_mensal_centavos": ciclo_mes_estimado,
                "provisao_mensal": _fmt_reais(ciclo_mes_estimado),
                "por_plano": list(por_plano.values()),
                "por_periodo": list(por_periodo.values()),
            },
            "itens": ativas_pagantes,
            "cortesia": ativas_cortesia,
        },
        "inadimplencia": {
            "resumo": {
                "qtd_atraso": len(em_atraso),
                "valor_atraso_centavos": atraso_total,
                "valor_atraso": _fmt_reais(atraso_total),
                "qtd_rebaixados": len(rebaixados),
                "qtd_ainda_starter": sum(1 for r in rebaixados if r["ainda_starter"]),
            },
            "em_atraso": em_atraso,
            "rebaixados": rebaixados,
        },
        "faturamento": {
            "filtros": {
                "ano": ano_sel,
                "mes": mes_sel,
                "mes_label": f"{mes_sel:02d}/{ano_sel}",
            },
            "resumo": {
                "pago_mes_centavos": pago_mes_centavos,
                "pago_mes": _fmt_reais(pago_mes_centavos),
                "pago_mes_qtd": pago_mes_qtd,
                "ticket_medio_centavos": int(round(pago_mes_centavos / pago_mes_qtd)) if pago_mes_qtd else 0,
                "ticket_medio": _fmt_reais(
                    int(round(pago_mes_centavos / pago_mes_qtd)) if pago_mes_qtd else 0
                ),
                "pago_ano_centavos": pago_ano_centavos,
                "pago_ano": _fmt_reais(pago_ano_centavos),
            },
            "emitidas_mes": emitidas_mes,
            "serie_ano": {
                "ano": ano_sel,
                "meses": serie_ano,
                "faturado_ano_centavos": pago_ano_centavos,
                "faturado_ano": _fmt_reais(pago_ano_centavos),
                "pago_ano_centavos": pago_ano_centavos,
                "pago_ano": _fmt_reais(pago_ano_centavos),
            },
            "pagos_recentes": pagos_recentes,
        },
        "cancelados": {
            "filtros": {
                "ano": ano_sel,
                "mes": mes_sel,
                "mes_label": f"{mes_sel:02d}/{ano_sel}",
            },
            "resumo": {
                "qtd_planos": len(planos_cancelados_mes),
                "qtd_cobrancas": len(cobrancas_canceladas_mes),
                "valor_cobrancas_centavos": cancelados_valor,
                "valor_cobrancas": _fmt_reais(cancelados_valor),
            },
            "planos": planos_cancelados_mes,
            "cobrancas": cobrancas_canceladas_mes,
        },
        "conciliacao": _montar_conciliacao(cur, ano_sel, mes_sel),
        "nota_fiscal": _montar_nota_fiscal(cur, ano_sel, mes_sel),
        "bloqueados": {
            "resumo": {
                "qtd": len(bloqueados),
                "valor_centavos": valor_bloq,
                "valor": _fmt_reais(valor_bloq),
                "saldo_efi": _fmt_reais(sync_med.get("saldo_centavos")),
                "bloqueio_med_efi": _fmt_reais(sync_med.get("bloqueio_med_centavos")),
                "bloqueio_total_efi": _fmt_reais(sync_med.get("bloqueio_total_centavos")),
            },
            "itens": bloqueados,
            "sync": sync_med,
        },
    }
