# FinOps Framework (FinOps Foundation)

Referência: https://www.finops.org/framework/ (CC BY 4.0). Nomes conforme o Framework 2025; a versão 2026 acrescentou uma
capacidade e guias por categoria de tecnologia. Confira a lista atual no site se for citar capacidades novas.

## Princípios (para orientar recomendações)

Times colaboram · decisões guiadas pelo valor de negócio · todos são donos do seu uso · dados acessíveis, oportunos e precisos ·
FinOps habilitada de forma centralizada · tirar proveito do modelo de custo variável.

## Fases

| Fase | Pergunta | Sinal de que a conta está nela |
|---|---|---|
| **Inform** | Quanto gastamos, com o quê e de quem é? | sem budgets, tags incompletas, sem showback |
| **Optimize** | Como gastar melhor? | visibilidade ok; muitos achados de uso e de preço |
| **Operate** | Como manter isso no dia a dia? | budgets, anomalias, cadência de revisão, metas por time |

## Domínios e capacidades

| Domínio | Capacidades |
|---|---|
| Understand Usage & Cost | Data Ingestion · Allocation · Reporting & Analytics · Anomaly Management |
| Quantify Business Value | Planning & Estimating · Forecasting · Budgeting · Benchmarking · Unit Economics |
| Optimize Usage & Cost | Architecting & Workload Placement · Usage Optimization · Rate Optimization · Licensing & SaaS · Sustainability |
| Manage the FinOps Practice | FinOps Practice Operations · Governance, Policy & Risk · FinOps Assessment · FinOps Tools & Services · FinOps Education & Enablement · Invoicing & Chargeback · Executive Strategy Alignment · Intersecting Disciplines |

## Maturidade (Crawl / Walk / Run) — critérios usados

| Capacidade | Crawl | Walk | Run |
|---|---|---|---|
| Allocation | > 30% do gasto sem tag | 10-30% | ≤ 10% e showback por time |
| Anomaly Management | sem monitores | monitores + alerta | alerta com dono e tempo de resposta |
| Budgeting | sem budget | budget por conta | budget por produto/time com previsão |
| Usage Optimization | desperdício > 15% do gasto | 5-15% | < 5% e limpeza automatizada |
| Rate Optimization | cobertura < 40% | 40-70% | ≥ 70% com utilização > 95% |
| Architecting & Workload Placement | achados de versão/modernização HIGH+ | só médios/baixos | nenhum |
| Governance, Policy & Risk | achados de governança HIGH+ | médios | políticas como código (Tag Policies, SCP, guardrails) |
| Unit Economics / Forecasting / Chargeback / Education | sem prática | prática manual | prática automatizada e usada em decisões |

As capacidades de processo (Forecasting, Unit Economics, Education, Chargeback, Practice Operations…) não aparecem na
configuração: a IA marca `NOT_EVALUATED` ou estima com o que o usuário contou, sempre com nota.

## KPIs sugeridos para o resumo

- % do gasto alocado por tag · % de desperdício (ocioso + rightsizing + agendamento ÷ gasto)
- cobertura e utilização de Savings Plans/RIs · custo evitável de Extended Support
- custo unitário (ex.: custo por 1.000 transações, por cliente ativo, por deploy)
- tempo para responder a uma anomalia
