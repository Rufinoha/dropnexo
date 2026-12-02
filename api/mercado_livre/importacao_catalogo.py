"""Importação de catálogo Mercado Livre → DropNexo (fornecedor), espelho Bling."""
from __future__ import annotations

import json
import logging
import re
import threading
from decimal import Decimal, InvalidOperation
from typing import Any

import requests

from api.mercado_livre.import_convite import (
    carregar_access_token,
    marcar_importando,
    voltar_conectado,
)
from api.mercado_livre.mercado_livre import ML_API_BASE, ML_API_TIMEOUT
from api.bling.produtos import aplicar_imagens_produto
from fornecedor.importacao.servico_importacao import (
    MODULO_CATALOGO,
    ORIGEM_INTEGRACAO,
    STATUS_CONCLUIDO,
    STATUS_ERRO,
    atualizar_progresso_lote,
    criar_lote,
    finalizar_lote,
    registrar_erro_lote,
)
from global_utils import Var_ConectarBanco, agora_utc

_log = logging.getLogger(__name__)

_JOBS: dict[int, dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()


class ErroImportMl(Exception):
    pass


def _api_token(token: str, method: str, path: str, *, params: dict | None = None) -> Any:
    url = path if path.startswith("http") else f"{ML_API_BASE}{path}"
    try:
        r = requests.request(
            method.upper(),
            url,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            params=params,
            timeout=ML_API_TIMEOUT,
        )
    except requests.RequestException as e:
        raise ErroImportMl(f"Falha de rede Mercado Livre: {e}") from e
    if r.status_code >= 400:
        raise ErroImportMl(f"Mercado Livre HTTP {r.status_code}: {(r.text or '')[:400]}")
    if not r.content:
        return {}
    return r.json()


def _dec(v, default="0") -> Decimal:
    try:
        if v is None or v == "":
            return Decimal(default)
        return Decimal(str(v).replace(",", "."))
    except (InvalidOperation, ValueError):
        return Decimal(default)


def _sku_de_item(item: dict) -> str:
    for attr in item.get("attributes") or []:
        if not isinstance(attr, dict):
            continue
        if str(attr.get("id") or "").upper() in {"SELLER_SKU", "SKU"}:
            val = (attr.get("value_name") or attr.get("value_id") or "").strip()
            if val:
                return val[:80]
    seller = item.get("seller_custom_field")
    if seller:
        return str(seller).strip()[:80]
    return str(item.get("id") or "").strip()[:80]


def _attr_val(item: dict, *ids: str) -> str:
    want = {i.upper() for i in ids}
    for attr in item.get("attributes") or []:
        if not isinstance(attr, dict):
            continue
        if str(attr.get("id") or "").upper() in want:
            return str(attr.get("value_name") or "").strip()
    return ""


def _attr_entry(item: dict, *ids: str) -> dict | None:
    want = {i.upper() for i in ids}
    for attr in item.get("attributes") or []:
        if not isinstance(attr, dict):
            continue
        if str(attr.get("id") or "").upper() in want:
            return attr
    return None


def _num_de_attr(item: dict, *ids: str) -> Decimal | None:
    """Lê número de attribute (value_struct.number ou value_name)."""
    attr = _attr_entry(item, *ids)
    if not attr:
        return None
    struct = attr.get("value_struct")
    if isinstance(struct, dict) and struct.get("number") is not None:
        try:
            return Decimal(str(struct.get("number")))
        except (InvalidOperation, ValueError):
            pass
    nome = str(attr.get("value_name") or "").strip()
    if not nome:
        return None
    m = re.search(r"([0-9]+(?:[.,][0-9]+)?)", nome.replace(" ", ""))
    if not m:
        return None
    try:
        return Decimal(m.group(1).replace(",", "."))
    except (InvalidOperation, ValueError):
        return None


def _unidade_attr(item: dict, *ids: str) -> str:
    attr = _attr_entry(item, *ids)
    if not attr:
        return ""
    struct = attr.get("value_struct")
    if isinstance(struct, dict) and struct.get("unit"):
        return str(struct.get("unit") or "").strip().lower()
    nome = str(attr.get("value_name") or "").lower()
    for u in ("kg", "g", "cm", "mm", "m"):
        if re.search(rf"\b{u}\b", nome):
            return u
    return ""


def _para_kg(valor: Decimal | None, unidade: str) -> Decimal | None:
    if valor is None:
        return None
    u = (unidade or "").lower()
    if u in ("g", "gr", "gram", "grams", "gramas"):
        return (valor / Decimal("1000")).quantize(Decimal("0.001"))
    if u in ("kg", "kilo", "kilos", "kilogram", "quilograma", ""):
        return valor
    if u in ("mg",):
        return (valor / Decimal("1000000")).quantize(Decimal("0.001"))
    return valor


def _para_cm(valor: Decimal | None, unidade: str) -> Decimal | None:
    if valor is None:
        return None
    u = (unidade or "").lower()
    if u in ("mm", "milimetro", "milímetros", "milimetros"):
        return (valor / Decimal("10")).quantize(Decimal("0.01"))
    if u in ("m", "metro", "metros"):
        return (valor * Decimal("100")).quantize(Decimal("0.01"))
    return valor


def _medidas_de_item(item: dict) -> dict[str, Decimal | None]:
    """Extrai peso/medidas dos atributos de pacote (+ shipping.dimensions)."""
    alt = _para_cm(
        _num_de_attr(item, "SELLER_PACKAGE_HEIGHT", "PACKAGE_HEIGHT", "HEIGHT"),
        _unidade_attr(item, "SELLER_PACKAGE_HEIGHT", "PACKAGE_HEIGHT", "HEIGHT") or "cm",
    )
    larg = _para_cm(
        _num_de_attr(item, "SELLER_PACKAGE_WIDTH", "PACKAGE_WIDTH", "WIDTH"),
        _unidade_attr(item, "SELLER_PACKAGE_WIDTH", "PACKAGE_WIDTH", "WIDTH") or "cm",
    )
    comp = _para_cm(
        _num_de_attr(item, "SELLER_PACKAGE_LENGTH", "PACKAGE_LENGTH", "LENGTH", "DEPTH"),
        _unidade_attr(item, "SELLER_PACKAGE_LENGTH", "PACKAGE_LENGTH", "LENGTH", "DEPTH")
        or "cm",
    )
    peso_pacote = _para_kg(
        _num_de_attr(item, "SELLER_PACKAGE_WEIGHT", "PACKAGE_WEIGHT"),
        _unidade_attr(item, "SELLER_PACKAGE_WEIGHT", "PACKAGE_WEIGHT") or "g",
    )
    peso_liq = _para_kg(
        _num_de_attr(item, "NET_WEIGHT", "WEIGHT"),
        _unidade_attr(item, "NET_WEIGHT", "WEIGHT") or "g",
    )
    peso_bru = _para_kg(
        _num_de_attr(item, "GROSS_WEIGHT"),
        _unidade_attr(item, "GROSS_WEIGHT") or "g",
    )

    # ME1 legado: shipping.dimensions = "AxLxC,gramas"
    ship = item.get("shipping") if isinstance(item.get("shipping"), dict) else {}
    dims = str((ship or {}).get("dimensions") or "").strip()
    if dims and (alt is None or larg is None or comp is None or peso_pacote is None):
        m = re.match(
            r"^\s*([0-9]+(?:[.,][0-9]+)?)\s*x\s*([0-9]+(?:[.,][0-9]+)?)\s*x\s*"
            r"([0-9]+(?:[.,][0-9]+)?)\s*,\s*([0-9]+(?:[.,][0-9]+)?)\s*$",
            dims,
            re.I,
        )
        if m:
            try:
                if alt is None:
                    alt = Decimal(m.group(1).replace(",", "."))
                if larg is None:
                    larg = Decimal(m.group(2).replace(",", "."))
                if comp is None:
                    comp = Decimal(m.group(3).replace(",", "."))
                if peso_pacote is None:
                    peso_pacote = (Decimal(m.group(4).replace(",", ".")) / Decimal("1000")).quantize(
                        Decimal("0.001")
                    )
            except (InvalidOperation, ValueError):
                pass

    if peso_bru is None:
        peso_bru = peso_pacote
    if peso_liq is None:
        peso_liq = peso_bru or peso_pacote

    return {
        "altura_cm": alt,
        "largura_cm": larg,
        "profundidade_cm": comp,
        "peso_liquido_kg": peso_liq,
        "peso_bruto_kg": peso_bru,
    }


def _digitos(val: Any, lim: int | None = None) -> str:
    d = re.sub(r"\D", "", str(val or ""))
    return d[:lim] if lim else d


def _buscar_fiscal_ml(token: str, item: dict) -> dict[str, Any]:
    """NCM/CEST/origem via fiscal_information (item ou SKU)."""
    out: dict[str, Any] = {}
    item_id = str(item.get("id") or "").strip()
    sku = _sku_de_item(item)
    candidatos: list[str] = []
    if item_id:
        candidatos.append(f"/items/{item_id}/fiscal_information/detail")
    if sku:
        from urllib.parse import quote

        candidatos.append(f"/items/fiscal_information/{quote(sku, safe='')}")

    data = None
    for path in candidatos:
        try:
            data = _api_token(token, "GET", path)
            if isinstance(data, dict):
                break
        except ErroImportMl as ex:
            if "404" in str(ex) or "not found" in str(ex).lower():
                continue
            _log.info("Fiscal ML %s: %s", path, ex)
            continue
        except Exception as ex:
            _log.info("Fiscal ML %s: %s", path, ex)
            continue

    if not isinstance(data, dict):
        return out

    tax = data.get("tax_information") or data.get("taxInformation") or {}
    if not isinstance(tax, dict):
        # detail pode vir como lista de vínculos
        detalhe = data.get("fiscal_information") or data.get("detail") or data
        if isinstance(detalhe, list) and detalhe:
            first = detalhe[0] if isinstance(detalhe[0], dict) else {}
            tax = first.get("tax_information") or first
        elif isinstance(detalhe, dict):
            tax = detalhe.get("tax_information") or detalhe
    if not isinstance(tax, dict):
        tax = {}

    ncm = _digitos(tax.get("ncm") or _attr_val(item, "NCM"), 8)
    cest = _digitos(tax.get("cest") or _attr_val(item, "CEST"), 7)
    origem = _digitos(tax.get("origin_detail") or tax.get("originDetail"), 1)
    if origem and origem[0] in "012345678":
        out["origem_fiscal"] = origem[0]
    if ncm:
        out["ncm"] = ncm
    if cest:
        out["cest"] = cest

    for key_src, key_dst in (("net_weight", "peso_liquido_kg"), ("gross_weight", "peso_bruto_kg")):
        try:
            v = tax.get(key_src)
            if v is not None and str(v).strip() != "":
                out[key_dst] = Decimal(str(v).replace(",", "."))
        except (InvalidOperation, ValueError):
            pass

    csosn = _digitos(tax.get("csosn") or tax.get("cst"), 4)
    if csosn:
        out["icms_situacao"] = csosn
    return out


def _urls_fotos_ml(item: dict) -> list[str]:
    """URLs de imagem (maior resolução disponível)."""
    urls: list[str] = []
    seen: set[str] = set()

    def _add(u: str) -> None:
        u = (u or "").strip()
        if not u.startswith("http"):
            return
        u = u.replace("http://", "https://", 1)
        # Preferência full (-F) quando a API devolve -O
        if re.search(r"-O\.(jpg|jpeg|png|webp)$", u, re.I):
            u_f = re.sub(r"-O\.(jpg|jpeg|png|webp)$", r"-F.\1", u, flags=re.I)
            if u_f not in seen:
                seen.add(u_f)
                urls.append(u_f)
                return
        if u not in seen:
            seen.add(u)
            urls.append(u)

    for p in item.get("pictures") or []:
        if not isinstance(p, dict):
            continue
        best = ""
        best_area = -1
        for var in p.get("variations") or []:
            if not isinstance(var, dict):
                continue
            size = str(var.get("size") or "")
            m = re.match(r"(\d+)\s*x\s*(\d+)", size, re.I)
            area = int(m.group(1)) * int(m.group(2)) if m else 0
            cand = (var.get("secure_url") or var.get("url") or "").strip()
            if cand and area >= best_area:
                best_area = area
                best = cand
        if best:
            _add(best)
        else:
            _add(p.get("secure_url") or p.get("url") or "")
    return urls[:10]


def listar_itens_pai(token: str, ml_user_id: int) -> list[dict[str, Any]]:
    """Lista anúncios do vendedor (todos os status). Retorna só pais (itens)."""
    ids: list[str] = []
    offset = 0
    while True:
        data = _api_token(
            token,
            "GET",
            f"/users/{int(ml_user_id)}/items/search",
            params={"offset": offset, "limit": 50, "orders": "last_updated_desc"},
        )
        batch = [str(x) for x in (data.get("results") or [])]
        ids.extend(batch)
        paging = data.get("paging") or {}
        total = int(paging.get("total") or 0)
        offset += len(batch)
        if not batch or offset >= total or offset >= 2000:
            break

    out: list[dict[str, Any]] = []
    for i in range(0, len(ids), 20):
        chunk = ids[i : i + 20]
        multi = _api_token(token, "GET", f"/items?ids={','.join(chunk)}")
        if not isinstance(multi, list):
            continue
        for entry in multi:
            body = entry.get("body") if isinstance(entry, dict) else None
            if not isinstance(body, dict) or not body.get("id"):
                continue
            pics = body.get("pictures") or []
            thumb = ""
            if pics and isinstance(pics[0], dict):
                thumb = pics[0].get("secure_url") or pics[0].get("url") or ""
            vars_ = body.get("variations") or []
            out.append(
                {
                    "id": str(body.get("id")),
                    "titulo": body.get("title") or "",
                    "status": body.get("status") or "",
                    "preco": body.get("price"),
                    "estoque": body.get("available_quantity"),
                    "sku": _sku_de_item(body),
                    "thumbnail": thumb,
                    "qtd_variacoes": len(vars_) if isinstance(vars_, list) else 0,
                    "categoria_id": body.get("category_id") or "",
                }
            )
    return out


def _garantir_categoria_ml(cur, id_tenant: int, token: str, category_id: str) -> int | None:
    cid = (category_id or "").strip()
    if not cid:
        return None
    # mapa existente
    cur.execute(
        """
        SELECT id_dropnexo FROM tbl_integracao_map
         WHERE id_tenant = %s AND provedor = 'mercado_livre' AND contexto = 'fornecedor'
           AND entidade = 'categoria' AND id_bling = %s
         LIMIT 1
        """,
        (id_tenant, cid),
    )
    row = cur.fetchone()
    if row and row[0]:
        return int(row[0])
    nome = cid
    try:
        cat = _api_token(token, "GET", f"/categories/{cid}")
        if isinstance(cat, dict) and cat.get("name"):
            nome = str(cat.get("name")).strip()[:120]
    except Exception:
        pass
    cur.execute(
        """
        SELECT id FROM tbl_categoria
         WHERE id_tenant = %s AND lower(nome) = lower(%s)
         ORDER BY id LIMIT 1
        """,
        (id_tenant, nome),
    )
    row = cur.fetchone()
    if row:
        cat_id = int(row[0])
    else:
        cur.execute(
            """
            INSERT INTO tbl_categoria (id_tenant, nome)
            VALUES (%s, %s)
            RETURNING id
            """,
            (id_tenant, nome),
        )
        cat_id = int(cur.fetchone()[0])
    cur.execute(
        """
        INSERT INTO tbl_integracao_map (
            id_tenant, provedor, contexto, entidade, id_bling, id_dropnexo, sku, meta, atualizado_em
        ) VALUES (%s, 'mercado_livre', 'fornecedor', 'categoria', %s, %s, NULL, %s::jsonb, %s)
        ON CONFLICT (id_tenant, provedor, contexto, entidade, id_bling) DO UPDATE SET
            id_dropnexo = EXCLUDED.id_dropnexo,
            atualizado_em = EXCLUDED.atualizado_em
        """,
        (
            id_tenant,
            cid,
            cat_id,
            json.dumps({"nome": nome}, ensure_ascii=False),
            agora_utc(),
        ),
    )
    return cat_id


def _resolver_produto(cur, id_tenant: int, ml_id: str, sku: str) -> int | None:
    cur.execute(
        """
        SELECT id_dropnexo FROM tbl_integracao_map
         WHERE id_tenant = %s AND provedor = 'mercado_livre' AND contexto = 'fornecedor'
           AND entidade = 'produto' AND id_bling = %s
         LIMIT 1
        """,
        (id_tenant, ml_id),
    )
    row = cur.fetchone()
    if row and row[0]:
        return int(row[0])
    if sku:
        cur.execute(
            """
            SELECT id FROM tbl_produto
             WHERE id_tenant = %s AND lower(sku) = lower(%s)
             LIMIT 1
            """,
            (id_tenant, sku),
        )
        row = cur.fetchone()
        if row:
            return int(row[0])
    return None


def _upsert_mapa_produto(cur, id_tenant: int, ml_id: str, id_produto: int, sku: str) -> None:
    cur.execute(
        """
        INSERT INTO tbl_integracao_map (
            id_tenant, provedor, contexto, entidade, id_bling, id_dropnexo, sku, meta, atualizado_em
        ) VALUES (%s, 'mercado_livre', 'fornecedor', 'produto', %s, %s, %s, %s::jsonb, %s)
        ON CONFLICT (id_tenant, provedor, contexto, entidade, id_bling) DO UPDATE SET
            id_dropnexo = EXCLUDED.id_dropnexo,
            sku = EXCLUDED.sku,
            meta = EXCLUDED.meta,
            atualizado_em = EXCLUDED.atualizado_em
        """,
        (
            id_tenant,
            ml_id,
            id_produto,
            sku or None,
            json.dumps({"ml_item_id": ml_id}, ensure_ascii=False),
            agora_utc(),
        ),
    )


def _gravar_estoque(cur, id_produto: int, id_variante: int, qtd: int) -> None:
    qtd = max(0, int(qtd or 0))
    agora = agora_utc()
    cur.execute(
        """
        INSERT INTO tbl_produto_variante_estoque (id_variante, quantidade, atualizado_em)
        VALUES (%s, %s, %s)
        ON CONFLICT (id_variante) DO UPDATE SET
            quantidade = EXCLUDED.quantidade, atualizado_em = EXCLUDED.atualizado_em
        """,
        (id_variante, qtd, agora),
    )
    cur.execute(
        """
        INSERT INTO tbl_produto_estoque (id_produto, quantidade, atualizado_em)
        VALUES (%s, %s, %s)
        ON CONFLICT (id_produto) DO UPDATE SET
            quantidade = EXCLUDED.quantidade, atualizado_em = EXCLUDED.atualizado_em
        """,
        (id_produto, qtd, agora),
    )


def _atributos_variacao(var: dict) -> dict:
    out = {}
    for a in var.get("attribute_combinations") or []:
        if not isinstance(a, dict):
            continue
        nome = (a.get("name") or a.get("id") or "").strip()
        val = (a.get("value_name") or a.get("value_id") or "").strip()
        if nome and val:
            out[nome] = val
    return out


def _garantir_variante_padrao(cur, id_produto: int, id_tenant: int, nome: str) -> int:
    # tbl_produto_variante não tem id_tenant — escopo é id_produto
    cur.execute(
        """
        SELECT id FROM tbl_produto_variante
         WHERE id_produto = %s
         ORDER BY ordem NULLS LAST, id
         LIMIT 1
        """,
        (id_produto,),
    )
    row = cur.fetchone()
    if row:
        return int(row[0])
    cur.execute(
        """
        INSERT INTO tbl_produto_variante (
            id_produto, sku, nome_exibicao, atributos, ordem, ativo, atualizado_em
        ) VALUES (%s, NULL, %s, '{}'::jsonb, 0, TRUE, %s)
        RETURNING id
        """,
        (id_produto, nome[:200], agora_utc()),
    )
    return int(cur.fetchone()[0])


def _salvar_produto_ml(
    cur,
    *,
    id_tenant: int,
    item: dict,
    id_categoria: int | None,
    id_lote: int,
    fiscal: dict | None = None,
) -> tuple[int, bool]:
    """Retorna (id_produto, criado)."""
    ml_id = str(item.get("id") or "")
    sku = _sku_de_item(item) or ml_id
    nome = (item.get("title") or sku or "Produto ML")[:200]
    preco = _dec(item.get("price"))
    desc = (item.get("plain_text") or item.get("description") or nome)[:8000]
    marca = _attr_val(item, "BRAND") or None
    gtin = _attr_val(item, "GTIN", "EAN", "UPC") or None
    ativo = str(item.get("status") or "").lower() == "active"
    formato = "E" if (item.get("variations") or []) else "S"
    medidas = _medidas_de_item(item)
    fiscal = fiscal or {}
    ncm = (fiscal.get("ncm") or _digitos(_attr_val(item, "NCM"), 8) or None) or None
    cest = (fiscal.get("cest") or _digitos(_attr_val(item, "CEST"), 7) or None) or None
    origem_fiscal = str(fiscal.get("origem_fiscal") or "0")[:1]
    if origem_fiscal not in "012345678":
        origem_fiscal = "0"
    peso_liq = fiscal.get("peso_liquido_kg") or medidas.get("peso_liquido_kg")
    peso_bru = fiscal.get("peso_bruto_kg") or medidas.get("peso_bruto_kg")
    alt = medidas.get("altura_cm")
    larg = medidas.get("largura_cm")
    prof = medidas.get("profundidade_cm")
    ship = item.get("shipping") if isinstance(item.get("shipping"), dict) else {}
    frete_gratis = bool((ship or {}).get("free_shipping"))
    existente = _resolver_produto(cur, id_tenant, ml_id, sku)
    agora = agora_utc()
    criado = False
    if existente:
        cur.execute(
            """
            UPDATE tbl_produto SET
                nome = %s, descricao = COALESCE(NULLIF(%s, ''), descricao),
                sku = %s, preco = %s, unidade = COALESCE(unidade, 'UN'),
                marca = COALESCE(%s, marca), gtin = COALESCE(%s, gtin),
                ncm = COALESCE(%s, ncm), cest = COALESCE(%s, cest),
                origem_fiscal = COALESCE(%s, origem_fiscal, '0'),
                peso_liquido_kg = COALESCE(%s, peso_liquido_kg),
                peso_bruto_kg = COALESCE(%s, peso_bruto_kg),
                altura_cm = COALESCE(%s, altura_cm),
                largura_cm = COALESCE(%s, largura_cm),
                profundidade_cm = COALESCE(%s, profundidade_cm),
                frete_gratis = %s,
                id_categoria = COALESCE(%s, id_categoria),
                formato = %s, atualizado_em = %s,
                publicado = CASE WHEN %s THEN publicado ELSE FALSE END
             WHERE id = %s AND id_tenant = %s
            RETURNING id
            """,
            (
                nome,
                desc,
                sku,
                preco,
                marca,
                gtin,
                ncm,
                cest,
                origem_fiscal,
                peso_liq,
                peso_bru,
                alt,
                larg,
                prof,
                frete_gratis,
                id_categoria,
                formato,
                agora,
                ativo,
                existente,
                id_tenant,
            ),
        )
        prod_id = int(cur.fetchone()[0])
    else:
        from sistema.planos.limites import exigir_novo_produto_catalogo

        exigir_novo_produto_catalogo(cur, int(id_tenant))
        cur.execute(
            """
            INSERT INTO tbl_produto (
                id_tenant, id_categoria, nome, descricao, sku, preco, unidade,
                marca, gtin, ncm, cest, origem_fiscal,
                peso_liquido_kg, peso_bruto_kg, altura_cm, largura_cm, profundidade_cm,
                frete_gratis, publicado, formato, tipo, origem, id_importacao_lote, atualizado_em
            ) VALUES (
                %s, %s, %s, %s, %s, %s, 'UN', %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s, 'P', %s, %s, %s
            ) RETURNING id
            """,
            (
                id_tenant,
                id_categoria,
                nome,
                desc,
                sku,
                preco,
                marca,
                gtin,
                ncm,
                cest,
                origem_fiscal,
                peso_liq,
                peso_bru,
                alt,
                larg,
                prof,
                frete_gratis,
                False,  # fora da rede até completar fiscal
                formato,
                ORIGEM_INTEGRACAO,
                id_lote,
                agora,
            ),
        )
        prod_id = int(cur.fetchone()[0])
        criado = True

    vars_ = item.get("variations") or []
    if isinstance(vars_, list) and vars_:
        # limpa e recria variações (igual Bling grupo)
        cur.execute("DELETE FROM tbl_produto_variante WHERE id_produto = %s", (prod_id,))
        total_estoque = 0
        for ord_, var in enumerate(vars_):
            if not isinstance(var, dict):
                continue
            atr = _atributos_variacao(var)
            nome_var = " / ".join(f"{k}: {v}" for k, v in atr.items()) or f"Var {ord_ + 1}"
            sku_var = str(var.get("seller_custom_field") or var.get("id") or f"{sku}-{ord_+1}")[:80]
            qtd = int(var.get("available_quantity") or 0)
            total_estoque += max(0, qtd)
            preco_v = _dec(var.get("price"), str(preco))
            cur.execute(
                """
                INSERT INTO tbl_produto_variante (
                    id_produto, sku, nome_exibicao, preco, atributos,
                    ordem, ativo, atualizado_em
                ) VALUES (%s, %s, %s, %s, %s::jsonb, %s, TRUE, %s)
                RETURNING id
                """,
                (
                    prod_id,
                    sku_var,
                    nome_var[:200],
                    preco_v,
                    json.dumps(atr, ensure_ascii=False),
                    ord_,
                    agora,
                ),
            )
            vid = int(cur.fetchone()[0])
            # estoque por variante; total do produto no fim
            cur.execute(
                """
                INSERT INTO tbl_produto_variante_estoque (id_variante, quantidade, atualizado_em)
                VALUES (%s, %s, %s)
                ON CONFLICT (id_variante) DO UPDATE SET
                    quantidade = EXCLUDED.quantidade, atualizado_em = EXCLUDED.atualizado_em
                """,
                (vid, max(0, qtd), agora),
            )
        cur.execute(
            """
            INSERT INTO tbl_produto_estoque (id_produto, quantidade, atualizado_em)
            VALUES (%s, %s, %s)
            ON CONFLICT (id_produto) DO UPDATE SET
                quantidade = EXCLUDED.quantidade, atualizado_em = EXCLUDED.atualizado_em
            """,
            (prod_id, max(0, total_estoque), agora),
        )
    else:
        vid = _garantir_variante_padrao(cur, prod_id, id_tenant, nome)
        cur.execute(
            """
            UPDATE tbl_produto_variante SET
                sku = %s, nome_exibicao = %s, preco = %s, ativo = %s, atualizado_em = %s
             WHERE id = %s
            """,
            (sku, nome, preco, ativo, agora, vid),
        )
        _gravar_estoque(cur, prod_id, vid, int(item.get("available_quantity") or 0))

    _upsert_mapa_produto(cur, id_tenant, ml_id, prod_id, sku)

    urls = _urls_fotos_ml(item)
    if urls:
        # Mesmo caminho do Bling: download local síncrono via aplicar_imagens_produto
        midia = [
            {"url": u, "tipo": "externa", "bling_anexo_id": None}
            for u in urls
            if (u or "").strip().startswith(("http://", "https://"))
        ]
        try:
            aplicar_imagens_produto(
                cur,
                id_tenant=id_tenant,
                id_produto=prod_id,
                sku=sku,
                midia_itens=midia,
                modo_imagem="download",
                adiar_download=False,
                id_importacao_lote=id_lote,
            )
        except Exception as ex:
            _log.warning("Fotos ML %s: %s", ml_id, ex)

    return prod_id, criado


def _buscar_descricao(token: str, item_id: str) -> str:
    try:
        data = _api_token(token, "GET", f"/items/{item_id}/description")
        if isinstance(data, dict):
            return (data.get("plain_text") or data.get("text") or "").strip()
    except Exception:
        pass
    return ""


def _processar_item(cur, token: str, id_tenant: int, item_id: str, id_lote: int) -> dict:
    item = _api_token(
        token,
        "GET",
        f"/items/{item_id}",
        params={"include_internal_attributes": "true"},
    )
    if not isinstance(item, dict) or not item.get("id"):
        raise ErroImportMl(f"Item {item_id} inválido.")
    desc = _buscar_descricao(token, item_id)
    if desc:
        item["plain_text"] = desc
    fiscal = {}
    try:
        fiscal = _buscar_fiscal_ml(token, item)
    except Exception as ex:
        _log.info("Fiscal ML ignorado %s: %s", item_id, ex)
    id_cat = None
    try:
        id_cat = _garantir_categoria_ml(cur, id_tenant, token, str(item.get("category_id") or ""))
    except Exception as ex:
        _log.info("Categoria ML ignorada: %s", ex)
    prod_id, criado = _salvar_produto_ml(
        cur,
        id_tenant=id_tenant,
        item=item,
        id_categoria=id_cat,
        id_lote=id_lote,
        fiscal=fiscal,
    )
    return {"id_produto": prod_id, "criado": criado, "sku": _sku_de_item(item), "ml_id": item_id}


def iniciar_importacao(
    *,
    id_sessao: int,
    id_tenant: int,
    item_ids: list[str],
) -> dict[str, Any]:
    ids = [str(x).strip() for x in item_ids if str(x).strip()]
    if not ids:
        raise ErroImportMl("Selecione ao menos um produto.")
    conn = Var_ConectarBanco()
    try:
        cur = conn.cursor()
        token = carregar_access_token(cur, id_sessao)
        id_lote, numero = criar_lote(
            cur,
            id_tenant=id_tenant,
            modulo=MODULO_CATALOGO,
            origem=ORIGEM_INTEGRACAO,
            provedor="mercado_livre",
            nome_lote="Importação Mercado Livre",
            meta={"fonte": "ml_import_link", "total": len(ids)},
        )
        marcar_importando(cur, id_sessao, id_lote)
        atualizar_progresso_lote(
            cur,
            id_lote,
            total=len(ids),
            processados=0,
            importados=0,
            atualizados=0,
            rejeitadas=0,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    def _worker():
        importados = atualizados = rejeitadas = 0
        erros: list[dict] = []
        c = Var_ConectarBanco()
        try:
            cur = c.cursor()
            tok = carregar_access_token(cur, id_sessao)
            for i, mid in enumerate(ids, start=1):
                try:
                    cur.execute("SAVEPOINT sp_ml_item")
                    res = _processar_item(cur, tok, id_tenant, mid, id_lote)
                    cur.execute("RELEASE SAVEPOINT sp_ml_item")
                    if res.get("criado"):
                        importados += 1
                    else:
                        atualizados += 1
                    c.commit()
                except Exception as ex:
                    try:
                        cur.execute("ROLLBACK TO SAVEPOINT sp_ml_item")
                    except Exception:
                        c.rollback()
                        cur = c.cursor()
                        tok = carregar_access_token(cur, id_sessao)
                    rejeitadas += 1
                    msg = str(ex)[:500]
                    erros.append({"ml_id": mid, "erro": msg})
                    try:
                        registrar_erro_lote(
                            cur,
                            id_tenant=id_tenant,
                            id_lote=id_lote,
                            modulo=MODULO_CATALOGO,
                            mensagem=msg,
                            ref_externa=mid,
                            sku_registro=mid,
                            origem="mercado_livre",
                        )
                        c.commit()
                    except Exception:
                        c.rollback()
                        cur = c.cursor()
                try:
                    atualizar_progresso_lote(
                        cur,
                        id_lote,
                        total=len(ids),
                        processados=i,
                        importados=importados,
                        atualizados=atualizados,
                        rejeitadas=rejeitadas,
                        meta_patch={"erros_resumo": erros[-20:]},
                    )
                    c.commit()
                except Exception:
                    c.rollback()
                    cur = c.cursor()

            status = STATUS_ERRO if importados + atualizados == 0 else STATUS_CONCLUIDO
            finalizar_lote(
                cur,
                id_lote,
                status=status,
                total_linhas=len(ids),
                total_importadas=importados,
                total_atualizadas=atualizados,
                total_rejeitadas=rejeitadas,
            )
            voltar_conectado(cur, id_sessao)
            c.commit()
            with _JOBS_LOCK:
                _JOBS[id_lote] = {
                    "ok": True,
                    "importados": importados,
                    "atualizados": atualizados,
                    "rejeitadas": rejeitadas,
                    "erros": erros,
                    "status": status,
                }
        except Exception as ex:
            _log.exception("Worker import ML")
            try:
                c.rollback()
                cur = c.cursor()
                finalizar_lote(
                    cur,
                    id_lote,
                    status=STATUS_ERRO,
                    total_linhas=len(ids),
                    total_importadas=importados,
                    total_atualizadas=atualizados,
                    total_rejeitadas=rejeitadas + 1,
                )
                voltar_conectado(cur, id_sessao)
                c.commit()
            except Exception:
                pass
            with _JOBS_LOCK:
                _JOBS[id_lote] = {"ok": False, "erro": str(ex), "erros": erros}
        finally:
            c.close()

    t = threading.Thread(target=_worker, daemon=True, name=f"ml-import-{id_lote}")
    t.start()
    with _JOBS_LOCK:
        _JOBS[id_lote] = {"ok": None, "rodando": True}
    return {"id_lote": id_lote, "numero": numero, "total": len(ids)}


def progresso_lote(cur, id_tenant: int, id_lote: int) -> dict[str, Any]:
    cur.execute(
        """
        SELECT status, total_linhas, total_importadas, total_atualizadas, total_rejeitadas, meta, numero
          FROM tbl_importacao_lote
         WHERE id = %s AND id_tenant = %s
        """,
        (id_lote, id_tenant),
    )
    row = cur.fetchone()
    if not row:
        raise ErroImportMl("Lote não encontrado.")
    meta = row[5] if isinstance(row[5], dict) else {}
    with _JOBS_LOCK:
        mem = dict(_JOBS.get(id_lote) or {})
    return {
        "id_lote": id_lote,
        "numero": row[6],
        "status": row[0],
        "total": int(row[1] or 0),
        "importados": int(row[2] or 0),
        "atualizados": int(row[3] or 0),
        "rejeitadas": int(row[4] or 0),
        "processados": int(meta.get("processados") or 0),
        "erros": meta.get("erros_resumo") or mem.get("erros") or [],
        "mem": mem,
        "concluido": str(row[0] or "").lower() in {"concluido", "erro", "cancelado"},
    }
