"""
report_model.py - Cálculos compartilhados entre build_report.py e ledger.py (v3).

  load_config(dir)            lê e valida config/orcamento.json e config/politica-tags.json
  tag_compliance(tags, pol)   % de recursos com as tags obrigatórias, por chave, conta, squad e tipo
  allocation(costs, tags, pol) showback por squad e centro de custo, com rateio do compartilhado
  kpi_snapshot(...)           valores dos indicadores de uma coleta (guardados no histórico para as curvas)

Os arquivos de configuração usam chaves em português, as mesmas que a página "Orçamento e câmbio" exporta.
"""
import json
import os
import re

ENV_ORDER = {"PRD": 0, "HML": 1, "DEV": 2, "TOOLS": 3, "SANDBOX": 4}


# ------------------------------------------------------------------------------------------------ configuração
def _load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def validate_orcamento(cfg, known_accounts=None):
    errs = []
    if not isinstance(cfg, dict):
        return ["orcamento.json: o conteúdo precisa ser um objeto JSON"]
    cb = cfg.get("cambio") or {}
    rate = cb.get("reais_por_dolar")
    if not isinstance(rate, (int, float)) or rate <= 0:
        errs.append("orcamento.json: cambio.reais_por_dolar precisa ser um número maior que zero")
    seen = {}
    for i, p in enumerate(cfg.get("produtos") or []):
        nome = (p.get("nome") or "").strip()
        tag = nome or f"produto {i + 1}"
        if not nome:
            errs.append(f"orcamento.json: {tag} está sem nome")
        contas = p.get("contas") or []
        if not contas:
            errs.append(f"orcamento.json: {tag} precisa de ao menos uma conta")
        for c in contas:
            if not re.fullmatch(r"\d{12}", str(c)):
                errs.append(f"orcamento.json: {tag} tem a conta '{c}', que não tem 12 dígitos")
            if c in seen:
                errs.append(f"orcamento.json: a conta {c} está em {seen[c]} e em {tag}; cada conta só pode estar em um produto")
            seen[c] = tag
        om = p.get("orcamento_mensal") or {}
        if om.get("moeda") not in ("BRL", "USD"):
            errs.append(f"orcamento.json: {tag} precisa de orcamento_mensal.moeda BRL ou USD")
        if not isinstance(om.get("valor"), (int, float)) or om.get("valor") <= 0:
            errs.append(f"orcamento.json: {tag} precisa de orcamento_mensal.valor maior que zero")
        div = p.get("divisao_por_conta")
        if div:
            fora = [c for c in div if c not in contas]
            if fora:
                errs.append(f"orcamento.json: {tag} divide orçamento para conta fora do produto: {', '.join(fora)}")
            tot = sum(v for v in div.values() if isinstance(v, (int, float)))
            if isinstance(om.get("valor"), (int, float)) and tot > om["valor"] + 0.5:
                errs.append(f"orcamento.json: em {tag} a divisão por conta ({tot:,.0f}) passa do orçamento ({om['valor']:,.0f})")
    me = cfg.get("meta_economia")
    if me is not None:
        if me.get("moeda", "USD") not in ("BRL", "USD"):
            errs.append("orcamento.json: meta_economia.moeda precisa ser BRL ou USD")
        if not isinstance(me.get("valor_mensal"), (int, float)) or me["valor_mensal"] <= 0:
            errs.append("orcamento.json: meta_economia.valor_mensal precisa ser maior que zero")
    metas = cfg.get("metas") or {}
    known = {"cobertura_sp_prd", "cpu_nos_eks_prd", "orfaos", "idade_media_dias", "desvio_previsao_pct"}
    for k, v in metas.items():
        if k not in known:
            errs.append(f"orcamento.json: meta desconhecida '{k}' (aceitas: {', '.join(sorted(known))})")
        elif not isinstance(v, (int, float)):
            errs.append(f"orcamento.json: metas.{k} precisa ser um número")
    return errs


def validate_politica(pol):
    errs = []
    if not isinstance(pol, dict):
        return ["politica-tags.json: o conteúdo precisa ser um objeto JSON"]
    keys = pol.get("chaves_obrigatorias") or []
    if not keys:
        errs.append("politica-tags.json: informe ao menos uma chave em chaves_obrigatorias")
    for k in keys:
        if not (k.get("chave") or "").strip():
            errs.append("politica-tags.json: toda chave obrigatória precisa do campo 'chave'")
        if k.get("formato"):
            try:
                re.compile(k["formato"])
            except re.error as e:
                errs.append(f"politica-tags.json: formato inválido em {k.get('chave')}: {e}")
    meta = pol.get("meta") or {}
    if meta and not (isinstance(meta.get("percentual"), (int, float)) and 0 < meta["percentual"] <= 100):
        errs.append("politica-tags.json: meta.percentual precisa estar entre 1 e 100")
    comp = pol.get("compartilhado") or {}
    if comp and comp.get("regra", "proporcional") not in ("proporcional", "igual"):
        errs.append("politica-tags.json: compartilhado.regra aceita 'proporcional' ou 'igual'")
    return errs


def load_config(config_dir=None, orcamento=None, politica=None):
    """Devolve (orcamento, politica, erros, origem). Arquivo ausente não é erro: a página mostra como configurar."""
    errs, src = [], {}
    orc = pol = None
    po = orcamento or (os.path.join(config_dir, "orcamento.json") if config_dir else None)
    pp = politica or (os.path.join(config_dir, "politica-tags.json") if config_dir else None)
    if po and os.path.exists(po):
        try:
            orc = _load(po)
            errs += validate_orcamento(orc)
            src["orcamento"] = po
        except ValueError as e:
            errs.append(f"{po}: JSON inválido ({e})")
    if pp and os.path.exists(pp):
        try:
            pol = _load(pp)
            errs += validate_politica(pol)
            src["politica"] = pp
        except ValueError as e:
            errs.append(f"{pp}: JSON inválido ({e})")
    return orc, pol, errs, src


def config_for_page(orc, rate_fallback=None, source=None, version=None):
    """Formato usado pelo template (o mesmo da demo)."""
    if not orc:
        if rate_fallback:
            return {"rate": rate_fallback, "rateLabel": "taxa informada no build", "rateFrom": None, "products": [],
                    "source": "--brl-rate"}
        return None
    cb = orc.get("cambio") or {}
    prods = []
    for i, p in enumerate(orc.get("produtos") or []):
        om = p.get("orcamento_mensal") or {}
        prods.append({"id": f"p{i + 1}", "name": p.get("nome"), "accounts": list(p.get("contas") or []),
                      "budget": {"cur": om.get("moeda", "USD"), "value": om.get("valor")},
                      "split": dict(p["divisao_por_conta"]) if p.get("divisao_por_conta") else None})
    me = orc.get("meta_economia") or {}
    goal = {"cur": me.get("moeda", "USD"), "value": me.get("valor_mensal"), "by": me.get("prazo")} if me.get("valor_mensal") else None
    return {"rate": cb.get("reais_por_dolar"), "rateLabel": cb.get("origem") or "", "rateFrom": cb.get("vale_a_partir_de"),
            "products": prods, "savingsGoal": goal, "goals": dict(orc.get("metas") or {}),
            "source": (source or "config/orcamento.json") + (f", versão de {version}" if version else "")}


# ------------------------------------------------------------------------------------------------ tags
def _valid(val, rule):
    if val is None or str(val).strip() == "":
        return False
    if rule.get("valores") and val not in rule["valores"]:
        return False
    if rule.get("formato") and not re.fullmatch(rule["formato"], str(val)):
        return False
    return True


def tag_compliance(tags, pol, accounts=None):
    """tags = lista de tags.json de todas as contas. Devolve None sem política."""
    if not pol:
        return None
    keys = [k for k in (pol.get("chaves_obrigatorias") or []) if k.get("chave")]
    ignore = set(pol.get("tipos_ignorados") or [])
    exc = {}
    for e in pol.get("excecoes") or []:
        exc.setdefault(e.get("tipo"), set()).update(e.get("dispensa") or [])
    rows = [t for t in tags if t.get("type") not in ignore]
    total = len(rows)
    ok_all = 0
    by_key = {k["chave"]: {"key": k["chave"], "ok": 0, "missing": 0, "invalid": 0} for k in keys}
    by_acc, by_squad, by_type = {}, {}, {}
    missing = []
    sq_key = next((k for k in (pol.get("chaves_alocacao") or []) if k), "squad")
    for t in rows:
        tg = t.get("tags") or {}
        bad = []
        for k in keys:
            if k["chave"] in exc.get(t.get("type"), set()):
                by_key[k["chave"]]["ok"] += 1
                continue
            v = tg.get(k["chave"])
            if v is None or str(v).strip() == "":
                by_key[k["chave"]]["missing"] += 1
                bad.append(k["chave"])
            elif not _valid(v, k):
                by_key[k["chave"]]["invalid"] += 1
                bad.append(k["chave"] + " (valor fora da política)")
            else:
                by_key[k["chave"]]["ok"] += 1
        good = not bad
        ok_all += 1 if good else 0
        for bucket, name in ((by_acc, t.get("account_id")), (by_squad, tg.get(sq_key) or ""), (by_type, f"{t.get('service')} {t.get('type')}")):
            b = bucket.setdefault(name, {"name": name, "total": 0, "ok": 0, "cost_missing": 0.0})
            b["total"] += 1
            b["ok"] += 1 if good else 0
            if not good:
                b["cost_missing"] += t.get("est_monthly") or 0
        if not good:
            missing.append({"account_id": t.get("account_id"), "region": t.get("region"), "service": t.get("service"), "type": t.get("type"),
                            "id": t.get("id"), "name": t.get("name"), "missing": bad, "est_monthly": t.get("est_monthly"),
                            "squad": tg.get(sq_key)})

    def pct(b):
        return round(b["ok"] / b["total"] * 100, 1) if b["total"] else None
    for b in list(by_acc.values()) + list(by_squad.values()) + list(by_type.values()):
        b["pct"] = pct(b)
        b["cost_missing"] = round(b["cost_missing"], 2)
    for k in by_key.values():
        n = k["ok"] + k["missing"] + k["invalid"]
        k["pct"] = round(k["ok"] / n * 100, 1) if n else None
    missing.sort(key=lambda m: -(m.get("est_monthly") or 0))
    meta = pol.get("meta") or {}
    return {"keys": [k["chave"] for k in keys], "rules": keys, "total": total, "ok": ok_all,
            "pct": round(ok_all / total * 100, 1) if total else None,
            "goal": meta.get("percentual"), "goal_date": meta.get("prazo"),
            "by_key": list(by_key.values()), "by_account": sorted(by_acc.values(), key=lambda b: b["name"] or ""),
            "by_squad": sorted(by_squad.values(), key=lambda b: (b["name"] == "", -(b["total"]))),
            "by_type": sorted(by_type.values(), key=lambda b: -(b["total"] - b["ok"]))[:20],
            "missing": missing[:300], "ignored_types": sorted(ignore)}


# ------------------------------------------------------------------------------------------------ alocação
def allocation(costs, tags, pol, accounts):
    """Showback do último mês fechado. Fonte: Cost Explorer pelas tags ativadas; sem elas, estimativa pelos recursos."""
    keys = [k for k in ((pol or {}).get("chaves_alocacao") or ["squad", "centro-custo"]) if k]
    comp = (pol or {}).get("compartilhado") or {}
    out = {"keys": keys, "dims": {}, "shared_rule": comp or None}
    acc_total = sum((costs.get(a["id"]) or {}).get("last_month_total") or 0 for a in accounts)
    for key in keys:
        rows, src, unalloc, active_any = {}, "cost_explorer", 0.0, False
        missing_accounts = []
        for a in accounts:
            c = costs.get(a["id"]) or {}
            bt = (c.get("by_tag") or {}).get(key)
            if bt is None:
                missing_accounts.append(a["id"])
                continue
            active_any = True
            for r in bt:
                if r["value"]:
                    rows[r["value"]] = rows.get(r["value"], 0.0) + r["amount"]
                else:
                    unalloc += r["amount"]
        if not active_any:
            # estimativa: preço de referência dos recursos com a tag
            src = "estimativa"
            unalloc = 0.0
            for t in tags:
                v = (t.get("tags") or {}).get(key)
                m = t.get("est_monthly") or 0
                if v:
                    rows[v] = rows.get(v, 0.0) + m
                else:
                    unalloc += m
        elif missing_accounts:
            src = "cost_explorer_parcial"
        shared_vals = set(comp.get("valores") or []) if comp.get("chave") == key else set()
        direct = {k: v for k, v in rows.items() if k not in shared_vals}
        shared = sum(v for k, v in rows.items() if k in shared_vals)
        dsum = sum(direct.values()) or 1
        res = []
        for k, v in sorted(direct.items(), key=lambda kv: -kv[1]):
            part = (v / dsum) if comp.get("regra", "proporcional") == "proporcional" else (1.0 / max(1, len(direct)))
            res.append({"name": k, "direct": round(v, 2), "shared": round(shared * part, 2), "total": round(v + shared * part, 2)})
        tot = sum(rows.values()) + unalloc
        out["dims"][key] = {"source": src, "rows": res, "shared_total": round(shared, 2), "shared_values": sorted(shared_vals),
                            "unallocated": round(unalloc, 2), "total": round(tot, 2),
                            "pct_allocated": round((1 - unalloc / tot) * 100, 1) if tot else None,
                            "missing_accounts": missing_accounts, "account_total": round(acc_total, 2)}
    return out


# ------------------------------------------------------------------------------------------------ indicadores
def kpi_snapshot(data):
    """Valores de uma coleta; o histórico guarda um por execução para desenhar as curvas."""
    accs = data.get("accounts") or []
    costs = data.get("costs") or {}
    lm = sum((costs.get(a["id"]) or {}).get("last_month_total") or 0 for a in accs)
    fc = [((costs.get(a["id"]) or {}).get("forecast") or {}).get("month_end") for a in accs]
    tc = data.get("tag_compliance") or {}
    al = (data.get("alloc") or {}).get("dims") or {}
    first = next(iter(al.values()), None)
    vals = [((((data.get("commitments") or {}).get(a["id"]) or {}).get("sp") or {}).get("coverage_pct"),
             (((data.get("commitments") or {}).get(a["id"]) or {}).get("sp") or {}).get("on_demand_cost") or 1) for a in accs if a.get("env") == "PRD"]
    vals = [(v, w) for v, w in vals if v is not None]
    sp_pct = round(sum(v * w for v, w in vals) / sum(w for _, w in vals), 1) if vals else None
    orphans = sum(len(f.get("resources") or []) or 1 for f in data.get("findings", [])
                  if f.get("category") == "idle" and f.get("status") not in ("FALSE_POSITIVE", "WONT_FIX"))
    eks = (data.get("workloads") or {}).get("eks") or []
    prd_eks = [c for c in eks if c.get("env") == "PRD" and (c.get("ci") or {}).get("cpu_use") is not None]
    eks_cpu = round(sum(c["ci"]["cpu_use"] for c in prd_eks) / len(prd_eks), 1) if prd_eks else None
    return {"spend_last_month": round(lm, 2), "forecast_month_end": round(sum(x for x in fc if x), 2) if any(fc) else None,
            "tags_pct": tc.get("pct"), "alloc_pct": (first or {}).get("pct_allocated"), "sp_coverage_prd": sp_pct,
            "orphans": orphans, "eks_cpu_prd": eks_cpu}
