#!/usr/bin/env python3
"""
validate_ai.py - Valida os arquivos da etapa 3 (IA) em <execucao>/ai/ contra o contrato fixo
(references/ai-output-schemas.md). Qualquer IA que rode a skill precisa passar por aqui.

Uso:  python3 validate_ai.py <execucao> [<execucao2> ...]
Sai com codigo 1 se houver erro.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import writing_rules as W  # noqa: E402

ALLOWED = {"ai_findings.json", "ai_annotations.json", "ai_versions.json", "well_architected.json",
           "finops_maturity.json", "executive_summary.md"}
SEVS = {"CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"}
CATS = {"idle", "rightsizing", "modernization", "pricing_model", "scheduling", "storage", "data_transfer",
        "lifecycle", "governance", "architecture", "hygiene"}
LEVELS = {"HIGH", "MEDIUM", "LOW"}
PATHS = {"iac", "gmud", "manual"}
FORBIDDEN = [("time global", "não cite 'time global': a própria célula executa a mudança (use execution_path iac/gmud/manual)")]
HORIZONS = {"quick_win", "d30_60", "d60_90", "backlog"}
STATUSES = {"NEW", "ACCEPTED", "IN_PROGRESS", "DONE", "WONT_FIX", "FALSE_POSITIVE"}
VSTATUS = {"STANDARD", "ENDING_SOON", "EXTENDED", "DEPRECATED", "UNSUPPORTED", "ANNOUNCED", "UNKNOWN"}
WA_STATUS = {"MEETS", "PARTIAL", "NOT_MEETS", "NOT_EVALUATED"}
PILLARS = {"Excelência Operacional", "Segurança", "Confiabilidade", "Eficiência de Desempenho", "Otimização de Custos", "Sustentabilidade"}
PHASES = {"INFORM", "OPTIMIZE", "OPERATE"}
MATURITY = {"CRAWL", "WALK", "RUN", "NOT_EVALUATED"}
REQ_FINDING = ["id", "rule_id", "title", "description", "service", "category", "severity", "region", "resources",
               "monthly_savings", "confidence", "effort", "change_risk", "execution_path", "horizon", "recommendation", "evidence"]


def _num_or_null(v):
    return v is None or (isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0)


def validate(run_dir):
    errs, warns = [], []
    ai = os.path.join(run_dir, "ai")
    if not os.path.isdir(ai):
        return errs, ["sem pasta ai/ (etapa 3 não executada) - o relatório sai só com as regras determinísticas"]
    for fn in os.listdir(ai):
        if fn not in ALLOWED:
            errs.append(f"arquivo não permitido em ai/: {fn} (permitidos: {', '.join(sorted(ALLOWED))})")
    known = set()
    try:
        known = {f["id"] for f in json.load(open(os.path.join(run_dir, "findings.json")))}
    except (OSError, ValueError):
        warns.append("findings.json não encontrado (rode analyze.py antes)")

    def load(fn):
        p = os.path.join(ai, fn)
        if not os.path.exists(p):
            return None
        try:
            with open(p) as fh:
                return json.load(fh)
        except ValueError as e:
            errs.append(f"{fn}: JSON inválido ({e})")
            return None

    af = load("ai_findings.json")
    if af is not None:
        if not isinstance(af, list):
            errs.append("ai_findings.json deve ser uma lista")
            af = []
        ids = set()
        for i, f in enumerate(af):
            w = f"ai_findings.json[{i}]"
            if not isinstance(f, dict):
                errs.append(f"{w}: deve ser objeto")
                continue
            for k in REQ_FINDING:
                if k not in f:
                    errs.append(f"{w}: campo obrigatório ausente '{k}'")
            if not str(f.get("id", "")).startswith("AI-"):
                errs.append(f"{w}: id deve começar com 'AI-'")
            if f.get("id") in ids:
                errs.append(f"{w}: id duplicado {f.get('id')}")
            ids.add(f.get("id"))
            if f.get("severity") not in SEVS:
                errs.append(f"{w}: severity inválida {f.get('severity')}")
            if f.get("category") not in CATS:
                errs.append(f"{w}: category inválida {f.get('category')} (use: {', '.join(sorted(CATS))})")
            for k, allowed in (("confidence", LEVELS), ("effort", LEVELS), ("change_risk", LEVELS),
                               ("execution_path", PATHS), ("horizon", HORIZONS)):
                if k in f and f[k] not in allowed:
                    errs.append(f"{w}: {k} inválido {f[k]} (use: {', '.join(sorted(allowed))})")
            for k in ("monthly_savings", "monthly_cost", "cost_avoidance"):
                if k in f and not _num_or_null(f[k]):
                    errs.append(f"{w}: {k} deve ser número >= 0 ou null")
            if not isinstance(f.get("resources", []), list) or not all(isinstance(r, dict) and "id" in r for r in f.get("resources", [])):
                errs.append(f"{w}: resources deve ser lista de objetos com 'id'")
            if f.get("monthly_savings") and not f.get("evidence"):
                errs.append(f"{w}: economia informada sem 'evidence' (de onde veio o número?)")
            if "steps" in f and not isinstance(f["steps"], list):
                errs.append(f"{w}: steps deve ser lista")
            if "implementation" in f and not (isinstance(f["implementation"], list) and all(isinstance(x, str) for x in f["implementation"])):
                errs.append(f"{w}: implementation deve ser lista de strings (comandos/trechos de IaC)")
            if not f.get("analysis"):
                warns.append(f"{w}: sem 'analysis' (explique tecnicamente o que foi analisado: métricas, idades, custos, configuração)")
            refs = f.get("refs", {})
            if refs and not isinstance(refs, dict):
                errs.append(f"{w}: refs deve ser objeto {{waf, finops, docs}}")
            for wid in (refs or {}).get("waf", []) or []:
                if not re.match(r"^(COST|SEC|REL|PERF|OPS|SUS)\d{2}(-BP\d{2})?$", str(wid)):
                    errs.append(f"{w}: referência WA inválida '{wid}' (ex.: COST06-BP03)")
        known |= ids

    ann = load("ai_annotations.json")
    if ann is not None:
        if not isinstance(ann, dict):
            errs.append("ai_annotations.json deve ser objeto {id_do_achado: {...}}")
        else:
            okk = {"severity", "priority", "note", "false_positive", "monthly_savings", "cost_avoidance", "execution_path",
                   "horizon", "status", "confidence", "analysis", "recommendation", "implementation", "steps", "title"}
            for fid, a in ann.items():
                if known and fid not in known:
                    warns.append(f"ai_annotations.json: id '{fid}' não existe em findings.json/ai_findings.json")
                if not isinstance(a, dict):
                    errs.append(f"ai_annotations.json[{fid}]: deve ser objeto")
                    continue
                bad = set(a) - okk
                if bad:
                    errs.append(f"ai_annotations.json[{fid}]: campos não permitidos {sorted(bad)}")
                if "severity" in a and a["severity"] not in SEVS:
                    errs.append(f"ai_annotations.json[{fid}]: severity inválida")
                if "priority" in a and not (isinstance(a["priority"], int) and a["priority"] >= 1):
                    errs.append(f"ai_annotations.json[{fid}]: priority deve ser inteiro >= 1")
                if "status" in a and a["status"] not in STATUSES:
                    errs.append(f"ai_annotations.json[{fid}]: status inválido")
                if "execution_path" in a and a["execution_path"] not in PATHS:
                    errs.append(f"ai_annotations.json[{fid}]: execution_path inválido")
                if "horizon" in a and a["horizon"] not in HORIZONS:
                    errs.append(f"ai_annotations.json[{fid}]: horizon inválido")
                for k in ("monthly_savings", "cost_avoidance"):
                    if k in a and not _num_or_null(a[k]):
                        errs.append(f"ai_annotations.json[{fid}]: {k} deve ser número >= 0 ou null")
                for k in ("implementation", "steps"):
                    if k in a and not (isinstance(a[k], list) and all(isinstance(x, str) for x in a[k])):
                        errs.append(f"ai_annotations.json[{fid}]: {k} deve ser lista de strings")
                if ("severity" in a or "false_positive" in a or "monthly_savings" in a) and not (a.get("note") or a.get("analysis")):
                    errs.append(f"ai_annotations.json[{fid}]: mudança de severidade/economia/falso positivo exige 'note' com a justificativa")

    av = load("ai_versions.json")
    if av is not None:
        if not isinstance(av, list):
            errs.append("ai_versions.json deve ser lista")
        else:
            for i, v in enumerate(av):
                w = f"ai_versions.json[{i}]"
                for k in ("service", "resource", "current", "notes", "sources"):
                    if k not in v:
                        errs.append(f"{w}: campo obrigatório ausente '{k}'")
                if "status" in v and v["status"] not in VSTATUS:
                    errs.append(f"{w}: status inválido {v['status']}")
                src = v.get("sources") or []
                if not isinstance(src, list) or not src or not all(str(s).startswith("http") for s in src):
                    errs.append(f"{w}: 'sources' deve ter ao menos 1 URL oficial (não invente datas de EOL)")
                for k in ("end_standard", "end_extended"):
                    if v.get(k) and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(v[k])):
                        errs.append(f"{w}: {k} deve ser AAAA-MM-DD")

    wa = load("well_architected.json")
    if wa is not None:
        if not isinstance(wa, dict):
            errs.append("well_architected.json deve ser objeto {cost: [...], other_pillars: [...]}")
        else:
            for i, q in enumerate(wa.get("cost", [])):
                if not re.match(r"^COST(0[1-9]|1[01])$", str(q.get("id"))):
                    errs.append(f"well_architected.json cost[{i}]: id deve ser COST01..COST11")
                if q.get("status") not in WA_STATUS:
                    errs.append(f"well_architected.json cost[{i}]: status inválido (use {', '.join(sorted(WA_STATUS))})")
            for i, p in enumerate(wa.get("other_pillars", [])):
                if p.get("pillar") not in PILLARS:
                    errs.append(f"well_architected.json other_pillars[{i}]: pillar inválido (use {', '.join(sorted(PILLARS))})")
                if "status" in p and p["status"] not in WA_STATUS:
                    errs.append(f"well_architected.json other_pillars[{i}]: status inválido")
                if not p.get("notes"):
                    errs.append(f"well_architected.json other_pillars[{i}]: 'notes' obrigatório")

    fo = load("finops_maturity.json")
    if fo is not None:
        if not isinstance(fo, dict):
            errs.append("finops_maturity.json deve ser objeto {phase, capabilities}")
        else:
            if "phase" in fo and fo["phase"] not in PHASES:
                errs.append("finops_maturity.json: phase inválida (INFORM|OPTIMIZE|OPERATE)")
            for i, c in enumerate(fo.get("capabilities", [])):
                if c.get("maturity") not in MATURITY:
                    errs.append(f"finops_maturity.json capabilities[{i}]: maturity inválida (CRAWL|WALK|RUN|NOT_EVALUATED)")
                if not c.get("capability"):
                    errs.append(f"finops_maturity.json capabilities[{i}]: 'capability' obrigatório")

    # regras de escrita (docs/WRITING.md) em todo texto exibido produzido na etapa 3
    for fn in sorted(ALLOWED):
        pth = os.path.join(ai, fn)
        if not os.path.exists(pth):
            continue
        if fn.endswith(".md"):
            items = [("texto", open(pth, encoding="utf-8").read())]
        else:
            try:
                items = list(W.walk(json.load(open(pth, encoding="utf-8"))))
            except ValueError:
                continue
        for where, txt in items:
            for name, trecho, fix in W.check_text(txt):
                errs.append(f"{fn} {where}: {name} em \"{trecho.strip()}\" ({fix})")
    for i, f in enumerate(load("ai_findings.json") or [] if os.path.exists(os.path.join(ai, "ai_findings.json")) else []):
        if isinstance(f, dict) and not str(f.get("id", "")).startswith("AI-"):
            warns.append(f"ai_findings.json[{i}]: id '{f.get('id')}' fora do padrão AI-<TEMA>-<hash>; o histórico usa o id para acompanhar o item")
    p = os.path.join(ai, "executive_summary.md")
    if os.path.exists(p):
        txt = open(p, encoding="utf-8").read()
        if len(txt) > 8000:
            errs.append("executive_summary.md: máximo ~8000 caracteres (~600 palavras)")
        if "<script" in txt.lower() or "<iframe" in txt.lower():
            errs.append("executive_summary.md: HTML ativo não é permitido (use markdown simples)")
    return errs, warns


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    bad = False
    for rd in sys.argv[1:]:
        errs, warns = validate(rd)
        for w in warns:
            print(f"[aviso] {rd}: {w}")
        for e in errs:
            print(f"[ERRO]  {rd}: {e}")
        if errs:
            bad = True
        else:
            print(f"[ok]    {rd}: arquivos de IA válidos")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
