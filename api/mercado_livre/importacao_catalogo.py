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
from fornecedor.catalogo.catalogo import (
    aplicar_galeria_produto,
    salvar_imagens_variante,
    sincronizar_cache_variante,
    vincular_variante_padrao_galeria,
)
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


def _attr_textos(attr: dict) -> list[str]:
    """Extrai value_name e values[].name (GTIN multivalorado)."""
    out: list[str] = []
    vn = str(attr.get("value_name") or "").strip()
    if vn and vn.lower() not in {"null", "n/a", "-1"}:
        out.append(vn)
    for v in attr.get("values") or []:
        if isinstance(v, dict):
            nome = str(v.get("name") or v.get("value_name") or "").strip()
        else:
            nome = str(v or "").strip()
        if nome and nome.lower() not in {"null", "n/a", "-1"}:
            out.append(nome)
    return out


def _iter_atributos_item(item: dict):
    """Atributos do item + de cada variação (GTIN costuma ficar na variação)."""
    for attr in item.get("attributes") or []:
        if isinstance(attr, dict):
            yield attr
    for var in item.get("variations") or []:
        if not isinstance(var, dict):
            continue
        for attr in var.get("attributes") or []:
            if isinstance(attr, dict):
                yield attr


def _attr_val(item: dict, *ids: str) -> str:
    want = {i.upper() for i in ids}
    for attr in _iter_atributos_item(item):
        if str(attr.get("id") or "").upper() in want:
            textos = _attr_textos(attr)
            if textos:
                return textos[0]
    return ""


def _attr_entry(item: dict, *ids: str) -> dict | None:
    want = {i.upper() for i in ids}
    for attr in _iter_atributos_item(item):
        if str(attr.get("id") or "").upper() in want:
            return attr
    return None


def _gtin_de_item(item: dict, fiscal: dict | None = None) -> str | None:
    """GTIN/EAN: atributos (item/variação) → fiscal.ean."""
    candidatos: list[str] = []
    for attr in _iter_atributos_item(item):
        aid = str(attr.get("id") or "").upper()
        if aid in {"GTIN", "EAN", "UPC", "JAN", "ISBN"}:
            candidatos.extend(_attr_textos(attr))
    if fiscal:
        for k in ("ean", "gtin", "EAN", "GTIN"):
            if fiscal.get(k):
                candidatos.append(str(fiscal.get(k)))
    for raw in candidatos:
        d = _digitos(raw)
        if len(d) in (8, 12, 13, 14):
            return d[:20]
        if 8 <= len(d) <= 14:
            return d[:20]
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


def _skus_candidatos_fiscal(item: dict) -> list[str]:
    """SKUs possíveis para lookup no faturador (item + variações)."""
    out: list[str] = []
    seen: set[str] = set()

    def _add(v: Any) -> None:
        s = str(v or "").strip()
        if not s or s in seen:
            return
        seen.add(s)
        out.append(s)

    _add(_sku_de_item(item))
    _add(_attr_val(item, "SELLER_SKU", "SKU"))
    _add(item.get("seller_custom_field"))
    for var in item.get("variations") or []:
        if not isinstance(var, dict):
            continue
        _add(var.get("seller_custom_field"))
        for attr in var.get("attributes") or []:
            if not isinstance(attr, dict):
                continue
            if str(attr.get("id") or "").upper() in {"SELLER_SKU", "SKU"}:
                for t in _attr_textos(attr):
                    _add(t)
    return out


def _extrair_blocos_tax(payload: Any) -> list[dict]:
    """Normaliza respostas dict/list do fiscal_information em blocos tax_information."""
    blocos: list[dict] = []

    def _push(obj: Any) -> None:
        if not isinstance(obj, dict):
            return
        tax = obj.get("tax_information") or obj.get("taxInformation")
        if isinstance(tax, dict) and (tax.get("ncm") or tax.get("cest") or tax.get("ean")):
            blocos.append(tax)
            return
        # o próprio nó já é tax_information
        if obj.get("ncm") or obj.get("cest") or obj.get("ean") or obj.get("origin_detail"):
            blocos.append(obj)
            return
        for key in ("fiscal_information", "detail", "data", "results", "items", "skus"):
            filho = obj.get(key)
            if isinstance(filho, (dict, list)):
                _walk(filho)

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for it in node:
                _push(it) if isinstance(it, dict) else None
                if isinstance(it, (dict, list)):
                    _walk(it)
        elif isinstance(node, dict):
            _push(node)

    _walk(payload)
    return blocos


def _mesclar_tax_em_out(out: dict[str, Any], tax: dict) -> None:
    if not isinstance(tax, dict):
        return
    ncm = _digitos(tax.get("ncm"), 8)
    cest = _digitos(tax.get("cest"), 7)
    ean = _digitos(tax.get("ean") or tax.get("gtin"))
    origem = _digitos(tax.get("origin_detail") or tax.get("originDetail"), 1)
    if ncm and not out.get("ncm"):
        out["ncm"] = ncm
    if cest and not out.get("cest"):
        out["cest"] = cest
    if ean and not out.get("ean"):
        out["ean"] = ean
    if origem and origem[0] in "012345678" and not out.get("origem_fiscal"):
        out["origem_fiscal"] = origem[0]
    for key_src, key_dst in (("net_weight", "peso_liquido_kg"), ("gross_weight", "peso_bruto_kg")):
        if out.get(key_dst) is not None:
            continue
        try:
            v = tax.get(key_src)
            if v is not None and str(v).strip() != "":
                out[key_dst] = Decimal(str(v).replace(",", "."))
        except (InvalidOperation, ValueError):
            pass
    csosn = _digitos(tax.get("csosn") or tax.get("cst"), 4)
    if csosn and not out.get("icms_situacao"):
        out["icms_situacao"] = csosn


def _buscar_fiscal_ml(token: str, item: dict) -> dict[str, Any]:
    """NCM/CEST/origem/EAN via fiscal_information (item ou SKU)."""
    from urllib.parse import quote

    out: dict[str, Any] = {}
    item_id = str(item.get("id") or "").strip()
    paths: list[str] = []
    if item_id:
        paths.append(f"/items/{item_id}/fiscal_information/detail")
    for sku in _skus_candidatos_fiscal(item)[:8]:
        # evita lookup pelo próprio MLB id (quase nunca é o SKU fiscal)
        if sku.upper().startswith("MLB") and sku.upper() == item_id.upper():
            continue
        paths.append(f"/items/fiscal_information/{quote(sku, safe='')}")

    for path in paths:
        try:
            data = _api_token(token, "GET", path)
        except ErroImportMl as ex:
            if "404" in str(ex) or "not found" in str(ex).lower():
                continue
            _log.info("Fiscal ML %s: %s", path, ex)
            continue
        except Exception as ex:
            _log.info("Fiscal ML %s: %s", path, ex)
            continue
        if data in (None, {}, []):
            continue
        for tax in _extrair_blocos_tax(data):
            _mesclar_tax_em_out(out, tax)
        if out.get("ncm") or out.get("cest") or out.get("ean"):
            break

    # fallback raro: NCM/CEST como atributo do anúncio
    if not out.get("ncm"):
        ncm_attr = _digitos(_attr_val(item, "NCM", "PRODUCT_NCM"), 8)
        if ncm_attr:
            out["ncm"] = ncm_attr
    if not out.get("cest"):
        cest_attr = _digitos(_attr_val(item, "CEST", "PRODUCT_CEST"), 7)
        if cest_attr:
            out["cest"] = cest_attr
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


def _ids_itens_vendedor(token: str, ml_user_id: int, *, max_ids: int = 5000) -> list[str]:
    """Coleta IDs de anúncios do vendedor via /users/{id}/items/search.

    1) Paginação offset limpa (sem orders) — passo fixo = limit.
    2) Se total > 1000 ou offset for rejeitado, usa search_type=scan + scroll_id.
    """
    path = f"/users/{int(ml_user_id)}/items/search"
    limit = 50
    max_ids = max(50, min(int(max_ids or 5000), 10000))
    ids: list[str] = []
    seen: set[str] = set()

    def _push(batch: list[str]) -> None:
        for x in batch:
            sid = str(x or "").strip()
            if not sid or sid in seen:
                continue
            seen.add(sid)
            ids.append(sid)

    def _via_offset() -> tuple[list[str], int, bool]:
        """Retorna (ids, total, precisa_scan)."""
        local: list[str] = []
        local_seen: set[str] = set()
        offset = 0
        total = 0
        while offset < max_ids:
            try:
                data = _api_token(
                    token,
                    "GET",
                    path,
                    params={"limit": limit, "offset": offset},
                )
            except ErroImportMl as e:
                msg = str(e).lower()
                if "invalid limit and offset" in msg:
                    return local, total, True
                raise
            batch = [str(x) for x in (data.get("results") or []) if x is not None]
            paging = data.get("paging") or {}
            total = int(paging.get("total") or total or 0)
            for x in batch:
                if x not in local_seen:
                    local_seen.add(x)
                    local.append(x)
            if not batch:
                break
            offset += limit  # passo fixo (= limit), não len(batch)
            if total and offset >= total:
                break
            if total > 1000 and offset >= 1000:
                # API clássica corta em ~1000; o restante vem via scan
                return local, total, True
        return local, total, False

    def _via_scan(ja_tem: list[str]) -> list[str]:
        out = list(ja_tem)
        out_seen = set(ja_tem)
        scroll_id = None
        # scroll_id expira em ~5 min; páginas curtas
        for _ in range(0, max_ids, limit):
            params: dict[str, Any] = {"search_type": "scan", "limit": limit}
            if scroll_id:
                params["scroll_id"] = scroll_id
            data = _api_token(token, "GET", path, params=params)
            batch = [str(x) for x in (data.get("results") or []) if x is not None]
            scroll_id = data.get("scroll_id") or scroll_id
            for x in batch:
                if x not in out_seen:
                    out_seen.add(x)
                    out.append(x)
            if not batch or not scroll_id:
                break
            if len(out) >= max_ids:
                break
        return out

    coletados, total, precisa_scan = _via_offset()
    _push(coletados)
    if precisa_scan or (total and total > len(ids)):
        try:
            _push(_via_scan(ids))
        except ErroImportMl:
            if not ids:
                raise
            _log.exception(
                "ML items/search scan falhou após offset (user=%s, já=%s)",
                ml_user_id,
                len(ids),
            )
    return ids[:max_ids]


def _corpo_item_multiget(entry: dict[str, Any]) -> dict[str, Any] | None:
    """Normaliza entrada de /items/bulk ou /items?ids= → body do item."""
    if not isinstance(entry, dict):
        return None
    status = entry.get("status_code", entry.get("code", 200))
    try:
        status_i = int(status)
    except (TypeError, ValueError):
        status_i = 200
    if status_i >= 400:
        return None
    body = entry.get("body") if isinstance(entry.get("body"), dict) else None
    if not body and entry.get("id") and entry.get("title"):
        body = entry
    if not isinstance(body, dict) or not body.get("id"):
        return None
    return body


def _buscar_itens_detalhe(token: str, ids: list[str]) -> list[dict[str, Any]]:
    """Detalhes dos anúncios: bulk → legado multiget → GET individual (rede de segurança)."""
    if not ids:
        return []
    ids_q = ",".join(ids)
    multi = None
    for path in (f"/items/bulk?ids={ids_q}", f"/items?ids={ids_q}"):
        try:
            multi = _api_token(token, "GET", path)
            break
        except ErroImportMl as e:
            msg = str(e).lower()
            if "resourcedeprecated" in msg or "resource deprecated" in msg:
                continue
            if path.startswith("/items/bulk") and ("404" in msg or "not_found" in msg):
                continue
            # Outro erro no bulk: ainda tenta o próximo path / individual
            _log.warning("ML multiget %s falhou: %s", path.split("?")[0], e)
            continue

    out: list[dict[str, Any]] = []
    if isinstance(multi, list):
        for entry in multi:
            body = _corpo_item_multiget(entry) if isinstance(entry, dict) else None
            if body:
                out.append(body)

    # Fallback: item a item (GET /items/{id} permanece válido na doc ML)
    faltam = [i for i in ids if str(i) not in {str(b.get("id")) for b in out}]
    for item_id in faltam:
        try:
            item = _api_token(token, "GET", f"/items/{item_id}")
        except ErroImportMl as e:
            _log.warning("ML GET /items/%s falhou: %s", item_id, e)
            continue
        if isinstance(item, dict) and item.get("id"):
            out.append(item)
    return out


def _resumo_item_lista(body: dict[str, Any]) -> dict[str, Any]:
    pics = body.get("pictures") or []
    thumb = ""
    if pics and isinstance(pics[0], dict):
        thumb = pics[0].get("secure_url") or pics[0].get("url") or ""
    vars_ = body.get("variations") or []
    return {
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


def listar_itens_pai(token: str, ml_user_id: int) -> list[dict[str, Any]]:
    """Lista anúncios do vendedor (todos os status). Retorna só pais (itens)."""
    try:
        ids = _ids_itens_vendedor(token, int(ml_user_id))
    except ErroImportMl as e:
        msg = str(e)
        low = msg.lower()
        if "invalid limit and offset" in low:
            raise ErroImportMl(
                "Não foi possível listar os anúncios no Mercado Livre (paginação rejeitada). "
                "Tente desconectar e conectar de novo; se persistir, fale com o suporte."
            ) from e
        if "resourcedeprecated" in low or "resource deprecated" in low:
            raise ErroImportMl(
                "O Mercado Livre bloqueou a busca de anúncios deste app (ResourceDeprecated). "
                "No painel de desenvolvedores ML, confira se a API de Itens/Buscas está ativa "
                "no aplicativo de produção."
            ) from e
        raise

    out: list[dict[str, Any]] = []
    for i in range(0, len(ids), 20):
        for body in _buscar_itens_detalhe(token, ids[i : i + 20]):
            out.append(_resumo_item_lista(body))
    if ids and not out:
        raise ErroImportMl(
            "A conta conectou, mas nenhum anúncio pôde ser lido na API do Mercado Livre. "
            "Tente desconectar/conectar de novo; se persistir, fale com o suporte."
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


def _attr_val_em(attrs: list | None, *ids: str) -> str:
    want = {i.upper() for i in ids}
    for attr in attrs or []:
        if not isinstance(attr, dict):
            continue
        if str(attr.get("id") or "").upper() not in want:
            continue
        textos = _attr_textos(attr)
        if textos:
            return textos[0]
    return ""


def _sku_variacao(var: dict, sku_pai: str, ord_: int) -> str:
    sku = _attr_val_em(var.get("attributes"), "SELLER_SKU", "SKU")
    if sku:
        return sku[:80]
    custom = str(var.get("seller_custom_field") or "").strip()
    if custom:
        return custom[:80]
    if sku_pai:
        return f"{sku_pai}-{ord_ + 1}"[:80]
    return str(var.get("id") or f"var-{ord_ + 1}")[:80]


def _gtin_variacao(var: dict) -> str | None:
    for aid in ("GTIN", "EAN", "UPC", "JAN", "ISBN"):
        raw = _attr_val_em(var.get("attributes"), aid)
        d = _digitos(raw)
        if len(d) in (8, 12, 13, 14) or 8 <= len(d) <= 14:
            return d[:20]
    return None


def _url_foto_melhor(pic: dict) -> str:
    best = ""
    best_area = -1
    for var in pic.get("variations") or []:
        if not isinstance(var, dict):
            continue
        size = str(var.get("size") or "")
        m = re.match(r"(\d+)\s*x\s*(\d+)", size, re.I)
        area = int(m.group(1)) * int(m.group(2)) if m else 0
        cand = (var.get("secure_url") or var.get("url") or "").strip()
        if cand and area >= best_area:
            best_area = area
            best = cand
    if not best:
        best = (pic.get("secure_url") or pic.get("url") or "").strip()
    if not best.startswith("http"):
        return ""
    best = best.replace("http://", "https://", 1)
    if re.search(r"-O\.(jpg|jpeg|png|webp)$", best, re.I):
        return re.sub(r"-O\.(jpg|jpeg|png|webp)$", r"-F.\1", best, flags=re.I)
    return best


def _mapa_picture_id_url(item: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in item.get("pictures") or []:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("id") or "").strip()
        url = _url_foto_melhor(p)
        if pid and url:
            out[pid] = url
    return out


def _resolver_id_img_url(mapa: dict[str, int], url: str) -> int | None:
    u = (url or "").strip()
    if not u:
        return None
    if u in mapa:
        return int(mapa[u])
    base = u.split("?")[0]
    for caminho, id_img in mapa.items():
        if str(caminho).split("?")[0] == base:
            return int(id_img)
        # -O vs -F
        if re.sub(r"-[OF]\.(jpg|jpeg|png|webp)$", "", str(caminho).split("?")[0], flags=re.I) == re.sub(
            r"-[OF]\.(jpg|jpeg|png|webp)$", "", base, flags=re.I
        ):
            return int(id_img)
    return None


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
    ativo = str(item.get("status") or "").lower() == "active"
    formato = "E" if (item.get("variations") or []) else "S"
    medidas = _medidas_de_item(item)
    fiscal = fiscal or {}
    gtin = _gtin_de_item(item, fiscal) or None
    ncm = (fiscal.get("ncm") or _digitos(_attr_val(item, "NCM", "PRODUCT_NCM"), 8) or None) or None
    cest = (fiscal.get("cest") or _digitos(_attr_val(item, "CEST", "PRODUCT_CEST"), 7) or None) or None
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
    variantes_criadas: list[tuple[int, dict]] = []  # (id_variante, var_ml)
    if isinstance(vars_, list) and vars_:
        # limpa e recria variações (igual Bling grupo)
        cur.execute("UPDATE tbl_produto SET id_variante_padrao = NULL WHERE id = %s", (prod_id,))
        cur.execute("DELETE FROM tbl_produto_variante WHERE id_produto = %s", (prod_id,))
        total_estoque = 0
        primeira_vid: int | None = None
        for ord_, var in enumerate(vars_):
            if not isinstance(var, dict):
                continue
            atr = _atributos_variacao(var)
            nome_var = " / ".join(f"{k}: {v}" for k, v in atr.items()) or f"Var {ord_ + 1}"
            sku_var = _sku_variacao(var, sku, ord_)
            gtin_var = _gtin_variacao(var) or (gtin if ord_ == 0 else None)
            qtd = int(var.get("available_quantity") or 0)
            total_estoque += max(0, qtd)
            preco_v = _dec(var.get("price"), str(preco))
            cur.execute(
                """
                INSERT INTO tbl_produto_variante (
                    id_produto, sku, nome_exibicao, preco, atributos,
                    gtin, ncm, peso_liquido_kg, peso_bruto_kg,
                    altura_cm, largura_cm, profundidade_cm,
                    herda_pai, ordem, ativo, atualizado_em
                ) VALUES (
                    %s, %s, %s, %s, %s::jsonb,
                    %s, %s, %s, %s, %s, %s, %s,
                    TRUE, %s, TRUE, %s
                )
                RETURNING id
                """,
                (
                    prod_id,
                    sku_var,
                    nome_var[:200],
                    preco_v,
                    json.dumps(atr, ensure_ascii=False),
                    gtin_var,
                    ncm,
                    peso_liq,
                    peso_bru,
                    alt,
                    larg,
                    prof,
                    ord_,
                    agora,
                ),
            )
            vid = int(cur.fetchone()[0])
            if primeira_vid is None:
                primeira_vid = vid
            variantes_criadas.append((vid, var))
            cur.execute(
                """
                INSERT INTO tbl_produto_variante_estoque (id_variante, quantidade, atualizado_em)
                VALUES (%s, %s, %s)
                ON CONFLICT (id_variante) DO UPDATE SET
                    quantidade = EXCLUDED.quantidade, atualizado_em = EXCLUDED.atualizado_em
                """,
                (vid, max(0, qtd), agora),
            )
        if primeira_vid:
            cur.execute(
                "UPDATE tbl_produto SET id_variante_padrao = %s, formato = 'E' WHERE id = %s",
                (primeira_vid, prod_id),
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
                sku = %s, nome_exibicao = %s, preco = %s, gtin = COALESCE(%s, gtin),
                ncm = COALESCE(%s, ncm),
                peso_liquido_kg = COALESCE(%s, peso_liquido_kg),
                peso_bruto_kg = COALESCE(%s, peso_bruto_kg),
                altura_cm = COALESCE(%s, altura_cm),
                largura_cm = COALESCE(%s, largura_cm),
                profundidade_cm = COALESCE(%s, profundidade_cm),
                ativo = %s, atualizado_em = %s
             WHERE id = %s
            """,
            (
                sku,
                nome,
                preco,
                gtin,
                ncm,
                peso_liq,
                peso_bru,
                alt,
                larg,
                prof,
                ativo,
                agora,
                vid,
            ),
        )
        cur.execute(
            "UPDATE tbl_produto SET id_variante_padrao = %s, formato = COALESCE(formato, 'S') WHERE id = %s",
            (vid, prod_id),
        )
        _gravar_estoque(cur, prod_id, vid, int(item.get("available_quantity") or 0))

    _upsert_mapa_produto(cur, id_tenant, ml_id, prod_id, sku)

    urls = _urls_fotos_ml(item)
    mapa_url_id: dict[str, int] = {}
    if urls:
        try:
            _, mapa_url_id, _ = aplicar_galeria_produto(
                cur,
                id_tenant=id_tenant,
                id_produto=prod_id,
                sku=sku,
                urls=urls,
                adiar_download=False,
                id_importacao_lote=id_lote,
            )
            mapa_url_id = mapa_url_id or {}
        except Exception as ex:
            _log.warning("Fotos ML %s: %s", ml_id, ex)
            mapa_url_id = {}

    # Vincula fotos específicas de cada variação (picture_ids do ML)
    if variantes_criadas and mapa_url_id:
        pic_map = _mapa_picture_id_url(item)
        for vid, var in variantes_criadas:
            ids_img: list[int] = []
            for pid in var.get("picture_ids") or []:
                url = pic_map.get(str(pid).strip())
                if not url:
                    continue
                id_img = _resolver_id_img_url(mapa_url_id, url)
                if id_img and id_img not in ids_img:
                    ids_img.append(id_img)
            if not ids_img:
                continue
            try:
                salvar_imagens_variante(
                    cur,
                    id_variante=vid,
                    id_produto=prod_id,
                    ids_imagens=ids_img,
                    herda_pai=False,
                )
                cur.execute(
                    """
                    UPDATE tbl_produto_variante
                       SET herda_pai = FALSE, atualizado_em = %s
                     WHERE id = %s
                    """,
                    (agora, vid),
                )
                sincronizar_cache_variante(cur, vid)
            except Exception as ex:
                _log.warning("Foto variação ML %s/%s: %s", ml_id, vid, ex)
    else:
        try:
            vincular_variante_padrao_galeria(cur, prod_id)
        except Exception:
            pass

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
