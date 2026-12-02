"""Dry-run inventário + migração boleto oneshot (somente leitura / rollback)."""
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
except Exception:
    pass

from global_utils import Var_ConectarBanco
from sistema.financeiro.cobranca import (
    garantir_colunas_assinatura,
    inventario_cobranca_gaps,
    migrar_boletos_para_oneshot,
)


def main() -> None:
    conn = Var_ConectarBanco()
    try:
        cur = conn.cursor()
        garantir_colunas_assinatura(cur)
        conn.commit()

        inv = inventario_cobranca_gaps(cur)
        print("=== CONTAGEM ===")
        for k, v in inv["contagem"].items():
            print(f"{k}: {v}")

        print("\n=== ACOES (fora ok_*) ===")
        for it in inv["itens"]:
            if it["classe"] in ("ok_cartao", "ok_boleto_local"):
                continue
            nome = (it["nome"] or "")[:40]
            print(
                f"#{it['id_tenant']} {nome!r} plano={it['plano']} "
                f"forma={it['forma_pagamento']} classe={it['classe']} "
                f"acao={it['acao_sugerida']} sub={it['efi_subscription_id'] or '-'} "
                f"dia={it['dia_vencimento']}"
            )

        dry = migrar_boletos_para_oneshot(cur, dry_run=True)
        conn.rollback()
        print("\n=== MIGRAR BOLETO DRY-RUN ===")
        print("previstos:", dry["previstos"])
        for it in dry["itens"]:
            print(
                f"#{it['id_tenant']} forma={it['forma_atual']}->boleto "
                f"dia={it['dia_vencimento']} venc={it['proximo_vencimento']} "
                f"emissao={it['proxima_emissao']} cancelar_sub={it['cancelar_sub']} "
                f"emitir_agora={it['emitir_agora']} sub={it['efi_subscription_id'] or '-'}"
            )
    finally:
        conn.close()


if __name__ == "__main__":
    main()
