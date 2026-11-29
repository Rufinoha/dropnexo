# Integração HubSupport (DropNexo)

Cliente HTTP: `api/hubsupport/hubsupport_client.py`  
Regras de negócio: `api/hubsupport/hubsupport_service.py`  
UI: Central de Chamados (`sistema/demandas/`).

## Respostas (interações)

`POST …/chamados/<ref>/interacoes`

| Quem responde | JSON enviado |
|---------------|--------------|
| Cliente final (vendedor/comprador) | `{ "corpo" }` — HubSupport grava como **cliente** |
| Operador de suporte (`_operador_suporte`, ex. Trova Drop) | `{ "corpo", "papel": "suporte", "autor_nome": "<nome_suporte>", "proximo_status": "aguardando_cliente" }` — HubSupport exibe **Nome · Dropnexo** e deixa o chamado aguardando cliente |

`autor_nome` usa `nome_suporte_tenant` (configuração de comissão do tenant; fallback `Suporte DropNexo`).

### Deduplicação no webhook

Ao responder, o DropNexo grava a bolha local com o `interacao_id` devolvido pelo HubSupport.  
O evento `chamado.interacao.criada` (papel `agente` ou `suporte`) chama `_append_interacao_cache`, que **atualiza** a linha existente com o mesmo `interacao_id` — não cria mensagem duplicada. Interações com `tipo_autor=cliente` no webhook são ignoradas (já vieram da origem local).

## Encaminhar N2 (H74)

Disponível **somente** para operador de suporte, na ficha do chamado.

1. `GET …/meta` — perguntas do nível N2 (cache ~60s no cliente).
2. UI: botão **Encaminhar para a H74 (N2)** → três campos obrigatórios (até 500 chars) + perguntas do meta.
3. `POST /api/demandas/encaminhar-n2/<ref>` → `POST …/chamados/<ref>/nivel` com `{ nivel: "N2", pediu, feito, falta, respostas?, autor_nome }`.
4. Só após sucesso: log de API + linha **interna** no cache (`tipo_autor=interno`, texto `Encaminhado à H74 (N2): …`). Cliente final **não** vê o botão nem essa linha.
5. Selo **Com a H74 (N2)** usa o `nivel` devolvido pelo HubSupport no detalhe (não um flag local). Com N2/N3 o botão some.

Erro 400/422/5xx do HubSupport: a API devolve a `message` do HubSupport; **nada** é gravado no cache local.

## Status locais relevantes

- Resposta do operador → `aguardando_cliente`
- Resposta do cliente (após atendimento) → `aguardando_suporte`
- Fechado / cancelado → sem resposta / sem N2
