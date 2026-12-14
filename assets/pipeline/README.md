# Coleta agendada

Modelos para rodar as etapas 1, 2, 4 e 5 toda semana. Copie para o repositório privado da equipe (o mesmo de `config/` e
`historico/`) e ajuste contas, roles e regiões.

Requisitos:

- Uma role **somente leitura** em cada conta (`ReadOnlyAccess` mais `scripts/iam-policy-finops.json` da skill), que o pipeline
  assume por OIDC (GitHub) ou pela role do projeto (CodeBuild). Nenhuma permissão de escrita na AWS.
- Escrita apenas no repositório, para o commit de `historico/` e `relatorios/`.
- A skill copiada ou como submódulo em `skill/`.

O pipeline não roda a etapa 3 (análise aprofundada). Quando alguém quiser, rode-a numa sessão com o modelo e gere o relatório
de novo com `--historico`. Itens da análise aprofundada continuam abertos no histórico até alguém marcar.

Os relatórios têm o mapa de custo do parque: mantenha o repositório privado e não publique o HTML.
