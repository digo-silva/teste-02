#!/usr/bin/env python3
"""
gerar_demo.py - Gera a pagina de demonstracao com DADOS FICTICIOS, rodando o pipeline completo offline:
collect.py (contra um boto3 falso) -> analyze.py -> etapa 3 simulada (ai_demo.py) -> validate_ai.py -> build_report.py.

Uso:
  python3 scripts/demo/gerar_demo.py [--out examples/demo-relatorio-finops-aws.html] [--keep /tmp/finops-demo]
A demo usa assets/config-exemplo/ (orcamento.json e politica-tags.json) e monta um historico ficticio de quatro
coletas semanais; a coleta atual e aplicada por ledger.py atualizar, que faz as transicoes de verdade.
Nao acessa a AWS. Util para ver o template, testar mudancas nas regras e treinar o time.
"""
import argparse
import datetime as dt
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
ROOT = os.path.dirname(SCRIPTS)
sys.path.insert(0, HERE)
import ai_demo  # noqa: E402

PROFILES = ["pagamentos-dev", "pagamentos-hml", "pagamentos-prd", "pagamentos-tools"]


def run(cmd, env=None):
    r = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"falhou: {' '.join(cmd)}\n{r.stdout}\n{r.stderr}")
    return r.stdout


def _load(rd, name, default):
    try:
        return json.load(open(os.path.join(rd, name), encoding="utf-8"))
    except (OSError, ValueError):
        return default


def demo_state(runs, now):
    """Marcações feitas depois da coleta (ficam aguardando a próxima) e três jornadas gravadas."""
    F = []
    for rd in runs:
        F += _load(rd, "findings.json", [])
    later = (now + dt.timedelta(hours=2)).isoformat(timespec="seconds")
    picks = [("333333333333", "DT-NAT-PROCESSING", "Ana (SRE)", "Endpoints criados pelo módulo de rede (PR #918). GMUD 2026-1240."),
             ("111111111111", "NAT-PER-AZ-NONPROD", "Bruno (DevOps)", "Um NAT por VPC em DEV, aplicado pelo Terraform."),
             ("222222222222", "TG-ALL-UNHEALTHY", "Ana (SRE)", "Ambiente de teste de carga removido via Terraform (PR #412).")]
    items = {}
    for acct, rule, who, note in picks:
        f = next((x for x in F if x["account_id"] == acct and x["rule_id"] == rule), None)
        if f:
            items["f:" + f["id"]] = {"done": True, "at": later, "done_at": later, "by": who, "note": note, "type": "finding", "label": f["title"],
                                     "sev": f["severity"], "svc": f["service"], "acct": acct, "env": f["env"], "region": f["region"],
                                     "savings": f.get("monthly_savings")}
    j = [("j-demo-contabil", "Conciliação contábil", "Jobs de conciliação, ledger e relatórios contábeis (squad backoffice).",
          [{"k": "departamento", "v": "contabil"}, {"k": "setor", "v": "02"}, {"k": "centro-custo", "v": "00031"}], "Ana (SRE)"),
         ("j-demo-pix", "Jornada PIX", "Autorizador, antifraude e filas do PIX em todos os ambientes.", [{"k": "jornada", "v": "pix"}], "Bruno (DevOps)"),
         ("j-demo-plataforma", "Plataforma compartilhada", "EKS, NAT, logs e ferramentas de build rateados pelo centro de custo de tecnologia.",
          [{"k": "centro-custo", "v": "00010"}], "Carla (Cloud)")]
    created = (now - dt.timedelta(days=5)).isoformat(timespec="seconds")
    journeys = [{"id": i, "name": n, "desc": d, "match": "all", "tags": t, "created": created, "updated": created, "by": b} for i, n, d, t, b in j]
    return {"version": 2, "updated": later, "items": items, "journeys": journeys, "cfg": None}


def demo_history(runs, now):
    """Histórico fictício de quatro coletas semanais anteriores, para a demo mostrar confirmações, reaberturas e curvas.
    A coleta atual é aplicada depois por ledger.py atualizar, que faz as transições de verdade."""
    sys.path.insert(0, SCRIPTS)
    import ledger as L
    led = L.empty()
    past = [(now - dt.timedelta(days=d)).replace(hour=4, minute=10, second=0, microsecond=0) for d in (28, 21, 14, 7)]
    P = [x.isoformat(timespec="seconds") for x in past]
    led["created"] = P[0]
    newer = {"EKS-NO-CONTAINER-INSIGHTS", "EBS-INUSE-NO-IO", "RDS-STORAGE-OVERALLOCATED"}
    by_acc = {}
    for rd in runs:
        F = _load(rd, "findings.json", [])
        idx = _load(rd, "resources.json", {"fp": {}})
        acct = _load(rd, "coverage.json", {}).get("account_id")
        by_acc[acct] = (F, idx, rd)
        ai = _load(os.path.join(rd, "ai"), "ai_findings.json", []) if os.path.isdir(os.path.join(rd, "ai")) else []
        for f in F + [dict(x, account_id=acct, source="ai") for x in ai]:
            if f["rule_id"] in newer:
                continue  # aparecem pela primeira vez na coleta atual
            first = P[0]
            it = L._row(f, first)
            it["last_seen"] = P[3]
            it["seen_count"] = 1 if first == P[3] else 4
            it["fingerprints"] = {r["id"]: idx["fp"][r["id"]] for r in f.get("resources", []) if r["id"] in idx["fp"]}
            it["history"] = [{"at": first, "status": "aberto", "reason": "apareceu na coleta", "by": None}]
            led["items"][f["id"]] = it
            led["events"].append({"at": first, "id": f["id"], "from": None, "to": "aberto", "reason": "apareceu na coleta", "by": None})
            if f.get("source") == "ai":
                it["payload"] = f
        for v in _load(rd, "versions.json", []):
            if v.get("status") in ("STANDARD", "UNKNOWN"):
                continue
            vid = "v:%s|%s|%s" % (acct, v["service"], v["resource"])
            led["items"][vid] = {"id": vid, "kind": "version", "rule_id": "VERSION-" + v["status"], "family": vid, "account_id": acct,
                                 "account_alias": v.get("account_alias"), "env": v.get("env"), "region": v.get("region"), "service": v["service"],
                                 "category": "lifecycle", "title": f"{v['service']} {v['resource']}", "severity": "HIGH", "source": "regra",
                                 "resources": [{"id": v["resource"], "name": "", "detail": ""}], "savings": v.get("extra_monthly_cost"), "in_total": False,
                                 "first_seen": P[0], "last_seen": P[3], "seen_count": 4, "status": "aberto", "closed_at": None, "closed_reason": None,
                                 "savings_confirmed": None, "marked": None, "mark_failed": None, "reopened": 0, "history": []}
    # 1) confirmado em 05/12 que volta agora (reaberto)
    prd = by_acc.get("333333333333")
    if prd:
        f = next((x for x in prd[0] if x["rule_id"] == "EBS-GP2-TO-GP3"), None)
        if f:
            it = led["items"][f["id"]]
            it.update({"status": "confirmado", "closed_at": P[3], "closed_reason": "configuração alterada", "savings_confirmed": f.get("monthly_savings"),
                       "marked": {"by": "Carla (Cloud)", "at": P[2], "note": "Volume trocado para gp3 na GMUD 2026-1201."}})
            it["history"].append({"at": P[3], "status": "confirmado", "reason": "configuração alterada", "by": "Carla (Cloud)"})
            led["events"].append({"at": P[3], "id": f["id"], "from": "aguardando", "to": "confirmado", "reason": "configuração alterada", "by": "Carla (Cloud)"})
    # 2) marcado antes da coleta e ainda presente (a coleta devolve para a fila)
    dev = by_acc.get("111111111111")
    if dev:
        f = next((x for x in dev[0] if x["rule_id"] == "LOGS-NO-RETENTION"), None)
        if f:
            it = led["items"][f["id"]]
            it.update({"status": "aguardando", "marked": {"by": "Bruno (DevOps)", "at": (past[3] + dt.timedelta(days=2)).isoformat(timespec="seconds"),
                                                          "note": "Retenção de 30 dias no módulo de logs."}})
    # 3) itens abertos que a coleta atual vai confirmar (recursos que não existem mais)
    gone = [("111111111111", "DEV", "pagamentos-dev", "sa-east-1", "EBS-UNATTACHED", "idle", "EBS", "Excluir o volume solto vol-0demo1a2b3c4 (1000 GiB gp2)",
             [{"id": "vol-0demo1a2b3c4", "name": "dump-migracao-2025", "detail": "1000 GiB gp2"}], 190.0, ("Bruno (DevOps)", "Snapshot final criado antes de excluir.")),
            ("111111111111", "DEV", "pagamentos-dev", "sa-east-1", "EIP-UNASSOCIATED", "idle", "VPC", "Elastic IPs não associados (2)",
             [{"id": "eipalloc-0demo11", "name": "", "detail": ""}, {"id": "eipalloc-0demo12", "name": "", "detail": ""}], 7.3, None),
            ("333333333333", "PRD", "pagamentos-prd", "sa-east-1", "ELB-IDLE", "idle", "ELB", "Remover o ALB prd-alb-campanha-2025 sem requisições",
             [{"id": "prd-alb-campanha-2025", "name": "", "detail": "0 requisições em 14 dias"}], 39.4, ("Ana (SRE)", "GMUD 2026-1233.")),
            ("222222222222", "HML", "pagamentos-hml", "sa-east-1", "EC2-IDLE-CPU", "idle", "EC2", "Desligar a instância hml-carga-2025 sem uso",
             [{"id": "i-0demohml0001", "name": "hml-carga-2025", "detail": "c5.2xlarge"}], 362.0, None)]
    for acct, env, alias, reg, rule, cat, svc, title, res, sav, mark in gone:
        fid = f"{rule}-demo" + hashlib.sha1(title.encode()).hexdigest()[:6]
        f = {"id": fid, "rule_id": rule, "account_id": acct, "account_alias": alias, "env": env, "region": reg, "service": svc, "category": cat,
             "title": title, "severity": "MEDIUM", "source": "rule", "execution_path": "iac" if env != "PRD" else "gmud", "horizon": "quick_win",
             "resources": res, "monthly_savings": sav, "monthly_cost": sav, "in_total": True}
        it = L._row(f, P[1])
        it["last_seen"], it["seen_count"] = P[3], 3
        it["fingerprints"] = {r["id"]: "State=available" for r in res}
        if mark:
            it["status"] = "aguardando"
            it["marked"] = {"by": mark[0], "at": (past[3] + dt.timedelta(days=3)).isoformat(timespec="seconds"), "note": mark[1]}
        led["items"][fid] = it
        led["events"].append({"at": P[1], "id": fid, "from": None, "to": "aberto", "reason": "apareceu na coleta", "by": None})
    # 4) fechados em coletas anteriores
    closed = [("333333333333", "PRD", "EBS-SNAPSHOT-OLD", "Excluir 38 snapshots EBS de 2023 sem AMI", 96.0, P[1], "confirmado", "recurso removido", "Carla (Cloud)"),
              ("111111111111", "DEV", "EC2-STOPPED-LONG", "Excluir a instância dev-ferramenta-velha parada há 200 dias", 141.0, P[1], "confirmado", "recurso removido", None),
              ("333333333333", "PRD", "RDS-IDLE", "Remover o RDS prd-relatorios-antigo sem conexões", 612.0, P[2], "confirmado", "recurso removido", "Ana (SRE)"),
              ("222222222222", "HML", "EC2-SCHEDULE-NONPROD", "Agendar o desligamento noturno do hml-api-cluster", 418.0, P[2], "confirmado", "configuração alterada", "Bruno (DevOps)"),
              ("111111111111", "DEV", "OS-RIGHTSIZE", "Reduzir o OpenSearch dev-logs de r6g.xlarge para r6g.large", 287.0, P[2], "confirmado", "configuração alterada", None),
              ("444444444444", "TOOLS", "CODEBUILD-IDLE", "Remover 6 projetos CodeBuild sem execução", 0.0, P[3], "confirmado", "recurso removido", "Carla (Cloud)"),
              ("333333333333", "PRD", "ELASTICACHE-PREV-GEN", "Trocar o prd-redis-sessoes de cache.r5 para cache.r7g", 1640.0, P[3], "confirmado", "configuração alterada", "Ana (SRE)"),
              ("333333333333", "PRD", "AI-S3-REPLICATION", "Desligar a replicação do bucket de logs antigos para us-east-1", 520.0, P[3], "fechado_manual", "item da análise aprofundada marcado como feito", "Ana (SRE)"),
              ("111111111111", "DEV", "EC2-IDLE-CPU", "Desligar dev-worker-teste sem uso", 0.0, P[2], "saiu_da_regra", "o recurso continua igual e o uso mudou; sem mudança confirmada", None),
              ("222222222222", "HML", "EBS-UNATTACHED", "Excluir 4 volumes soltos de testes de 2025", 152.0, P[3], "confirmado", "recurso removido", "Bruno (DevOps)")]
    for acct, env, rule, title, sav, when, st, reason, who in closed:
        fid = f"{rule}-old" + hashlib.sha1(title.encode()).hexdigest()[:6]
        f = {"id": fid, "rule_id": rule, "account_id": acct, "account_alias": acct, "env": env, "region": "sa-east-1", "service": rule.split("-")[0],
             "category": "idle", "title": title, "severity": "MEDIUM", "source": "ai" if rule.startswith("AI-") else "rule", "execution_path": "iac",
             "resources": [{"id": fid.lower(), "name": "", "detail": ""}], "monthly_savings": sav, "in_total": True}
        it = L._row(f, P[0])
        it.update({"status": st, "closed_at": when, "closed_reason": reason, "savings_confirmed": None if st == "saiu_da_regra" else sav,
                   "last_seen": P[max(0, P.index(when) - 1)], "seen_count": max(1, P.index(when))})
        if who:
            it["marked"] = {"by": who, "at": when, "note": ""}
        led["items"][fid] = it
        led["events"].append({"at": P[0], "id": fid, "from": None, "to": "aberto", "reason": "apareceu na coleta", "by": None})
        led["events"].append({"at": when, "id": fid, "from": "aberto", "to": st, "reason": reason, "by": who})
    # coletas anteriores (curvas, previsto contra realizado)
    conf_by = {}
    for it in led["items"].values():
        if it["status"] in ("confirmado", "fechado_manual") and it.get("closed_at") in P:
            conf_by[it["closed_at"]] = conf_by.get(it["closed_at"], 0) + (it.get("savings_confirmed") or 0)
    cum = 0.0
    kp = {"tags_pct": [36.8, 38.9, 40.7, 42.1], "alloc_pct": [71.9, 73.4, 74.6, 75.3], "sp_coverage_prd": [38.0, 38.0, 38.0, 38.0],
          "orphans": [63, 60, 57, 55], "eks_cpu_prd": [19.5, 20.4, 21.6, 20.9], "open_age_avg": [0.0, 7.0, 14.0, 21.0],
          "open_items": [322, 320, 317, 314]}
    for k, at in enumerate(P):
        cum += conf_by.get(at, 0)
        accounts = {}
        for acct, (F, idx, rd) in by_acc.items():
            c = _load(rd, "costs.json", {})
            cov = _load(rd, "coverage.json", {})
            in_nov = at[:7] == (c.get("last_month") or "")
            lm_tot = c.get("last_month_total") if not in_nov else c.get("prev_month_total")
            fc = (c.get("last_month_total") or 0) * (1.018 if acct == "333333333333" else 0.985) if in_nov else None
            accounts[acct] = {"env": cov.get("env"), "alias": cov.get("account_alias"), "last_month": c.get("last_month") if not in_nov else None,
                              "last_month_total": lm_tot, "mtd_total": None, "forecast_month_end": round(fc, 2) if fc else None,
                              "forecast_next": None, "collected_at": at}
        kpis = {x: v[k] for x, v in kp.items()}
        kpis.update({"spend_last_month": round(sum((a["last_month_total"] or 0) for a in accounts.values()), 2), "forecast_month_end": None,
                     "open_savings": None, "confirmed_cum": round(cum, 2)})
        led["runs"].append({"at": at, "accounts": accounts, "kpis": kpis})
        for acct in by_acc:
            led["processed"].append(f"{acct}|{at}")
    return led


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "examples", "demo-relatorio-finops-aws.html"))
    ap.add_argument("--keep", help="pasta para manter as execucoes geradas")
    a = ap.parse_args()
    work = a.keep or tempfile.mkdtemp(prefix="finops-demo-")
    if os.path.exists(work):
        shutil.rmtree(work)
    os.makedirs(work)
    env = dict(os.environ, PYTHONPATH=os.path.join(HERE, "fake_aws"), PYTHONHASHSEED="0")
    cfg = os.path.join(ROOT, "assets", "config-exemplo")
    runs = []
    for p in PROFILES:
        out = run([sys.executable, os.path.join(SCRIPTS, "collect.py"), "--profile", p, "--out", work,
                   "--politica-tags", os.path.join(cfg, "politica-tags.json")], env=env)
        rd = [x.split("=", 1)[1] for x in out.splitlines() if x.startswith("output_dir=")][0]
        print(run([sys.executable, os.path.join(SCRIPTS, "analyze.py"), rd, "--expected-regions", "sa-east-1,us-east-1"]).strip())
        findings = json.load(open(os.path.join(rd, "findings.json")))
        ai_demo.write(rd, p, findings)
        runs.append(rd)
    print(run([sys.executable, os.path.join(SCRIPTS, "validate_ai.py")] + runs).strip())
    summ = os.path.join(work, "resumo-consolidado.md")
    with open(summ, "w", encoding="utf-8") as fh:
        fh.write(ai_demo.SUMMARY)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    now = max(dt.datetime.fromisoformat(json.load(open(os.path.join(rd, "coverage.json")))["collected_at"]) for rd in runs)
    hist = os.path.join(work, "historico", "ledger.json")
    os.makedirs(os.path.join(work, "historico", "marcacoes"), exist_ok=True)
    with open(hist, "w", encoding="utf-8") as fh:
        json.dump(demo_history(runs, now), fh, ensure_ascii=False, indent=1)
    state = os.path.join(work, "progresso-demo.json")
    with open(state, "w", encoding="utf-8") as fh:
        json.dump(demo_state(runs, now), fh, ensure_ascii=False, indent=1)
    print(run([sys.executable, os.path.join(SCRIPTS, "ledger.py"), "atualizar", "--historico", hist, "--config", cfg,
               "--marcacoes", os.path.join(work, "historico", "marcacoes")] + runs).strip())
    print(run([sys.executable, os.path.join(SCRIPTS, "build_report.py")] + runs +
              ["--out", a.out, "--title", "FinOps AWS, demonstração", "--subtitle", "Produto Pagamentos, dados fictícios",
               "--config", cfg, "--historico", hist, "--summary", summ, "--carry-from", state]).strip())
    mes = json.load(open(os.path.join(runs[0], "costs.json"))).get("last_month")
    rel = run([sys.executable, os.path.join(SCRIPTS, "ledger.py"), "relatorio", "--historico", hist, "--mes", mes,
               "--md", os.path.join(ROOT, "examples", "fechamento-exemplo.md")])
    print(rel.strip().splitlines()[0])
    # modelos dos arquivos da etapa 3 (para qualquer IA copiar o formato)
    ex = os.path.join(ROOT, "examples", "ai")
    if os.path.isdir(ex):
        shutil.rmtree(ex)
    prd = [r for r in runs if "/333333333333/" in r][0]
    shutil.copytree(os.path.join(prd, "ai"), ex)
    shutil.copy(summ, os.path.join(ex, "resumo-consolidado.md"))
    print(f"demo: {a.out}")
    if not a.keep:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
