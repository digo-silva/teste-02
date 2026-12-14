"""
writing_rules.py - Regras de escrita do relatório (docs/WRITING.md), usadas por validate_ai.py e pelos testes.

Cada regra é (nome, expressão regular, como corrigir). Valem para textos exibidos: títulos, descrições, análises,
recomendações, notas e o resumo executivo. Comandos de "Como aplicar" ficam de fora.
"""
import re

RULES = [
    ("time global", r"time global", "a própria equipe executa a mudança; use execution_path iac, gmud ou manual"),
    ("palavra IA em texto exibido", r"(?<![\w-])IA(?![\w-])", "escreva 'análise' ou 'análise aprofundada'"),
    ("importância vazia", r"papel (crucial|fundamental|essencial|vital)|momento decisivo|de suma importância|crucial para", "troque pelo número que mostra o tamanho"),
    ("tom de propaganda", r"solução robusta|abrangente|de ponta|inovador|potencializ|alavanc|revolucion|sem precedentes", "diga o que muda e quanto"),
    ("comentário editorial", r"é importante (notar|destacar|ressaltar|lembrar)|vale (destacar|ressaltar|lembrar|notar)|cabe (destacar|ressaltar)|convém notar", "apague a moldura e mantenha o fato"),
    ("paralelismo negativo", r"não (é|se trata de) (só|apenas|somente) [^.]{1,60}, (é|mas)", "afirme direto"),
    ("atribuição vaga", r"especialistas (recomendam|afirmam|apontam|dizem)|estudos (mostram|indicam|apontam)|segundo especialistas", "cite a documentação da AWS ou corte"),
    ("gerúndio de análise no fim da frase", r", (refletindo|destacando|evidenciando|ressaltando|demonstrando|sinalizando|reforçando) ", "corte ou transforme em frase com um fato"),
    ("resumo ao final", r"(^|\n)\s*(em resumo|em suma|resumindo|no geral|em síntese)\b", "termine quando a informação termina"),
    ("resto de conversa", r"espero ter ajudado|ótima pergunta|fico à disposição|claro!|com certeza!", "nunca no relatório"),
    ("travessão", r"—", "use vírgula, ponto ou parênteses"),
    ("& em nome", r"(?<=\w) & (?=\w)", "escreva 'e'"),
    ("emoji", r"[\U0001F300-\U0001FAFF☀-➿]", "sem emoji no relatório"),
    ("seta no texto", r"→\s*$", "sem seta no fim de botão ou título"),
]
_COMPILED = [(n, re.compile(rx, re.IGNORECASE if n not in ("palavra IA em texto exibido",) else 0), fix) for n, rx, fix in RULES]
TEXT_KEYS = ("title", "description", "analysis", "recommendation", "notes", "note", "steps", "evidence")


def check_text(txt):
    """Lista de (regra, trecho, correção) encontrados no texto."""
    out = []
    for name, rx, fix in _COMPILED:
        m = rx.search(txt or "")
        if m:
            a = max(0, m.start() - 25)
            out.append((name, (txt[a:m.end() + 25]).replace("\n", " "), fix))
    return out


def walk(obj, path=""):
    """(caminho, texto) de todos os campos de texto exibidos dentro de um JSON da etapa 3."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("implementation", "verify_cmd", "sources", "docs", "refs"):
                continue
            p = f"{path}.{k}" if path else k
            if isinstance(v, str) and k in TEXT_KEYS:
                yield p, v
            elif isinstance(v, list) and k == "steps":
                for i, s in enumerate(v):
                    if isinstance(s, str):
                        yield f"{p}[{i}]", s
            else:
                yield from walk(v, p)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk(v, f"{path}[{i}]")
