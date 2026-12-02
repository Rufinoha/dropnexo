"""Convites e sessão efêmera para importar catálogo ML (fornecedor)."""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from core.tokens import criptografar_token, descriptografar_token
from global_utils import agora_utc

_log = logging.getLogger(__name__)

VALIDADES_HORAS = {1, 6, 24, 48}
STATE_PREFIX = "mlimp:"


def _hash_token(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def _hint(token: str) -> str:
    t = (token or "").strip()
    if len(t) <= 8:
        return t
    return f"{t[:4]}…{t[-4:]}"


def tabelas_ok(cur) -> bool:
    cur.execute("SELECT to_regclass(%s)", ("tbl_ml_import_convite",))
    a = cur.fetchone()
    cur.execute("SELECT to_regclass(%s)", ("tbl_ml_import_sessao",))
    b = cur.fetchone()
    return bool(a and a[0] and b and b[0])


def criar_convite(
    cur,
    *,
    id_tenant: int,
    horas: int,
    criado_por: int | None,
) -> dict[str, Any]:
    if not tabelas_ok(cur):
        raise RuntimeError("Aplique __doc/sql/068_ml_import_convite.sql no banco.")
    horas = int(horas)
    if horas not in VALIDADES_HORAS:
        raise ValueError("Validade inválida. Use 1, 6, 24 ou 48 horas.")
    cur.execute("SELECT id, tipo_negocio FROM tbl_tenant WHERE id = %s", (int(id_tenant),))
    row = cur.fetchone()
    if not row:
        raise ValueError("Tenant não encontrado.")
    tipo = (row[1] or "").strip().lower()
    if tipo not in {"fornecedor", "hibrido"}:
        raise ValueError("O link é só para tenant fornecedor (ou híbrido).")

    token = secrets.token_urlsafe(32)
    valido_ate = datetime.now(timezone.utc) + timedelta(hours=horas)
    cur.execute(
        """
        INSERT INTO tbl_ml_import_convite (
          token_hash, token_hint, id_tenant, criado_por, valido_ate
        ) VALUES (%s, %s, %s, %s, %s)
        RETURNING id, valido_ate, criado_em
        """,
        (_hash_token(token), _hint(token), int(id_tenant), criado_por, valido_ate),
    )
    cid, ate, criado = cur.fetchone()
    cur.execute(
        """
        INSERT INTO tbl_ml_import_sessao (id_convite, status)
        VALUES (%s, 'pendente')
        RETURNING id
        """,
        (int(cid),),
    )
    sid = int(cur.fetchone()[0])
    return {
        "id": int(cid),
        "id_sessao": sid,
        "token": token,
        "token_hint": _hint(token),
        "id_tenant": int(id_tenant),
        "horas": horas,
        "valido_ate": ate.isoformat() if hasattr(ate, "isoformat") else str(ate),
        "criado_em": criado.isoformat() if hasattr(criado, "isoformat") else str(criado),
    }


def obter_convite_por_token(cur, token: str) -> dict[str, Any] | None:
    if not tabelas_ok(cur):
        return None
    token = (token or "").strip()
    if not token:
        return None
    cur.execute(
        """
        SELECT c.id, c.id_tenant, c.valido_ate, c.usado_em, c.revogado_em, c.token_hint,
               t.nome, t.nome_fantasia, t.tipo_negocio,
               s.id, s.status, s.ml_user_id, s.ml_conta_info, s.conectado_em, s.id_lote
          FROM tbl_ml_import_convite c
          JOIN tbl_tenant t ON t.id = c.id_tenant
          LEFT JOIN tbl_ml_import_sessao s
            ON s.id_convite = c.id
           AND s.status IN ('pendente', 'conectado', 'importando')
         WHERE c.token_hash = %s
         ORDER BY s.id DESC NULLS LAST
         LIMIT 1
        """,
        (_hash_token(token),),
    )
    row = cur.fetchone()
    if not row:
        return None
    agora = datetime.now(timezone.utc)
    valido_ate = row[2]
    if valido_ate and getattr(valido_ate, "tzinfo", None) is None:
        valido_ate = valido_ate.replace(tzinfo=timezone.utc)
    expirado = bool(valido_ate and valido_ate < agora)
    revogado = row[4] is not None
    return {
        "id": int(row[0]),
        "id_tenant": int(row[1]),
        "valido_ate": valido_ate.isoformat() if valido_ate else None,
        "usado_em": row[3].isoformat() if row[3] else None,
        "revogado": revogado,
        "expirado": expirado,
        "token_hint": row[5] or "",
        "tenant_nome": (row[7] or row[6] or "").strip(),
        "tipo_negocio": row[8] or "",
        "id_sessao": int(row[9]) if row[9] else None,
        "status_sessao": row[10] or "pendente",
        "ml_user_id": int(row[11]) if row[11] else None,
        "ml_conta_info": row[12] if isinstance(row[12], dict) else {},
        "conectado_em": row[13].isoformat() if row[13] else None,
        "id_lote": int(row[14]) if row[14] else None,
        "ativo": (not expirado) and (not revogado),
    }


def marcar_oauth_state(cur, id_sessao: int, state: str) -> None:
    cur.execute(
        """
        UPDATE tbl_ml_import_sessao
           SET oauth_state = %s, atualizado_em = %s
         WHERE id = %s AND status IN ('pendente', 'conectado')
        """,
        (state, agora_utc(), int(id_sessao)),
    )


def obter_sessao_por_state(cur, state: str) -> dict[str, Any] | None:
    state = (state or "").strip()
    if not state.startswith(STATE_PREFIX):
        return None
    cur.execute(
        """
        SELECT s.id, s.id_convite, s.status, c.id_tenant, c.valido_ate, c.revogado_em
          FROM tbl_ml_import_sessao s
          JOIN tbl_ml_import_convite c ON c.id = s.id_convite
         WHERE s.oauth_state = %s
         LIMIT 1
        """,
        (state,),
    )
    row = cur.fetchone()
    if not row:
        return None
    return {
        "id_sessao": int(row[0]),
        "id_convite": int(row[1]),
        "status": row[2],
        "id_tenant": int(row[3]),
        "valido_ate": row[4],
        "revogado": row[5] is not None,
    }


def salvar_tokens_sessao(cur, id_sessao: int, tokens: dict[str, Any], conta: dict | None = None) -> None:
    access = tokens.get("access_token") or ""
    refresh = tokens.get("refresh_token") or ""
    ml_user = tokens.get("user_id")
    expires_in = tokens.get("expires_in")
    expires = None
    if expires_in:
        expires = datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))
    cur.execute(
        """
        UPDATE tbl_ml_import_sessao
           SET access_token_enc = %s,
               refresh_token_enc = %s,
               token_expires_em = %s,
               ml_user_id = %s,
               ml_conta_info = %s::jsonb,
               status = 'conectado',
               conectado_em = COALESCE(conectado_em, %s),
               oauth_state = NULL,
               atualizado_em = %s
         WHERE id = %s
        """,
        (
            criptografar_token(access),
            criptografar_token(refresh),
            expires,
            int(ml_user) if ml_user else None,
            json.dumps(conta or {}, ensure_ascii=False),
            agora_utc(),
            agora_utc(),
            int(id_sessao),
        ),
    )
    cur.execute(
        """
        UPDATE tbl_ml_import_convite
           SET usado_em = COALESCE(usado_em, %s)
         WHERE id = (SELECT id_convite FROM tbl_ml_import_sessao WHERE id = %s)
        """,
        (agora_utc(), int(id_sessao)),
    )


def carregar_access_token(cur, id_sessao: int) -> str:
    cur.execute(
        """
        SELECT access_token_enc, status
          FROM tbl_ml_import_sessao
         WHERE id = %s
        """,
        (int(id_sessao),),
    )
    row = cur.fetchone()
    if not row or row[1] not in {"conectado", "importando"}:
        raise RuntimeError("Sessão Mercado Livre desconectada. Abra o link e conecte de novo.")
    access = descriptografar_token(row[0] or "") if row[0] else ""
    if not access:
        raise RuntimeError("Token Mercado Livre ausente. Conecte novamente.")
    return access


def desconectar_sessao(cur, id_sessao: int | None = None, id_convite: int | None = None) -> None:
    """Encerra só sessões com token (conectado/importando). Não mata OAuth pendente."""
    if id_sessao:
        cur.execute(
            """
            UPDATE tbl_ml_import_sessao
               SET access_token_enc = NULL,
                   refresh_token_enc = NULL,
                   oauth_state = NULL,
                   status = 'encerrado',
                   desconectado_em = %s,
                   atualizado_em = %s
             WHERE id = %s AND status IN ('conectado', 'importando')
            """,
            (agora_utc(), agora_utc(), int(id_sessao)),
        )
        return
    if id_convite:
        cur.execute(
            """
            UPDATE tbl_ml_import_sessao
               SET access_token_enc = NULL,
                   refresh_token_enc = NULL,
                   oauth_state = NULL,
                   status = 'encerrado',
                   desconectado_em = %s,
                   atualizado_em = %s
             WHERE id_convite = %s AND status IN ('conectado', 'importando')
            """,
            (agora_utc(), agora_utc(), int(id_convite)),
        )


def marcar_importando(cur, id_sessao: int, id_lote: int | None) -> None:
    cur.execute(
        """
        UPDATE tbl_ml_import_sessao
           SET status = 'importando', id_lote = COALESCE(%s, id_lote), atualizado_em = %s
         WHERE id = %s AND status IN ('conectado', 'importando')
        """,
        (id_lote, agora_utc(), int(id_sessao)),
    )


def voltar_conectado(cur, id_sessao: int) -> None:
    cur.execute(
        """
        UPDATE tbl_ml_import_sessao
           SET status = 'conectado', atualizado_em = %s
         WHERE id = %s AND status = 'importando'
           AND access_token_enc IS NOT NULL
        """,
        (agora_utc(), int(id_sessao)),
    )


def revogar_convite(cur, id_convite: int, id_tenant: int) -> bool:
    cur.execute(
        """
        UPDATE tbl_ml_import_convite
           SET revogado_em = COALESCE(revogado_em, %s)
         WHERE id = %s AND id_tenant = %s AND revogado_em IS NULL
        """,
        (agora_utc(), int(id_convite), int(id_tenant)),
    )
    ok = cur.rowcount > 0
    # Revogar encerra qualquer sessão ativa (inclui OAuth pendente)
    cur.execute(
        """
        UPDATE tbl_ml_import_sessao
           SET access_token_enc = NULL,
               refresh_token_enc = NULL,
               oauth_state = NULL,
               status = 'encerrado',
               desconectado_em = %s,
               atualizado_em = %s
         WHERE id_convite = %s AND status <> 'encerrado'
        """,
        (agora_utc(), agora_utc(), int(id_convite)),
    )
    return ok


def listar_convites_tenant(cur, id_tenant: int, limite: int = 20) -> list[dict[str, Any]]:
    if not tabelas_ok(cur):
        return []
    cur.execute(
        """
        SELECT c.id, c.token_hint, c.valido_ate, c.usado_em, c.revogado_em, c.criado_em,
               s.status, s.ml_user_id, s.ml_conta_info
          FROM tbl_ml_import_convite c
          LEFT JOIN LATERAL (
            SELECT status, ml_user_id, ml_conta_info
              FROM tbl_ml_import_sessao
             WHERE id_convite = c.id
             ORDER BY id DESC
             LIMIT 1
          ) s ON TRUE
         WHERE c.id_tenant = %s
         ORDER BY c.criado_em DESC
         LIMIT %s
        """,
        (int(id_tenant), int(limite)),
    )
    agora = datetime.now(timezone.utc)
    out = []
    for row in cur.fetchall() or []:
        ate = row[2]
        if ate and getattr(ate, "tzinfo", None) is None:
            ate = ate.replace(tzinfo=timezone.utc)
        out.append(
            {
                "id": int(row[0]),
                "token_hint": row[1] or "",
                "valido_ate": ate.isoformat() if ate else None,
                "usado_em": row[3].isoformat() if row[3] else None,
                "revogado": row[4] is not None,
                "expirado": bool(ate and ate < agora),
                "criado_em": row[5].isoformat() if row[5] else None,
                "status_sessao": row[6] or "pendente",
                "ml_user_id": int(row[7]) if row[7] else None,
                "conta": row[8] if isinstance(row[8], dict) else {},
            }
        )
    return out


def preparar_oauth_sessao(cur, id_convite: int, id_sessao: int | None, state: str) -> int:
    """Garante sessão ativa com oauth_state; limpa tokens anteriores."""
    if id_sessao:
        cur.execute(
            """
            UPDATE tbl_ml_import_sessao
               SET access_token_enc = NULL,
                   refresh_token_enc = NULL,
                   token_expires_em = NULL,
                   ml_user_id = NULL,
                   ml_conta_info = NULL,
                   status = 'pendente',
                   oauth_state = %s,
                   desconectado_em = NULL,
                   atualizado_em = %s
             WHERE id = %s AND id_convite = %s
               AND status IN ('pendente', 'conectado', 'importando')
            """,
            (state, agora_utc(), int(id_sessao), int(id_convite)),
        )
        if cur.rowcount:
            return int(id_sessao)
    cur.execute(
        """
        INSERT INTO tbl_ml_import_sessao (id_convite, status, oauth_state)
        VALUES (%s, 'pendente', %s)
        RETURNING id
        """,
        (int(id_convite), state),
    )
    return int(cur.fetchone()[0])
