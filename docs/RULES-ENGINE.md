# Motor de regras: como adicionar ou ajustar uma regra

## Anatomia de um achado

```python
self.add(
    "EC2-IDLE-CPU",                 # rule_id: MAIÚSCULAS-COM-HÍFEN, único
    "idle",                         # category (enum)
    "EC2",                          # service (nome curto do GLOSSARY)
    f"Desligar {nm} ({itype}): CPU máxima de {cpu:.1f}% em 14 dias",   # title: começa pela ação, cita o recurso
    r,                              # região ("global" para itens de conta)
    [{"id": iid, "name": nm, "detail": f"{itype}, CPU máx {cpu:.1f}%"}],
    desc="Problema: o que está errado e por que custa.",
    analysis="O que foi verificado: métrica, janela, idade (LaunchTime), custo atual e fonte do preço.",
    rec="Ação técnica específica: recurso, de → para, quantidade, valor, prazo.",
    steps=["passo 1", "passo 2"],   # opcional
    savings=cost * 1.0,             # economia mensal (None se não houver)
    cost=cost,                      # custo mensal atual do item
    avoid=None,                     # custo evitável (ainda não está na fatura)
    conf="MEDIUM", effort="LOW", risk="LOW",
    base="MEDIUM", min_sev=None,    # piso de criticidade por risco
    iac=has_iac_tags,               # influencia execution_path
    scope=None,                     # "account" para itens de conta (vira manual/gmud)
    waf=["COST04-BP03"], finops=["Usage Optimization"], docs=[DOC["..."]],
    pricing_source="referencia",    # referencia | tabela AWS | cost explorer | compute optimizer
)
```

O `add()` calcula: id estável, severidade (`max(peso da economia pelos thresholds, base/min_sev)`), `execution_path`
(`iac` | `gmud` | `manual`), `horizon`, `analysis` padrão (se não vier) e `implementation` via `playbooks.get()`.

## Passo a passo

1. **Coleta**: se precisar de dado novo, acrescente a chamada **somente leitura** no coletor do serviço em `collect.py`
   (função `r_<serviço>` ou `g_<serviço>`), usando `ctx.call/ctx.pages`. Acrescente a ação na
   `scripts/iam-policy-finops.json` se ela não estiver no `ViewOnlyAccess`. Simule no `scripts/demo/world.py`
   (`h_<serviço>__<operação>`) para a demo e os testes.
2. **Regra**: escreva a regra no método do serviço em `analyze.py`. Regras:
   - título começa por verbo de ação e cita o recurso (`Excluir`, `Reduzir`, `Migrar`, `Atualizar`, `Contratar`, `Agendar`);
   - `analysis` com números verificáveis; `rec` específica (nada de "avaliar com a área responsável");
   - economia só com base clara (`pricing.py` ou Cost Explorer); sem economia, use `avoid` ou deixe `None`;
   - itens de conta/organização: `scope="account"`; nunca "time global".
3. **Como aplicar**: registre em `scripts/playbooks.py` com `@pb("RULE-ID")` uma função `(r, ids, f) -> [str]` que devolve
   comandos AWS CLI e/ou trechos de Terraform. Use `<placeholders>` para valores que a equipe precisa confirmar. São só
   textos: a skill nunca executa.
4. **Dupla contagem**: se a regra mira um recurso que outras regras também miram, confira `dedupe_totals()`.
5. **Documentação**: acrescente o `rule_id` em `references/service-checklist.md` (coluna Automático) e, se tiver nova base
   de preço, em `references/pricing-notes.md`.
6. **Teste**: `python3 scripts/demo/gerar_demo.py` e `python3 tests/run_checks.py`. O teste falha se alguma regra não tiver
   playbook, se algum texto tiver termo proibido ou se o pipeline quebrar.

## Convenções

| Item | Convenção |
|---|---|
| rule_id | `SERVIÇO-PROBLEMA[-ESCOPO]`, ex.: `RDS-MULTIAZ-NONPROD` |
| id do achado | `RULE-<sha1(conta|região|regra|ids ordenados)[:8]>` (estável entre coletas) |
| Não produtivo | ambiente em `NONPROD = {"DEV", "HML", "SANDBOX"}` |
| Preço | `pricing.py` (`ec2_month`, `rds_month`, `ebs_month`, `nat_month`, `lb_month`, `unit()`), fator por região |
| Texto | português, técnico, sem "time global", sem "IA", sem "&" |
| Severidade | `references/severity-rubric.md` |

## Regras da v3 fora do `analyze.py`

Regras que dependem de vários coletores ficam em módulos próprios, chamados pelo `analyze.py` depois das regras de serviço:

| Módulo | Regras | Fonte |
|---|---|---|
| `workloads.py` | `EKS-CLUSTER-OVERSIZED`, `EKS-REQUESTS-ABOVE-USAGE`, `EKS-NO-CONTAINER-INSIGHTS`, `EKS-NO-AUTOSCALER`, `EKS-AUTOSCALER-IDLE`, `EKS-MIN-EQUALS-DESIRED` | Container Insights, instâncias dos nós, ASGs e atividades de escala |
| `workloads.py` | `RDS-STORAGE-OVERALLOCATED` | `FreeStorageSpace` mínimo contra o alocado; redução por Blue/Green (PostgreSQL 12+, MySQL 5.7+, MariaDB 10.4+) |
| `workloads.py` | `EBS-INUSE-NO-IO` | `VolumeReadOps` e `VolumeWriteOps` somando zero na janela |

Essas regras passam `impl=` direto ao `Engine.add` (os comandos dependem do cluster ou da instância), então não precisam de
entrada em `playbooks.py`. A classificação completa do que entra no scan, do que pede ajuste e do que fica fora está em
`references/rules-matrix.md`.

## Histórico

Mudar o conjunto de recursos de uma regra muda o id do achado. O histórico trata isso: se sobra um item da mesma família
(regra, conta e região) com parte dos recursos, o antigo fecha como "parte dos recursos corrigida". Evite mudar a chave de
recursos de regras existentes sem necessidade, porque isso gera transições no histórico da equipe.
