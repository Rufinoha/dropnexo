# api/hubsupport/hubsupport_service.py — provisionamento, chamados, isolamento por tenant
from __future__ import annotations

import json
import logging
import os
import re
import uuid
from typing import Any

from flask import session

from api.hubsupport.hubsupport_client import HubSupportClient, HubSupportError

logger = logging.getLogger(__name__)

PREFIX = "dropnexo"
CATEGORIAS = ("duvida", "sugestao", "problema")
PRIORIDADES = ("baixa", "normal", "alta", "urgente")
STATUS_SEM_RESPOSTA = ("fechado", "cancelado")

CATEGORIA_LABEL = {
    "duvida": "Dúvida",
    "sugestao": "Sugestão",
    "problema": "Problema",
}
PRIORIDADE_LABEL = {
    "baixa": "Baixa",
    "normal": "Normal",
    "alta": "Alta",
    "urgente": "Urgente",
}
STATUS_LABEL = {
    "aberto": "Aberto",
    "em_atendimento": "Em atendimento",
    "aguardando_suporte": "Aguardando suporte",
    "aguardando_cliente": "Aguardando você",
    "fechado": "Fechado",
    "cancelado": "Cancelado",
}

MSG_TABELAS_SQL = (
    "Integração HubSupport: execute o SQL "
    "__doc/sql/090_hubsupport_integracao.sql no banco."
)


def external_id_empresa(id_tenant: int) -> str:
    return f"{PREFIX}:empresa:{int(id_tenant)}"


def external_id_usuario(id_usuario: int) -> str:
    return f"{PREFIX}:usuario:{int(id_usuario)}"


def external_id_chamado(chamado_uuid: str | None = None) -> str:
    uid = (chamado_uuid or str(uuid.uuid4())).strip()
    return f"{PREFIX}:chamado:{uid}"


def uuid_de_external_id(external_id: str) -> str:
    m = re.match(rf"^{re.escape(PREFIX)}:chamado:(.+)$", external_id or "")
    return m.group(1) if m else (external_id or "")


def _portal_hubsupport() -> str:
    return (os.getenv("HUBSUPPORT_PORTAL") or "h74").strip() or "h74"


def _fmt_data_iso(val) -> str:
    if not val:
        return ""
    if hasattr(val, "isoformat"):
        return val.isoformat()
    return str(val)


def _usuario_ver_todos_do_tenant() -> bool:
    """Dono/admin do tenant vê todos os chamados DO MESMO tenant — nunca de outro."""
    perfil = (session.get("perfil_codigo") or session.get("papel") or "").strip().lower()
    if session.get("eh_desenvolvedor"):
        return True
    return perfil in ("dono", "administrador", "admin", "gestor")


def _log_api(conn, operacao: str, sucesso: bool, mensagem: str = "", http_status: int | None = None):
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO tbl_hubsupport_api_log (operacao, sucesso, mensagem, http_status)
            VALUES (%s, %s, %s, %s)
            """,
            (operacao[:40], bool(sucesso), (mensagem or "")[:2000] or None, http_status),
        )
    except Exception:
        pass


def _extrair_hubsupport_id(resposta: dict) -> str | None:
    if not isinstance(resposta, dict):
        return None
    for key in ("interacao_id", "id", "hubsupport_id", "chamado_id"):
        val = resposta.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    data = resposta.get("data")
    if isinstance(data, dict):
        for key in ("interacao_id", "id", "hubsupport_id", "chamado_id"):
            val = data.get(key)
            if val is not None and str(val).strip():
                return str(val).strip()
        interacao = data.get("interacao")
        if isinstance(interacao, dict):
            for key in ("interacao_id", "id"):
                val = interacao.get(key)
                if val is not None and str(val).strip():
                    return str(val).strip()
    return None


def _extrair_nivel_hubsupport(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    for fonte in (payload, payload.get("data") if isinstance(payload.get("data"), dict) else {}):
        if not isinstance(fonte, dict):
            continue
        for key in ("nivel", "nivel_atual", "level"):
            val = fonte.get(key)
            if val is not None and str(val).strip():
                return str(val).strip().upper()
        chamado = fonte.get("chamado")
        if isinstance(chamado, dict):
            for key in ("nivel", "nivel_atual", "level"):
                val = chamado.get(key)
                if val is not None and str(val).strip():
                    return str(val).strip().upper()
    return None


def _perguntas_nivel_meta(meta: Any, nivel: str = "N2") -> list[dict]:
    """Extrai perguntas do GET /meta para um nível (formato flexível)."""
    if not isinstance(meta, dict):
        return []
    nivel_u = (nivel or "N2").strip().upper()
    candidatos: list[Any] = []
    data = meta.get("data") if isinstance(meta.get("data"), dict) else meta
    if isinstance(data, dict):
        niveis = data.get("niveis") or data.get("levels") or data.get("niveis_atendimento")
        if isinstance(niveis, list):
            for item in niveis:
                if not isinstance(item, dict):
                    continue
                codigo = str(
                    item.get("codigo") or item.get("nivel") or item.get("id") or ""
                ).strip().upper()
                if codigo == nivel_u:
                    candidatos.append(item.get("perguntas") or item.get("questions") or [])
        elif isinstance(niveis, dict):
            bloco = niveis.get(nivel_u) or niveis.get(nivel_u.lower())
            if isinstance(bloco, dict):
                candidatos.append(bloco.get("perguntas") or bloco.get("questions") or [])
            elif isinstance(bloco, list):
                candidatos.append(bloco)
        bloco_dir = data.get(nivel_u) or data.get(nivel_u.lower())
        if isinstance(bloco_dir, dict):
            candidatos.append(bloco_dir.get("perguntas") or bloco_dir.get("questions") or [])
        elif isinstance(bloco_dir, list):
            candidatos.append(bloco_dir)
    out: list[dict] = []
    for lista in candidatos:
        if not isinstance(lista, list):
            continue
        for i, p in enumerate(lista):
            if isinstance(p, str) and p.strip():
                out.append({"id": f"p{i+1}", "texto": p.strip()[:300]})
            elif isinstance(p, dict):
                texto = str(p.get("texto") or p.get("pergunta") or p.get("label") or "").strip()
                if not texto:
                    continue
                pid = str(p.get("id") or p.get("codigo") or f"p{i+1}").strip()[:40]
                out.append({"id": pid, "texto": texto[:300]})
        if out:
            break
    return out


def _salvar_map(
    conn,
    tipo: str,
    id_local: int | None,
    id_tenant: int | None,
    external_id: str,
    hubsupport_id: str | None = None,
):
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO tbl_hubsupport_map (tipo, id_local, id_tenant, external_id, hubsupport_id, updated_at)
        VALUES (%s, %s, %s, %s, %s, NOW())
        ON CONFLICT (external_id) DO UPDATE SET
            hubsupport_id = COALESCE(EXCLUDED.hubsupport_id, tbl_hubsupport_map.hubsupport_id),
            id_tenant = COALESCE(EXCLUDED.id_tenant, tbl_hubsupport_map.id_tenant),
            updated_at = NOW()
        """,
        (tipo, id_local, id_tenant, external_id, hubsupport_id),
    )


def _carregar_tenant(conn, id_tenant: int) -> dict:
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id,
               COALESCE(NULLIF(TRIM(nome_fantasia), ''), NULLIF(TRIM(nome), ''),
                        NULLIF(TRIM(nome_completo), ''), NULLIF(TRIM(razao_social), ''), '') AS nome,
               COALESCE(documento, '') AS documento,
               COALESCE(NULLIF(TRIM(email_comercial), ''), '') AS email,
               COALESCE(tipo_negocio, '') AS tipo_negocio,
               COALESCE(tipo_pessoa, '') AS tipo_pessoa
        FROM tbl_tenant
        WHERE id = %s
        LIMIT 1
        """,
        (int(id_tenant),),
    )
    row = cur.fetchone()
    if not row:
        raise HubSupportError("Tenant não encontrado para integração.")
    cols = [c[0] for c in cur.description]
    return dict(zip(cols, row))


def _carregar_usuario(conn, id_usuario: int) -> dict:
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, COALESCE(nome, '') AS nome, COALESCE(email, '') AS email
        FROM tbl_usuario
        WHERE id = %s
        LIMIT 1
        """,
        (int(id_usuario),),
    )
    row = cur.fetchone()
    if not row:
        raise HubSupportError("Usuário não encontrado para integração.")
    cols = [c[0] for c in cur.description]
    return dict(zip(cols, row))


def _tipo_pessoa_hubsupport(tenant: dict) -> str:
    """
    HubSupport exige pf/pj coerente com o documento:
    - PJ → CNPJ 14 dígitos
    - PF → CPF 11 dígitos (ou sem documento)
    DropNexo grava tipo_pessoa como F/J.
    """
    doc = re.sub(r"\D", "", tenant.get("documento") or "")
    if len(doc) == 11:
        return "pf"
    if len(doc) == 14:
        return "pj"

    raw = (tenant.get("tipo_pessoa") or "").strip().upper()
    if raw in ("F", "PF"):
        return "pf"
    if raw in ("J", "PJ"):
        return "pj"
    # sem documento confiável: PF evita ck_cliente_pj_documento
    return "pf"


def _payload_cliente(tenant: dict, id_tenant: int, email_fallback: str = "") -> dict:
    nome = (tenant.get("nome") or f"Tenant {id_tenant}").strip()
    documento = re.sub(r"\D", "", tenant.get("documento") or "")
    email = (tenant.get("email") or email_fallback or "").strip()
    tipo = _tipo_pessoa_hubsupport(tenant)

    # HubSupport: PJ exige CNPJ 14 dígitos — senão cai para PF (evita ck_cliente_pj_documento)
    if tipo == "pj" and len(documento) != 14:
        tipo = "pf"
        if len(documento) != 11:
            documento = ""
    elif tipo == "pf" and documento and len(documento) != 11:
        documento = ""

    out = {
        "external_id": external_id_empresa(id_tenant),
        "tipo_pessoa": tipo,
        "nome": nome,
    }
    if documento:
        out["documento"] = documento
    if email:
        out["email"] = email
    return out


def _payload_usuario(usuario: dict, id_usuario: int, id_tenant: int) -> dict:
    return {
        "external_id": external_id_usuario(id_usuario),
        "cliente_external_id": external_id_empresa(id_tenant),
        "nome": (usuario.get("nome") or "Usuário").strip(),
        "email": usuario.get("email"),
        "ver_todos_chamados": _usuario_ver_todos_do_tenant(),
    }


def garantir_provisionamento(
    conn,
    id_usuario: int,
    id_tenant: int,
    client: HubSupportClient | None = None,
) -> None:
    """Garante que HubSupport recebe o tenant (nome) e o usuário (nome) corretos."""
    client = client or HubSupportClient(conn=conn)
    if not client.configurado():
        raise HubSupportError(
            "Integração HubSupport não configurada. "
            "Informe a chave de API em Configurações → HubSupport."
        )

    tenant = _carregar_tenant(conn, id_tenant)
    usuario = _carregar_usuario(conn, id_usuario)
    ext_empresa = external_id_empresa(id_tenant)
    ext_usuario = external_id_usuario(id_usuario)

    try:
        resp_cli = client.upsert_cliente(
            _payload_cliente(tenant, id_tenant, usuario.get("email") or "")
        )
        _salvar_map(
            conn,
            "empresa",
            id_tenant,
            id_tenant,
            ext_empresa,
            _extrair_hubsupport_id(resp_cli if isinstance(resp_cli, dict) else {}),
        )
        _log_api(conn, "provisionar_cliente", True, tenant.get("nome") or "")

        resp_usr = client.upsert_usuario(_payload_usuario(usuario, id_usuario, id_tenant))
        _salvar_map(
            conn,
            "usuario",
            id_usuario,
            id_tenant,
            ext_usuario,
            _extrair_hubsupport_id(resp_usr if isinstance(resp_usr, dict) else {}),
        )
        _log_api(conn, "provisionar_usuario", True, usuario.get("nome") or "")
    except HubSupportError as e:
        _log_api(conn, "provisionar", False, str(e), e.status_code)
        raise


def _row_para_chamado(cols, row) -> dict:
    d = dict(zip(cols, row))
    ext = d.get("external_id") or ""
    st = d.get("status") or "aberto"
    cat = d.get("categoria") or ""
    pri = d.get("prioridade") or "normal"
    return {
        "external_id": ext,
        "uuid": uuid_de_external_id(ext),
        "protocolo": d.get("protocolo") or "",
        "titulo": d.get("titulo") or "",
        "status": st,
        "status_label": STATUS_LABEL.get(st, st),
        "categoria": cat,
        "categoria_label": CATEGORIA_LABEL.get(cat, cat),
        "prioridade": pri,
        "prioridade_label": PRIORIDADE_LABEL.get(pri, pri),
        "data_abertura": _fmt_data_iso(d.get("criado_em")),
        "data_ultima_interacao": _fmt_data_iso(d.get("ultima_interacao_em") or d.get("atualizado_em")),
        "ultima_interacao_preview": d.get("ultima_interacao_preview") or "",
        "id_usuario": d.get("id_usuario"),
        "tenant_nome": d.get("tenant_nome") or "",
    }


NOME_SUPORTE = "Suporte DropNexo"
_NOME_CONTA = "COALESCE(NULLIF(TRIM(t.nome_fantasia), ''), NULLIF(TRIM(t.nome), ''), 'Conta')"


def _operador_suporte(cur, id_usuario: int, id_tenant: int) -> bool:
    """Fornecedor/híbrido com acesso_chamados vê os chamados de todas as contas.

    Aceita:
    - dono real com vínculo em tbl_usuario_tenant; ou
    - DEV / Acesso suporte / Acesso ao tenant que entrou nessa conta (sessão
      sintética), para o menu/lista não sumirem ao usar \"Entrar no tenant\".
    """
    try:
        from flask import has_request_context

        if not has_request_context():
            return False
    except Exception:
        return False
    if int(session.get("id_tenant") or 0) != int(id_tenant):
        return False
    from sistema.financeiro.comissao import acesso_chamados_ativo

    if not acesso_chamados_ativo(cur, id_tenant):
        return False

    cur.execute(
        """
        SELECT 1
        FROM tbl_usuario_tenant ut
        JOIN tbl_perfil p ON p.id = ut.id_perfil
        JOIN tbl_tenant t ON t.id = ut.id_tenant
        WHERE ut.id_usuario = %s AND ut.id_tenant = %s AND ut.ativo = TRUE
          AND lower(p.codigo) = 'dono'
          AND lower(COALESCE(t.tipo_negocio, '')) IN ('fornecedor', 'hibrido')
        LIMIT 1
        """,
        (int(id_usuario), int(id_tenant)),
    )
    if cur.fetchone():
        return True

    # Entrou via switcher (DEV / acesso_suporte / acesso_tenant) sem vínculo real.
    if not (
        session.get("eh_desenvolvedor")
        or session.get("acesso_suporte")
        or session.get("acesso_tenant")
    ):
        return False
    cur.execute(
        """
        SELECT 1 FROM tbl_tenant
         WHERE id = %s
           AND lower(COALESCE(tipo_negocio, '')) IN ('fornecedor', 'hibrido')
         LIMIT 1
        """,
        (int(id_tenant),),
    )
    return bool(cur.fetchone())


def _chamado_autorizado(conn, id_usuario: int, id_tenant: int, external_id: str) -> bool:
    """Chamado do próprio tenant, ou de qualquer conta se o dono for operador de suporte."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id_usuario, id_tenant
        FROM tbl_hubsupport_chamado
        WHERE external_id = %s
        LIMIT 1
        """,
        (external_id,),
    )
    row = cur.fetchone()
    if not row:
        return False
    if int(row[1]) != int(id_tenant):
        return _operador_suporte(cur, id_usuario, id_tenant)
    if int(row[0]) == int(id_usuario):
        return True
    return _usuario_ver_todos_do_tenant()


def listar_chamados_tenant(
    conn,
    id_usuario: int,
    id_tenant: int,
    *,
    page: int = 1,
    per_page: int = 20,
) -> dict:
    """Lista os chamados do tenant da sessão. O operador de suporte vê todas as contas."""
    page = max(1, int(page or 1))
    cur = conn.cursor()
    operador = _operador_suporte(cur, id_usuario, id_tenant)
    per_page = min(200 if operador else 50, max(5, int(per_page or 20)))
    ver_todos = _usuario_ver_todos_do_tenant()

    if operador:
        cur.execute("SELECT COUNT(*) FROM tbl_hubsupport_chamado")
    elif ver_todos:
        cur.execute(
            "SELECT COUNT(*) FROM tbl_hubsupport_chamado WHERE id_tenant = %s",
            (int(id_tenant),),
        )
    else:
        cur.execute(
            """
            SELECT COUNT(*) FROM tbl_hubsupport_chamado
            WHERE id_tenant = %s AND id_usuario = %s
            """,
            (int(id_tenant), int(id_usuario)),
        )
    total = int(cur.fetchone()[0] or 0)
    offset = (page - 1) * per_page

    if operador:
        cur.execute(
            f"""
            SELECT c.external_id, c.protocolo, c.titulo, c.categoria, c.prioridade, c.status,
                   c.ultima_interacao_preview, c.criado_em, c.ultima_interacao_em,
                   c.atualizado_em, c.id_usuario, {_NOME_CONTA} AS tenant_nome
            FROM tbl_hubsupport_chamado c
            LEFT JOIN tbl_tenant t ON t.id = c.id_tenant
            ORDER BY CASE
                       WHEN c.status = 'aguardando_suporte' THEN 0
                       WHEN c.status IN ('fechado', 'cancelado') THEN 2
                       ELSE 1
                     END,
                     c.atualizado_em DESC NULLS LAST
            LIMIT %s OFFSET %s
            """,
            (per_page, offset),
        )
    else:
        cols_sql = """
            SELECT external_id, protocolo, titulo, categoria, prioridade, status,
                   ultima_interacao_preview, criado_em, ultima_interacao_em, atualizado_em, id_usuario
            FROM tbl_hubsupport_chamado
        """
        order = " ORDER BY atualizado_em DESC NULLS LAST LIMIT %s OFFSET %s"
        if ver_todos:
            cur.execute(cols_sql + " WHERE id_tenant = %s" + order, (int(id_tenant), per_page, offset))
        else:
            cur.execute(
                cols_sql + " WHERE id_tenant = %s AND id_usuario = %s" + order,
                (int(id_tenant), int(id_usuario), per_page, offset),
            )

    cols = [c[0] for c in cur.description]
    chamados = [_row_para_chamado(cols, r) for r in cur.fetchall()]
    return {
        "chamados": chamados,
        "page": page,
        "per_page": per_page,
        "total": total,
        "fonte": "local",
        "operador": operador,
    }


def _anexos_de_campo(raw) -> list:
    if isinstance(raw, list):
        return [a for a in raw if isinstance(a, dict)]
    if isinstance(raw, dict):
        return [raw]
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except Exception:
        return []
    if isinstance(parsed, list):
        return [a for a in parsed if isinstance(a, dict)]
    return []


def _append_interacao_cache(conn, external_id: str, item: dict) -> bool:
    """Grava interação no cache. Retorna True se criou mensagem nova; False se só atualizou (replay)."""
    from api.hubsupport.hubsupport_anexos import mesclar_anexos

    cur = conn.cursor()
    interacao_id = item.get("interacao_id") or item.get("id")
    anexos_novos = item.get("anexos") or []
    if not isinstance(anexos_novos, list):
        anexos_novos = []
    corpo_novo = (item.get("corpo") or "").strip()

    if interacao_id:
        cur.execute(
            """
            SELECT id, corpo, anexos_json FROM tbl_hubsupport_interacao
            WHERE external_id_chamado = %s AND interacao_id = %s
            LIMIT 1
            """,
            (external_id, str(interacao_id)),
        )
        row = cur.fetchone()
        if row:
            atuais = _anexos_de_campo(row[2])
            merged = mesclar_anexos(atuais, anexos_novos) if anexos_novos else atuais
            corpo_atual = (row[1] or "").strip()
            corpo_final = corpo_atual
            if corpo_novo and (not corpo_atual or corpo_atual == "(anexo)"):
                corpo_final = corpo_novo
            cur.execute(
                """
                UPDATE tbl_hubsupport_interacao
                SET anexos_json = %s, corpo = %s
                WHERE id = %s
                """,
                (json.dumps(merged, ensure_ascii=False), corpo_final, row[0]),
            )
            return False

    cur.execute(
        """
        INSERT INTO tbl_hubsupport_interacao (
            external_id_chamado, interacao_id, tipo_autor, nome_autor, corpo,
            created_at_remoto, anexos_json
        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            external_id,
            str(interacao_id) if interacao_id else None,
            (item.get("tipo_autor") or "cliente")[:20],
            (item.get("nome_autor") or "")[:120] or None,
            item.get("corpo") or "",
            item.get("created_at") or None,
            json.dumps(anexos_novos, ensure_ascii=False),
        ),
    )
    return True


def _listar_interacoes_cache(conn, external_id: str) -> list[dict]:
    cur = conn.cursor()
    cur.execute(
        """
        SELECT interacao_id, tipo_autor, nome_autor, corpo, created_at_remoto, anexos_json, synced_at
        FROM tbl_hubsupport_interacao
        WHERE external_id_chamado = %s
        ORDER BY COALESCE(created_at_remoto, synced_at) ASC, id ASC
        """,
        (external_id,),
    )
    out = []
    for row in cur.fetchall():
        anexos = _anexos_de_campo(row[5])
        tipo = (row[1] or "").lower()
        corpo = (row[3] or "").strip()
        # Bolha só "(anexo)" é redundante: o arquivo já vai na mensagem de texto / aba Anexos.
        if tipo == "agente" and corpo == "(anexo)":
            continue
        out.append(
            {
                "id": row[0],
                "tipo_autor": row[1],
                "nome_autor": row[2] or ("Suporte" if row[1] == "agente" else "Você"),
                "corpo": row[3] or "",
                "created_at": _fmt_data_iso(row[4] or row[6]),
                "anexos": anexos,
            }
        )
    return out


def abrir_chamado(
    conn,
    id_usuario: int,
    id_tenant: int,
    *,
    titulo: str,
    mensagem: str,
    categoria: str,
    prioridade: str,
    modulo: str = "",
    url_origem: str = "",
    tela: str = "",
    anexos: list | None = None,
) -> dict:
    titulo = (titulo or "").strip()
    mensagem = (mensagem or "").strip()
    categoria = (categoria or "duvida").strip().lower()
    prioridade = (prioridade or "normal").strip().lower()

    if len(titulo) < 3:
        raise HubSupportError("Informe um assunto com pelo menos 3 caracteres.")
    if len(mensagem) < 5:
        raise HubSupportError("Descreva sua demanda com pelo menos 5 caracteres.")
    if categoria not in CATEGORIAS:
        raise HubSupportError("Categoria inválida.")
    if prioridade not in PRIORIDADES:
        raise HubSupportError("Prioridade inválida.")

    client = HubSupportClient(conn=conn)
    tenant = _carregar_tenant(conn, id_tenant)
    usuario = _carregar_usuario(conn, id_usuario)
    garantir_provisionamento(conn, id_usuario, id_tenant, client)

    chamado_uuid = str(uuid.uuid4())
    ext_chamado = external_id_chamado(chamado_uuid)
    ext_usuario = external_id_usuario(id_usuario)

    tags = {
        "sistema_origem": "dropnexo",
        "id_tenant": int(id_tenant),
        "tenant_nome": (tenant.get("nome") or "").strip() or None,
        "empresa_nome": (tenant.get("nome") or "").strip() or None,
        "modulo": (modulo or "").strip() or None,
        "tela": (tela or "").strip() or None,
        "url": (url_origem or "").strip() or None,
        "perfil": session.get("perfil_codigo") or session.get("papel"),
    }
    tags = {k: v for k, v in tags.items() if v is not None}

    payload = {
        "external_id": ext_chamado,
        "usuario_external_id": ext_usuario,
        "titulo": titulo,
        "mensagem": mensagem,
        "categoria": categoria,
        "prioridade": prioridade,
        "tags": tags,
        "cliente": _payload_cliente(tenant, id_tenant, usuario.get("email") or ""),
        "usuario": _payload_usuario(usuario, id_usuario, id_tenant),
        "canal": "api",
        "portal": _portal_hubsupport(),
    }

    try:
        resp = client.criar_chamado(payload, idempotency_key=ext_chamado)
    except HubSupportError as e:
        _log_api(conn, "abrir_chamado", False, str(e), e.status_code)
        raise

    from api.hubsupport.hubsupport_anexos import enviar_anexos_chamado

    try:
        anexos_meta = enviar_anexos_chamado(
            client,
            ext_chamado,
            anexos,
            enviado_por=(usuario.get("nome") or "").strip() or "Você",
        )
    except HubSupportError as e:
        _log_api(conn, "anexo_chamado", False, str(e), e.status_code)
        raise

    hs_id = _extrair_hubsupport_id(resp if isinstance(resp, dict) else {})
    protocolo = ""
    status = "aberto"
    if isinstance(resp, dict):
        data = resp.get("data") if isinstance(resp.get("data"), dict) else resp
        protocolo = str(data.get("protocolo") or "")
        status = str(data.get("status") or "aberto")

    _log_api(conn, "abrir_chamado", True, f"protocolo={protocolo or '—'} tenant={id_tenant}", 200)
    _salvar_map(conn, "chamado", None, id_tenant, ext_chamado, hs_id)

    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO tbl_hubsupport_chamado (
            external_id, hubsupport_id, protocolo, id_tenant, id_usuario,
            titulo, categoria, prioridade, status, tags_json, atualizado_em
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
        """,
        (
            ext_chamado,
            hs_id,
            protocolo or None,
            int(id_tenant),
            int(id_usuario),
            titulo,
            categoria,
            prioridade,
            status,
            json.dumps(tags, ensure_ascii=False),
        ),
    )

    _append_interacao_cache(
        conn,
        ext_chamado,
        {
            "interacao_id": "abertura",
            "tipo_autor": "cliente",
            "nome_autor": (usuario.get("nome") or "").strip() or "Você",
            "corpo": mensagem,
            "anexos": anexos_meta,
        },
    )

    return {
        "external_id": ext_chamado,
        "uuid": chamado_uuid,
        "protocolo": protocolo,
        "titulo": titulo,
        "status": status,
        "status_label": STATUS_LABEL.get(status, status),
        "tenant_nome": tenant.get("nome"),
        "usuario_nome": usuario.get("nome"),
    }


def detalhar_chamado(conn, id_usuario: int, id_tenant: int, external_id: str) -> dict:
    external_id = (external_id or "").strip()
    if not external_id.startswith(f"{PREFIX}:chamado:"):
        external_id = external_id_chamado(external_id)

    if not _chamado_autorizado(conn, id_usuario, id_tenant, external_id):
        raise HubSupportError("Chamado não encontrado ou acesso negado.", status_code=403)

    cur = conn.cursor()
    cur.execute(
        f"""
        SELECT c.protocolo, c.titulo, c.categoria, c.prioridade, c.status,
               c.id_usuario, c.criado_em, c.ultima_interacao_em, {_NOME_CONTA}
        FROM tbl_hubsupport_chamado c
        LEFT JOIN tbl_tenant t ON t.id = c.id_tenant
        WHERE c.external_id = %s
        LIMIT 1
        """,
        (external_id,),
    )
    row = cur.fetchone()
    if not row:
        raise HubSupportError("Chamado não encontrado.", status_code=404)

    # Detalhe = banco local + disco (padrão BARACAT). Sem GET HubSupport na abertura.
    protocolo, titulo, categoria, prioridade, status = (
        str(row[0] or ""),
        str(row[1] or ""),
        str(row[2] or ""),
        str(row[3] or "normal"),
        str(row[4] or "aberto"),
    )

    solicitante_nome = ""
    id_dono = int(row[5] or 0)
    if id_dono:
        try:
            dono = _carregar_usuario(conn, id_dono)
            solicitante_nome = (dono.get("nome") or "").strip()
        except HubSupportError:
            pass

    from api.hubsupport.hubsupport_anexos import (
        consolidar_anexos_thread,
        listar_anexos_disco,
        mesclar_anexos,
        ordenar_anexos_mais_recentes,
    )

    operador = _operador_suporte(cur, id_usuario, id_tenant)
    thread = _listar_interacoes_cache(conn, external_id)
    if not operador:
        # Linhas internas (ex.: encaminhamento N2) só para a equipe de suporte.
        thread = [
            m
            for m in thread
            if str(m.get("tipo_autor") or "").lower() not in {"interno", "sistema"}
        ]
    anexos_chamado = ordenar_anexos_mais_recentes(
        mesclar_anexos(consolidar_anexos_thread(thread), listar_anexos_disco(external_id))
    )

    nivel = None
    n2_perguntas: list[dict] = []
    if operador and _normalizar_status(status) not in STATUS_SEM_RESPOSTA:
        client = HubSupportClient(conn=conn)
        if client.configurado():
            try:
                rem = client.detalhar_chamado(external_id)
                nivel = _extrair_nivel_hubsupport(rem)
            except HubSupportError as e:
                logger.info("HubSupport detalhe (nível) indisponível: %s", e)
            try:
                n2_perguntas = _perguntas_nivel_meta(client.meta_niveis(), "N2")
            except HubSupportError as e:
                logger.info("HubSupport meta (N2) indisponível: %s", e)

    nivel_u = (nivel or "").upper()
    pode_encaminhar_n2 = bool(
        operador
        and _normalizar_status(status) not in STATUS_SEM_RESPOSTA
        and nivel_u not in {"N2", "N3"}
    )

    return {
        "external_id": external_id,
        "uuid": uuid_de_external_id(external_id),
        "protocolo": protocolo,
        "titulo": titulo,
        "status": status,
        "status_label": STATUS_LABEL.get(status, status),
        "categoria": categoria,
        "categoria_label": CATEGORIA_LABEL.get(categoria, categoria),
        "prioridade": prioridade,
        "prioridade_label": PRIORIDADE_LABEL.get(prioridade, prioridade),
        "pode_responder": status not in STATUS_SEM_RESPOSTA,
        "pode_fechar": _normalizar_status(status) in ("em_atendimento", "em_andamento"),
        "solicitante_nome": solicitante_nome,
        "tenant_nome": row[8] or "",
        "operador": operador,
        "nivel": nivel_u or None,
        "pode_encaminhar_n2": pode_encaminhar_n2,
        "n2_perguntas": n2_perguntas,
        "data_abertura": _fmt_data_iso(row[6]),
        "data_ultima_interacao": _fmt_data_iso(row[7]),
        "interacoes": thread,
        "anexos": anexos_chamado,
        "anexos_status": "ok" if anexos_chamado else "vazio",
        "fonte": "local",
    }


def baixar_anexo_local(
    conn, id_usuario: int, id_tenant: int, external_id: str, nome_armazenado: str
) -> tuple[str, str]:
    from api.hubsupport.hubsupport_anexos import resolver_caminho_anexo_local

    external_id = (external_id or "").strip()
    if not external_id.startswith(f"{PREFIX}:chamado:"):
        external_id = external_id_chamado(external_id)
    if not _chamado_autorizado(conn, id_usuario, id_tenant, external_id):
        raise HubSupportError("Chamado não encontrado ou acesso negado.", status_code=403)
    return resolver_caminho_anexo_local(external_id, nome_armazenado)


def responder_chamado(
    conn,
    id_usuario: int,
    id_tenant: int,
    external_id: str,
    corpo: str,
    *,
    anexos: list | None = None,
) -> dict:
    external_id = (external_id or "").strip()
    if not external_id.startswith(f"{PREFIX}:chamado:"):
        external_id = external_id_chamado(external_id)

    corpo = (corpo or "").strip()
    if len(corpo) < 2 and not (anexos or []):
        raise HubSupportError("Digite uma resposta válida ou anexe um arquivo.")

    if not _chamado_autorizado(conn, id_usuario, id_tenant, external_id):
        raise HubSupportError("Chamado não encontrado ou acesso negado.", status_code=403)

    garantir_provisionamento(conn, id_usuario, id_tenant)
    usuario = _carregar_usuario(conn, id_usuario)
    client = HubSupportClient(conn=conn)
    cur_op = conn.cursor()
    operador = _operador_suporte(cur_op, id_usuario, id_tenant)
    if operador:
        from sistema.financeiro.comissao import nome_suporte_tenant

        nome_autor = nome_suporte_tenant(cur_op, id_tenant, fallback=NOME_SUPORTE)
    else:
        nome_autor = (usuario.get("nome") or "").strip() or "Você"
    tipo_autor = "agente" if operador else "cliente"

    if corpo:
        try:
            if operador:
                resp = client.criar_interacao(
                    external_id,
                    corpo,
                    papel="suporte",
                    autor_nome=nome_autor,
                    proximo_status="aguardando_cliente",
                )
            else:
                resp = client.criar_interacao(external_id, corpo)
        except HubSupportError as e:
            _log_api(conn, "responder_chamado", False, str(e), e.status_code)
            raise
    else:
        resp = {}
        corpo = "(anexo)"

    from api.hubsupport.hubsupport_anexos import enviar_anexos_chamado

    try:
        anexos_meta = enviar_anexos_chamado(
            client, external_id, anexos, enviado_por=nome_autor
        )
    except HubSupportError as e:
        _log_api(conn, "anexo_chamado", False, str(e), e.status_code)
        raise

    hs_id = _extrair_hubsupport_id(resp if isinstance(resp, dict) else {})
    if not hs_id:
        # Sem id externo, o webhook não consegue deduplicar — gera id estável local.
        hs_id = str(uuid.uuid4())
        logger.warning(
            "HubSupport não devolveu interacao_id ao responder %s; usando id local.",
            external_id,
        )
    criou = _append_interacao_cache(
        conn,
        external_id,
        {
            "interacao_id": hs_id,
            "tipo_autor": tipo_autor,
            "nome_autor": nome_autor,
            "corpo": corpo,
            "anexos": anexos_meta,
        },
    )
    preview = corpo if corpo != "(anexo)" else (
        anexos_meta[0]["nome"] if anexos_meta else corpo
    )
    cur = conn.cursor()
    cur.execute(
        "SELECT status FROM tbl_hubsupport_chamado WHERE external_id = %s",
        (external_id,),
    )
    row_st = cur.fetchone()
    status_antes = _normalizar_status(row_st[0] if row_st else None)
    if status_antes in STATUS_SEM_RESPOSTA:
        status_novo = status_antes
    elif operador:
        # Espelha o padrão do HubSupport (papel suporte → aguardando_cliente).
        status_novo = "aguardando_cliente"
    elif status_antes == "aberto":
        status_novo = "aberto"
    else:
        status_novo = "aguardando_suporte"
    cur.execute(
        """
        UPDATE tbl_hubsupport_chamado
        SET status = %s,
            ultima_interacao_preview = %s,
            ultima_interacao_em = NOW(),
            atualizado_em = NOW()
        WHERE external_id = %s
        """,
        (status_novo, str(preview)[:240], external_id),
    )
    # Operador DropNexo: e-mail da resposta aqui (webhook repetirá o mesmo interacao_id e não reenvia).
    if operador and criou:
        _notificar_resposta_chamado(conn, external_id, nome_autor, corpo)
    elif (
        not operador
        and status_novo != status_antes
        and status_novo == "em_atendimento"
    ):
        _notificar_status_chamado(conn, external_id, "em_atendimento")
    _log_api(conn, "responder_chamado", True, external_id, 200)
    return {"ok": True, "external_id": external_id, "anexos": anexos_meta}


def encaminhar_n2(
    conn,
    id_usuario: int,
    id_tenant: int,
    external_id: str,
    *,
    pediu: str,
    feito: str,
    falta: str,
    respostas: dict | list | None = None,
) -> dict:
    """Operador de suporte encaminha o chamado ao N2 (H74) via HubSupport."""
    external_id = (external_id or "").strip()
    if not external_id.startswith(f"{PREFIX}:chamado:"):
        external_id = external_id_chamado(external_id)

    cur = conn.cursor()
    if not _operador_suporte(cur, id_usuario, id_tenant):
        raise HubSupportError("Apenas o operador de suporte pode encaminhar ao N2.", status_code=403)
    if not _chamado_autorizado(conn, id_usuario, id_tenant, external_id):
        raise HubSupportError("Chamado não encontrado ou acesso negado.", status_code=403)

    pediu = (pediu or "").strip()[:500]
    feito = (feito or "").strip()[:500]
    falta = (falta or "").strip()[:500]
    if not pediu or not feito or not falta:
        raise HubSupportError(
            "Preencha os três campos: o que o cliente pediu, o que já foi feito e o que falta.",
            status_code=422,
        )

    from sistema.financeiro.comissao import nome_suporte_tenant

    autor_nome = nome_suporte_tenant(cur, id_tenant, fallback=NOME_SUPORTE)
    client = HubSupportClient(conn=conn)
    try:
        resp = client.mudar_nivel(
            external_id,
            "N2",
            pediu,
            feito,
            falta,
            respostas=respostas,
            autor_nome=autor_nome,
        )
    except HubSupportError as e:
        _log_api(conn, "encaminhar_n2", False, str(e), e.status_code)
        raise

    # Só após sucesso no HubSupport: log + linha interna (equipe).
    _append_interacao_cache(
        conn,
        external_id,
        {
            "interacao_id": f"n2:{uuid.uuid4()}",
            "tipo_autor": "interno",
            "nome_autor": autor_nome,
            "corpo": f"Encaminhado à H74 (N2): {falta}",
        },
    )
    cur.execute(
        """
        UPDATE tbl_hubsupport_chamado
        SET ultima_interacao_preview = %s,
            ultima_interacao_em = NOW(),
            atualizado_em = NOW()
        WHERE external_id = %s
        """,
        (f"Encaminhado à H74 (N2): {falta}"[:240], external_id),
    )
    _log_api(conn, "encaminhar_n2", True, external_id, 200)
    nivel = _extrair_nivel_hubsupport(resp if isinstance(resp, dict) else {}) or "N2"
    return {"ok": True, "external_id": external_id, "nivel": nivel}


def fechar_chamado(
    conn,
    id_usuario: int,
    id_tenant: int,
    external_id: str,
) -> dict:
    """Fecha o chamado localmente e no HubSupport. Só se status = em atendimento."""
    external_id = (external_id or "").strip()
    if not external_id.startswith(f"{PREFIX}:chamado:"):
        external_id = external_id_chamado(external_id)

    if not _chamado_autorizado(conn, id_usuario, id_tenant, external_id):
        raise HubSupportError("Chamado não encontrado ou acesso negado.", status_code=403)

    cur = conn.cursor()
    cur.execute(
        "SELECT status FROM tbl_hubsupport_chamado WHERE external_id = %s",
        (external_id,),
    )
    row = cur.fetchone()
    if not row:
        raise HubSupportError("Chamado não encontrado.", status_code=404)

    status_atual = _normalizar_status(row[0])
    if status_atual in STATUS_SEM_RESPOSTA:
        raise HubSupportError("Este chamado já está fechado.")
    if status_atual not in ("em_atendimento", "em_andamento"):
        raise HubSupportError(
            "Só é possível fechar chamados em atendimento. "
            f"Status atual: {STATUS_LABEL.get(status_atual or '', status_atual or '—')}."
        )

    client = HubSupportClient(conn=conn)
    try:
        client.fechar_chamado(external_id)
    except HubSupportError as e:
        _log_api(conn, "fechar_chamado", False, str(e), e.status_code)
        raise

    _atualizar_chamado_webhook(conn, external_id, status="fechado")
    _log_api(conn, "fechar_chamado", True, external_id, 200)
    return {
        "ok": True,
        "external_id": external_id,
        "status": "fechado",
        "status_label": STATUS_LABEL["fechado"],
    }


def webhook_delivery_processado(conn, delivery_id: str) -> bool:
    cur = conn.cursor()
    cur.execute(
        "SELECT 1 FROM tbl_hubsupport_webhook_entrega WHERE delivery_id = %s LIMIT 1",
        (delivery_id,),
    )
    return bool(cur.fetchone())


def webhook_registrar_entrega(conn, delivery_id: str, evento: str, ext: str | None) -> None:
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO tbl_hubsupport_webhook_entrega (delivery_id, evento, chamado_external_id)
        VALUES (%s, %s, %s)
        ON CONFLICT (delivery_id) DO NOTHING
        """,
        (delivery_id, (evento or "")[:80], ext),
    )


def _normalizar_status(val: str | None) -> str | None:
    s = (val or "").strip().lower().replace(" ", "_")
    return s or None


def _dados_email_chamado(conn, external_id: str) -> dict[str, Any] | None:
    """Dados do destinatário (quem abriu) e do chamado para e-mails DropNexo."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT c.protocolo, c.titulo, c.id_tenant,
               COALESCE(u.nome, ''), COALESCE(u.email, ''),
               COALESCE(NULLIF(TRIM(t.nome_fantasia), ''), NULLIF(TRIM(t.nome), ''), '')
        FROM tbl_hubsupport_chamado c
        JOIN tbl_usuario u ON u.id = c.id_usuario
        LEFT JOIN tbl_tenant t ON t.id = c.id_tenant
        WHERE c.external_id = %s
        """,
        (external_id,),
    )
    row = cur.fetchone()
    if not row:
        return None
    protocolo, titulo, id_tenant, nome, email, conta = row
    email = (email or "").strip()
    if "@" not in email:
        return None
    return {
        "protocolo": (protocolo or "").strip() or "—",
        "titulo": (titulo or "Chamado").strip(),
        "id_tenant": int(id_tenant) if id_tenant else None,
        "nome": (nome or "").strip() or "olá",
        "email": email,
        "conta": (conta or "").strip(),
    }


def _contexto_rodape_email(base: str) -> dict[str, Any]:
    from datetime import datetime

    return {
        "ano": datetime.now().year,
        "url_politica_privacidade": os.getenv("URL_POLITICA_PRIVACIDADE") or f"{base}/privacidade",
        "url_politica_interna": os.getenv("URL_POLITICA_INTERNA") or f"{base}/politica-interna",
        "url_dpo": os.getenv("URL_DPO") or f"{base}/dpo",
    }


def _notificar_status_chamado(conn, external_id: str, status_novo: str) -> None:
    """Avisa quem abriu o chamado. Falha de e-mail não desfaz a atualização do status."""
    try:
        dados = _dados_email_chamado(conn, external_id)
        if not dados:
            return
        label = STATUS_LABEL.get(status_novo, status_novo.replace("_", " ").capitalize())
        from flask import render_template

        from api.brevo.srotas_brevo import enviar_email
        from global_utils import obter_base_url

        base = obter_base_url().rstrip("/")
        link = f"{base}/demandas"
        prot = dados["protocolo"]
        assunto = f"Chamado {prot} • {label} • DropNexo"
        html = render_template(
            "cadastro/emails/chamado_status.html",
            titulo_email=assunto,
            nome_usuario=dados["nome"],
            nome_conta=dados["conta"],
            protocolo=prot,
            titulo_chamado=dados["titulo"],
            status_label=label,
            link_chamado=link,
            **_contexto_rodape_email(base),
        )
        ok, _msg, _ = enviar_email(
            [dados["email"]],
            assunto,
            html,
            tag="dropnexo_chamado_status",
            dest_meta=[{
                "email": dados["email"],
                "id_tenant": dados["id_tenant"],
                "nome_tenant": dados["conta"],
            }],
        )
        if not ok:
            logger.warning("E-mail de status do chamado não enviado. protocolo=%s", prot)
    except Exception:
        logger.exception("Falha ao notificar status do chamado")


def _notificar_resposta_chamado(
    conn, external_id: str, nome_autor: str, corpo: str
) -> None:
    """Avisa quem abriu o chamado que houve uma resposta. Falha de e-mail só no log."""
    try:
        dados = _dados_email_chamado(conn, external_id)
        if not dados:
            return
        from html import escape

        from flask import render_template

        from api.brevo.srotas_brevo import enviar_email
        from global_utils import obter_base_url

        base = obter_base_url().rstrip("/")
        link = f"{base}/demandas"
        prot = dados["protocolo"]
        texto = (corpo or "").strip()
        if not texto or texto == "(anexo)":
            texto = "Há uma nova mensagem no chamado (com anexo)."
        corpo_html = escape(texto).replace("\n", "<br>")
        autor = (nome_autor or "").strip() or "Suporte"
        assunto = f"Chamado {prot} • Você recebeu uma resposta • DropNexo"
        html = render_template(
            "cadastro/emails/chamado_resposta.html",
            titulo_email=assunto,
            nome_usuario=dados["nome"],
            nome_conta=dados["conta"],
            protocolo=prot,
            titulo_chamado=dados["titulo"],
            nome_autor=autor,
            corpo_html=corpo_html,
            link_chamado=link,
            **_contexto_rodape_email(base),
        )
        ok, _msg, _ = enviar_email(
            [dados["email"]],
            assunto,
            html,
            tag="dropnexo_chamado_resposta",
            dest_meta=[{
                "email": dados["email"],
                "id_tenant": dados["id_tenant"],
                "nome_tenant": dados["conta"],
            }],
        )
        if not ok:
            logger.warning("E-mail de resposta do chamado não enviado. protocolo=%s", prot)
    except Exception:
        logger.exception("Falha ao notificar resposta do chamado")


def _atualizar_chamado_webhook(
    conn,
    ext: str,
    *,
    status: str | None = None,
    protocolo: str | None = None,
    preview: str | None = None,
    preservar_aguardando_suporte: bool = True,
    notificar_email: bool = True,
) -> int:
    cur = conn.cursor()
    novo = _normalizar_status(status)
    anterior = None
    if novo:
        cur.execute(
            "SELECT status FROM tbl_hubsupport_chamado WHERE external_id = %s",
            (ext,),
        )
        row = cur.fetchone()
        anterior = _normalizar_status(row[0] if row else None)
        if (
            preservar_aguardando_suporte
            and anterior == "aguardando_suporte"
            and novo not in STATUS_SEM_RESPOSTA
        ):
            novo = None
    cur.execute(
        """
        UPDATE tbl_hubsupport_chamado SET
            status = COALESCE(%s, status),
            protocolo = COALESCE(%s, protocolo),
            ultima_interacao_preview = COALESCE(%s, ultima_interacao_preview),
            ultima_interacao_em = NOW(),
            atualizado_em = NOW()
        WHERE external_id = %s
        """,
        (
            novo,
            (protocolo or None),
            (preview[:240] if preview else None),
            ext,
        ),
    )
    alterou = cur.rowcount or 0
    if notificar_email and alterou and novo and novo != anterior:
        _notificar_status_chamado(conn, ext, novo)
    return alterou


def processar_webhook(
    conn,
    payload: dict,
    *,
    delivery_id: str = "",
    event_header: str = "",
    client_ip: str = "",
) -> dict:
    from api.hubsupport.hubsupport_config import registrar_log_webhook

    if not isinstance(payload, dict):
        return {"message": "Payload ignorado.", "ignored": True}

    evento = str(payload.get("event") or event_header or "").strip()
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    occurred_at = payload.get("occurred_at")
    ext = (data.get("chamado_external_id") or data.get("external_id") or "").strip()

    registrar_log_webhook(
        conn,
        evento or "desconhecido",
        ext or None,
        {
            **payload,
            "_meta": {
                "delivery_id": delivery_id or None,
                "event_header": event_header or None,
                "client_ip": client_ip or None,
            },
        },
    )

    if not evento:
        return {"message": "Evento ignorado."}

    # Só processa chamados DropNexo (prefixo) — ignora BARACAT e outros
    if ext and not ext.startswith(f"{PREFIX}:"):
        return {"message": "Evento de outro sistema — ignorado.", "evento": evento}

    from api.hubsupport.hubsupport_anexos import (
        _lista_anexos_raw,
        materializar_anexos_remotos,
        normalizar_anexos_lista,
        resgatar_anexos_hubsupport,
    )

    if evento == "chamado.interacao.criada":
        tipo_autor = str(data.get("tipo_autor") or data.get("papel") or "").lower()
        corpo = (data.get("corpo") or "").strip()
        if tipo_autor == "cliente":
            return {"message": "Interação de cliente ignorada (origem local).", "evento": evento}
        # "suporte" = operador DropNexo / equipe HubSupport (mesmo papel agente no cache).
        if tipo_autor not in {"agente", "suporte"} or not ext:
            return {"message": "Interação ignorada.", "evento": evento}
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM tbl_hubsupport_chamado WHERE external_id = %s LIMIT 1", (ext,))
        if not cur.fetchone():
            return {
                "message": "Chamado local não encontrado (outro tenant/sistema).",
                "evento": evento,
                "chamado_external_id": ext,
            }
        nome_agente = str(data.get("nome_autor") or data.get("nome") or "Suporte").strip()
        # Só anexos deste evento entram na bolha — não misturar GET /anexos do chamado inteiro.
        anexos_brutos = []
        for raw_a in (_lista_anexos_raw(data) or normalizar_anexos_lista(data)):
            if not isinstance(raw_a, dict):
                continue
            item = dict(raw_a)
            item.setdefault("enviado_por", nome_agente)
            if occurred_at and not item.get("enviado_em"):
                item["enviado_em"] = occurred_at
            anexos_brutos.append(item)
        anexos_meta = materializar_anexos_remotos(
            conn, ext, anexos_brutos, log_fn=lambda c, op, ok, msg, st=None: _log_api(c, op, ok, msg, st)
        )
        # Espelha disco (aba Anexos), sem colar todos os arquivos do chamado nesta mensagem.
        if not anexos_meta:
            resgatar_anexos_hubsupport(
                conn, ext, log_fn=lambda c, op, ok, msg, st=None: _log_api(c, op, ok, msg, st)
            )

        if not corpo and not anexos_meta:
            return {"message": "Interação sem conteúdo.", "evento": evento}

        # Dedup: se já gravamos localmente com o mesmo interacao_id (resposta do operador),
        # _append_interacao_cache só atualiza anexos/corpo — não cria bolha duplicada.
        corpo_msg = corpo or "(anexo)"
        criou = _append_interacao_cache(
            conn,
            ext,
            {
                "interacao_id": data.get("interacao_id") or data.get("id"),
                "tipo_autor": "agente",
                "nome_autor": nome_agente,
                "corpo": corpo_msg,
                "created_at": occurred_at,
                "anexos": anexos_meta,
            },
        )
        enviou_resposta = False
        if criou:
            _notificar_resposta_chamado(conn, ext, nome_agente, corpo_msg)
            enviou_resposta = True
        status_wh = (
            data.get("status")
            or data.get("novo_status")
            or data.get("proximo_status")
            or "em_atendimento"
        )
        # Mesma resposta + mudança de status → só o e-mail da resposta.
        _atualizar_chamado_webhook(
            conn,
            ext,
            status=status_wh,
            protocolo=data.get("protocolo"),
            preview=corpo or (anexos_meta[0].get("nome") if anexos_meta else None),
            preservar_aguardando_suporte=False,
            notificar_email=not enviou_resposta,
        )
        return {
            "message": "Resposta do suporte registrada.",
            "evento": evento,
            "chamado_external_id": ext,
            "anexos": len(anexos_meta),
            "email_resposta": enviou_resposta,
        }

    if evento in ("chamado.anexo.criado", "chamado.anexo.adicionado", "chamado.anexos.atualizados"):
        if not ext:
            return {"message": "Anexo ignorado — sem external_id.", "evento": evento}
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM tbl_hubsupport_chamado WHERE external_id = %s LIMIT 1", (ext,))
        if not cur.fetchone():
            return {"message": "Chamado local não encontrado.", "evento": evento}
        anexos_brutos = _lista_anexos_raw(data) or normalizar_anexos_lista(data)
        metas = materializar_anexos_remotos(
            conn, ext, anexos_brutos, log_fn=lambda c, op, ok, msg, st=None: _log_api(c, op, ok, msg, st)
        )
        if not metas and not anexos_brutos:
            # Payload sem arquivo: tenta espelhar no disco, sem criar bolha na conversa.
            resgate = resgatar_anexos_hubsupport(
                conn, ext, log_fn=lambda c, op, ok, msg, st=None: _log_api(c, op, ok, msg, st)
            )
            metas = resgate.get("anexos") or []
        interacao_id = data.get("interacao_id") or data.get("id")
        if metas and interacao_id:
            # Vincula à mensagem existente — não cria bolha "(anexo)" separada.
            _append_interacao_cache(
                conn,
                ext,
                {
                    "interacao_id": interacao_id,
                    "tipo_autor": "agente",
                    "nome_autor": str(data.get("nome_autor") or "Suporte"),
                    "corpo": "",
                    "created_at": occurred_at,
                    "anexos": metas,
                },
            )
        if metas:
            _atualizar_chamado_webhook(conn, ext, preview=metas[0].get("nome"))
        return {
            "message": (
                "Anexo espelhado."
                if metas
                else "Anexo sem conteúdo baixável."
            ),
            "evento": evento,
            "anexos": len(metas),
            "vinculado_interacao": bool(metas and interacao_id),
        }

    if evento == "chamado.status_alterado":
        if not ext:
            return {"message": "Status sem chamado.", "evento": evento}
        rows = _atualizar_chamado_webhook(
            conn, ext, status=data.get("status") or data.get("novo_status"), protocolo=data.get("protocolo")
        )
        return {
            "message": "Status atualizado." if rows else "Chamado local não encontrado.",
            "evento": evento,
            "chamado_external_id": ext,
        }

    if evento == "chamado.criado":
        if ext:
            resgatar_anexos_hubsupport(
                conn, ext, log_fn=lambda c, op, ok, msg, st=None: _log_api(c, op, ok, msg, st)
            )
        return {"message": "Criação já tratada na abertura local.", "evento": evento}

    return {"message": "Evento recebido.", "evento": evento}
