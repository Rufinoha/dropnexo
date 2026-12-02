"""Executa migração boleto oneshot (grava no banco)."""
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
except Exception:
    pass

from global_utils import Var_ConectarBanco
from sistema.financeiro.cobranca import garantir_colunas_assinatura, migrar_boletos_para_oneshot


def main() -> None:
    conn = Var_ConectarBanco()
    try:
        cur = conn.cursor()
        garantir_colunas_assinatura(cur)
        out = migrar_boletos_para_oneshot(cur, dry_run=False)
        conn.commit()
        print("ok:", out.get("ok"))
        print("dry_run:", out.get("dry_run"))
        print("previstos:", out.get("previstos"))
        print("migrados:", out.get("migrados"))
        for it in out.get("itens") or []:
            print(
                f"#{it['id_tenant']} dia={it['dia_vencimento']} venc={it['proximo_vencimento']} "
                f"emissao={it['proxima_emissao']} cancelar_sub={it['cancelar_sub']} "
                f"emitir_agora={it['emitir_agora']} sub={it['efi_subscription_id'] or '-'}"
            )
        errs = out.get("erros") or []
        if errs:
            print("ERROS:")
            for e in errs:
                print(f"  #{e.get('id_tenant')}: {e.get('erro')}")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
