"""Месячный Excel «Загрузка гейтов и прилёты»: один файл по итогам месяца.

Листы: Содержание; Точки — динамика; Направления и авиакомпании; Справочно — весь
аэропорт; Сводка по месяцам; Прилёты (сводка, по дням, города вылета, рейсы по дням).
Источник: только данные бота (data/daily, data/arrivals, data/ops_daily). История
коллег (data/history_ALL.parquet) нужна лишь для сравнения год к году, пока у бота
нет данных за тот же месяц прошлого года.

Запуск (из корня репозитория):
    python -m src.monthly_report --month 2026-11
Без --month берётся прошлый месяц. Файл по умолчанию: data/reports/
«Загрузка гейтов и прилеты <месяц> <год>.xlsx».
"""
from __future__ import annotations

import argparse
import collections
import datetime
import glob
import json
import os
import re

import openpyxl
import pandas as pd
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from src.report import POINTS, POINT_GATES, TRACKED, canon_gate

G, GREY, RED, GRN = "1B5E20", "6B6B6B", "C62828", "1B7A3D"
THIN = Side(style="thin", color="D0D0D0")
BD = Border(THIN, THIN, THIN, THIN)
HF = PatternFill("solid", fgColor=G)
BAND = PatternFill("solid", fgColor="F1F8E9")
PCT = "+0.0%;-0.0%;0.0%"
MON = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
       "сентября", "октября", "ноября", "декабря"]
MON_NOM = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август",
           "сентябрь", "октябрь", "ноябрь", "декабрь"]
ABBR = ["Янв", "Фев", "Мар", "Апр", "Май", "Июн", "Июл", "Авг", "Сен", "Окт", "Ноя", "Дек"]
WD = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


def F(**k):
    return Font(name="Segoe UI", size=k.pop("size", 9), **k)


def shift(ym: str, n: int) -> str:
    y, m = int(ym[:4]), int(ym[5:])
    t = y * 12 + (m - 1) + n
    return f"{t // 12}-{t % 12 + 1:02d}"


def lab(ym: str) -> str:
    return f"{ABBR[int(ym[5:]) - 1]}'{ym[2:4]}"


def days_in(ym: str) -> int:
    y, m = int(ym[:4]), int(ym[5:])
    return (datetime.date(y + (m == 12), m % 12 + 1, 1) - datetime.date(y, m, 1)).days


# ---------- оформление ----------
def sheet(wb, name, title, sub, ncols, widths):
    ws = wb.create_sheet(name)
    ws.sheet_view.showGridLines = False
    ws["A1"] = title
    ws["A1"].font = F(size=13, bold=True, color=G)
    ws.row_dimensions[1].height = 18.75
    ws["A2"] = sub
    ws["A2"].font = F(color=GREY)
    ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncols)
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=ncols)
    ws.row_dimensions[2].height = max(15, 13 * (1 + len(sub) // int(sum(widths) * 1.1)))
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    return ws


def hdr(ws, r, vals, h=30):
    for i, v in enumerate(vals, 1):
        c = ws.cell(r, i, v)
        c.font = F(bold=True, color="FFFFFF")
        c.fill = HF
        c.border = BD
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[r].height = h


def put(ws, r, vals, fmts=None, bold0=False, band=False, signcols=()):
    for i, v in enumerate(vals, 1):
        c = ws.cell(r, i, v)
        c.font = F(bold=(bold0 and i == 1))
        c.border = BD
        if band:
            c.fill = BAND
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            c.alignment = Alignment(horizontal="right")
            if fmts and fmts.get(i):
                c.number_format = fmts[i]
            if i in signcols:
                c.font = F(color=(GRN if v > 0 else RED if v < 0 else "000000"))
        elif v in ("—", "н/д"):
            c.alignment = Alignment(horizontal="right")


def block(ws, r0, df, fmts=None, signcols=(), hh=30):
    hdr(ws, r0, list(df.columns), hh)
    for k, row in enumerate(df.itertuples(index=False)):
        put(ws, r0 + 1 + k, [None if (isinstance(v, float) and v != v) else v for v in row],
            fmts, band=(k % 2 == 1), signcols=signcols)
    return r0 + 1 + len(df)


# ---------- данные ----------
def gset(a, t, g, split):
    if g is None or g != g:
        return frozenset()
    parts = str(g).split(",") if split else [str(g)]
    return frozenset(x for x in (canon_gate(a, t, p) for p in parts) if x)


def load_bot():
    fs = sorted(glob.glob("data/daily/2026-*.csv")) + sorted(glob.glob("data/daily/2027-*.csv"))
    b = pd.concat([pd.read_csv(f, dtype=str) for f in fs], ignore_index=True)
    b["ym"] = b.flight_date.str[:7]
    b["terminal"] = b.terminal.fillna("")
    b["gs"] = [gset(a, t, g, a == "VKO") for a, t, g in zip(b.airport, b.terminal, b.gate)]
    return b


def load_hist():
    h = pd.read_parquet("data/history_ALL.parquet")
    h = h[h.is_future.astype(str) != "True"].copy()
    h["ym"] = h.flight_date.str[:7]
    h["terminal"] = h.terminal.fillna("")
    h["gs"] = [gset(a, t, g, a == "VKO") for a, t, g in zip(h.airport, h.terminal, h.gate)]
    return h


def cname(df, icol, ncol):
    m = {}
    for i, g in df[df[icol].notna()].groupby(icol):
        names = g[ncol].dropna()
        ru = names[names.map(lambda s: bool(re.search("[А-Яа-я]", s)))]
        m[i] = (ru if len(ru) else names).value_counts().index[0]
    return m


def point_count(df, p, ym):
    s = df[(df.airport == p["airport"]) & (df.terminal == p["terminal"]) & (df.ym == ym)]
    return sum(bool(x & POINT_GATES[p["point"]]) for x in s.gs), s


def denom(p, s):
    if p["airport"] == "VKO":
        return sum(bool(x & TRACKED["VKO"]) for x in s.gs)
    if p["airport"] == "DME":
        return len(s)
    return sum(bool(x & POINT_GATES[p["point"]]) for x in s.gs)


def cancels():
    agg = collections.defaultdict(lambda: [0, 0])
    for f in sorted(glob.glob("data/ops_daily/*.json")):
        j = json.load(open(f, encoding="utf-8"))
        for r in j["rows"]:
            a = agg[(j["date"][:7], r["airport"])]
            a[0] += r["planned"]
            a[1] += r["canceled"]
    return lambda m, a: (agg[(m, a)][1] / agg[(m, a)][0]) if agg[(m, a)][0] else None


def build(month: str, out: str):
    L, P, YA = month, shift(month, -1), shift(month, -12)
    b, h = load_bot(), load_hist()
    if not (b.ym == L).any():
        raise SystemExit(f"Нет данных бота за {L}")
    dmap = cname(b, "destination_iata", "destination")
    b["dest"] = [dmap.get(i, d) for i, d in zip(b.destination_iata, b.destination)]
    canc = cancels()
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    # --- Точки — динамика
    ya_src = h if (h.ym == YA).any() else b
    ya_lab = "коллеги" if ya_src is h else "бот"
    rows = []
    for p in POINTS:
        nL, sL = point_count(b, p, L)
        nP, _ = point_count(b, p, P)
        nY, _ = point_count(ya_src, p, YA)
        rows.append((p, nY, nP, nL, denom(p, sL)))

    def cp(m, a):
        v = canc(m, a)
        return "н/д" if v is None else f"{v * 100:.1f}%"
    sub1 = (f"Рейсы на гейтах точки. {lab(YA)} из {'ручного учёта коллег' if ya_src is h else 'данных бота'}. "
            f"{lab(P)} и {lab(L)} по всем трём аэропортам из данных бота (табло Яндекса плюс AeroDataBox). "
            "Доля: Внуково от гейтов 11–25, которые ведут коллеги, Домодедово от всего терминала, "
            "Шереметьево от гейтов точки. "
            f"Отмены, % рейсов: {lab(P)} SVO {cp(P, 'SVO')}, VKO {cp(P, 'VKO')}, DME {cp(P, 'DME')}; "
            f"{lab(L)} SVO {cp(L, 'SVO')}, VKO {cp(L, 'VKO')}, DME {cp(L, 'DME')}. "
            "Во Внукове гейты с двумя номерами (например «11,16») считаются для каждого гейта.")
    ws = sheet(wb, "Точки — динамика", f"Загрузка наших гейтов у точек, {MON_NOM[int(L[5:]) - 1]} {L[:4]}",
               sub1, 10, [18, 6, 20, 11, 9, 9, 9, 9, 10, 48])
    hdr(ws, 4, ["Точка", "Аэр", "Гейты точки", f"{lab(YA)}\n({ya_lab})", lab(P), lab(L),
                "Δ мес", "Δ год", f"Доля\n{lab(L)}", "Примечание"])
    for k, (p, nY, nP, nL, dn) in enumerate(rows):
        mom = (nL - nP) / nP if nP else None
        yoy = (nL - nY) / nY if nY and nL else None
        share = nL / dn if dn and nL else None
        note = "терминал C закрыт с 08.09.2026, вылетов нет" if p["point"] == "Баттерфляй" and not nL else ""
        if yoy is not None and yoy > 1:
            note = f"в {lab(YA)} всего {nY} рейсов, Δ год, скорее всего, завышен"
        vals = [p["point"], p["airport"], p["gates"].replace("-", "–"), nY if nY else "н/д", nP, nL,
                mom, yoy, share if share is not None else "—", note]
        put(ws, 5 + k, vals, {4: "#,##0", 5: "#,##0", 6: "#,##0", 7: PCT, 8: PCT, 9: "0.0%"},
            bold0=True, band=(k % 2 == 1), signcols=(7, 8))
        for c in (7, 8):
            if vals[c - 1] is None:
                cell = ws.cell(5 + k, c)
                cell.value = "—" if note else "н/д"
                cell.alignment = Alignment(horizontal="right")
    ws.freeze_panes = "D5"

    # --- Направления
    ws = sheet(wb, "Направления и авиакомпании", "Детализация по направлениям",
               f"Рейсы с гейтов каждой точки, {MON_NOM[int(L[5:]) - 1]} против {MON_NOM[int(P[5:]) - 1]}. "
               "Топ-12 направлений месяца.", 5, [26, 9, 8, 9, 8])
    r = 4
    for p in POINTS:
        ws.cell(r, 1, p["point"]).font = F(size=10, bold=True, color=G)
        r += 1

        def sel(ym):
            s = b[(b.airport == p["airport"]) & (b.terminal == p["terminal"]) & (b.ym == ym)]
            return s[[bool(x & POINT_GATES[p["point"]]) for x in s.gs]]
        sL, sP = sel(L), sel(P)
        if len(sL) == 0:
            ws.cell(r, 1, "в этом месяце вылетов с гейтов точки нет").font = F(color=GREY)
            r += 2
            continue
        hdr(ws, r, ["Направление", lab(L), "доля", lab(P), "Δ"], 30)
        cl, cpv = sL.dest.value_counts().head(12), sP.dest.value_counts()
        for k, (d, n) in enumerate(cl.items()):
            put(ws, r + 1 + k, [d, int(n), n / len(sL), int(cpv.get(d, 0)), int(n - cpv.get(d, 0))],
                {3: "0.0%", 5: "+0;-0;0"}, band=(k % 2 == 1), signcols=(5,))
        r += len(cl) + 3

    # --- Справочно
    ms = [shift(L, -2), P, L]
    ws = sheet(wb, "Справочно — весь аэропорт", "Справочно: все гейты аэропорта",
               "Бот собирает весь аэропорт, не только гейты наших точек.", 5, [36, 11, 11, 11, 10])
    hdr(ws, 4, ["Аэропорт"] + [lab(m) for m in ms] + ["Δ мес"])
    for k, a in enumerate(("SVO", "VKO", "DME")):
        v = [int(((b.ym == m) & (b.airport == a)).sum()) for m in ms]
        put(ws, 5 + k, [a] + v + [(v[2] - v[1]) / v[1] if v[1] else None],
            {2: "#,##0", 3: "#,##0", 4: "#,##0", 5: PCT}, bold0=True, band=(k % 2 == 1), signcols=(5,))
    ws.cell(9, 1, f"{MON_NOM[int(L[5:]) - 1].capitalize()} {days_in(L)} дн., "
                  f"{MON_NOM[int(P[5:]) - 1]} {days_in(P)}.").font = F(color=GREY)

    # --- Сводка по месяцам
    bot_days = set(zip(b.airport, b.flight_date))
    hh = h[[(a, d) not in bot_days for a, d in zip(h.airport, h.flight_date)]]
    bt = b[[bool(s & TRACKED[a]) for a, s in zip(b.airport, b.gs)]]
    tracked = pd.concat([hh[["airport", "ym"]], bt[["airport", "ym"]]]).groupby(["ym", "airport"]).size().unstack(fill_value=0)
    whole = b.groupby(["ym", "airport"]).size().unstack(fill_value=0)
    ws = sheet(wb, "Сводка по месяцам", "Загрузка гейтов — сводка по месяцам, два базиса",
               "«Весь аэропорт» — все рейсы, данные бота (бот работает с 27.05.2026, май неполный). «Наши гейты» — "
               "только гейты, которые ведут коллеги: данные бота, а до запуска бота данные коллег (для сравнения год к году). "
               "Числа не сопоставимы между базисами, сопоставимы по месяцам внутри одного.", 9, [18, 9, 9, 9, 3, 9, 9, 9, 9])
    hdr(ws, 4, ["Месяц", "SVO", "VKO", "DME", "", "SVO", "VKO", "DME", "Всего"], 20)
    ws.cell(3, 2, "ВЕСЬ АЭРОПОРТ (бот)").font = F(bold=True, color=G)
    ws.cell(3, 6, "НАШИ ГЕЙТЫ (как у коллег)").font = F(bold=True, color=G)
    months = sorted((set(tracked.index) | set(whole.index)) & {m for m in set(tracked.index) | set(whole.index) if m <= L})
    r = 5
    for k, m in enumerate(months):
        vw = [int(whole.loc[m, a]) if (m in whole.index and a in whole.columns) else None for a in ("SVO", "VKO", "DME")]
        vt = [int(tracked.loc[m, a]) if (m in tracked.index and a in tracked.columns and tracked.loc[m, a]) else None
              for a in ("SVO", "VKO", "DME")]
        vals = [m] + vw + [None] + vt + [sum(x for x in vt if x) or None]
        put(ws, r, vals, {i: "#,##0" for i in range(2, 10)}, bold0=True, band=(k % 2 == 1))
        for i in range(2, 10):
            if vals[i - 1] is None and i != 5:
                ws.cell(r, i).value = "—"
                ws.cell(r, i).alignment = Alignment(horizontal="right")
        ws.cell(r, 5).border = Border()
        ws.cell(r, 5).fill = PatternFill()
        r += 1
    ws.freeze_panes = "B5"
    r += 1
    ws.cell(r, 1, "Доля точки во всём терминале (бот), %").font = F(size=10, bold=True, color=G)
    r += 1
    mm = [shift(L, -i) for i in range(5, -1, -1)]
    mm = [m for m in mm if m >= "2026-06"]
    hdr(ws, r, ["Точка"] + mm, 20)
    r += 1
    for k, p in enumerate(POINTS):
        vals = [p["point"]]
        for m in mm:
            n, s = point_count(b, p, m)
            vals.append(n / len(s) if len(s) and n else None)
        put(ws, r, vals, {i: "0.0%" for i in range(2, len(vals) + 1)}, bold0=True, band=(k % 2 == 1))
        for i in range(2, len(vals) + 1):
            if vals[i - 1] is None:
                ws.cell(r, i).value = "—"
                ws.cell(r, i).alignment = Alignment(horizontal="right")
        r += 1

    # --- Прилёты
    fs = [f for f in sorted(glob.glob("data/arrivals/*.csv")) if "summary" not in f]
    ar = pd.concat([pd.read_csv(f, dtype=str) for f in fs], ignore_index=True)
    ar["ym"] = ar.flight_date.str[:7]
    ar["terminal"] = ar.terminal.fillna("")
    amap = cname(ar, "origin_iata", "origin")
    ar["orig"] = [amap.get(i, o) for i, o in zip(ar.origin_iata, ar.origin)]
    aL = ar[ar.ym == L].copy()
    dL = max(1, aL.flight_date.nunique())
    dP = ar[ar.ym == P].flight_date.nunique()
    ws = sheet(wb, "Прилёты — сводка", "Прилёты: аэропорты, зоны, терминалы",
               "Данные бота: табло Яндекса, прилёты собираются с 17.10.2026. Зона: ВВЛ внутренние рейсы, МВЛ международные. "
               + (f"Прошлый месяц неполный ({dP} дн.), поэтому сравнение по среднему в день." if dP and dP < days_in(P) else ""),
               7, [16, 14, 12, 12, 14, 14, 12])
    hdr(ws, 4, ["Аэропорт", "Зона", f"{lab(P)} ({dP} дн.)", f"{lab(L)} ({dL} дн.)", f"В день, {ABBR[int(P[5:]) - 1].lower()}",
                f"В день, {ABBR[int(L[5:]) - 1].lower()}", "Δ в день"], 30)
    g = ar[ar.ym.isin([P, L])].groupby(["airport", "zone", "ym"]).size().unstack(fill_value=0)
    r = 5
    for k, ((a, z), row) in enumerate(g.iterrows()):
        o, n = int(row.get(P, 0)), int(row.get(L, 0))
        dpv = o / dP if dP else None
        put(ws, r, [a, "не определена" if z == "?" else z, o, n, dpv, n / dL,
                    ((n / dL) / dpv - 1) if dpv else None],
            {3: "#,##0", 4: "#,##0", 5: "0.0", 6: "0.0", 7: PCT}, bold0=True, band=(k % 2 == 1), signcols=(7,))
        r += 1
    tot_o, tot_n = int((ar.ym == P).sum()), len(aL)
    put(ws, r, ["Итого", "", tot_o, tot_n, tot_o / dP if dP else None, tot_n / dL,
                ((tot_n / dL) / (tot_o / dP) - 1) if dP and tot_o else None],
        {3: "#,##0", 4: "#,##0", 5: "0.0", 6: "0.0", 7: PCT}, signcols=(7,))
    for i in range(1, 8):
        ws.cell(r, i).font = F(bold=True, color=ws.cell(r, i).font.color.rgb if (i == 7 and ws.cell(r, i).font.color) else "000000")
        ws.cell(r, i).border = Border(top=Side(style="medium", color=G), bottom=BD.bottom)
    r += 2
    ws.cell(r, 1, f"По терминалам, {MON_NOM[int(L[5:]) - 1]}").font = F(size=10, bold=True, color=G)
    r += 1
    hdr(ws, r, ["Аэропорт", "Терминал", "Зона", "Рейсов", "В день", "Доля в аэропорте"], 30)
    r += 1
    t = aL.groupby(["airport", "terminal", "zone"]).size().reset_index(name="n")
    tot_a = aL.groupby("airport").size()
    for k, row in enumerate(t.itertuples()):
        put(ws, r, [row.airport, row.terminal or "не указан", "не определена" if row.zone == "?" else row.zone,
                    row.n, row.n / dL, row.n / tot_a[row.airport]], {4: "#,##0", 5: "0.0", 6: "0.0%"},
            bold0=True, band=(k % 2 == 1))
        r += 1
    r += 1
    ws.cell(r, 1, "Качество данных").font = F(size=10, bold=True, color=G)
    r += 1
    for a_, v_ in [(f"Всего рейсов прилёта за {MON_NOM[int(L[5:]) - 1]}", len(aL)), ("Дней в данных", dL),
                   ("Рейсов без терминала (в основном ДМД)", int((aL.terminal == "").sum())),
                   ("Рейсов с неопределённой зоной (ВНК)", int((aL.zone == "?").sum()))]:
        ws.cell(r, 1, a_).font = F()
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=3)
        c = ws.cell(r, 4, v_)
        c.font = F(bold=True)
        c.number_format = "#,##0"
        r += 1

    ws = sheet(wb, "Прилёты — по дням", "Прилёты по дням",
               "Сколько рейсов прилетело в каждый аэропорт за день. Каждый рейс с направлением и временем на листе «Прилёты — рейсы по дням».",
               7, [12, 6, 9, 9, 9, 9, 10])
    d = aL.groupby(["flight_date", "airport"]).size().unstack(fill_value=0).reset_index()
    for a in ("SVO", "VKO", "DME"):
        if a not in d:
            d[a] = 0
    df = pd.DataFrame({"Дата": d.flight_date, "День": [WD[datetime.date.fromisoformat(x).weekday()] for x in d.flight_date],
                       "SVO": d.SVO, "VKO": d.VKO, "DME": d.DME, "Всего": d.SVO + d.VKO + d.DME})
    block(ws, 4, df, {i: "#,##0" for i in range(3, 7)}, hh=20)
    ws.freeze_panes = "A5"

    ws = sheet(wb, "Прилёты — города вылета", f"Откуда прилетают, {MON_NOM[int(L[5:]) - 1]}",
               "Все города вылета по аэропортам и зонам за месяц, от большего к меньшему.", 6, [10, 24, 8, 13, 10, 10])
    c = aL.groupby(["airport", "zone", "orig", "origin_iata"]).size().reset_index(name="n")
    c["zone"] = c.zone.replace("?", "не определена")
    c["air"] = pd.Categorical(c.airport, ["SVO", "VKO", "DME"], ordered=True)
    c = c.sort_values(["air", "n"], ascending=[True, False])
    df = pd.DataFrame({"Аэропорт": c.airport, "Откуда": c.orig, "IATA": c.origin_iata, "Зона": c.zone,
                       "Рейсов": c.n, "В день": c.n / dL})
    block(ws, 4, df, {5: "#,##0", 6: "0.0"}, hh=20)
    ws.freeze_panes = "A5"
    ws.auto_filter.ref = f"A4:F{4 + len(df)}"

    ws = sheet(wb, "Прилёты — рейсы по дням", "Прилёты: каждый рейс",
               "Все рейсы прилёта за месяц: дата, плановое и фактическое время, откуда, авиакомпания. "
               "Включён фильтр: можно выбрать день и аэропорт.", 10, [11, 9, 9, 8, 8, 8, 22, 6, 26, 12])
    a2 = aL.sort_values(["flight_date", "airport", "scheduled_time"])
    df = pd.DataFrame({"Дата": a2.flight_date, "Аэропорт": a2.airport, "Терминал": a2.terminal.replace("", "—"),
                       "Зона": a2.zone.replace("?", "—"), "План": a2.scheduled_time, "Факт": a2.actual_time,
                       "Откуда": a2.orig, "IATA": a2.origin_iata, "Авиакомпания": a2.airlines, "Рейс": a2.flight_numbers})
    hdr(ws, 4, list(df.columns), 20)
    for k, row in enumerate(df.itertuples(index=False), 5):
        for i, v in enumerate(row, 1):
            c = ws.cell(k, i, None if (isinstance(v, float) and v != v) else v)
            c.font = F()
            c.border = BD
            if k % 2 == 1:
                c.fill = BAND
    ws.freeze_panes = "A5"
    ws.auto_filter.ref = f"A4:J{4 + len(df)}"

    # --- Содержание
    ws = sheet(wb, "Содержание", f"Загрузка гейтов и прилёты, {MON_NOM[int(L[5:]) - 1]} {L[:4]}",
               f"Один файл: загрузка гейтов у точек, весь аэропорт и прилёты. Данные бота по {days_in(L)}.{L[5:]}.{L[:4]} включительно.",
               3, [34, 70, 12])
    items = [("Точки — динамика", f"Рейсы на гейтах каждой точки: {lab(L)}, {lab(P)}, {lab(YA)}, доли"),
             ("Направления и авиакомпании", f"Топ-12 направлений по каждой точке, {lab(L)} против {lab(P)}"),
             ("Справочно — весь аэропорт", "Все рейсы по аэропортам за три месяца"),
             ("Сводка по месяцам", "Месяцы по двум базисам, доля точки во всём терминале"),
             ("Прилёты — сводка", "Прилёты по аэропортам, зонам и терминалам, качество данных"),
             ("Прилёты — по дням", "Сколько рейсов прилетело в каждый аэропорт за день"),
             ("Прилёты — города вылета", "Откуда прилетают рейсы за месяц"),
             ("Прилёты — рейсы по дням", "Каждый рейс: дата, время плана и факта, откуда, авиакомпания")]
    hdr(ws, 4, ["Лист", "Что внутри", ""], 20)
    for k, (n, dsc) in enumerate(items):
        c = ws.cell(5 + k, 1, n)
        c.hyperlink = f"#'{n}'!A1"
        c.font = F(color="1155CC", underline="single")
        c.border = BD
        d_ = ws.cell(5 + k, 2, dsc)
        d_.font = F()
        d_.border = BD
        if k % 2:
            c.fill = BAND
            d_.fill = BAND
    wb._sheets = [wb["Содержание"]] + [wb[n] for n, _ in items]
    for w in wb:
        w.sheet_properties.tabColor = "1565C0" if w.title.startswith("Прилёты") else G
    wb.active = 0
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    wb.save(out)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--month", help="YYYY-MM, по умолчанию прошлый месяц")
    ap.add_argument("--out", help="путь файла")
    a = ap.parse_args()
    month = a.month or shift(datetime.date.today().strftime("%Y-%m"), -1)
    out = a.out or f"data/reports/Загрузка гейтов и прилеты {MON_NOM[int(month[5:]) - 1]} {month[:4]}.xlsx"
    print("Готово:", build(month, out))


if __name__ == "__main__":
    main()
