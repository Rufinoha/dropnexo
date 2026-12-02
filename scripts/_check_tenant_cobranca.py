from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from api.efi.efi import efi_disponivel
from global_utils import Var_ConectarBanco

print("efi_disponivel:", efi_disponivel())
conn = Var_ConectarBanco()
cur = conn.cursor()
cur.execute(
    """
    SELECT id_tenant, forma_pagamento, dia_vencimento, efi_subscription_id,
           assinatura_status, migrado_boleto_oneshot
    FROM tbl_tenant_cobranca
    WHERE id_tenant = 1
    """
)
print("tc:", cur.fetchone())
cur.execute(
    """
    SELECT id, status, referencia, vencimento_em, efi_charge_id
    FROM tbl_fatura
    WHERE id_tenant = 1
    ORDER BY id DESC
    LIMIT 5
    """
)
print("faturas:", cur.fetchall())
conn.close()
