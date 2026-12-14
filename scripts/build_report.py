#!/usr/bin/env python3
"""
build_report.py - Etapa 4 da skill aws-finops-audit: gera a pagina interativa (HTML autocontido, funciona offline).

Junta a saida do analyze.py com os arquivos da etapa 3 (<execucao>/ai/) e injeta os DADOS no template FIXO
assets/report_template.html. O template nunca e editado nem gerado por IA: so os dados mudam.
O script confere o SHA-256 do template (assets/report_template.sha256) e recusa um template alterado.

Uso:
  python3 build_report.py <execucao> [<execucao2> ...] --out relatorio.html
          [--config config/] [--historico historico/ledger.json]
          [--title "FinOps AWS - Produto X"] [--subtitle "Parque DEV/HML/PRD/TOOLS"]
          [--summary resumo-consolidado.md] [--json-out dados.json] [--carry-from relatorio-anterior.html]
  (varias execucoes = varias contas consolidadas na mesma pagina)
  --config      pasta com orcamento.json (produtos, orcamento, cambio) e politica-tags.json
  --historico   historico de correcoes (atualize antes com ledger.py atualizar)
  --brl-rate    so quando nao ha orcamento.json
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from validate_ai import validate  # noqa: E402
import report_model  # noqa: E402

TEMPLATE = os.path.join(HERE, "..", "assets", "report_template.html")
TEMPLATE_SHA = os.path.join(HERE, "..", "assets", "report_template.sha256")
PLACEHOLDER = "/*__FINOPS_DATA__*/"
STATE_PLACEHOLDER = "/*__FINOPS_STATE__*/"
SCHEMA = "aws-finops-report/2"
SEVS = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"]
TOOL_VERSION = "3.0.0"


def load(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except ValueError as e:
        print(f"aviso: JSON inválido em {path}: {e}", file=sys.stderr)
        return default


def read_text(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def check_template(allow_custom):
    raw = open(TEMPLATE, "rb").read()
    digest = hashlib.sha256(raw).hexdigest()
    expected = (read_text(TEMPLATE_SHA) or "").split()[0] if os.path.exists(TEMPLATE_SHA) else None
    if expected and digest != expected and not allow_custom:
        sys.exit("ERRO: assets/report_template.html foi alterado (SHA-256 diferente de assets/report_template.sha256). "
                 "O template é fixo para que todas as execuções/IAs gerem a mesma página. Restaure o arquivo original "
                 "ou, se a mudança for intencional e versionada, atualize o .sha256 e use --allow-custom-template.")
    tpl = raw.decode("utf-8")
    if PLACEHOLDER not in tpl:
        sys.exit("ERRO: placeholder de dados não encontrado no template.")
    return tpl, digest


def merge_run(rd, data):
    cov = load(os.path.join(rd, "coverage.json"), {})
    acct = cov.get("account_id") or os.path.basename(os.path.dirname(rd))
    alias, env = cov.get("account_alias", acct), cov.get("env", "DESCONHECIDO")
    costs = load(os.path.join(rd, "costs.json"), {})
    findings = load(os.path.join(rd, "findings.json"), [])
    ai = os.path.join(rd, "ai")
    ann = load(os.path.join(ai, "ai_annotations.json"), {})
    extra = load(os.path.join(ai, "ai_findings.json"), [])
    for f in extra:
        f.setdefault("account_id", acct)
        f.setdefault("account_alias", alias)
        f.setdefault("env", env)
        f.setdefault("source", "ai")
        f.setdefault("in_total", True)
        f.setdefault("status", "NEW")
        f.setdefault("priority", None)
        f.setdefault("monthly_cost", None)
        f.setdefault("cost_avoidance", None)
        f.setdefault("steps", [])
        f.setdefault("refs", {"waf": [], "finops": [], "docs": []})
        f.setdefault("pricing_source", "ia" if f.get("monthly_savings") else None)
    allf = findings + extra
    for f in allf:
        a = ann.get(f["id"])
        if not a:
            continue
        if "severity" in a and a["severity"] != f.get("severity"):
            f["original_severity"] = f.get("severity")
            f["severity"] = a["severity"]
        for k in ("priority", "execution_path", "horizon", "status", "confidence", "recommendation", "title"):
            if k in a:
                f[k] = a[k]
        if a.get("steps"):
            f["steps"] = a["steps"]
        if a.get("implementation"):
            f["implementation"] = list(a["implementation"]) + [x for x in f.get("implementation", []) if x not in a["implementation"]]
        extra = " ".join(x for x in (a.get("analysis"), a.get("note")) if x)
        if extra:
            f["analysis_extra"] = extra
        for k in ("monthly_savings", "cost_avoidance"):
            if k in a:
                f[k] = a[k]
                f["pricing_source"] = "ia"
        if a.get("false_positive"):
            f["status"] = "FALSE_POSITIVE"
            f["in_total"] = False
    data["findings"].extend(allf)

    versions = load(os.path.join(rd, "versions.json"), [])
    for v in load(os.path.join(ai, "ai_versions.json"), []):
        hit = next((x for x in versions if x["service"] == v["service"] and x["resource"] == v["resource"]), None)
        if hit:
            for k in ("status", "end_standard", "end_extended", "target", "extra_monthly_cost"):
                if v.get(k) is not None:
                    hit[k] = v[k]
            hit["notes"] = ((hit.get("notes") or "") + " " + (v.get("notes") or "")).strip()
            hit["sources"] = v.get("sources", [])
            hit["source"] = "ia"
        else:
            v.setdefault("account_id", acct)
            v.setdefault("account_alias", alias)
            v.setdefault("env", env)
            v.setdefault("region", "global")
            v.setdefault("component", "")
            v.setdefault("status", "UNKNOWN")
            v["source"] = "ia"
            versions.append(v)
    data["versions"].extend(versions)
    data["inventory"].extend(load(os.path.join(rd, "inventory.json"), []))
    wl = load(os.path.join(rd, "workloads.json"), {})
    for k in ("eks", "ecs"):
        data["workloads"][k].extend(wl.get(k) or [])
    data["tags"].extend(load(os.path.join(rd, "tags.json"), []))

    ut = costs.get("usage_types") or []
    costs["usage_types"] = [u for u in ut if u.get("category")] + [u for u in ut if not u.get("category")][:80]
    data["costs"][acct] = costs
    data["commitments"][acct] = load(os.path.join(rd, "commitments.json"), {})
    data["native"][acct] = load(os.path.join(rd, "native.json"), {})
    data["coverage"][acct] = cov
    for s in costs.get("services_without_rules") or []:
        data["services_without_rules"].append(dict(s, account_id=acct))

    wa = load(os.path.join(rd, "wa_auto.json"), {"cost": [], "other_pillars": []})
    wai = load(os.path.join(ai, "well_architected.json"), {})
    for q in wai.get("cost", []):
        hit = next((x for x in wa["cost"] if x["id"] == q["id"]), None)
        if hit:
            hit["status"] = q.get("status", hit["status"])
            hit["notes"] = q.get("notes", hit.get("notes", ""))
            hit["findings"] = sorted(set(hit.get("findings", [])) | set(q.get("findings", [])))
            hit["source"] = "ia"
    wa["other_pillars"] = wai.get("other_pillars", wa.get("other_pillars", []))
    data["well_architected"][acct] = wa

    fo = load(os.path.join(rd, "finops_auto.json"), {"phase": None, "capabilities": []})
    foi = load(os.path.join(ai, "finops_maturity.json"), {})
    if foi.get("phase"):
        fo["phase"] = foi["phase"]
    for c in foi.get("capabilities", []):
        hit = next((x for x in fo["capabilities"] if x["capability"] == c["capability"]), None)
        if hit:
            hit.update({k: v for k, v in c.items() if k in ("maturity", "notes")})
            hit["source"] = "ia"
        else:
            fo["capabilities"].append(dict(c, domain=c.get("domain", "Outros"), source="ia"))
    data["finops"][acct] = fo
    summ = read_text(os.path.join(ai, "executive_summary.md"))
    if summ:
        data["summaries"][acct] = summ

    data["accounts"].append({
        "id": acct, "alias": alias, "env": env, "regions": cov.get("regions", []), "collected_at": cov.get("collected_at"),
        "profile": cov.get("profile"), "tools": cov.get("tools", {}), "calls": cov.get("calls", {}),
        "is_management_account": cov.get("is_management_account"),
        "last_month": costs.get("last_month"), "last_month_total": costs.get("last_month_total"),
        "prev_month_total": costs.get("prev_month_total"), "mtd_total": costs.get("mtd_total"),
        "ai_stage": os.path.isdir(ai),
    })


def build(run_dirs, title, subtitle, brl, summary_md, digest, orc=None, pol=None, ledger=None, cfg_src=None):
    env_order = {"PRD": 0, "HML": 1, "DEV": 2, "TOOLS": 3, "SANDBOX": 4}
    data = {"schema": SCHEMA, "template_sha256": digest, "title": title, "subtitle": subtitle,
            "generated_at": dt.datetime.now().astimezone().isoformat(timespec="minutes"),
            "generated_by": f"aws-finops-audit {TOOL_VERSION}", "currency": "USD", "brl_rate": brl,
            "accounts": [], "findings": [], "versions": [], "inventory": [], "costs": {}, "commitments": {},
            "native": {}, "coverage": {}, "well_architected": {}, "finops": {}, "summaries": {}, "services_without_rules": [], "tags": [],
            "workloads": {"eks": [], "ecs": []}}
    for rd in run_dirs:
        merge_run(rd, data)
    for rd in run_dirs:
        th = load(os.path.join(rd, "coverage.json"), {}).get("thresholds")
        if th:
            data["thresholds"] = th
            break
    data["accounts"].sort(key=lambda a: (env_order.get(a["env"], 9), a["alias"]))
    if summary_md:
        data["summaries"]["_global"] = summary_md
    data["findings"].sort(key=lambda f: (f.get("priority") or 9999, SEVS.index(f.get("severity", "INFO")),
                                         -((f.get("monthly_savings") or 0) + (f.get("cost_avoidance") or 0))))
    # v3: configuração, tags, alocação, histórico e indicadores
    ver = None
    if cfg_src and cfg_src.get("orcamento"):
        ver = dt.datetime.fromtimestamp(os.path.getmtime(cfg_src["orcamento"])).strftime("%d/%m/%Y")
    data["config"] = report_model.config_for_page(orc, brl, "config/orcamento.json" if orc else None, ver)
    if data["config"] and data["config"].get("rate"):
        data["brl_rate"] = data["config"]["rate"]
    data["tag_policy"] = pol
    data["tag_compliance"] = report_model.tag_compliance(data["tags"], pol, data["accounts"])
    data["alloc"] = report_model.allocation(data["costs"], data["tags"], pol, data["accounts"])
    data["history"] = history_view(ledger, data) if ledger else None
    data["kpis_now"] = report_model.kpi_snapshot(data)
    return data


def history_view(led, data):
    """Parte do histórico que a página usa: status de cada item, coletas, eventos recentes e itens fechados."""
    accs = {a["id"] for a in data["accounts"]}
    cur = {f["id"] for f in data["findings"]}
    # itens da análise aprofundada que seguem abertos no histórico e não vieram nesta execução
    for it in led["items"].values():
        if it["account_id"] in accs and it["status"] in ("aberto", "aguardando") and it.get("payload") and it["id"] not in cur:
            f = dict(it["payload"])
            f["carried"] = True
            data["findings"].append(f)
            cur.add(f["id"])
    items = {}
    for iid, it in led["items"].items():
        if it.get("account_id") not in accs:
            continue
        items[iid] = {k: it.get(k) for k in ("status", "first_seen", "last_seen", "closed_at", "closed_reason", "savings", "savings_confirmed",
                                             "marked", "mark_failed", "reopened", "kind", "title", "account_id", "env", "region", "service",
                                             "category", "severity", "rule_id", "in_total", "execution_path", "seen_count", "unverified_at",
                                             "reopened_at", "previous_close")}
    runs = led.get("runs") or []
    ev = [e for e in led.get("events") or [] if e["id"] in items][-400:]
    return {"items": items, "runs": runs[-60:], "events": ev, "updated": led.get("updated"), "created": led.get("created"),
            "previous_run": runs[-2]["at"] if len(runs) >= 2 else None, "last_run": runs[-1]["at"] if runs else None}


def load_state(path):
    """Estado (checkboxes, notas, jornadas) de um JSON ou do bloco finops-state de um relatório HTML anterior."""
    if not path:
        return {"version": 2, "items": {}, "journeys": []}
    if not os.path.exists(path):
        print(f"aviso: {path} não existe; o relatório sai sem estado anterior", file=sys.stderr)
        return {"version": 2, "items": {}, "journeys": []}
    txt = open(path, encoding="utf-8").read()
    if path.lower().endswith((".html", ".htm")):
        import re
        m = re.search(r'<script id="finops-state" type="application/json">([\s\S]*?)</script>', txt)
        if not m or "__FINOPS_STATE__" in m.group(1):
            print(f"aviso: {path} não tem progresso embutido", file=sys.stderr)
            return {"version": 2, "items": {}, "journeys": []}
        txt = m.group(1)
    st = json.loads(txt)
    st["version"] = 2
    st.setdefault("items", {})
    st.setdefault("journeys", [])
    return st


def main():
    ap = argparse.ArgumentParser(description="Gera o relatório FinOps interativo (template fixo)")
    ap.add_argument("run_dirs", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="Análise FinOps AWS")
    ap.add_argument("--subtitle", default="")
    ap.add_argument("--brl-rate", type=float, default=None, help="cotação USD→BRL quando não há config/orcamento.json")
    ap.add_argument("--config", help="pasta com orcamento.json e politica-tags.json (config/ do repositório da equipe)")
    ap.add_argument("--orcamento", help="caminho do orcamento.json, se não estiver em --config")
    ap.add_argument("--politica-tags", help="caminho do politica-tags.json, se não estiver em --config")
    ap.add_argument("--historico", help="historico/ledger.json (atualize antes com ledger.py atualizar)")
    ap.add_argument("--summary", help="markdown com o resumo executivo consolidado (todas as contas)")
    ap.add_argument("--json-out", help="grava também os dados consolidados em JSON")
    ap.add_argument("--carry-from", help="relatório HTML anterior (ou state JSON) para levar checkboxes, notas e jornadas")
    ap.add_argument("--allow-custom-template", action="store_true")
    a = ap.parse_args()
    tpl, digest = check_template(a.allow_custom_template)
    failed = False
    for rd in a.run_dirs:
        errs, warns = validate(rd)
        for w in warns:
            print(f"[aviso] {rd}: {w}", file=sys.stderr)
        for e in errs:
            print(f"[ERRO]  {rd}: {e}", file=sys.stderr)
        failed = failed or bool(errs)
    if failed:
        sys.exit("ERRO: dados da etapa 3 fora do contrato. Corrija e rode validate_ai.py antes de gerar o relatório.")
    summary = read_text(a.summary) if a.summary else None
    orc, pol, cerrs, src = report_model.load_config(a.config, a.orcamento, a.politica_tags)
    for e in cerrs:
        print(f"[ERRO]  {e}", file=sys.stderr)
    if cerrs:
        sys.exit("ERRO: configuração inválida. Corrija os arquivos de config antes de gerar o relatório.")
    led = None
    if a.historico:
        import ledger as L
        if not os.path.exists(a.historico):
            sys.exit(f"ERRO: {a.historico} não existe. Rode antes: ledger.py atualizar --historico {a.historico} <execuções>")
        led = L.load(a.historico)
    data = build(a.run_dirs, a.title, a.subtitle, a.brl_rate, summary, digest, orc=orc, pol=pol, ledger=led, cfg_src=src)
    payload = json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":")).replace("</", "<\\/")
    state = load_state(a.carry_from)
    state_txt = json.dumps(state, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = tpl.replace(PLACEHOLDER, payload, 1).replace(STATE_PLACEHOLDER, state_txt, 1)
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(html)
    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1, default=str)
    tot = sum((f.get("monthly_savings") or 0) for f in data["findings"] if f.get("in_total") and f.get("status") != "FALSE_POSITIVE")
    brl = f"{tot:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    print(f"[build_report] {a.out}: {len(data['accounts'])} conta(s), {len(data['findings'])} achados, economia somável US$ {brl} por mês")


if __name__ == "__main__":
    main()
