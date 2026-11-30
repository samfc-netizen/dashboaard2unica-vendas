"""Exporta índices de vendas sem alterar o dashboard."""
import ast
import json
import hashlib
from pathlib import Path
import pandas as pd
import re
import unicodedata

ROOT = Path(__file__).resolve().parent
BASE = ROOT / "base unica.xlsx"
OUT = ROOT / "dados_ia"

# Reutiliza funções puras e parâmetros do dashboard, sem executar Streamlit.
tree = ast.parse((ROOT / "unica.py").read_text(encoding="utf-8"))
names = {"normalize_col", "parse_brl_number", "norm_text", "find_col", "split_city_uf"}
constants = {"MESES_PT", "ANO_1", "ANO_1_MENSAL", "METAS_MENSAL", "DIAS_UTEIS_MENSAL"}
nodes = [n for n in tree.body if
    (isinstance(n, ast.FunctionDef) and n.name in names) or
    (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in constants for t in n.targets))]
exec(compile(ast.Module(body=nodes, type_ignores=[]), "unica_helpers", "exec"))

def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n", encoding="utf-8")

def money(v):
    return round(float(v), 2)

def metrics(g):
    f, c = g["fat"].sum(), g["custo"].sum()
    days = g.groupby("dia")["fat"].sum()
    return {"faturamento": money(f), "custo": money(c) if has_cost else None,
            "markup": round(float(f/c), 4) if has_cost and c else None,
            "margem_bruta": money(f-c) if has_cost else None,
            "margem_pct": round(float((f-c)/f*100), 2) if has_cost and f else None,
            "clientes": int(g["CLIENTE"].replace("N/I", pd.NA).nunique()) if "CLIENTE" in g else None,
            "quantidade": round(float(g["quantidade"].sum()), 4) if has_qty else None,
            "dias_com_venda_positiva": int((days>0).sum()),
            "media_diaria": money(days[days>0].mean()) if (days>0).any() else None,
            "linhas_base": len(g)}

def ranking(g, cols):
    rows = []
    for key, sub in g.groupby(cols[0] if len(cols)==1 else cols, sort=True, dropna=False):
        key = key if isinstance(key, tuple) else (key,)
        rows.append(dict(zip(cols, key)) | metrics(sub))
    return sorted(rows, key=lambda x: -x["faturamento"])

df = pd.read_excel(BASE, sheet_name=0)
df.columns = [normalize_col(c) for c in df.columns]
assert {"DATA", "VR.TOTAL"} <= set(df.columns), "Colunas obrigatorias ausentes"
df["DATA"] = pd.to_datetime(df["DATA"], errors="coerce", dayfirst=True)
invalid_dates = int(df["DATA"].isna().sum())
df = df[df["DATA"].notna()].copy()
assert len(df), "Base sem datas validas"
df["fat"] = df["VR.TOTAL"].map(parse_brl_number).fillna(0)
has_cost = "CUSTO" in df
df["custo"] = df["CUSTO"].map(parse_brl_number).fillna(0) if has_cost else 0
qty = find_col(df.columns, exact=["QTD","QTDE","QUANTIDADE","QTD_ITEM","QTDITEM","QTD. ITEM"], must_contain=["QTD"])
has_qty = qty is not None
df["quantidade"] = df[qty].map(parse_brl_number).fillna(0) if has_qty else 0
df["dia"] = df["DATA"].dt.strftime("%Y-%m-%d")
df["mes"] = df["DATA"].dt.strftime("%Y-%m")
dims = [c for c in ["VENDEDOR","CLIENTE","MARCA","LINHA","SEGMENTO","CIDADE","BAIRRO"] if c in df]
for c in dims:
    df[c] = df[c].fillna("").astype(str).map(norm_text).replace("", "N/I")
if "CIDADE" in dims:
    df["UF"] = df["CIDADE"].map(lambda x: split_city_uf(x)[0])
    dims.append("UF")
code = find_col(df.columns, exact=["CODIGO","COD_PRODUTO","COD PRODUTO","CODITEM","COD_ITEM","CODIGOITEM","CODIGO_ITEM","COD. PRODUTO","COD. PROD","COD_PROD"], must_contain=["COD"])
desc = find_col(df.columns, exact=["DESCRICAO","DESCRICAO_PRODUTO","DESCRICAO PRODUTO","DESC","DESCR","DESCR. PRODUTO","DESCR. PROD"], must_contain=["DESCR"])
if code and desc:
    df["PRODUTO_CODIGO"] = df[code].fillna("").astype(str).map(norm_text).replace("", "N/I")
    df["PRODUTO_DESCRICAO"] = df[desc].fillna("").astype(str).map(norm_text).replace("", "N/I")
    lookup = df.groupby(["PRODUTO_CODIGO","PRODUTO_DESCRICAO"]).size().reset_index(name="n")
    lookup["tam"] = lookup["PRODUTO_DESCRICAO"].str.len()
    lookup = lookup.sort_values(["n","tam"], ascending=False).drop_duplicates("PRODUTO_CODIGO")
    df["PRODUTO_DESCRICAO"] = df["PRODUTO_CODIGO"].map(lookup.set_index("PRODUTO_CODIGO")["PRODUTO_DESCRICAO"])
OUT.mkdir(exist_ok=True)
for old in OUT.glob("mes_*/*.json"):
    old.unlink()
months = {}
for month, g in df.groupby("mes"):
    folder = OUT / ("mes_" + month)
    summary = metrics(g)
    month_name = MESES_PT[int(month[5:])-1]
    summary["meta"] = METAS_MENSAL[month_name] if month[:4]=="2026" else None
    summary["dias_uteis_planejados"] = DIAS_UTEIS_MENSAL[month_name] if month[:4]=="2026" else None
    summary["ultima_data"] = g["dia"].max()
    months[month] = summary
    write(folder / "resumo.json", summary)
    for dim in dims:
        rows = ranking(g, [dim])
        # Particiona listas grandes para facilitar consulta por API.
        for i in range(0, len(rows), 100):
            write(folder / f"{dim.lower()}_{i//100+1:03}.json", rows[i:i+100])
        assert abs(sum(r["faturamento"] for r in rows)-summary["faturamento"]) <= max(.02,len(rows)*.0051)
    if code and desc:
        rows = ranking(g, ["PRODUTO_CODIGO","PRODUTO_DESCRICAO"])
        for i in range(0,len(rows),100):
            write(folder / f"produto_{i//100+1:03}.json", rows[i:i+100])
    write(folder / "diario.json", {day:metrics(sub) for day,sub in g.groupby("dia")})
write(OUT / "indice_analitico.json", {"fonte":"base unica.xlsx","sha256":hashlib.sha256(BASE.read_bytes()).hexdigest(),"data_min":df["dia"].min(),"data_max":df["dia"].max(),"datas_invalidas":invalid_dates,"dimensoes":dims,"meses":months,"historico_2025_dashboard":ANO_1_MENSAL,"observacao":"Historico fixo separado dos dados efetivamente presentes na planilha; ausencia de mes nao equivale a zero."})
write(OUT / "indice_diario.json", {day:money(g["fat"].sum()) for day,g in df.groupby("dia")})
print("Indices gerados:", len(months), "meses;", len(df), "linhas")
