"""Раздел «Внуково, стойки регистрации» для дневного, недельного и месячного отчётов.

section(с, по, база_с, база_по, подпись базы) отдаёт HTML по data/checkin.
За несколько суток показываем среднее в сутки: так день, неделя и месяц
сравнимы между собой. Расчёты в DuckDB. Нет стоек за период или любой сбой:
возвращает пустую строку, письмо уходит без раздела.
"""
from __future__ import annotations

from datetime import date

from src.checkin import BLOCKS, CANCELED, OUT_DIR
from src.utils import get_logger

log = get_logger("checkin-section")

NEAR = {"A": ", у Хамовников"}
EXTRA_INTL = ("DWC", "HRI", "DMB")   # Дубай Аль-Мактум, Хамбантота, Тараз
GOOD, BAD = "#1b7a3d", "#c62828"
LINES = [("%s, стойки %d-%d%s" % (b, lo, hi, NEAR.get(b, "")), "block='%s'" % b, "")
         for b, lo, hi in BLOCKS] + [
    ("Все блоки", "true", "tot"),
    ("B и C вместе, у Едим Летим", "block in ('B','C')", ""),
    ("Turkish, блок B", "al='TK'", ""),
    ("AJet (дочка Turkish), блок A", "al='VF'", "")]


def _num(v: float, avg: bool) -> str:
    return "0" if not v else (("%.1f" % v).replace(".", ",") if avg else "%d" % round(v))


def _build(d1: date, d2: date, b1: date, b2: date, base_label: str) -> str:
    import duckdb
    files = [str(p) for p in sorted(OUT_DIR.glob("*.csv"))]
    if not files:
        return ""
    con = duckdb.connect()
    # Задержка: факт минус план по времени суток, переход через полночь
    # учтён, вылет раньше плана до 4 часов остаётся отрицательным.
    con.execute("""create table t as select date::date d, block,
        split_part(number,' ',1) al, substr(scheduled_time,1,2)::int h,
        case when zone='?' and destination_iata in ('%s') then 'МВЛ' else zone end z,
        (date_diff('minute', scheduled_time::time, actual_time::time) + 1680) %% 1440 - 240 dl
        from read_csv(?, all_varchar=true)
        where block is not null and lower(status) not in ('%s')"""
                % ("','".join(EXTRA_INTL), "','".join(CANCELED)), [files])

    def days(a, b):
        return con.execute("select count(distinct d) from t where d between ? and ?", [a, b]).fetchone()[0]

    def cut(a, b, n, where):
        return con.execute("""select count(*)/%d, 100.0*count(*) filter(dl>=60)/nullif(count(dl),0),
            count(*) filter(z='МВЛ')/%d, count(*) filter(z='ВВЛ')/%d,
            count(*) filter(h<6)/%d, count(*) filter(h between 6 and 11)/%d,
            count(*) filter(h between 12 and 17)/%d, count(*) filter(h>=18)/%d
            from t where d between ? and ? and %s""" % (n, n, n, n, n, n, n, where), [a, b]).fetchone()

    n, nb = days(d1, d2), days(b1, b2)
    if not n:
        return ""
    avg = d1 != d2
    total = cut(d1, d2, n, "true")[0]
    head = '<th class="l">Блок стоек</th><th>Рейсов%s</th><th>Доля</th>' % ("<br>в сутки" if avg else "")
    if nb:
        head += "<th>%s</th><th>Разница</th>" % base_label.replace("{n}", str(nb))
    head += "<th>Задержано<br>от часа, %</th>"
    if nb:
        head += "<th>Задержки,<br>%s</th>" % base_label.replace("{n}", str(nb)).lower()
    head += "<th>МВЛ</th><th>ВВЛ</th><th>Вылет<br>0-6 ч</th><th>6-12 ч</th><th>12-18 ч</th><th>18-24 ч</th>"
    h = ['<h2>Внуково, стойки регистрации</h2><table class="dl"><tr>%s</tr>' % head]
    for i, (label, where, kind) in enumerate(LINES):
        r = cut(d1, d2, n, where)
        b = cut(b1, b2, nb, where) if nb else None
        cls = ' class="tot"' if kind else (' class="zebra"' if i % 2 else "")
        tds = [_num(r[0], avg), "%.0f%%" % (100.0 * r[0] / total)]
        if b:
            p = 100.0 * (r[0] - b[0]) / b[0] if b[0] else None
            col = "" if p is None or abs(p) < 10 else ' style="color:%s"' % (GOOD if p > 0 else BAD)
            tds += [_num(b[0], True), "н/д" if p is None else "<span%s>%+.0f%%</span>" % (col, p)]
        tds.append("н/д" if r[1] is None else "%.0f%%" % r[1])
        if b:
            tds.append("н/д" if b[1] is None else "%.0f%%" % b[1])
        tds += [_num(x, avg) for x in r[2:]]
        h.append('<tr%s><td class="l">%s</td>%s</tr>'
                 % (cls, label, "".join("<td>%s</td>" % x for x in tds)))
    h.append("</table>")
    want = (d2 - d1).days + 1
    note = ("Вылетевшие рейсы по стойкам, где шла регистрация. Это рейсы, а не пассажиры. "
            "Источник AeroDataBox, части рейсов в нём нет (Газпромавиа, Red Sea, Северо-Запад), "
            "поэтому итог может отличаться от таблицы по аэропортам.")
    if n < want:
        note += " Стойки есть за %d суток из %d." % (n, want)
    if not nb:
        note += " Сравнения пока нет: стойки собираем с 1 декабря 2026."
    h.append('<p class="note">%s</p>' % note)
    return "".join(h)


def section(d1: date, d2: date, b1: date, b2: date, base_label: str) -> str:
    try:
        return _build(d1, d2, b1, b2, base_label)
    except Exception as exc:
        log.error("раздел по стойкам не собрался: %s", exc)
        return ""
