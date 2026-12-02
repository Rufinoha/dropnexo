import json
import urllib.request

url = "https://dropnexo.com.br/configuracoes/assinaturas-faturamento/migrar-boleto-oneshot"
req = urllib.request.Request(
    url,
    data=json.dumps({"dry_run": True}).encode("utf-8"),
    headers={
        "Content-Type": "application/json",
        "Accept": "application/json",
    },
    method="POST",
)
try:
    with urllib.request.urlopen(req, timeout=60) as resp:
        body = resp.read().decode("utf-8", errors="replace")
        print("status", resp.status)
        print(body[:2000])
except Exception as e:
    print("error", type(e).__name__, e)
    if hasattr(e, "code"):
        print("code", e.code)
    if hasattr(e, "read"):
        print(e.read().decode("utf-8", errors="replace")[:2000])
