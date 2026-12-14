---
name: aws-finops-audit
description: Análise FinOps somente leitura das contas AWS DEV, HML, PRD e TOOLS (desperdício, dimensionamento, EKS, Savings Plans, EOL, rede, tags, orçamento por produto) com relatório HTML fixo e histórico de correções entre coletas. Use para reduzir custo na AWS.
---

# Análise FinOps AWS (coleta por conta, relatório do parque, histórico entre coletas)

A skill avalia **todos** os recursos das contas do produto com olhar de FinOps e entrega uma **página HTML interativa**
(autocontida, offline, tema claro e escuro, US$ e R$) gerada sempre do mesmo template. Um **histórico** em git confirma
sozinho, a cada coleta, o que foi corrigido na AWS, mesmo quando ninguém marcou no relatório.

```
1. collect.py      coleta somente leitura de UMA conta (boto3, todas as regiões, Cost Explorer, CloudWatch, Container Insights, tags)
2. analyze.py      regras FinOps com análise técnica e "Como aplicar", economia sem dupla contagem, digest compacto
3. análise         valida e prioriza, aprofunda, cobre serviços sem regra, revalida EOL, Well-Architected, FinOps, resumo
4. ledger.py       atualiza historico/ledger.json: novos, confirmados pela coleta, reabertos, marcações das pessoas
5. build_report.py página fixa com config/ (orçamento por produto, câmbio, política de tags) e o histórico
```

Mapa do projeto para quem mantém a skill: `AGENTS.md`, depois `docs/ARCHITECTURE.md`.

## Regras inegociáveis

1. **Somente leitura.** Na AWS use só `describe-*`, `list-*`, `get-*`, `batch-get-*` e `sts get-caller-identity`. Nunca crie,
   altere, pare ou apague nada, nem em DEV. Credenciais de admin temporário de GMUD **não** servem para a análise.
   Correções viram recomendação com via de execução (IaC ou pipeline, GMUD, Manual) e comandos em "Como aplicar".
2. **Uma conta por coleta, com confirmação.** Antes de coletar rode `aws sts get-caller-identity --profile <P>` e mostre conta,
   ARN e o ambiente que vai atribuir. Conta inesperada: pare.
3. **Nunca exponha segredos nem dados.** Nada de `GetSecretValue`, `GetParameter --with-decryption`, objetos S3, itens de banco.
   Os scripts guardam só nomes de variáveis. Não cole credenciais no chat.
4. **A saída é sensível.** `finops-out/`, o HTML e o repositório do histórico têm o mapa de custos. Mantenha privados e não
   publique o HTML sem autorização.
5. **Não invente.** EOL, preços e economias precisam de fonte (API, Cost Explorer, Compute Optimizer, documentação oficial,
   tabela da skill). Na dúvida, escreva "verificar" e baixe a confiança.
6. **Formato fixo.** A página sai **sempre** de `scripts/build_report.py` com `assets/report_template.html` (SHA-256 conferido).
   Não crie HTML, dashboard ou planilha próprios. A etapa 3 só grava **dados** em `<execução>/ai/`.
7. **Escrita do relatório.** Siga `docs/WRITING.md` (13 regras contra sinais de texto gerado por IA). Sem "time global", sem a
   palavra "IA" em textos exibidos, sem "&" em nomes, sem travessão. `validate_ai.py` recusa o que fugir disso.

## Contexto do parque

Leia `references/account-context.md` antes da etapa 3. Resumo: **DEV** tem muitos autores (ociosos, órfãos, agendamento, Spot,
TTL); **HML** é controlada por pipeline (agendamento, Spot, ensaio das GMUDs); **PRD** é somente leitura e muda por pipeline ou
GMUD (compromissos, dimensionamento com evidência, rede, versões e Extended Support; recomendação cabe numa GMUD); **TOOLS** é o
legado do CodePipeline central (avalie o descomissionamento). Compras de Savings Plans e RIs também são executadas pela equipe.

## Pré-requisitos

- `python3 --version` (3.9+) e `python3 -c "import boto3"`.
- Um profile por conta com `ReadOnlyAccess` (ou `ViewOnlyAccess`) mais `scripts/iam-policy-finops.json`. Detalhes em
  `references/permissions.md`.
- Cost Explorer cobra US$ 0,01 por requisição; a coleta faz cerca de 30 por conta. `--skip cost_explorer` desliga.
- Configuração da equipe em `config/` (modelos em `assets/config-exemplo/`, explicação em `docs/CONFIG.md`):
  `orcamento.json` (produtos, contas, orçamento, câmbio fixo, meta de economia, metas dos indicadores) e
  `politica-tags.json` (chaves obrigatórias, meta, chaves de alocação, compartilhado).
- Histórico: repositório git privado com `historico/` e `config/`. Sem ele a skill funciona, mas não confirma correções.

## Etapa 1: coleta

```bash
python3 <skill>/scripts/collect.py --profile <PROFILE> --ambiente PRD --out ./finops-out --politica-tags config/politica-tags.json
```
Opções: `--regions`, `--alias`, `--metric-days 14`, `--cost-months 6`, `--tag-keys squad,centro-custo`, `--only`, `--skip`.
Leia `meta.json` → `errors`; permissão negada vira lacuna no relatório. Repita por profile para o parque inteiro.

## Etapa 2: regras

```bash
python3 <skill>/scripts/analyze.py <execução> --expected-regions sa-east-1,us-east-1
```
Gera `findings.json` (cada item com `analysis` e `implementation`), `versions.json`, `costs.json` (com previsão, custo por tag,
semana por serviço, recursos mais caros), `commitments.json`, `workloads.json` (capacidade EKS e uso ECS), `tags.json` (recursos
com e sem tags), `resources.json` (base do histórico), `coverage.json`, `wa_auto.json`, `finops_auto.json` e `llm_digest.md`.
Cobertura: `references/service-checklist.md`. O que entra e o que não entra no scan: `references/rules-matrix.md`.

## Etapa 3: análise aprofundada

Leia **apenas** o `llm_digest.md` de cada conta e consulte os brutos de forma pontual (`jq` num recurso). Grave em
`<execução>/ai/` nos formatos de `references/ai-output-schemas.md` (modelos em `examples/ai/`):

1. **Validar e aprofundar** os achados CRITICAL e HIGH → `ai_annotations.json` (prioridade, criticidade, falso positivo,
   `analysis`, `recommendation` e `implementation` mais precisos, título como ação).
2. **Ir além da lista:** cada serviço com gasto e sem regra (seção "Serviços com custo e SEM regra dedicada") → `ai_findings.json`,
   com id `AI-<TEMA>-<sha1(conta|região|tema|recursos)[:8]>` estável entre execuções.
3. **EKS:** com Container Insights, confira requests contra uso por namespace; sem ele, recomende ligar. Leitura no cluster
   (`kubectl get`, `kubectl top`) só se o usuário pedir e com credencial de leitura.
4. **Versões e EOL** com fonte oficial → `ai_versions.json`. 5. **Rede**: arquitetura mais barata → `ai_findings.json`.
6. **Well-Architected** COST01 a COST11 → `well_architected.json`. 7. **FinOps Framework** → `finops_maturity.json`.
8. **Resumo executivo** por conta (`executive_summary.md`, até 400 palavras) e um consolidado fora das execuções.

Como escrever: `analysis` diz o que foi verificado, com números; `recommendation` diz recurso, de, para, quantidade, valor e
prazo ("Contratar Compute Savings Plan de US$ 6,90/h por 1 ano, início em 17/01/2027, para as 12 m5.2xlarge do ng-core");
`implementation` traz comandos e Terraform para a equipe aplicar. Depois rode `python3 <skill>/scripts/validate_ai.py <execuções>`
até passar.

## Etapa 4: histórico

```bash
python3 <skill>/scripts/ledger.py atualizar --historico historico/ledger.json --config config/ \
        --marcacoes historico/marcacoes/ <execução1> <execução2> ...
```
Regras de estado em `docs/LEDGER.md`: item que sumiu porque o recurso foi removido ou a configuração mudou vira **confirmado**,
com a economia; item que volta vira **reaberto**; marcação no HTML deixa o item **aguardando a coleta**; marcação que a coleta
desmente volta para a fila. Itens da análise aprofundada só fecham com marcação. Nunca edite `ledger.json` à mão.

## Etapa 5: relatório

```bash
python3 <skill>/scripts/build_report.py <execuções> --config config/ --historico historico/ledger.json \
        --out relatorio-finops.html --title "FinOps AWS" --subtitle "Produto Pagamentos" --summary resumo-consolidado.md \
        [--carry-from relatorio-finops.html]
```
Páginas: Resumo, Ações, Semana, Fechamento do mês, Histórico, Custos, Alocação, Tags, Jornada, EKS e ECS, Compromissos,
Transferência de dados, Versões e EOL, Well-Architected, FinOps Framework, Cobertura e método, Orçamento e câmbio. Todo bloco
tem "?". O HTML tem nome fixo e é só uma vista: pode ser regerado a cada coleta sem perder nada. `--carry-from` leva jornadas,
notas e ajustes locais. Relatório gerencial do mês: `ledger.py relatorio --mes AAAA-MM --csv ... --md ...`.

## Coleta agendada

Modelos em `assets/pipeline/` (GitHub Actions e CodeBuild) rodam as etapas 1, 2, 4 e 5 toda semana com uma role somente
leitura por conta e fazem commit de `historico/`. A etapa 3 roda quando alguém pede, numa sessão com o modelo. Detalhes e
permissões em `docs/LEDGER.md`.

## Entrega ao usuário

Informe o caminho do HTML e, no chat: gasto do último mês contra o orçamento, economia aberta e confirmada, previsão do mês,
as 5 maiores ações, o que vai por GMUD, o que a coleta confirmou desde a anterior e as lacunas de cobertura. Lembre que marcar
no HTML e salvar (ou exportar as marcações para `historico/marcacoes/`) é o que leva o trabalho da equipe para o histórico.

## Demo com dados fictícios

`python3 <skill>/scripts/demo/gerar_demo.py` roda o pipeline inteiro offline (boto3 falso, parque fictício de 4 contas, histórico
de quatro coletas, orçamento e política de exemplo) e regrava `examples/demo-relatorio-finops-aws.html`.
`python3 <skill>/tests/run_checks.py --browser` valida tudo.

## Divisão de modelos

Etapas 1, 2, 4 e 5 são scripts (qualquer modelo só executa). A etapa 3 pede o modelo mais forte disponível; em Claude Code,
rode-a numa sessão separada com o "Prompt 2" de `PROMPT.md`.

## Referências

- `references/account-context.md`, `references/service-checklist.md`, `references/rules-matrix.md`
- `references/eol-lifecycle.md`, `references/pricing-notes.md`, `references/severity-rubric.md`
- `references/well-architected-cost.md`, `references/finops-framework.md`, `references/ai-output-schemas.md`
- `references/permissions.md` e `scripts/iam-policy-finops.json`
- `docs/`: arquitetura, interface, histórico, configuração, escrita, regras, glossário, decisões e testes
