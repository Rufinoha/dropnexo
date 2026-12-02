"""Rotas públicas: link ML → OAuth efêmero → lista → importar catálogo."""
from __future__ import annotations

import logging
from pathlib import Path

from flask import Blueprint, jsonify, make_response, redirect, render_template, request, url_for

from api.mercado_livre.import_convite import (
    STATE_PREFIX,
    carregar_access_token,
    desconectar_sessao,
    obter_convite_por_token,
    obter_sessao_por_state,
    preparar_oauth_sessao,
    salvar_tokens_sessao,
    tabelas_ok,
)
from api.mercado_livre.importacao_catalogo import (
    ErroImportMl,
    iniciar_importacao,
    listar_itens_pai,
    progresso_lote,
)
from api.mercado_livre.mercado_livre import (
    ML_API_BASE,
    ML_API_TIMEOUT,
    gerar_state_oauth,
    ml_configurado,
    trocar_code_por_tokens,
    url_autorizacao,
)
from global_utils import Var_ConectarBanco

_log = logging.getLogger(__name__)
_MOD = Path(__file__).resolve().parent

ml_import_bp = Blueprint(
    "ml_importar",
    __name__,
    root_path=str(_MOD),
    template_folder="templates",
    static_folder="static",
    static_url_path="/static/api/ml-importar",
)


def init_app(app):
    app.register_blueprint(ml_import_bp)


def _cookie_token():
    return (request.cookies.get("ml_imp_token") or "").strip()


def _set_cookie(resp, token: str):
    resp.set_cookie(
        "ml_imp_token",
        token,
        httponly=True,
        samesite="Lax",
        max_age=60 * 60 * 48,
        secure=request.is_secure,
    )
    return resp


def _clear_cookie(resp):
    resp.delete_cookie("ml_imp_token")
    return resp


def _carregar_convite(token: str | None = None):
    token = (token or _cookie_token() or "").strip()
    if not token:
        return None, None
    conn = Var_ConectarBanco()
    try:
        cur = conn.cursor()
        if not tabelas_ok(cur):
            return None, "SQL 068 não aplicado."
        conv = obter_convite_por_token(cur, token)
        return conv, token
    finally:
        conn.close()


@ml_import_bp.get("/ml-importar/<token>")
def pagina_importar(token: str):
    conv, _ = _carregar_convite(token)
    if not conv:
        return render_template(
            "frm_ml_importar.html",
            erro="Link inválido ou não encontrado.",
            convite=None,
            token="",
        ), 404
    if not conv.get("ativo"):
        motivo = "expirado" if conv.get("expirado") else "revogado"
        return render_template(
            "frm_ml_importar.html",
            erro=f"Este link está {motivo}. Peça um novo em Configurações.",
            convite=conv,
            token="",
        ), 410
    resp = render_template(
        "frm_ml_importar.html",
        erro=None,
        convite=conv,
        token=token,
        ml_ok=ml_configurado(),
    )
    out = make_response(resp)
    return _set_cookie(out, token)


@ml_import_bp.get("/api/ml-importar/estado")
def api_estado():
    conv, token = _carregar_convite()
    if not conv or not conv.get("ativo"):
        return jsonify(success=False, message="Link inválido ou expirado."), 410
    return jsonify(
        success=True,
        conectado=conv.get("status_sessao") in {"conectado", "importando"},
        status_sessao=conv.get("status_sessao"),
        tenant_nome=conv.get("tenant_nome"),
        valido_ate=conv.get("valido_ate"),
        ml_user_id=conv.get("ml_user_id"),
        conta=conv.get("ml_conta_info") or {},
        id_lote=conv.get("id_lote"),
    )


@ml_import_bp.get("/api/ml-importar/oauth/iniciar")
def oauth_iniciar_import():
    conv, token = _carregar_convite(request.args.get("token") or None)
    if not conv or not conv.get("ativo"):
        return redirect(url_for("ml_importar.pagina_importar", token=token or "x") if token else "/")
    if not ml_configurado():
        return render_template(
            "frm_ml_importar.html",
            erro="Mercado Livre não configurado no servidor (credenciais).",
            convite=conv,
            token=token,
        ), 503
    state = STATE_PREFIX + gerar_state_oauth()
    conn = Var_ConectarBanco()
    try:
        cur = conn.cursor()
        preparar_oauth_sessao(cur, int(conv["id"]), conv.get("id_sessao"), state)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    resp = redirect(url_autorizacao(state))
    return _set_cookie(resp, token)


def processar_callback_import(state: str, code: str) -> str | None:
    """Usado pelo callback OAuth compartilhado. Retorna URL de redirect ou None se não for import."""
    if not (state or "").startswith(STATE_PREFIX):
        return None
    conn = Var_ConectarBanco()
    try:
        cur = conn.cursor()
        sess = obter_sessao_por_state(cur, state)
        if not sess or sess.get("revogado"):
            return url_for("ml_importar.pagina_importar", token="x") + "?erro=sessao"
        tokens = trocar_code_por_tokens(code)
        conta = {}
        access = tokens.get("access_token") or ""
        if access:
            try:
                import requests

                r = requests.get(
                    f"{ML_API_BASE}/users/me",
                    headers={"Authorization": f"Bearer {access}", "Accept": "application/json"},
                    timeout=ML_API_TIMEOUT,
                )
                if r.status_code < 400:
                    info = r.json()
                    conta = {
                        "id": info.get("id"),
                        "nickname": info.get("nickname"),
                        "email": info.get("email"),
                    }
                    if not tokens.get("user_id") and info.get("id"):
                        tokens["user_id"] = info.get("id")
            except Exception:
                _log.warning("Falha ao ler users/me no import ML", exc_info=True)
        salvar_tokens_sessao(cur, int(sess["id_sessao"]), tokens, conta)
        # recupera token plain via cookie na página; aqui só redireciona com flag
        cur.execute(
            "SELECT token_hint FROM tbl_ml_import_convite WHERE id = %s",
            (int(sess["id_convite"]),),
        )
        conn.commit()
        # página usa cookie; redirect genérico para path sem token no URL se cookie existir
        return "/ml-importar-retorno?ok=1"
    except Exception as e:
        conn.rollback()
        _log.exception("Callback import ML")
        return f"/ml-importar-retorno?erro={str(e)[:80]}"
    finally:
        conn.close()


@ml_import_bp.get("/ml-importar-retorno")
def retorno_oauth():
    """Pós-callback: usa cookie do token para reabrir a página."""
    token = _cookie_token()
    erro = request.args.get("erro")
    if not token:
        return render_template(
            "frm_ml_importar.html",
            erro=erro or "Sessão do link perdida. Abra o link original novamente.",
            convite=None,
            token="",
        ), 400
    return redirect(url_for("ml_importar.pagina_importar", token=token) + ("?conectado=1" if not erro else f"?erro={erro}"))


@ml_import_bp.get("/api/ml-importar/produtos")
def api_produtos():
    conv, token = _carregar_convite()
    if not conv or not conv.get("ativo"):
        return jsonify(success=False, message="Link inválido ou expirado."), 410
    if conv.get("status_sessao") not in {"conectado", "importando"}:
        return jsonify(success=False, message="Conecte o Mercado Livre primeiro."), 401
    conn = Var_ConectarBanco()
    try:
        cur = conn.cursor()
        access = carregar_access_token(cur, int(conv["id_sessao"]))
        ml_uid = conv.get("ml_user_id")
        if not ml_uid:
            return jsonify(success=False, message="Conta ML sem user_id."), 400
        itens = listar_itens_pai(access, int(ml_uid))
        return jsonify(success=True, itens=itens, total=len(itens))
    except Exception as e:
        _log.exception("Listar produtos ML import")
        return jsonify(success=False, message=str(e)[:300]), 502
    finally:
        conn.close()


@ml_import_bp.post("/api/ml-importar/importar")
def api_importar():
    conv, token = _carregar_convite()
    if not conv or not conv.get("ativo"):
        return jsonify(success=False, message="Link inválido ou expirado."), 410
    if conv.get("status_sessao") not in {"conectado", "importando"}:
        return jsonify(success=False, message="Conecte o Mercado Livre primeiro."), 401
    body = request.get_json(silent=True) or {}
    ids = body.get("ids") or body.get("item_ids") or []
    if not isinstance(ids, list):
        return jsonify(success=False, message="Envie a lista de ids."), 422
    try:
        out = iniciar_importacao(
            id_sessao=int(conv["id_sessao"]),
            id_tenant=int(conv["id_tenant"]),
            item_ids=ids,
        )
        return jsonify(success=True, **out)
    except ErroImportMl as e:
        return jsonify(success=False, message=str(e)), 422
    except Exception as e:
        _log.exception("Iniciar import ML")
        return jsonify(success=False, message=str(e)[:300]), 500


@ml_import_bp.get("/api/ml-importar/progresso/<int:id_lote>")
def api_progresso(id_lote: int):
    conv, _ = _carregar_convite()
    if not conv or not conv.get("ativo"):
        return jsonify(success=False, message="Link inválido ou expirado."), 410
    conn = Var_ConectarBanco()
    try:
        cur = conn.cursor()
        dados = progresso_lote(cur, int(conv["id_tenant"]), int(id_lote))
        return jsonify(success=True, **dados)
    except ErroImportMl as e:
        return jsonify(success=False, message=str(e)), 404
    finally:
        conn.close()


@ml_import_bp.post("/api/ml-importar/desconectar")
def api_desconectar():
    conv, token = _carregar_convite()
    if not conv:
        resp = jsonify(success=True, message="Já desconectado.")
        return _clear_cookie(resp)
    conn = Var_ConectarBanco()
    try:
        cur = conn.cursor()
        if conv.get("id_sessao"):
            desconectar_sessao(cur, id_sessao=int(conv["id_sessao"]))
        else:
            desconectar_sessao(cur, id_convite=int(conv["id"]))
        conn.commit()
    except Exception:
        conn.rollback()
        _log.exception("Desconectar sessão ML import")
    finally:
        conn.close()
    resp = jsonify(success=True, message="Conexão Mercado Livre encerrada.")
    return _clear_cookie(resp)
