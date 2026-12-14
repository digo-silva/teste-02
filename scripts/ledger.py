#!/usr/bin/env python3
"""
ledger.py - Histórico de correções entre coletas (v3 da skill aws-finops-audit).

O histórico (historico/ledger.json, num repositório git privado da equipe) guarda cada item já visto: quando apareceu,
quando sumiu, por quê, quem marcou como feito e quanto economizou. O HTML vira só uma vista desse arquivo.

Uso:
  python3 ledger.py atualizar --historico historico/ledger.json [--marcacoes relatorio-anterior.html] \\
          [--config config/] <execucao1> [<execucao2> ...]
  python3 ledger.py relatorio --historico historico/ledger.json --mes 2026-11 --csv fechamento-2026-11.csv [--md resumo.md]
  python3 ledger.py mostrar   --historico historico/ledger.json

Regras de estado (docs/LEDGER.md):
  aberto        apareceu na coleta mais recente
  aguardando    alguém marcou como feito no HTML; a próxima coleta confirma
  confirmado    sumiu da coleta: recurso removido, configuração alterada ou condição deixou de existir
  fechado_manual item da análise aprofundada marcado como feito (a coleta não consegue reproduzir esses itens)
  saiu_da_regra o recurso continua igual e só o uso mudou; fecha sem economia confirmada
  descartado    falso positivo ou "não fazer" registrado na análise aprofundada
Itens confirmados que voltam a aparecer viram "aberto" com a contagem de reaberturas.
O script nunca acessa a AWS: lê só as pastas de execução e o arquivo de marcações.
"""
import argparse
import csv
import datetime as dt
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SCHEMA = "aws-finops-ledger/1"
OPEN = ("aberto", "aguardando")
CLOSED = ("confirmado", "fechado_manual", "saiu_da_regra")
DETERMINISTIC = ("rule", "cost_explorer", "trusted_advisor", "compute_optimizer", "cost_optimization_hub", "native")
USAGE_CATS = ("idle", "rightsizing", "scheduling")
PREFIX_COLLECTOR = [("EC2", "ec2"), ("EBS", "ec2"), ("EIP", "ec2"), ("AMI", "ec2"), ("NAT", "ec2"), ("VPC", "ec2"), ("SG", "ec2"),
                    ("ASG", "autoscaling"), ("ELB", "elb"), ("ALB", "elb"), ("NLB", "elb"), ("CLB", "elb"), ("TG", "elb"),
                    ("EKS", "eks"), ("ECS", "ecs"), ("ECR", "ecr"), ("RDS", "rds"), ("DOCDB", "rds"), ("AURORA", "rds"),
                    ("CACHE", "elasticache"), ("ELASTICACHE", "elasticache"), ("OS", "opensearch"), ("OPENSEARCH", "opensearch"),
                    ("S3", "s3"), ("CF", "cloudfront"), ("SQS", "sqs"), ("SNS", "sns"), ("R53", "route53"), ("APIGW", "apigateway"),
                    ("ACM", "acm"), ("LAMBDA", "lambda"), ("LOGS", "cloudwatch"), ("CW", "cloudwatch"), ("KMS", "kms_secrets"),
                    ("SECRETS", "kms_secrets"), ("DDB", "dynamodb"), ("DYNAMO", "dynamodb"), ("EFS", "efs"), ("KINESIS", "streams"),
                    ("MSK", "streams"), ("COMMIT", "cost_explorer"), ("COST", "cost_explorer"), ("GOV", "governance")]


def today():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def day(s):
    return (s or "")[:10] or None


def empty():
    return {"schema": SCHEMA, "created": today(), "updated": today(), "items": {}, "runs": [], "events": [], "processed": []}


def load(path):
    if not path or not os.path.exists(path):
        return empty()
    with open(path, encoding="utf-8") as fh:
        led = json.load(fh)
    if led.get("schema") != SCHEMA:
        sys.exit(f"ERRO: {path} não é um histórico {SCHEMA}")
    for k, v in empty().items():
        led.setdefault(k, v)
    return led


def save(led, path):
    led["updated"] = today()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(led, fh, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)


def read_marks_many(paths):
    """Junta marcações de vários arquivos e pastas (HTML salvo ou JSON exportado). Vale a mais recente de cada item."""
    files = []
    for p in paths or []:
        if os.path.isdir(p):
            files += sorted(os.path.join(p, f) for f in os.listdir(p) if f.lower().endswith((".json", ".html", ".htm")))
        elif os.path.exists(p):
            files.append(p)
        else:
            print(f"[ledger] aviso: {p} não existe", file=sys.stderr)
    out = {}
    for f in files:
        try:
            for k, v in read_marks(f).items():
                if k not in out or str(v.get("at") or "") > str(out[k].get("at") or ""):
                    out[k] = v
        except (ValueError, OSError) as e:
            print(f"[ledger] aviso: não li {f}: {e}", file=sys.stderr)
    return out


def read_marks(path):
    """Marcações do bloco finops-state de um relatório HTML (v2 ou v3) ou de um JSON exportado."""
    if not path:
        return {}
    txt = open(path, encoding="utf-8").read()
    if path.lower().endswith((".html", ".htm")):
        m = re.search(r'<script id="finops-state" type="application/json">([\s\S]*?)</script>', txt)
        if not m or "__FINOPS_STATE__" in m.group(1):
            return {}
        txt = m.group(1)
    st = json.loads(txt)
    return st.get("items") or {}


def _event(led, at, iid, frm, to, reason, by=None):
    led["events"].append({"at": at, "id": iid, "from": frm, "to": to, "reason": reason, "by": by})
    if len(led["events"]) > 8000:
        led["events"] = led["events"][-8000:]


def _set(led, it, status, at, reason, by=None):
    if it.get("status") == status:
        return
    _event(led, at, it["id"], it.get("status"), status, reason, by)
    it["status"] = status
    it.setdefault("history", []).append({"at": at, "status": status, "reason": reason, "by": by})
    it["history"] = it["history"][-20:]


def _collector(rule_id):
    head = (rule_id or "").split("-")[0].upper()
    for p, c in PREFIX_COLLECTOR:
        if head == p:
            return c
    return None


def _not_verified(meta, f):
    """A coleta falhou no serviço e região do item: não dá para afirmar que foi corrigido."""
    col = _collector(f.get("rule_id"))
    for e in meta.get("errors") or []:
        if e.get("kind") not in ("access_denied", "error"):
            continue
        same_reg = e.get("region") in (f.get("region"), "global")
        if same_reg and (col is None or e.get("service") == col):
            return True
    return False


def _row(f, at, kind="finding"):
    return {"id": f["id"], "kind": kind, "rule_id": f.get("rule_id"), "family": f"{f.get('rule_id')}|{f.get('account_id')}|{f.get('region')}",
            "account_id": f.get("account_id"), "account_alias": f.get("account_alias"), "env": f.get("env"), "region": f.get("region"),
            "service": f.get("service"), "category": f.get("category"), "title": f.get("title"), "severity": f.get("severity"),
            "source": f.get("source") or "rule", "execution_path": f.get("execution_path"), "horizon": f.get("horizon"),
            "resources": (f.get("resources") or [])[:60], "savings": f.get("monthly_savings"), "avoidance": f.get("cost_avoidance"),
            "in_total": f.get("in_total", True), "cost": f.get("monthly_cost"),
            "first_seen": at, "last_seen": at, "seen_count": 0, "status": "aberto", "closed_at": None, "closed_reason": None,
            "savings_confirmed": None, "marked": None, "mark_failed": None, "reopened": 0, "history": []}


def apply_marks(led, marks, now):
    """Marcar no HTML = 'feito, aguardando a coleta'. Desmarcar volta para aberto."""
    n = 0
    for key, m in (marks or {}).items():
        iid = key[2:] if key[:2] in ("f:", "v:") else key
        it = led["items"].get(iid)
        if not it:
            continue
        at = m.get("done_at") or m.get("at") or now
        if m.get("done"):
            if it["status"] == "aberto":
                it["marked"] = {"by": m.get("by") or "", "at": at, "note": m.get("note") or ""}
                it["mark_failed"] = None
                _set(led, it, "aguardando", at, "marcado como feito no relatório", m.get("by"))
                n += 1
            elif it["status"] == "aguardando" and it.get("marked", {}).get("at") != at:
                it["marked"] = {"by": m.get("by") or "", "at": at, "note": m.get("note") or ""}
        elif it["status"] == "aguardando":
            it["marked"] = None
            _set(led, it, "aberto", now, "marcação desfeita no relatório", m.get("by"))
        if m.get("note") and it.get("marked") is not None:
            it["marked"]["note"] = m.get("note")
    return n


def _fps(index, f):
    fp = index.get("fp") or {}
    out = {}
    for r in f.get("resources") or []:
        if r["id"] in fp:
            out[r["id"]] = fp[r["id"]]
    return out


def update(led, data, run_meta, marks):
    """data = build_report.build(...) das execuções; run_meta = {conta: {collected_at, index, meta, ai}}."""
    now = today()
    stats = {"novos": 0, "confirmados": 0, "reabertos": 0, "saiu_da_regra": 0, "nao_verificados": 0, "marcados": 0, "falhou_marcacao": 0}
    stats["marcados"] = apply_marks(led, marks, now)
    by_acc = {}
    for f in data["findings"]:
        by_acc.setdefault(f["account_id"], []).append(f)
    vers = {}
    for v in data["versions"]:
        if v.get("status") not in ("STANDARD", "UNKNOWN"):
            vid = "v:%s|%s|%s" % (v["account_id"], v["service"], v["resource"])
            vers.setdefault(v["account_id"], {})[vid] = v
    for acct, rm in run_meta.items():
        tag = f"{acct}|{rm['collected_at']}"
        if tag in led["processed"]:
            continue  # mesma coleta já processada: só as marcações valem
        at = rm["collected_at"]
        index = rm["index"]
        ids = set(index.get("ids") or [])
        current = {f["id"]: f for f in by_acc.get(acct, [])}
        fam_now = {}
        for f in current.values():
            fam_now.setdefault(f"{f.get('rule_id')}|{acct}|{f.get('region')}", []).append(f)
        # 1) itens presentes
        for iid, f in current.items():
            it = led["items"].get(iid)
            if it is None:
                it = led["items"][iid] = _row(f, at)
                it["status"] = None
                _set(led, it, "aberto", at, "apareceu na coleta")
                stats["novos"] += 1
            else:
                if it["status"] in CLOSED:
                    it["reopened"] = it.get("reopened", 0) + 1
                    it["reopened_at"] = at
                    it["previous_close"] = {"at": it.get("closed_at"), "reason": it.get("closed_reason")}
                    it["closed_at"] = it["closed_reason"] = None
                    it["savings_confirmed"] = None
                    _set(led, it, "aberto", at, "voltou a aparecer na coleta")
                    stats["reabertos"] += 1
                elif it["status"] == "aguardando" and (it.get("marked") or {}).get("at", "") < at:
                    it["mark_failed"] = {"at": at, "by": (it.get("marked") or {}).get("by"), "marked_at": (it.get("marked") or {}).get("at")}
                    it["marked"] = None
                    _set(led, it, "aberto", at, "marcado como feito, mas a coleta ainda encontrou o problema")
                    stats["falhou_marcacao"] += 1
            for k in ("title", "severity", "category", "service", "execution_path", "horizon", "account_alias", "env", "source"):
                it[k] = f.get(k, it.get(k))
            it["resources"] = (f.get("resources") or [])[:60]
            it["savings"], it["avoidance"], it["cost"] = f.get("monthly_savings"), f.get("cost_avoidance"), f.get("monthly_cost")
            it["in_total"] = f.get("in_total", True)
            it["fingerprints"] = _fps(index, f)
            it["last_seen"] = at
            it["seen_count"] = it.get("seen_count", 0) + 1
            if f.get("source") not in DETERMINISTIC:
                it["payload"] = f
            if f.get("status") in ("FALSE_POSITIVE", "WONT_FIX") and it["status"] in OPEN:
                _set(led, it, "descartado", at, "falso positivo" if f["status"] == "FALSE_POSITIVE" else "registrado como não fazer")
        # 2) itens que sumiram
        for it in list(led["items"].values()):
            if it.get("account_id") != acct or it["kind"] != "finding" or it["status"] not in OPEN or it["id"] in current:
                continue
            if it.get("source") not in DETERMINISTIC:
                if it["status"] == "aguardando":
                    it["closed_at"] = (it.get("marked") or {}).get("at") or at
                    it["closed_reason"] = "item da análise aprofundada marcado como feito"
                    it["savings_confirmed"] = it.get("savings") if it.get("in_total") else 0
                    _set(led, it, "fechado_manual", at, it["closed_reason"], (it.get("marked") or {}).get("by"))
                continue  # itens da análise aprofundada ficam abertos até alguém marcar
            if _not_verified(rm["meta"], it):
                it["unverified_at"] = at
                stats["nao_verificados"] += 1
                continue
            had = [r for r in (it.get("fingerprints") or {})]
            present = [r for r in had if r in ids]
            fp_now = index.get("fp") or {}
            changed = [r for r in present if fp_now.get(r) != it["fingerprints"].get(r)]
            fam = [g for g in fam_now.get(it["family"], []) if g["id"] != it["id"]]
            old_ids = {r["id"] for r in it.get("resources") or []}
            partial = next((g for g in fam if {r["id"] for r in g.get("resources") or []} < old_ids), None)
            status, reason, conf = "confirmado", None, it.get("savings") if it.get("in_total", True) else 0
            if had and not present:
                reason = "recurso removido"
            elif changed:
                reason = "configuração alterada (" + ", ".join(changed[:3]) + ")"
            elif partial is not None:
                reason = f"parte dos recursos corrigida; o restante segue em {partial['id']}"
                conf = max(0.0, (it.get("savings") or 0) - (partial.get("monthly_savings") or 0)) if it.get("in_total", True) else 0
            elif had and it.get("category") in USAGE_CATS and not it.get("marked"):
                status, reason, conf = "saiu_da_regra", "o recurso continua igual e o uso mudou; sem mudança confirmada", None
            elif had:
                reason = "marcado como feito e não aparece mais" if it.get("marked") else "configuração alterada"
            else:
                reason = "a condição deixou de existir"
            if (it.get("category") == "pricing_model") and conf:
                reason += "; economia estimada, confira a economia líquida no Cost Explorer"
            it["closed_at"], it["closed_reason"], it["savings_confirmed"] = at, reason, (round(conf, 2) if conf is not None else None)
            _set(led, it, status, at, reason, (it.get("marked") or {}).get("by"))
            stats["confirmados" if status == "confirmado" else "saiu_da_regra"] += 1
        # 3) versões
        vnow = vers.get(acct, {})
        for vid, v in vnow.items():
            it = led["items"].get(vid)
            if it is None:
                it = led["items"][vid] = {"id": vid, "kind": "version", "rule_id": "VERSION-" + v["status"], "family": vid,
                                          "account_id": acct, "account_alias": v.get("account_alias"), "env": v.get("env"),
                                          "region": v.get("region"), "service": v["service"], "category": "lifecycle",
                                          "title": f"{v['service']} {v['resource']}: {v.get('current')} para {v.get('target') or 'versão suportada'}",
                                          "severity": "HIGH" if v["status"] in ("EXTENDED", "UNSUPPORTED", "DEPRECATED") else "MEDIUM",
                                          "source": v.get("source") or "regra", "resources": [{"id": v["resource"], "name": "", "detail": v.get("component") or ""}],
                                          "savings": v.get("extra_monthly_cost"), "in_total": False, "first_seen": at, "last_seen": at,
                                          "seen_count": 0, "status": "aberto", "closed_at": None, "closed_reason": None, "savings_confirmed": None,
                                          "marked": None, "mark_failed": None, "reopened": 0, "history": []}
                it["status"] = None
                _set(led, it, "aberto", at, "apareceu na coleta")
                stats["novos"] += 1
            elif it["status"] in CLOSED:
                it["reopened"] = it.get("reopened", 0) + 1
                it["reopened_at"] = at
                it["previous_close"] = {"at": it.get("closed_at"), "reason": it.get("closed_reason")}
                it["closed_at"] = it["closed_reason"] = None
                _set(led, it, "aberto", at, "voltou a aparecer na coleta")
                stats["reabertos"] += 1
            elif it["status"] == "aguardando" and (it.get("marked") or {}).get("at", "") < at:
                it["mark_failed"] = {"at": at, "by": (it.get("marked") or {}).get("by"), "marked_at": (it.get("marked") or {}).get("at")}
                it["marked"] = None
                _set(led, it, "aberto", at, "marcado como feito, mas a coleta ainda encontrou a versão")
            it["last_seen"] = at
            it["seen_count"] = it.get("seen_count", 0) + 1
            it["savings"] = v.get("extra_monthly_cost")
        cur_res = {(v["service"], v["resource"]) for v in data["versions"] if v.get("account_id") == acct}
        for it in list(led["items"].values()):
            if it.get("account_id") != acct or it["kind"] != "version" or it["status"] not in OPEN or it["id"] in vnow:
                continue
            svc, res = it["id"].split("|")[1], it["id"].split("|", 2)[2]
            reason = "versão atualizada" if (svc, res) in cur_res else "recurso removido"
            it["closed_at"], it["closed_reason"], it["savings_confirmed"] = at, reason, it.get("savings")
            _set(led, it, "confirmado", at, reason, (it.get("marked") or {}).get("by"))
            stats["confirmados"] += 1
        led["processed"].append(tag)
    return stats


def snapshot(led, data, run_meta):
    import report_model
    k = report_model.kpi_snapshot(data)
    items = list(led["items"].values())
    open_it = [i for i in items if i["status"] in OPEN and i["kind"] == "finding"]
    conf = [i for i in items if i["status"] in ("confirmado", "fechado_manual")]
    ages = []
    for i in open_it:
        try:
            ages.append((dt.date.fromisoformat(day(max(rm["collected_at"] for rm in run_meta.values()))) - dt.date.fromisoformat(day(i["first_seen"]))).days)
        except (ValueError, TypeError):
            pass
    k.update({"open_items": len(open_it), "open_savings": round(sum(i.get("savings") or 0 for i in open_it if i.get("in_total", True)), 2),
              "confirmed_cum": round(sum(i.get("savings_confirmed") or 0 for i in conf), 2),
              "open_age_avg": round(sum(ages) / len(ages), 1) if ages else None})
    at = max(rm["collected_at"] for rm in run_meta.values())
    accounts = {}
    for a in data["accounts"]:
        c = (data.get("costs") or {}).get(a["id"]) or {}
        accounts[a["id"]] = {"env": a.get("env"), "alias": a.get("alias"), "last_month": c.get("last_month"),
                             "last_month_total": c.get("last_month_total"), "mtd_total": c.get("mtd_total"),
                             "forecast_month_end": (c.get("forecast") or {}).get("month_end"),
                             "forecast_next": (c.get("forecast") or {}).get("next"), "collected_at": a.get("collected_at")}
    led["runs"] = [r for r in led["runs"] if r.get("at") != at]
    led["runs"].append({"at": at, "accounts": accounts, "kpis": k})
    led["runs"].sort(key=lambda r: r["at"])
    led["runs"] = led["runs"][-260:]


def run_meta_of(run_dirs):
    out = {}
    for rd in run_dirs:
        cov = json.load(open(os.path.join(rd, "coverage.json"), encoding="utf-8"))
        meta = json.load(open(os.path.join(rd, "meta.json"), encoding="utf-8"))
        idx_p = os.path.join(rd, "resources.json")
        if not os.path.exists(idx_p):
            sys.exit(f"ERRO: {rd} não tem resources.json. Rode o analyze.py da v3 nessa execução.")
        out[cov["account_id"]] = {"collected_at": cov.get("collected_at") or meta.get("finished"), "index": json.load(open(idx_p, encoding="utf-8")),
                                  "meta": meta, "ai": os.path.isdir(os.path.join(rd, "ai"))}
    return out


def cmd_update(a):
    import build_report
    import report_model
    led = load(a.historico)
    orc, pol, errs, src = report_model.load_config(a.config)
    for e in errs:
        print(f"[ERRO] {e}", file=sys.stderr)
    if errs:
        sys.exit("ERRO: corrija a configuração antes de atualizar o histórico.")
    data = build_report.build(a.run_dirs, "", "", None, None, "", orc=orc, pol=pol, ledger=None)
    rm = run_meta_of(a.run_dirs)
    marks = read_marks_many(a.marcacoes)
    st = update(led, data, rm, marks)
    snapshot(led, data, rm)
    save(led, a.historico)
    print("[ledger] " + ", ".join(f"{k} {v}" for k, v in st.items()) + f"; {len(led['items'])} itens no histórico")


def cmd_report(a):
    led = load(a.historico)
    mes = a.mes or (dt.date.today().replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")
    closed = [i for i in led["items"].values() if i.get("closed_at") and i["closed_at"][:7] == mes]
    opened = [i for i in led["items"].values() if (i.get("first_seen") or "")[:7] == mes]
    reopened = [e for e in led["events"] if e["at"][:7] == mes and e["reason"] == "voltou a aparecer na coleta"]
    open_now = [i for i in led["items"].values() if i["status"] in OPEN]
    conf = sum(i.get("savings_confirmed") or 0 for i in closed if i["status"] in ("confirmado", "fechado_manual"))
    # previsão contra realizado: última previsão feita no mês contra o total fechado do mês (registrado numa coleta posterior)
    fc = None
    runs_in = [r for r in led["runs"] if r["at"][:7] == mes]
    runs_after = [r for r in led["runs"] if r["at"][:7] > mes]
    if runs_in and runs_after:
        prev = sum(v.get("forecast_month_end") or 0 for v in runs_in[-1]["accounts"].values())
        real = sum((v.get("last_month_total") or 0) for v in runs_after[0]["accounts"].values() if v.get("last_month") == mes)
        if prev and real:
            fc = {"previsto": round(prev, 2), "realizado": round(real, 2), "desvio_pct": round((real / prev - 1) * 100, 1)}
    if a.csv:
        with open(a.csv, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh, delimiter=";")
            w.writerow(["id", "titulo", "conta", "ambiente", "regiao", "servico", "status", "motivo", "aberto_em", "fechado_em", "dias_aberto",
                        "economia_estimada_usd", "economia_confirmada_usd", "marcado_por", "nota", "reaberturas"])
            for i in sorted(closed, key=lambda x: x["closed_at"]):
                try:
                    dias = (dt.date.fromisoformat(day(i["closed_at"])) - dt.date.fromisoformat(day(i["first_seen"]))).days
                except (TypeError, ValueError):
                    dias = ""
                m = i.get("marked") or {}
                w.writerow([i["id"], i.get("title"), i.get("account_id"), i.get("env"), i.get("region"), i.get("service"), i["status"],
                            i.get("closed_reason"), day(i.get("first_seen")), day(i.get("closed_at")), dias,
                            ("%.2f" % (i.get("savings") or 0)).replace(".", ","), ("%.2f" % (i.get("savings_confirmed") or 0)).replace(".", ","),
                            m.get("by", ""), m.get("note", ""), i.get("reopened", 0)])
    def brl(v, dec=0):
        return f"{v:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    started = (led.get("created") or "")[:7] == mes
    lines = [f"# Fechamento FinOps de {mes}", "",
             f"- Itens fechados no mês: {len(closed)} ({sum(1 for i in closed if i['status'] == 'confirmado')} confirmados pela coleta, "
             f"{sum(1 for i in closed if i['status'] == 'fechado_manual')} fechados manualmente, {sum(1 for i in closed if i['status'] == 'saiu_da_regra')} sem mudança confirmada)",
             f"- Economia confirmada no mês: US$ {brl(conf, 2)} por mês",
             f"- Itens novos no mês: {len(opened)}; reaberturas: {len(reopened)}"
             + (" (o histórico começou neste mês, então tudo o que existia entrou como novo)" if started else ""),
             f"- Itens abertos hoje: {len(open_now)}"]
    if fc:
        lines.append(f"- Previsão contra realizado: previsto US$ {brl(fc['previsto'])}, realizado US$ {brl(fc['realizado'])} "
                     f"({'+' if fc['desvio_pct'] >= 0 else ''}{brl(fc['desvio_pct'], 1)}%)")
    txt = "\n".join(lines) + "\n"
    if a.md:
        with open(a.md, "w", encoding="utf-8") as fh:
            fh.write(txt)
    print(txt)


def cmd_show(a):
    led = load(a.historico)
    from collections import Counter
    c = Counter(i["status"] for i in led["items"].values())
    print(f"{len(led['items'])} itens: " + ", ".join(f"{k} {v}" for k, v in sorted(c.items())))
    print(f"{len(led['runs'])} coletas registradas; última em {led['runs'][-1]['at'] if led['runs'] else 'nenhuma'}")


def main():
    ap = argparse.ArgumentParser(description="Histórico de correções FinOps entre coletas")
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("atualizar")
    u.add_argument("run_dirs", nargs="+")
    u.add_argument("--historico", required=True)
    u.add_argument("--marcacoes", action="append", default=[],
                   help="relatório HTML salvo, JSON exportado ou pasta com eles (ex.: historico/marcacoes/); repita para mais de um")
    u.add_argument("--config", help="pasta com orcamento.json e politica-tags.json")
    r = sub.add_parser("relatorio")
    r.add_argument("--historico", required=True)
    r.add_argument("--mes", help="AAAA-MM (padrão: mês anterior)")
    r.add_argument("--csv")
    r.add_argument("--md")
    s = sub.add_parser("mostrar")
    s.add_argument("--historico", required=True)
    a = ap.parse_args()
    {"atualizar": cmd_update, "relatorio": cmd_report, "mostrar": cmd_show}[a.cmd](a)


if __name__ == "__main__":
    main()
