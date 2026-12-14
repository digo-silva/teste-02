#!/usr/bin/env python3
"""
run_checks.py - verificação completa da skill aws-finops-audit (sem acesso à AWS).

Uso:
  python3 tests/run_checks.py             # estático, configuração, histórico e pipeline offline com a demo
  python3 tests/run_checks.py --browser   # + teste no Chrome/Chromium com Playwright
  python3 tests/run_checks.py --keep /tmp/finops-check   # mantém os arquivos gerados

Código de saída 0 só se tudo passar. Ver docs/TESTING.md.
"""
import argparse
import copy
import glob
import hashlib
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
TEMPLATE = os.path.join(ROOT, "assets", "report_template.html")
CFG = os.path.join(ROOT, "assets", "config-exemplo")
sys.path.insert(0, SCRIPTS)
RESULTS = []
VIEWS = ["resumo", "acoes", "semana", "mes", "historico", "custos", "alocacao", "tags", "jornada", "eks", "compromissos",
         "rede", "versoes", "wa", "finops", "cobertura", "ajustes"]


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("[ok]    " if ok else "[ERRO]  ") + name + ("" if ok or not detail else f" -> {detail}"))
    return ok


def run(cmd, env=None):
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return r.returncode, r.stdout + r.stderr


def template_js():
    tpl = open(TEMPLATE, encoding="utf-8").read()
    i = tpl.index("<script>\n(function(){")
    return tpl, tpl[i + 8: tpl.rindex("</script>")]


def help_keys(js):
    blk = js[js.find("var HELP="):js.find("var pop=")]
    return set(re.findall(r'^\s*"?([a-z0-9-]+)"?:\[', blk, re.M))


# ------------------------------------------------------------------------------------------------ estático
def static_checks():
    bad = []
    for p in glob.glob(os.path.join(SCRIPTS, "**", "*.py"), recursive=True) + [os.path.abspath(__file__)]:
        try:
            py_compile.compile(p, doraise=True)
        except py_compile.PyCompileError as e:
            bad.append(f"{os.path.relpath(p, ROOT)}: {e.msg}")
    check("py_compile de todos os scripts", not bad, "; ".join(bad))
    tpl, js = template_js()
    want = open(os.path.join(ROOT, "assets", "report_template.sha256")).read().split()[0]
    got = hashlib.sha256(tpl.encode("utf-8")).hexdigest()
    check("SHA-256 do template confere", want == got, f"esperado {want[:12]}, atual {got[:12]}")
    check("template tem os placeholders de dados e estado", "/*__FINOPS_DATA__*/" in tpl and "/*__FINOPS_STATE__*/" in tpl)
    if shutil.which("node"):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(js)
        rc, out = run(["node", "--check", fh.name])
        os.unlink(fh.name)
        check("JavaScript do template (node --check)", rc == 0, out.strip()[:300])
    hd = help_keys(js)
    used = set(re.findall(r'help\("([a-z0-9-]+)"\)', js)) | set(re.findall(r'help:"([a-z0-9-]+)"', js)) \
        | set(re.findall(r'section\((?:"[^"]*"|[^,"]+),"([a-z0-9-]+)"', js))
    missing = sorted(used - hd)
    check(f"ajuda '?': {len(used)} chaves usadas no código, todas com texto em HELP", not missing and len(hd) > 60, ", ".join(missing))
    import playbooks
    src = open(os.path.join(SCRIPTS, "analyze.py"), encoding="utf-8").read()
    rules = set(re.findall(r'self\.add\(\s*"([A-Z0-9-]+[A-Z0-9])"', src))
    nopb = sorted(r for r in rules if r not in playbooks.PB)
    check(f"'Como aplicar' para as {len(rules)} regras do analyze.py", not nopb, ", ".join(nopb))
    wl = open(os.path.join(SCRIPTS, "workloads.py"), encoding="utf-8").read()
    n_add, n_impl = wl.count("E.add("), wl.count("impl=[")
    check("regras de workloads.py passam 'impl' próprio", n_add and n_add == n_impl, f"{n_add} regras, {n_impl} impl")
    # textos fixos do template e das regras sem as expressões proibidas
    import writing_rules as W
    hits = []
    strs = re.findall(r'"((?:[^"\\]|\\.){12,})"', js)
    for s in strs:
        if s.startswith(("http", "aws-finops", "data-help")) or "(" in s[:3]:
            continue
        for name, trecho, _ in W.check_text(s.replace("\\u2014", "")):
            if name in ("travessão",) and re.fullmatch(r"\s*—\s*", s):
                continue
            hits.append(f"template: {name} em '{trecho.strip()[:60]}'")
    for p in (os.path.join(SCRIPTS, "workloads.py"), os.path.join(SCRIPTS, "cost_views.py"), os.path.join(SCRIPTS, "ledger.py")):
        txt = open(p, encoding="utf-8").read()
        for s in re.findall(r'f?"((?:[^"\\]|\\.){20,})"', txt):
            for name, trecho, _ in W.check_text(s):
                hits.append(f"{os.path.basename(p)}: {name} em '{trecho.strip()[:60]}'")
    check("textos do template e das regras da v3 seguem docs/WRITING.md", not hits, " | ".join(hits[:5]))
    for f in ("SKILL.md", "AGENTS.md", "CLAUDE.md", "PROMPT.md", "docs/LEDGER.md", "docs/CONFIG.md", "docs/WRITING.md",
              "references/rules-matrix.md", "schemas/orcamento.schema.json", "schemas/politica-tags.schema.json",
              "schemas/ledger.schema.json", "assets/pipeline/github-actions-finops.yml", "assets/pipeline/buildspec-finops.yml"):
        if not os.path.exists(os.path.join(ROOT, f)):
            check(f"arquivo do harness presente: {f}", False)
            break
    else:
        check("harness da v3 completo (SKILL, AGENTS, docs, schemas, pipeline)", True)


# ------------------------------------------------------------------------------------------------ configuração e escrita
def config_checks(work):
    import report_model as M
    orc, pol, errs, _ = M.load_config(CFG)
    check("config de exemplo válida (orcamento.json e politica-tags.json)", not errs and orc and pol, "; ".join(errs))
    bad = copy.deepcopy(orc)
    bad["produtos"].append({"nome": "Outro", "contas": [orc["produtos"][0]["contas"][0]], "orcamento_mensal": {"moeda": "USD", "valor": 10}})
    bad["produtos"][0]["divisao_por_conta"]["111111111111"] = 10 ** 7
    e = M.validate_orcamento(bad)
    check("orçamento inválido é recusado (conta em dois produtos, divisão acima do total)",
          any("cada conta" in x for x in e) and any("passa do orçamento" in x for x in e), "; ".join(e))
    page = M.config_for_page(orc)
    check("config da página tem produtos, taxa, meta e metas", page["products"] and page["rate"] == 5.4 and page["savingsGoal"] and page["goals"])
    import writing_rules as W
    sample = "É importante notar que esta solução robusta — e abrangente — tem papel crucial. Em resumo, o time global decide."
    names = {n for n, _, _ in W.check_text(sample)}
    want = {"comentário editorial", "tom de propaganda", "travessão", "importância vazia", "time global"}
    check("regras de escrita detectam os sinais do texto de teste", want <= names, ", ".join(sorted(want - names)))
    rd = os.path.join(work, "ai-ruim")
    os.makedirs(os.path.join(rd, "ai"), exist_ok=True)
    json.dump([], open(os.path.join(rd, "findings.json"), "w"))
    json.dump({"X-1": {"analysis": "Vale destacar que a IA recomenda — com urgência."}}, open(os.path.join(rd, "ai", "ai_annotations.json"), "w"))
    rc, out = run([sys.executable, os.path.join(SCRIPTS, "validate_ai.py"), rd])
    check("validate_ai.py recusa texto fora das regras de escrita", rc != 0 and "travessão" in out and "IA" in out, out[-300:])


# ------------------------------------------------------------------------------------------------ histórico
def ledger_checks():
    import ledger as L
    acct = "999999999999"

    def f(fid, rid, cat="idle", src="rule", sav=100.0):
        return {"id": fid, "rule_id": fid.split("-")[0] + "-X", "account_id": acct, "region": "sa-east-1", "category": cat, "title": fid,
                "severity": "LOW", "source": src, "resources": [{"id": rid, "name": "", "detail": ""}], "monthly_savings": sav, "in_total": True}

    def rm(at, ids, fp, errors=()):
        return {acct: {"collected_at": at, "index": {"ids": ids, "fp": fp}, "meta": {"errors": list(errors)}, "ai": True}}
    led = L.empty()
    F1 = [f("A-1", "vol-a"), f("B-1", "i-b", "rightsizing"), f("C-1", "i-c", "idle"), f("D-1", "acc-scope", "governance"),
          f("E-1", "i-e", "idle", "ai"), f("G-1", "vol-g")]
    fp1 = {"vol-a": "x", "i-b": "t=m5", "i-c": "t=m5", "i-e": "t=m5", "vol-g": "x"}
    L.update(led, {"findings": F1, "versions": []}, rm("2026-01-01T00:00:00", list(fp1), fp1), {})
    check("histórico: itens novos entram como aberto", all(led["items"][x["id"]]["status"] == "aberto" for x in F1))
    marks = {"f:G-1": {"done": True, "at": "2026-01-03T00:00:00", "by": "Ana"}, "f:E-1": {"done": True, "at": "2026-01-03T00:00:00", "by": "Bia"}}
    fp2 = {"i-b": "t=m6", "i-c": "t=m5", "i-e": "t=m5", "vol-g": "x"}
    L.update(led, {"findings": [f("G-1", "vol-g")], "versions": []}, rm("2026-01-08T00:00:00", list(fp2), fp2), marks)
    st = {k: v["status"] for k, v in led["items"].items()}
    check("histórico: recurso removido vira confirmado", st["A-1"] == "confirmado" and "removido" in led["items"]["A-1"]["closed_reason"])
    check("histórico: configuração alterada vira confirmado", st["B-1"] == "confirmado" and "configuração" in led["items"]["B-1"]["closed_reason"])
    check("histórico: recurso igual em regra de uso vira saiu_da_regra", st["C-1"] == "saiu_da_regra" and led["items"]["C-1"]["savings_confirmed"] is None)
    check("histórico: item sem recurso indexável vira confirmado (condição deixou de existir)", st["D-1"] == "confirmado")
    check("histórico: item da análise marcado fecha como fechado_manual", st["E-1"] == "fechado_manual")
    check("histórico: marcação desmentida pela coleta volta para a fila", st["G-1"] == "aberto" and led["items"]["G-1"]["mark_failed"])
    n_ev = len(led["events"])
    L.update(led, {"findings": [f("G-1", "vol-g")], "versions": []}, rm("2026-01-08T00:00:00", list(fp2), fp2), {})
    check("histórico: a mesma coleta duas vezes não gera transições", len(led["events"]) == n_ev)
    fp3 = dict(fp2, **{"vol-a": "x"})
    L.update(led, {"findings": [f("A-1", "vol-a"), f("G-1", "vol-g")], "versions": []}, rm("2026-01-15T00:00:00", list(fp3), fp3), {})
    a1 = led["items"]["A-1"]
    check("histórico: item confirmado que volta vira aberto com reabertura", a1["status"] == "aberto" and a1["reopened"] == 1 and a1["reopened_at"])
    L.update(led, {"findings": [f("G-1", "vol-g")], "versions": []},
             rm("2026-01-22T00:00:00", ["vol-g"], {"vol-g": "x"}, [{"service": "ec2", "region": "sa-east-1", "kind": "access_denied"}]), {})
    check("histórico: falha de leitura não confirma nada", led["items"]["A-1"]["status"] == "aberto" and led["items"]["A-1"].get("unverified_at"))
    try:
        import jsonschema
        sch = json.load(open(os.path.join(ROOT, "schemas", "ledger.schema.json")))
        errs = list(jsonschema.Draft202012Validator(sch).iter_errors(led))
        check("histórico segue schemas/ledger.schema.json", not errs, errs[0].message[:120] if errs else "")
    except ImportError:
        pass


# ------------------------------------------------------------------------------------------------ pipeline
def pipeline_checks(work):
    out_html = os.path.join(work, "demo.html")
    keep = os.path.join(work, "runs")
    rc, out = run([sys.executable, os.path.join(SCRIPTS, "demo", "gerar_demo.py"), "--keep", keep, "--out", out_html])
    if not check("pipeline offline (coleta falsa, regras, etapa 3, validação, histórico, build, relatório do mês)", rc == 0, out[-600:]):
        return None
    runs = sorted(r for r in glob.glob(os.path.join(keep, "*", "*")) if os.path.isdir(r) and re.search(r"/\d{12}/", r))
    check("4 execuções geradas", len(runs) == 4, str(len(runs)))
    F, T = [], []
    for r in runs:
        F += json.load(open(os.path.join(r, "findings.json")))
        T += json.load(open(os.path.join(r, "tags.json")))
    check(f"{len(F)} ações com 'analysis' e 'implementation'", all(f.get("analysis") for f in F) and all(f.get("implementation") for f in F),
          ", ".join(f["id"] for f in F if not f.get("implementation"))[:200])
    check("execution_path só iac, gmud ou manual", all(f.get("execution_path") in ("iac", "gmud", "manual") for f in F))
    rules = {f["rule_id"] for f in F}
    want = {"EKS-CLUSTER-OVERSIZED", "EKS-REQUESTS-ABOVE-USAGE", "EKS-NO-CONTAINER-INSIGHTS", "EKS-NO-AUTOSCALER", "EKS-AUTOSCALER-IDLE",
            "EKS-MIN-EQUALS-DESIRED", "RDS-STORAGE-OVERALLOCATED", "EBS-INUSE-NO-IO"}
    check("regras da v3 disparam na demo", want <= rules, ", ".join(sorted(want - rules)))
    check("tags.json traz recursos com e sem tags", len(T) > 100 and any(not t["tags"] for t in T) and any("centro-custo" in t["tags"] for t in T))
    wl = [json.load(open(os.path.join(r, "workloads.json"))) for r in runs]
    check("workloads.json com clusters e serviços ECS", sum(len(w["eks"]) for w in wl) == 3 and sum(len(w["ecs"]) for w in wl) > 5)
    cs = [json.load(open(os.path.join(r, "costs.json"))) for r in runs]
    check("costs.json com previsão, custo por tag e semana por serviço",
          all(c["forecast"]["month_end"] for c in cs) and all(c["by_tag"].get("squad") for c in cs) and all(c["week_by_service"] for c in cs))
    led = json.load(open(os.path.join(keep, "historico", "ledger.json")))
    st = [i["status"] for i in led["items"].values()]
    check("histórico da demo com confirmados, aguardando, reaberto e marcação desmentida",
          st.count("confirmado") >= 10 and any(i.get("reopened") for i in led["items"].values()) and any(i.get("mark_failed") for i in led["items"].values()))
    check("relatório do mês gerado (examples/fechamento-exemplo.md)", os.path.exists(os.path.join(ROOT, "examples", "fechamento-exemplo.md")))
    html = open(out_html, encoding="utf-8").read()
    data = json.loads(re.search(r'<script id="finops-data" type="application/json">([\s\S]*?)</script>', html).group(1))
    state = json.loads(re.search(r'<script id="finops-state" type="application/json">([\s\S]*?)</script>', html).group(1))
    check("dados da página v3 (config, alocação, tags, histórico, indicadores)",
          data["schema"] == "aws-finops-report/2" and data["config"]["products"] and data["alloc"]["dims"] and data["tag_compliance"]
          and data["history"]["items"] and data["kpis_now"])
    check("estado embutido com marcações e jornadas", state.get("items") and len(state.get("journeys", [])) == 3)
    try:
        import jsonschema
        for name, obj in (("report_state", state), ("report_data", data)):
            sch = json.load(open(os.path.join(ROOT, "schemas", f"{name}.schema.json")))
            errs = list(jsonschema.Draft202012Validator(sch).iter_errors(obj))
            check(f"{name} segue o schema", not errs, errs[0].message[:120] if errs else "")
        for name in ("orcamento", "politica-tags"):
            sch = json.load(open(os.path.join(ROOT, "schemas", f"{name}.schema.json")))
            errs = list(jsonschema.Draft202012Validator(sch).iter_errors(json.load(open(os.path.join(CFG, f"{name}.json")))))
            check(f"config/{name}.json de exemplo segue o schema", not errs, errs[0].message[:120] if errs else "")
    except ImportError:
        check("jsonschema ausente: validação por schema pulada", True)
    hist = os.path.join(keep, "historico", "ledger.json")
    out2 = os.path.join(work, "demo2.html")
    rc, out = run([sys.executable, os.path.join(SCRIPTS, "build_report.py")] + runs +
                  ["--out", out2, "--config", CFG, "--historico", hist, "--carry-from", out_html])
    s2 = json.loads(re.search(r'<script id="finops-state" type="application/json">([\s\S]*?)</script>', open(out2, encoding="utf-8").read()).group(1))
    check("--carry-from leva marcações e jornadas para o novo relatório", rc == 0 and s2["items"] == state["items"] and s2["journeys"] == state["journeys"], out[-300:])
    badcfg = os.path.join(work, "cfg-ruim")
    shutil.rmtree(badcfg, ignore_errors=True)
    shutil.copytree(CFG, badcfg)
    o = json.load(open(os.path.join(badcfg, "orcamento.json")))
    o["cambio"]["reais_por_dolar"] = 0
    json.dump(o, open(os.path.join(badcfg, "orcamento.json"), "w"))
    rc, out = run([sys.executable, os.path.join(SCRIPTS, "build_report.py")] + runs[:1] + ["--out", os.path.join(work, "y.html"), "--config", badcfg])
    check("build recusa configuração inválida", rc != 0 and "reais_por_dolar" in out, out[-200:])
    bad_tpl = os.path.join(work, "tpl")
    shutil.rmtree(bad_tpl, ignore_errors=True)
    shutil.copytree(ROOT, bad_tpl, ignore=shutil.ignore_patterns("examples", "*.pyc", "__pycache__"))
    with open(os.path.join(bad_tpl, "assets", "report_template.html"), "a", encoding="utf-8") as fh:
        fh.write("<!-- alterado -->")
    rc, out = run([sys.executable, os.path.join(bad_tpl, "scripts", "build_report.py")] + runs[:1] + ["--out", os.path.join(work, "x.html")])
    check("build recusa template alterado", rc != 0 and "SHA" in out.upper(), out[-200:])
    return out_html


# ------------------------------------------------------------------------------------------------ navegador
def browser_checks(html_path, work):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return check("Playwright ausente: teste no navegador pulado (pip install playwright)", True)
    import writing_rules as W
    exe = next((p for p in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser",
                            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome") if os.path.exists(p)), None)
    _, js = template_js()
    hd = help_keys(js)
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=exe, args=["--no-sandbox"]) if exe else p.chromium.launch()
        errs = []

        def page(ctx):
            pg = ctx.new_page()
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
            return pg
        ctx = b.new_context(viewport={"width": 1440, "height": 1000}, accept_downloads=True)
        ctx.add_init_script("delete window.showSaveFilePicker;try{if(!localStorage.getItem('aws-finops-audit:user'))localStorage.setItem('aws-finops-audit:user','\"Teste\"');}catch(e){}")
        pg = page(ctx)
        pg.goto("file://" + html_path)
        pg.wait_for_timeout(400)
        rendered, words, broken = set(), [], []
        for v in VIEWS:
            pg.evaluate(f"location.hash='{v}'")
            pg.wait_for_timeout(150)
            txt = pg.locator("#view").inner_text()
            if "Erro ao montar" in txt:
                broken.append(v)
            rendered |= set(pg.evaluate("[...document.querySelectorAll('[data-help]')].map(e=>e.getAttribute('data-help'))"))
            clean = re.sub(r"(^|[\t\n])—(?=[\t\n]|$)", r"\1", txt)
            for name, trecho, _ in W.check_text(clean):
                words.append(f"{v}: {name} em '{trecho.strip()[:50]}'")
        check(f"{len(VIEWS)} páginas renderizam sem erro de JavaScript", not errs and not broken, "; ".join((errs + broken)[:3]))
        miss = sorted(rendered - hd)
        check(f"ajuda '?' em todos os blocos: {len(rendered)} chaves na tela, todas com texto", not miss and len(rendered) > 60, ", ".join(miss))
        check("texto renderizado segue docs/WRITING.md", not words, " | ".join(words[:5]))
        # marcar uma ação
        pg.evaluate("location.hash='acoes'")
        pg.wait_for_timeout(200)
        n_wait0 = pg.evaluate("(document.querySelector('a[href=\"#historico\"] .c')||{textContent:'0'}).textContent")
        row = pg.locator("tr.row").first
        title = row.locator(".t").inner_text()
        row.click()
        pg.wait_for_timeout(150)
        det = pg.locator("tr.detail").inner_text()
        check("detalhe mostra Problema, Análise, Recomendação e Como aplicar", all(k in det for k in ("Problema", "Análise", "Recomendação", "Como aplicar")), det[:120])
        pg.locator("input[aria-label='Marcar como feito: " + title.replace("'", "\\'") + "']").first.click()
        pg.wait_for_timeout(250)
        n_wait1 = pg.evaluate("(document.querySelector('a[href=\"#historico\"] .c')||{textContent:'0'}).textContent")
        pg.evaluate("location.hash='historico'")
        pg.wait_for_timeout(200)
        check("marcar como feito leva o item para Aguardando a coleta", int(n_wait1) == int(n_wait0) + 1 and title in pg.locator("#view").inner_text(), f"{n_wait0} -> {n_wait1}")
        # jornada
        pg.evaluate("location.hash='jornada'")
        pg.wait_for_timeout(200)
        sel = "select[aria-label='Escolha uma tag']"
        val = pg.evaluate("(s)=>{const e=document.querySelector(s);for(const o of e.options){if(o.value!=='')return o.value;}return null}", sel)
        pg.select_option(sel, val)
        pg.wait_for_timeout(150)
        pg.fill("input[aria-label='Nome da jornada']", "Jornada de teste")
        n0 = pg.locator(".jcard").count()
        pg.click("#jSave")
        pg.wait_for_timeout(200)
        check("jornada criada pelo construtor", pg.locator(".jcard").count() == n0 + 1)
        # moeda e orçamento
        pg.evaluate("location.hash='resumo'")
        pg.wait_for_timeout(150)
        pg.locator("#curCtl button", has_text="R$").click()
        pg.wait_for_timeout(200)
        check("seletor de moeda converte a página para reais", "R$" in pg.locator("#view .figs").inner_text())
        pg.evaluate("location.hash='ajustes'")
        pg.wait_for_timeout(200)
        pg.fill("input[aria-label='Reais por dólar']", "5,55")
        pg.wait_for_timeout(100)
        pg.click("text=Salvar ajustes")
        pg.wait_for_timeout(200)
        check("ajuste de câmbio fica gravado no estado do arquivo", "Alterado neste arquivo" in pg.locator("#view").inner_text())
        with pg.expect_download() as dl:
            pg.click("#saveBtn")
        saved = os.path.join(work, "salvo-" + dl.value.suggested_filename)
        dl.value.save_as(saved)
        st = json.loads(re.search(r'<script id="finops-state" type="application/json">([\s\S]*?)</script>', open(saved, encoding="utf-8").read()).group(1))
        check("Salvar grava marcação, jornada e ajuste dentro do HTML",
              any(v.get("label") == title and v.get("done") for v in st["items"].values()) and any(j["name"] == "Jornada de teste" for j in st["journeys"])
              and st.get("cfg", {}).get("rate") == 5.55)
        ctx2 = b.new_context(viewport={"width": 1440, "height": 1000})
        pg2 = page(ctx2)
        pg2.goto("file://" + saved + "#jornada")
        pg2.wait_for_timeout(300)
        check("arquivo salvo reabre num navegador limpo com tudo", "Jornada de teste" in pg2.locator("#view").inner_text() and pg2.locator("#saveBtn").inner_text() == "Salvo")
        ctx3 = b.new_context(viewport={"width": 390, "height": 900}, color_scheme="dark")
        pg3 = page(ctx3)
        pg3.goto("file://" + html_path)
        pg3.wait_for_timeout(300)
        wide = []
        for v in VIEWS:
            pg3.evaluate(f"location.hash='{v}'")
            pg3.wait_for_timeout(120)
            if pg3.evaluate("document.documentElement.scrollWidth") > 392:
                wide.append(v)
        pg3.screenshot(path=os.path.join(work, "celular-escuro.png"))
        check("tema escuro e celular (390 px) sem erro e sem rolagem horizontal", not errs and not wide, "; ".join((errs + wide)[:4]))
        b.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--browser", action="store_true")
    ap.add_argument("--keep")
    a = ap.parse_args()
    work = a.keep or tempfile.mkdtemp(prefix="finops-check-")
    os.makedirs(work, exist_ok=True)
    static_checks()
    config_checks(work)
    ledger_checks()
    html = pipeline_checks(work)
    if a.browser and html:
        browser_checks(html, work)
    bad = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} verificações ok" + (f", arquivos em {work}" if a.keep else ""))
    if not a.keep:
        shutil.rmtree(work, ignore_errors=True)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
