"""Valida cutover boleto oneshot: Efí × DropNexo."""
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from api.efi.efi import efi_disponivel
from global_utils import Var_ConectarBanco
from sistema.financeiro.cobranca import (
    coletar_assinaturas_efi,
    garantir_colunas_assinatura,
    inventario_cobranca_gaps,
    migrar_boletos_para_oneshot,
)


def main() -> None:
    print("efi_disponivel:", efi_disponivel())
    conn = Var_ConectarBanco()
    try:
        cur = conn.cursor()
        garantir_colunas_assinatura(cur)
        conn.commit()

        print("\n=== LOGS migrar_boleto_oneshot (últimos 30) ===")
        cur.execute(
            """
            SELECT id, id_tenant, ok, criado_em, LEFT(COALESCE(response_resumo::text,''), 180)
            FROM tbl_efi_log
            WHERE operacao = 'migrar_boleto_oneshot'
            ORDER BY id DESC
            LIMIT 30
            """
        )
        rows = cur.fetchall()
        if not rows:
            print("(nenhum log — executar provavelmente não chegou a gravar)")
        for r in rows:
            print(f"#{r[0]} tenant={r[1]} ok={r[2]} em={r[3]} | {r[4]}")

        print("\n=== TENANTS com migrado_boleto_oneshot / sub Efí ===")
        cur.execute(
            """
            SELECT t.id, COALESCE(t.nome_fantasia, t.nome, ''), t.plano,
                   tc.forma_pagamento, tc.efi_subscription_id, tc.assinatura_status,
                   tc.dia_vencimento, tc.migrado_boleto_oneshot
            FROM tbl_tenant t
            JOIN tbl_tenant_cobranca tc ON tc.id_tenant = t.id
            WHERE t.plano IN ('professional', 'scale', 'enterprise')
            ORDER BY t.id
            """
        )
        for r in cur.fetchall():
            print(
                f"#{r[0]} {str(r[1])[:35]!r} plano={r[2]} forma={r[3]} "
                f"sub={r[4] or '-'} st={r[5] or '-'} dia={r[6]} migrado={r[7]}"
            )

        if not efi_disponivel():
            print("\n(Efí indisponível neste .env — inventário Efí pode falhar)")
            return

        print("\n=== DRY-RUN atual (o que ainda faltaria migrar) ===")
        dry = migrar_boletos_para_oneshot(cur, dry_run=True)
        conn.rollback()
        print("previstos:", dry.get("previstos"))
        for it in dry.get("itens") or []:
            print(
                f"  #{it['id_tenant']} {it.get('nome','')[:30]!r} sub={it.get('efi_subscription_id')} "
                f"cancelar={it.get('cancelar_sub')} emitir_agora={it.get('emitir_agora')}"
            )
        for e in dry.get("erros") or []:
            print("  ERR", e)

        print("\n=== INVENTARIO EFI (resumo) ===")
        inv = inventario_cobranca_gaps(cur)
        for k, v in (inv.get("contagem") or {}).items():
            print(f"  {k}: {v}")
        print("list_erros:", inv.get("list_erros") or [])
        acao = [
            i
            for i in (inv.get("itens") or [])
            if i.get("acao_sugerida") not in (None, "nenhuma")
        ]
        print(f"itens com ação: {len(acao)}")
        for i in acao[:40]:
            print(
                f"  sub={i.get('efi_subscription_id')} forma_efi={i.get('forma_efi')} "
                f"#{i.get('id_tenant')} {str(i.get('nome') or '')[:28]!r} → {i.get('acao_sugerida')}"
            )
    finally:
        conn.close()


if __name__ == "__main__":
    main()
