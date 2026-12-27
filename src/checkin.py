"""Стойки регистрации Внукова: какой рейс в каком блоке стоек регистрировался.

Источник: поле checkInDesk в ответах AeroDataBox, которые ежедневный сбор
забирает и так. Лишних запросов нет: fetch_airport_day отдаёт сюда сутки,
уже разделённые по окнам. Проверено 27.12.2026 на сутках 26.12: стойки есть
у всех 119 вылетевших рейсов, пусто только у двух отменённых.

Блоки по карте vnukovo.ru (2 этаж, общая зона): A 51-70, B 71-90, C 91-115,
D 116-140. Буквы наши, на карте порта их нет.

Грабли: диапазон иногда приходит слитно, «113115» это 113-115, «5255» это
52-55. Перевозчик к блоку жёстко не привязан (часть ЮТэйр идёт через C),
поэтому блок берётся по стойкам самого рейса, а не по авиакомпании.

Хранение: data/checkin/<дата>.csv, дата плановая.

Добор прошлых суток (3 запроса на день, только Внуково):
    python -m src.checkin 2026-12-01 2026-12-26
"""
from __future__ import annotations

import csv
import os
import re
import sys
import time
from datetime import date, timedelta

from src.config import DATA_DIR
from src.utils import get_logger

log = get_logger("checkin")

OUT_DIR = DATA_DIR / "checkin"
AIRPORTS = ("VKO",)
BLOCKS = (("A", 51, 70), ("B", 71, 90), ("C", 91, 115), ("D", 116, 140))
FIELDS = ["date", "scheduled_time", "actual_time", "number", "airline",
          "destination", "destination_iata", "zone", "gate", "status",
          "desks_raw", "desk_from", "desk_to", "block", "blocks", "aircraft"]
CANCELED = {"canceled", "cancelled", "canceleduncertain"}


def parse_desks(raw) -> list[tuple[int, int]]:
    """'51,51-52' -> [(51, 51), (51, 52)]; '113115' -> [(113, 115)]."""
    out = []
    for tok in re.split(r"[,;/\s]+", str(raw or "").strip()):
        nums = re.findall(r"\d+", tok)
        if len(nums) == 1 and len(nums[0]) >= 4:
            s = nums[0]
            cut = 2 if s[0] in "56789" else 3
            nums = [s[:cut], s[cut:]]
        if not nums:
            continue
        lo, hi = int(nums[0]), int(nums[-1])
        if lo > hi or not (BLOCKS[0][1] <= lo and hi <= BLOCKS[-1][2]):
            log.warning("не разобрал стойки %r", raw)
            continue
        out.append((lo, hi))
    return out


def block_of(desk: int) -> str:
    return next((b for b, lo, hi in BLOCKS if lo <= desk <= hi), "")


def _hhmm(v) -> str:
    s = (v or {}).get("local") or ""
    return s[11:16]


def rows_from_payloads(airport: str, day: date, payloads: list[dict]) -> list[dict]:
    from src.ops_report import zone_by_place
    from src.zones import zone as zone_by_city

    groups: dict[tuple, list[tuple[int, dict]]] = {}
    for p in payloads:
        for it in p.get("departures") or []:
            if it.get("isCargo"):
                continue
            dep = it.get("movement") or it.get("departure") or {}
            sched = _hhmm(dep.get("scheduledTime"))
            if not sched:
                continue
            fact = _hhmm(dep.get("revisedTime")) or _hhmm(dep.get("runwayTime"))
            gate = str(dep.get("gate") or "").strip()
            arr = dep.get("airport") or (it.get("arrival") or {}).get("airport") or {}
            iata, city = arr.get("iata") or "", arr.get("name") or ""
            raw = str(dep.get("checkInDesk") or "").strip()
            spans = parse_desks(raw)
            lo = min((s[0] for s in spans), default=None)
            hi = max((s[1] for s in spans), default=None)
            row = {
                "date": day.isoformat(), "scheduled_time": sched, "actual_time": fact,
                "number": (it.get("number") or "").strip(),
                "airline": (it.get("airline") or {}).get("name") or "",
                "destination": city, "destination_iata": iata,
                "zone": zone_by_place(airport, str(dep.get("terminal") or ""), gate)
                        or zone_by_city(city),
                "gate": gate, "status": (it.get("status") or "").strip(),
                "desks_raw": raw, "desk_from": lo or "", "desk_to": hi or "",
                "block": block_of(lo) if lo else "",
                "blocks": "".join(b for b, a, z in BLOCKS
                                  if any(s[0] <= z and s[1] >= a for s in spans)),
                "aircraft": (it.get("aircraft") or {}).get("model") or "",
            }
            # Кодшеринг и перенос с новым номером (VF 276 и VF 276A) это один
            # борт: то же направление, гейт и фактическое время до минуты.
            key = (iata or city, gate, fact) if gate and fact else (iata or city, sched)
            cs = (it.get("codeshareStatus") or "").lower()
            rank = {"isoperator": 0, "iscodeshared": 2}.get(cs, 1)
            groups.setdefault(key, []).append((rank, row))
    out = []
    for obs in groups.values():
        obs.sort(key=lambda x: (x[0], not x[1]["desks_raw"], x[1]["scheduled_time"], x[1]["number"]))
        best = obs[0][1]
        if not best["desks_raw"]:   # у оператора пусто, у кодшеринга есть
            alt = next((r for _, r in obs if r["desks_raw"]), None)
            if alt:
                for f in ("desks_raw", "desk_from", "desk_to", "block", "blocks"):
                    best[f] = alt[f]
        out.append(best)
    out.sort(key=lambda r: (r["scheduled_time"], r["number"]))
    return out


def save(airport: str, day: date, payloads: list[dict]) -> int:
    if airport not in AIRPORTS:
        return 0
    rows = rows_from_payloads(airport, day, payloads)
    if not rows:
        return 0
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / ("%s.csv" % day.isoformat())
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    flew = [r for r in rows if r["status"].lower() not in CANCELED]
    log.info("[%s] %s: стойки есть у %d из %d рейсов", airport, day,
             sum(1 for r in flew if r["block"]), len(flew))
    return len(rows)


def main() -> int:
    import httpx
    from src import aerodatabox as adb

    if len(sys.argv) != 3:
        print("нужны две даты: python -m src.checkin 2026-12-01 2026-12-26")
        return 2
    d, end = date.fromisoformat(sys.argv[1]), date.fromisoformat(sys.argv[2])
    if not d <= end <= date.today() or (end - d).days > 31:
        print("диапазон должен быть в прошлом и не длиннее 32 суток")
        return 2
    key = os.environ["AERODATABOX_KEY"].strip()
    bad = []
    with httpx.Client(timeout=60) as client:
        while d <= end:
            try:
                for ap in AIRPORTS:      # save() вызывает сам fetch_airport_day
                    adb.fetch_airport_day(key, ap, d, client)
            except adb.AeroDataBoxError as e:
                log.error("%s: %s", d, e)
                bad.append(d.isoformat())
            d += timedelta(days=1)
            time.sleep(adb.REQUEST_PAUSE_SEC)
    if bad:
        print("не собрались: " + ", ".join(bad))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
