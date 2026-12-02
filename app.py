"""DropNexo — bootstrap Flask: dotenv, app, registro de APIs e módulos."""
from __future__ import annotations

import importlib
import os
from datetime import date, datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, request
from flask.json.provider import DefaultJSONProvider

from global_utils import init_app as global_init
from global_utils import is_modo_producao, registrar_templates_modulos
from sistema.acesso.srotas import init_app as acesso_init

load_dotenv()

ROOT = Path(__file__).resolve().parent


class DNJSONProvider(DefaultJSONProvider):
    def default(self, o):
        if isinstance(o, date) and not isinstance(o, datetime):
            return o.isoformat()
        if isinstance(o, datetime):
            if o.tzinfo is None:
                o = o.replace(tzinfo=timezone.utc)
            return o.isoformat()
        return super().default(o)


def registrar_srotas(app: Flask, *pastas: str) -> None:
    """Descobre srotas_*.py com init_app (padrão Flask / DropNexo)."""
    for pasta in pastas:
        base = ROOT / pasta
        if not base.is_dir():
            continue
        for arquivo in sorted(base.rglob("srotas_*.py")):
            mod_name = ".".join(arquivo.relative_to(ROOT).with_suffix("").parts)
            mod = importlib.import_module(mod_name)
            init = getattr(mod, "init_app", None)
            if callable(init):
                init(app)


app = Flask(__name__)
app.json = DNJSONProvider(app)
app.secret_key = os.getenv("SECRET_KEY", "troque-esta-chave-no-env")
app.config["SESSION_COOKIE_NAME"] = os.getenv("SESSION_COOKIE_NAME", "dropnexo_session")


@app.after_request
def _cache_static_imge(resp):
    """Thumbs/full locais: cache longo no browser (lista deixa de rebaixar a cada F5)."""
    if (request.path or "").startswith("/static/imge/") and resp.status_code == 200:
        resp.headers["Cache-Control"] = "public, max-age=604800"
    return resp


# Ordem: auth/shell → globais → integrações (api/) → módulos de negócio
acesso_init(app)
global_init(app)
registrar_srotas(app, "api")
registrar_srotas(app, "fornecedor", "vendedor", "armazem", "sistema")
registrar_templates_modulos(app)


if __name__ == "__main__":
    modo_producao = is_modo_producao()
    porta = int(os.getenv("PORTA", "5260"))
    app.run(
        host="0.0.0.0" if modo_producao else "127.0.0.1",
        port=porta,
        debug=not modo_producao,
        use_reloader=False,
    )
