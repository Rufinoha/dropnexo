(function () {
  const container = document.getElementById("config-container");
  if (!container) return;

  const cards = [
    {
      titulo: "Status de integração",
      texto: "Amarração padrão DropNexo ↔ Bling / ML / … (tabela global). Manutenção só desenvolvedor.",
      rota: "/configuracoes/integracao-status-padrao",
      iconeTech: "checklist",
    },
    {
      titulo: "Status do pedido",
      texto: "Escolhe um tenant e um pedido e altera o status, com estoque, pagamento e histórico. Sem canal e sem e-mail.",
      rota: "/configuracoes/status-pedido",
      iconeTech: "checklist",
    },
    {
      titulo: "Manutenção de tenant",
      texto: "Corrigir tipo (vendedor / fornecedor / híbrido), plano, ativo e dados básicos — só desenvolvedor.",
      rota: "/configuracoes/manutencao-tenant",
      iconeTech: "configuracoes",
    },
    {
      titulo: "Baixa de comissões",
      texto: "Fila dos fechamentos aguardando depósito, com a nota fiscal e a baixa do pagamento.",
      rota: "/configuracoes/comissoes-baixa",
      iconeTech: "shopping-bag",
    },
    {
      titulo: "Mala direta",
      texto: "Disparo de e-mail para tenants (vendedor/fornecedor), com dashboard de aberturas e erros via Brevo.",
      rota: "/configuracoes/mala-direta",
      iconeTech: "novidades",
    },
    {
      titulo: "Cupom de Desconto",
      texto: "Crie cupons com validade, % ou valor fixo, limite de usos e vínculo a mensal, semestral ou anual.",
      rota: "/configuracoes/cupons-desconto",
      iconeTech: "shopping-bag",
    },
    {
      titulo: "Assinaturas e faturamento",
      texto: "Assinantes ativos (MRR), inadimplência, cobranças em aberto e faturado × pago por mês/ano.",
      rota: "/configuracoes/assinaturas-faturamento",
      iconeTech: "shopping-bag",
    },
    {
      titulo: "HubSupport",
      texto: "Chave de API, URL do webhook e diagnóstico da Central de Chamados (chamados de suporte).",
      rota: "/configuracoes/hubsupport",
      iconeTech: "life-buoy",
    },
    {
      titulo: "Link Mercado Livre",
      texto: "Gera link temporário para o fornecedor autenticar no ML e importar anúncios (pais+filhos+fotos) ao catálogo.",
      rota: "/configuracoes/link-mercado-livre",
      iconeTech: "shopping-bag",
    },
    {
      titulo: "Hub H74",
      texto: "URL e tokens NF-e/NFS-e (H74). Credenciais criptografadas no banco, com fallback do .env. Ambiente fica em NFS-e → Parâmetros.",
      rota: "/configuracoes/hub-h74",
      iconeTech: "nf_hub",
    },
    {
      titulo: "API Externa",
      texto: "Liberar por tenant o card de integração com API do fornecedor (produtos, estoque, webhook e documentação).",
      rota: "/configuracoes/api-externa",
      iconeTech: "checklist",
    },
    {
      titulo: "API do Assistente",
      texto: "Token dn_assist_… para o assistente de IA acompanhar fornecedores (fase, contatos e saúde). Só desenvolvedor.",
      rota: "/configuracoes/assistente",
      iconeTech: "life-buoy",
    },
    {
      titulo: "Tarefas secundárias",
      texto: "Jobs agendados da plataforma (ex.: cache semanal de categorias do Mercado Livre) com status e log.",
      rota: "/configuracoes/tarefas-secundarias",
      iconeTech: "checklist",
    },
    {
      titulo: "Fornecedores na plataforma",
      texto: "Cadastro PJ, ativação e depósitos dos tenants fornecedor (somente desenvolvedor).",
      rota: "/configuracoes/fornecedores-plataforma",
      iconeTech: "fornecedores",
    },
    {
      titulo: "Segmentos",
      texto: "Nichos oficiais da plataforma (Moda, Calçados, Joias…). Fornecedores só escolhem os que atendem.",
      rota: "/configuracoes/segmentos-plataforma",
      iconeTech: "configuracoes",
    },
    {
      titulo: "Testes de integração",
      texto: "Homologação e validação técnica de ERPs e APIs antes de solicitar aprovação nos parceiros.",
      rota: "/configuracoes/testes-integracao",
      iconeTech: "checklist",
    },
    {
      titulo: "Usuários",
      texto: "Gerencie contas e permissões do sistema.",
      rota: "/configuracoes/usuarios",
      iconeTech: "favorecidos",
    },
    {
      titulo: "Perfil de Usuário",
      texto: "Gerencie os menus de cada perfil de acesso.",
      rota: "/configuracoes/perfis",
      iconeTech: "nivel_acesso",
    },
    {
      titulo: "Marktplace",
      texto: "Cadastre add-ons, armazenamento e treinamentos exibidos na vitrine da plataforma.",
      rota: "/configuracoes/marktplace-produtos",
      iconeTech: "shopping-bag",
    },
    {
      titulo: "Novidades",
      texto: "Publique avisos do sistema no sino. Escolha vendedor, fornecedor ou os dois, e um link para abrir uma página.",
      rota: "/configuracoes/novidades",
      iconeTech: "novidades",
    },
    {
      titulo: "Itens de Menu",
      texto: "Configure os menus e submenus do sistema.",
      rota: "/configuracoes/itens-menu",
      iconeTech: "configuracoes",
    },
  ];

  const gerarIcone = (chave) =>
    (window.Util && typeof window.Util.gerarIconeTech === "function"
      ? window.Util.gerarIconeTech(chave || "configuracoes")
      : "") || "";

  container.innerHTML = cards
    .map(
      (card) => `
    <article class="Cl_CardItem" role="button" tabindex="0" data-rota="${card.rota || ""}">
      <div class="card-topo">
        ${gerarIcone(card.iconeTech)}
        <span class="card-titulo">${card.titulo}</span>
      </div>
      <p class="card-texto">${card.texto}</p>
    </article>`
    )
    .join("");

  const abrirCard = (el) => {
    if (!el) return;
    const rota = el.getAttribute("data-rota");
    if (rota) window.location.href = rota;
  };

  container.addEventListener("click", (e) => {
    abrirCard(e.target.closest(".Cl_CardItem"));
  });

  container.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const el = e.target.closest(".Cl_CardItem");
    if (!el) return;
    e.preventDefault();
    abrirCard(el);
  });
})();
