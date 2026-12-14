"""
cost_views.py - Visões de custo da v3, a partir do que o collect.py leu do Cost Explorer.

Acrescenta ao costs.json:
  forecast            fim do mês corrente e próximos 3 meses (intervalo de 80%)
  by_tag / mtd_by_tag custo por valor de cada chave de alocação (mês fechado e mês corrente)
  by_cost_category    custo por Cost Category (até duas)
  untagged_by_creator custo sem a primeira tag obrigatória, por aws:createdBy
  week_by_service     últimos 7 dias contra os 7 anteriores, por serviço
  top_resources       recursos mais caros em 14 dias (Cost Explorer por recurso ou estimativa por preço de referência)
"""


def _amt(metrics):
    try:
        return float(list(metrics.values())[0]["Amount"])
    except (IndexError, KeyError, TypeError, ValueError):
        return 0.0


def _groups(results, prefix):
    out = {}
    for p in results or []:
        for g in p.get("Groups", []):
            key = g["Keys"][0]
            val = key.split("$", 1)[1] if "$" in key else key
            out[val] = out.get(val, 0.0) + _amt(g["Metrics"])
    return [{"value": k, "amount": round(v, 2)} for k, v in sorted(out.items(), key=lambda kv: -kv[1]) if abs(v) >= 0.01]


def build(R, C, est):
    ce = R.g("cost_explorer")
    # previsão
    fc = {"month_end": None, "low": None, "high": None, "next": []}
    rest = ce.get("forecast_rest_of_month")
    mtd = C.get("mtd_total") or 0.0
    if rest and rest.get("Total"):
        r_amt = float(rest["Total"].get("Amount") or 0)
        fc["month_end"] = round(mtd + r_amt, 2)
        rows = rest.get("ForecastResultsByTime") or []
        if rows:
            lo = sum(float(x.get("PredictionIntervalLowerBound") or 0) for x in rows)
            hi = sum(float(x.get("PredictionIntervalUpperBound") or 0) for x in rows)
            fc["low"], fc["high"] = round(mtd + lo, 2), round(mtd + hi, 2)
    elif C.get("mtd_total") is not None and C.get("daily"):
        # sem previsão do Cost Explorer: média dos últimos 7 dias projetada até o fim do mês (marcada como estimativa)
        import calendar
        import datetime as dt
        last7 = [d["amount"] for d in C["daily"][-7:]]
        if last7:
            today = dt.date.fromisoformat(C["daily"][-1]["date"]) + dt.timedelta(days=1)
            days_left = calendar.monthrange(today.year, today.month)[1] - today.day + 1
            fc["month_end"] = round(mtd + sum(last7) / len(last7) * days_left, 2)
            fc["source"] = "estimativa"
    for x in ((ce.get("forecast_next_3") or {}).get("ForecastResultsByTime") or []):
        fc["next"].append({"month": x["TimePeriod"]["Start"][:7], "mean": round(float(x.get("MeanValue") or 0), 2),
                           "low": round(float(x.get("PredictionIntervalLowerBound") or 0), 2),
                           "high": round(float(x.get("PredictionIntervalUpperBound") or 0), 2)})
    fc.setdefault("source", "cost_explorer" if rest or fc["next"] else None)
    C["forecast"] = fc
    # alocação
    C["by_tag"] = {k: _groups(v, k) for k, v in (ce.get("by_tag") or {}).items()}
    C["mtd_by_tag"] = {k: _groups(v, k) for k, v in (ce.get("mtd_by_tag") or {}).items()}
    C["by_cost_category"] = {k: _groups(v, k) for k, v in (ce.get("by_cost_category") or {}).items()}
    C["tag_keys_requested"] = ce.get("tag_keys_requested") or []
    C["active_tags"] = ce.get("active_cost_allocation_tags") or []
    C["untagged_by_creator"] = None
    if ce.get("untagged_by_creator") is not None:
        C["untagged_by_creator"] = {"key": ce.get("untagged_key"), "rows": _groups(ce["untagged_by_creator"], "aws:createdBy")}
    # semana por serviço
    daily = {}
    days = set()
    for p in ce.get("daily_by_service_14d") or []:
        d = p["TimePeriod"]["Start"]
        days.add(d)
        for g in p.get("Groups", []):
            daily.setdefault(g["Keys"][0], {})[d] = _amt(g["Metrics"])
    ds = sorted(days)
    wk = []
    if len(ds) >= 8:
        a, b = ds[:len(ds) - 7], ds[-7:]
        for svc, vals in daily.items():
            this = sum(vals.get(d, 0) for d in b)
            prev = sum(vals.get(d, 0) for d in a) * (7.0 / max(1, len(a)))
            if this < 1 and prev < 1:
                continue
            wk.append({"service": svc, "this_week": round(this, 2), "prev_week": round(prev, 2),
                       "delta_pct": round((this / prev - 1) * 100, 1) if prev >= 1 else None})
        wk.sort(key=lambda x: -x["this_week"])
    C["week_by_service"] = wk[:30]
    C["week_window"] = {"start": ds[-7] if len(ds) >= 7 else None, "end": ds[-1] if ds else None}
    # recursos mais caros
    top = []
    res14 = ce.get("resources_14d")
    if res14:
        agg = {}
        for blk in res14:
            for p in blk.get("results") or []:
                d = p["TimePeriod"]["Start"]
                for g in p.get("Groups", []):
                    rid = g["Keys"][0]
                    if not rid or rid == "NoResourceId":
                        continue
                    x = agg.setdefault(rid, {"id": rid, "service": blk["service"], "days": {}})
                    x["days"][d] = x["days"].get(d, 0) + _amt(g["Metrics"])
        for x in agg.values():
            dd = sorted(x["days"])
            tot = sum(x["days"].values())
            first = sum(x["days"][d] for d in dd[:7])
            last = sum(x["days"][d] for d in dd[7:])
            top.append({"id": x["id"].split("/")[-1] if x["id"].startswith("arn:") else x["id"], "arn": x["id"] if x["id"].startswith("arn:") else None,
                        "service": x["service"], "amount_14d": round(tot, 2),
                        "delta_pct": round((last / first - 1) * 100, 1) if first > 0 and len(dd) > 7 else None})
        C["top_resources_source"] = "cost_explorer"
    else:
        for rid, m in est.items():
            if m:
                top.append({"id": rid, "arn": None, "service": None, "amount_14d": round(m * 14 / 30.0, 2), "delta_pct": None})
        C["top_resources_source"] = "estimativa"
    top.sort(key=lambda x: -x["amount_14d"])
    C["top_resources"] = top[:25]
    return C
