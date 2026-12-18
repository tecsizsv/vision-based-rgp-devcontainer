#!/usr/bin/env python3
"""Megfogási kísérletek kiértékelése a Mérési terv (2026. 12. 11.) szerint.

Python 3.10+ szükséges. Telepítés: python3 -m pip install openpyxl matplotlib
A projekt gyökeréből:
    python3 scripts/evaluate.py
    python3 scripts/evaluate.py --date 20261210
    python3 scripts/evaluate.py 1210_meres.tar.xz --date 20261210

Naplók: src/dgl_ros/dgl_ros_pipeline/logfiles
Kézi jegyzőkönyv: a naplók alatt measurement_log/measurement_log_YYYYMMDD.xlsx
Több jegyzőkönyv esetén a --date választja ki a mérési napot.
Kimenet: measurements/measurement_series_YYYYMMDD/ alatt
evaluation_results_YYYYMMDD.xlsx és report_YYYYMMDD.pdf
Azonosító: YYYYMMDD_HHMMSS vagy HHMMSS. A rövid alakhoz a dátumot a
jegyzőkönyv neve vagy a --date adja. A cycle_id opcionális. A post_lift_switch
(0/1) opcionális oszlop felülírja a megjegyzésből felismert eseményt.
Az Excel pillanatfelvétel, az adatok módosítása után futtasd újra a szkriptet.
A másodperces kiegészítés a számformátumban tárolt, futáskor képzett felirat.
"""
# A szkript elkészítéséhez és a PDF-riport javításához ChatGPT-t használtam.
import argparse
import csv
import io
import math
import re
import statistics as stats
import tarfile
import textwrap
from collections import Counter, defaultdict
from datetime import datetime, time
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as col

STEPS = dict(open="Nyitás", pregrasp="Előmegfogás", grasp="Megfogás",
             close="Zárás", lift="Elemelés")
PHASES = dict(planning="tervezés", execution="végrehajtás")
MOVES = [f"{step}_{phase}_ms" for phase in PHASES for step in STEPS]
CLIENT = ["cycle_ms", "workspace_volume_m3", "workspace_ms", "grasp_estimation_ms",
          "candidate_count", *MOVES]
SERVER = ["cloud_point_count", "cropped_point_count", "gpd_ms"]
NAMES = {"mug": "Bögre", "bottle": "Palack", "box": "Doboz"}
LOG = re.compile(r"^(grasp_client|grasp_server|object_detector)_(?:.*_)?(\d{8}_\d{6})\.csv$")
PLAN = "https://app.notion.com/p/422e50a6b6be80b5ba49eaa6951f6429"
REPO = "https://github.com/tecsizsv/dgl_ros/blob/bme-5g-dev/"
PIPE = REPO + "dgl_ros_pipeline/"
PCT, MS, SEC = "0.00%", "#,##0.000", "#,##0.000"
TOTAL = "Összesen"


def clean(x):
    return "" if x is None else str(x).strip()


def number(x):
    try:
        v = float(x)
        return v if math.isfinite(v) and v >= 0 else None
    except (TypeError, ValueError):
        return None


def integer(x):
    v = number(x)
    return int(v) if v is not None and v.is_integer() else None


def ratio(a, b):
    return a / b if b else None


def complete_sum(values):
    values = list(values)
    return math.fsum(values) if None not in values else None


def summary(values):
    v = [x for x in values if x is not None]
    return [len(v), stats.fmean(v) if v else None, stats.stdev(v) if len(v) > 1 else None,
            stats.median(v) if v else None, min(v, default=None), max(v, default=None),
            math.fsum(v) if v else None]


ROOT = Path(__file__).resolve().parent
if ROOT.name == "scripts":
    ROOT = ROOT.parent
LOG_DIR = ROOT / "src/dgl_ros/dgl_ros_pipeline/logfiles"


def source_files(path, wanted):
    """Könyvtárból csak a kiválasztott fájlokat nyitja meg."""
    if path.is_dir():
        for p in sorted(path.rglob("*")):
            if wanted(p) and p.is_file():
                yield p.relative_to(path), p.read_bytes()
    else:
        with tarfile.open(path, "r:*") as archive:
            for member in archive:
                p = Path(member.name)
                if member.isfile() and wanted(p):
                    with archive.extractfile(member) as f:
                        yield p, f.read()


def selected_logs(path, records, date):
    keys = set()
    for r in records:
        key = identifier(r["experiment_id"])
        if date and re.fullmatch(r"\d{6}", key):
            key = date + "_" + key
        r["lookup"] = key
        keys.add(key)

    def wanted(p):
        match = LOG.fullmatch(p.name)
        return bool(match and (match[2] in keys or match[2][-6:] in keys))

    logs = defaultdict(lambda: defaultdict(list))
    for file, data in source_files(path, wanted):
        kind, eid = LOG.fullmatch(file.name).groups()
        logs[eid][kind].append((str(file), data))
    return logs


def protocol(files, sheet):
    options = []
    for path, data in files:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        for ws in wb:
            if sheet and ws.title != sheet:
                continue
            rows = ws.values
            names = [clean(x).lower() for x in next(rows, [])]
            required = {"experiment_id", "object_name", "placement_id", "grasp_success",
                        "lift_success", "failure_cause"}
            if not required.issubset(names):
                continue
            records = []
            for n, values in enumerate(rows, 2):
                r = dict(zip(names, values))
                r["notes"] = r.get("notes") or r.get("jegyzetek")
                # A sablon tárgy- és pontnevei önmagukban nem jelentenek kísérletet.
                if any(clean(r.get(k)) for k in ("experiment_id", "cycle_id", "grasp_success",
                                                 "lift_success", "failure_cause", "notes")):
                    records.append(dict(r, row=n))
            if records:
                options.append((str(path), ws.title, records))
        wb.close()
    if len(options) != 1:
        raise ValueError(f"{len(options)} kitöltött jegyzőkönyv található. "
                         "Adj meg egyet a --protocol és szükség esetén a --sheet kapcsolóval.")
    return options[0]


def identifier(x):
    if isinstance(x, datetime):
        return x.strftime("%Y%m%d_%H%M%S")
    if isinstance(x, time):
        return x.strftime("%H%M%S")
    s = re.sub(r"\.0+$", "", clean(x)).replace(":", "")
    return s.zfill(6) if s.isdigit() and len(s) <= 6 else s


def switch_event(r, lift):
    """Csak sikeres elemelés és kifejezett utóidejű megjegyzés esetén."""
    if clean(r.get("post_lift_switch")):
        return integer(r["post_lift_switch"]), "oszlop"
    note = clean(r["notes"]).casefold()
    switch = re.search(r"safety[ _-]*swi(?:tch|cht)|biztonsági[ -]*kapcsoló", note)
    after = re.search(r"végén|elemelés után|emelés után|utólag", note)
    if lift == 1 and switch and after and not re.search(r"\bnem\s+(?:kapcs|aktiv|nyom)", note):
        return 1, "jegyzet"
    return 0, None


def read_log(eid, files, kind, issue):
    """A kulcs ismétlődésekor egyik példány sem válik önkényesen mérési adattá."""
    items = files.get(kind, [])
    if not items:
        issue(eid, None, "Hiányzó fájl", kind)
        return {}, []
    if len(items) > 1:
        issue(eid, None, "Duplikált fájlazonosító", ", ".join(p for p, _ in items))
    detector = kind == "object_detector"
    fields = ["yolo_processing_ms"] if detector else (CLIENT if kind == "grasp_client" else SERVER)
    rows, times, repeated = {}, [], set()
    for path, data in items:
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
        needed = set(fields)
        if not detector:
            needed.add("cycle_id")
        if kind == "grasp_client":
            needed.add("outcome")
        missing = needed.difference(reader.fieldnames or [])
        if missing:
            issue(eid, None, "Hiányzó oszlop", f"{kind} – {', '.join(sorted(missing))}")
        for raw in reader:
            cid = integer(raw.get("cycle_id"))
            if not detector and not cid:
                issue(eid, None, "Hibás cycle_id", f"{path}, {reader.line_num}. sor")
                continue
            if None in raw or None in raw.values():
                issue(eid, cid, "Hibás CSV-sor", f"{path}, {reader.line_num}. sor")
            if clean(raw.get("experiment_id")) and clean(raw["experiment_id"]) != eid:
                issue(eid, cid, "Eltérő experiment_id", f"{path}, {reader.line_num}. sor")
                continue
            if detector:
                value = number(raw.get(fields[0]))
                if value is not None:
                    times.append(value)
                else:
                    issue(eid, None, "Hibás YOLO-idő", f"{path}, {reader.line_num}. sor")
                continue
            if cid in rows:
                repeated.add(cid)
                issue(eid, cid, "Duplikált cikluskulcs",
                      f"{kind}, {rows[cid]['line']}. és {reader.line_num}. sor")
                continue
            row = dict(line=reader.line_num, timestamp=clean(raw.get("timestamp")))
            for k in fields:
                v = clean(raw.get(k))
                row[k] = integer(v) if k.endswith("_count") else number(v)
                if v.lower() not in ("", "none", "null") and row[k] is None:
                    issue(eid, cid, "Hibás érték", f"{k} = {v}")
            for k in ("outcome", "moveit_error_code"):
                v = clean(raw.get(k))
                row[k] = None if v.lower() in ("", "none", "null") else v
            rows[cid] = row
        if not reader.line_num or reader.line_num == 1:
            issue(eid, None, "Üres napló", kind)
    if len(items) > 1:
        return {}, []
    for cid in repeated:
        rows.pop(cid)
    return rows, times


def enrich(c, delay, issue):
    """A GPD az action része. A detektor függetlenül fut a klienstől."""
    def warn(msg):
        issue(c["id"], c["cid"], "Idő vagy pontszám", msg)
    before, after = c.get("cloud_point_count"), c.get("cropped_point_count")
    if before and after is not None and after <= before:
        c["reduction"] = 1 - after / before
    elif c.get("server_line"):
        warn("A kivágás előtti és utáni pontszám nem ad érvényes viszonyítási alapot.")
    action, gpd = c["grasp_estimation_ms"], c.get("gpd_ms")
    if gpd is not None and action is not None:
        if action >= gpd:
            c["action_other_ms"] = action - gpd
        else:
            warn("A GPD-idő meghaladja az action idejét.")
    for phase in PHASES:
        c[phase + "_ms"] = complete_sum(c[f"{step}_{phase}_ms"] for step in STEPS)
    if c["outcome"] != "OK":
        return
    if c["cycle_ms"] is None:
        return
    c["wait_ms"] = len(STEPS) * delay * 1000
    corrected = c["cycle_ms"] - c["wait_ms"]
    measured = complete_sum([c["workspace_ms"], action, c["planning_ms"], c["execution_ms"]])
    if corrected < 0 or (measured is not None and corrected < measured - 0.01):
        warn("A várakozási idő nem egyeztethető össze a részidőkkel. Ellenőrizd a --delay-s értékét.")
        return
    c["corrected_ms"] = corrected
    if measured is None:
        warn("Hiányos részidők egy OK ciklusban.")
    else:
        c["raw_residual_ms"] = c["cycle_ms"] - measured
        c["other_ms"] = corrected - measured


def evaluate(records, logs, delay, issues):
    def issue(eid, cid, kind, info):
        issues.append([eid, cid, kind, info])
    grouped = defaultdict(list)
    for r in records:
        key = r["lookup"]
        matches = [e for e in logs if e.endswith("_" + key)] if len(key) == 6 else []
        if not key or len(matches) > 1:
            issue(key, integer(r.get("cycle_id")), "Hiányzó vagy többértelmű azonosító",
                  f'{r["row"]}. sor. ' + ", ".join(matches))
            continue
        eid = matches[0] if matches else key
        grouped[eid].append(r)
    experiments, cycles, yolo = [], [], []
    for eid, notes in grouped.items():
        files = logs.get(eid, {})
        C, S, D = "grasp_client", "grasp_server", "object_detector"
        client, _ = read_log(eid, files, C, issue)
        server, _ = read_log(eid, files, S, issue)
        _, frames = read_log(eid, files, D, issue)
        for cid in sorted(set(server) - set(client)):
            issue(eid, cid, "Szerver klienssor nélkül", f"Szervernapló, {server[cid]['line']}. sor")
        for cid in sorted(set(client) - set(server)):
            issue(eid, cid, "Kliens szerveradat nélkül", client[cid]["outcome"])
        for cid, row in client.items():
            if not row["outcome"]:
                issue(eid, cid, "Hiányzó outcome", f"Kliensnapló, {row['line']}. sor")
        if len(notes) > 1:
            for r in notes:
                issue(eid, integer(r.get("cycle_id")), "Duplikált jegyzőkönyvi azonosító",
                      f'{r["row"]}. sor. A kísérlet kimaradt.')
            continue
        r = notes[0]
        if not files:
            issue(eid, integer(r.get("cycle_id")), "Nincs naplópár", f'{r["row"]}. jegyzőkönyvi sor')
        ids = sorted(client)
        last = ids[-1] if ids else None
        outcome = client[last]["outcome"] if last else None
        explicit = integer(r.get("cycle_id"))
        target = explicit if clean(r.get("cycle_id")) else last
        if clean(r.get("cycle_id")) and (not explicit or explicit != last):
            issue(eid, explicit, "Eltérő jegyzőkönyvi ciklus", f"Utolsó kliensciklus = {last}")
        if ids and (last != len(ids) or ids[0] != 1):
            issue(eid, last, "Hiányos ciklussor", ", ".join(map(str, ids)))
        oks = [i for i in ids if client[i]["outcome"] == "OK"]
        for i in oks:
            if i != last:
                issue(eid, i, "OK után újabb ciklus", f"OK ciklusok = {oks}, utolsó = {last}")
        grasp, lift = (integer(r[k]) for k in ("grasp_success", "lift_success"))
        cause = clean(r["failure_cause"]).lower()
        event, method = switch_event(r, lift)
        for name, val in [("grasp_success", grasp), ("lift_success", lift), ("post_lift_switch", event)]:
            if clean(r.get(name)) and val not in (0, 1):
                issue(eid, target, "Hibás bináris érték", f"{name} = {r[name]}")
        if lift == 1 and (grasp != 1 or outcome != "OK" or target != last):
            issue(eid, target, "Ellentmondó siker", f"lift_success = 1, grasp_success = {grasp}, végső outcome = {outcome}")
        if event == 1 and lift != 1:
            issue(eid, target, "Ellentmondó esemény", "Utólagos kapcsolójelzés sikeres elemelés nélkül.")
        if lift == 1 and cause:
            issue(eid, target, "Siker hibacímkével", cause)
        if outcome == "OK" and lift != 1:
            detail = f"grasp_success = {grasp if grasp is not None else 'üres'}, lift_success = {lift if lift is not None else 'üres'}"
            issue(eid, target, "OK fizikai siker nélkül", f"{detail}. Hibacímke – {cause or 'nincs'}.")
        if lift != 1 and not cause:
            issue(eid, target, "Nincs hibacímke", clean(r["notes"]) or "Nincs megjegyzés.")
        if not clean(r["object_name"]) or not clean(r["placement_id"]):
            issue(eid, target, "Hiányzó csoport", f'{r["row"]}. jegyzőkönyvi sor')
        # A jegyzőkönyvi kísérlet a nevezőben marad, hiányzó adat nem igazol sikert.
        success = int(lift == grasp == 1 and outcome == "OK" and target == last)
        exp = dict(id=eid, raw_id=identifier(r["experiment_id"]), row=r["row"],
                   obj=clean(r["object_name"]) or "Ismeretlen", point=clean(r["placement_id"]) or "Ismeretlen",
                   last=last, outcome=outcome, explicit=explicit, target=target,
                   grasp=grasp, lift=lift, success=success, cause=cause, event=event, method=method,
                   notes=clean(r["notes"]), n=len(ids), retry=int(bool(last and last > 1)),
                   extra=max(0, len(ids)-1), sw=int(outcome == "OK") if outcome else None)
        if ids:
            exp["total_ms"] = complete_sum(client[i]["cycle_ms"] for i in ids)
            exp["ok_ms"] = client[oks[0]]["cycle_ms"] if len(oks) == 1 else None
            if all(client[i]["outcome"] for i in ids):
                exp["fail_ms"] = complete_sum(client[i]["cycle_ms"] for i in ids if i not in oks)
                if outcome == "OK":
                    exp["overhead_ms"] = exp["fail_ms"]
        exp["frames"], exp["yolo_mean_ms"] = summary(frames)[:2]
        for kind in (C, S, D):
            exp[kind] = ", ".join(p for p, _ in files.get(kind, []))
        experiments.append(exp)
        yolo.extend(frames)
        for i in ids:
            c = dict(client[i], id=eid, cid=i, row=r["row"], obj=exp["obj"], point=exp["point"],
                     final=int(i == last), paired=int(i == target))
            if i == target:
                c.update({k: exp[k] for k in ("grasp", "lift", "cause", "event", "success")})
            if i in server:
                s = server[i]
                c.update({k: s[k] for k in SERVER})
                c.update(server_line=s["line"], server_time=s["timestamp"])
            if c["cycle_ms"] is None:
                issue(eid, i, "Hiányzó ciklusidő", "A ciklus az időátlagból kimarad.")
            if c["outcome"] == "OK" and (not c["candidate_count"] or c["moveit_error_code"]):
                issue(eid, i, "Ellentmondó OK", "Ellenőrizd a jelöltszámot és a MoveIt hibakódját.")
            enrich(c, delay, issue)
            cycles.append(c)
    for x in issues:
        x.insert(0, "Eredményeltérés" if x[2] == "OK fizikai siker nélkül" else "Jegyzőkönyv")
    issues.sort(key=lambda x: (x[0] == "Eredményeltérés", str(x[1]), x[2] or 0, x[3]))
    return experiments, cycles, yolo


# A számításokat a Python végzi. Az eredménycellák szűrhető, teljes pontosságú számok.
DARK, BLUE, LIGHT = "233B50", "336B87", "DDEDF4"


def write_row(ws, row, values, formats=None, style="data"):
    formats = formats or {}
    lines = 1
    for j, value in enumerate(values, 2):
        cell = ws.cell(row, j, value)
        if isinstance(value, str):
            cell.data_type = "s"  # A bemeneti megjegyzés sosem Excel-képlet.
        if formats.get(j-2):
            cell.number_format = formats[j-2]
        head = style == "head"
        wrap = style in ("head", "data", "total")
        if wrap and isinstance(value, str):
            width = max(6, int(ws.column_dimensions[col(j)].width * .90) - (3 if head else 1))
            lines = max(lines, len(textwrap.wrap(value, width, break_on_hyphens=False)))
        align = "center" if head else ("right" if isinstance(value, (float, int, datetime)) else "left")
        cell.alignment = Alignment(vertical="center", horizontal=align, wrap_text=wrap,
                                   indent=int(j > 2 and align == "left" and wrap))
        cell.font = Font(name="Helvetica Neue", size=14 if style == "title" else 10,
                         bold=style in ("title", "head", "band", "total"),
                         color="FFFFFF" if style == "band" else BLUE if style == "note" else DARK)
        fill = dict(head="F2F2F2", total=LIGHT, band=DARK).get(style)
        if style == "data" and row % 2 == 0:
            fill = "F3F8FA"
        if fill:
            cell.fill = PatternFill("solid", fgColor=fill)
        if style == "title":
            cell.border = Border(bottom=Side(style="thin", color="92B6C7"))
    ws.row_dimensions[row].height = 23 if style == "title" else 18 if style == "band" else 14 * lines


def sheet(wb, name, title, widths):
    ws = wb.create_sheet(name)
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 2.83203125
    for j, width in enumerate(widths, 2):
        ws.column_dimensions[col(j)].width = width
    write_row(ws, 2, [title] + [None]*(len(widths)-1), style="title")
    write_row(ws, 3, [name], style="note")
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.page_margins.left = ws.page_margins.right = ws.page_margins.top = ws.page_margins.bottom = .25
    return ws


def band(ws, row, title):
    ws.cell(row, 1, "x").font = Font(name="Helvetica Neue", size=10, color="ACC4CF")
    write_row(ws, row, [title] + [None]*(ws.max_column-2), style="band")
    ws.row_dimensions[row+1].height = 6
    return row + 2


def table(ws, row, headers, rows, formats=None):
    write_row(ws, row, headers, style="head")
    for r in rows:
        row += 1
        write_row(ws, row, r, formats, "total" if r[0] == TOTAL else "data")
    return row + 2


def measures(wb, exps, cycles, issues):
    ws = sheet(wb, "Sikerarányok", "A megfogási ciklusok és kísérletek eredményessége",
               [51, 15, 15, 17, 47])
    k, c = len(exps), len(cycles)
    ok = sum(x["outcome"] == "OK" for x in cycles)
    final = sum(x["sw"] == 1 for x in exps)
    phys = sum(x["success"] for x in exps)
    first = sum(x["last"] == 1 and x["sw"] == 1 for x in exps)
    retried = sum(x["retry"] for x in exps)
    later = sum(x["retry"] and x["sw"] == 1 for x in exps)
    rows = [
        ("Szoftveres ciklussikerarány", ok, c, "OK ciklusok az összes kliensciklusból"),
        ("Szoftveres kísérletsikerarány", final, k, "Az utolsó ciklus eredménye OK"),
        ("Fizikai kísérletsikerarány", phys, k, "Sikeres megfogás és elemelés az utolsó OK ciklusban"),
        ("Fizikai siker feltételes aránya", phys, final, "Sikeres elemelés az OK végű kísérletek között"),
        ("Átlagos ciklusszám kísérletenként", c, k, "Ciklus/kísérlet"),
        ("Újrapróbálkozással járó kísérletek aránya", retried, k, "Az utolsó cycle_id nagyobb egynél"),
        ("Első ciklusban elért szoftveres siker", first, k, "Egyetlen ciklus, OK kimenetellel"),
        ("Újrapróbálkozás után elért szoftveres siker", later, k, "Több ciklus, az utolsó eredménye OK")]
    table(ws, 5, ["Mutató", "Számláló", "Nevező", "Érték", "Értelmezés"],
          [[name, a, b, ratio(a, b), note] for name, a, b, note in rows], {3: PCT})
    ws["E10"].number_format = "0.000"
    for r in (6, 7, 8, 9):
        ws[f"E{r}"].fill = PatternFill("solid", fgColor=LIGHT)
    r = band(ws, 15, "A mérési sorozat határai")
    write_row(ws, r, [f"A kiértékelt {k} kísérlethez {c} kliensciklus tartozik. Csak a jegyzőkönyvben szereplő indításokat vettem figyelembe."], style="note")
    write_row(ws, r+1, ["A Kísérletadatok és a Ciklusadatok lapon az experiment_id szerint szűrhetsz. Az eltéréseket az Adatellenőrzés lap sorolja fel."], style="note")
    if any(x[0] == "Jegyzőkönyv" and x[3] not in ("Nincs hibacímke",) for x in issues):
        write_row(ws, r+2, ["A sorozatban ellenőrzést igénylő adat található. Az érintett mutatók csak a feldolgozható sorokra érvényesek."], style="note")

    ws = sheet(wb, "Újrapróbálkozás", "Az újrapróbálkozások száma és időigénye",
               [39, 15, 16, 16, 16, 16, 17, 18])
    groups = []
    for n in sorted(set(x["n"] for x in exps)) + [None]:
        g = [x for x in exps if n is None or x["n"] == n]
        groups.append([TOTAL if n is None else n, len(g), sum(x["n"] for x in g), sum(x["extra"] for x in g),
                       sum(x["sw"] == 1 for x in g), sum(x["success"] for x in g)])
    r = table(ws, 5, ["Ciklus/kísérlet", "Kísérlet", "Ciklus", "Újrapróbálkozás", "Végső OK", "Fizikai siker"], groups)
    r = band(ws, r, "Kísérletenként összegzett ciklusidők")
    rows = []
    for title, field, group in [
        ("Minden kísérlet teljes ideje", "total_ms", exps),
        ("OK ciklus ideje", "ok_ms", exps),
        ("Nem OK ciklusok ideje", "fail_ms", exps),
        ("Többletidő az összes OK végű kísérletben", "overhead_ms", exps),
        ("Többletidő újrapróbálkozás után elért OK esetén", "overhead_ms", [x for x in exps if x["retry"]]),
        ("Nem OK végű kísérletek ideje", "fail_ms", [x for x in exps if x["sw"] == 0])]:
        rows.append([title, *summary(x[field]/1000 for x in group if x.get(field) is not None)])
    r = table(ws, r, time_headers("Kísérletcsoport", "s"), rows, {i: SEC for i in range(2, 8)})
    write_row(ws, r, ["A többletidő a végső OK előtti sikertelen ciklusok összege. Elsőre elért OK esetén nulla."], style="note")
    write_row(ws, r+1, ["A ciklusok közötti idő és a helyreállítási mozgás ideje kimarad az összegekből."], style="note")


def physical(wb, exps):
    ws_name = "Fizikai sikerarány"
    objects = list(dict.fromkeys(x["obj"] for x in exps))
    points = sorted(set(x["point"] for x in exps))
    ws = sheet(wb, ws_name, "Sikeres elemelések tárgy és mérési pont szerint",
               [32] + [19]*max(4, len(points)+1))
    headers = ["Tárgy", *points, TOTAL]
    r = 5
    for mode, title in enumerate(["Sikeres / összes kísérlet", "Fizikai kísérletsikerarány", "Összes kísérlet"]):
        r = band(ws, r, title)
        write_row(ws, r, headers, style="head")
        for obj in [*objects, None]:
            values, formats = [NAMES.get(obj, obj) if obj else TOTAL], {}
            for j, p in enumerate([*points, None], 1):
                group = [x for x in exps if (obj is None or x["obj"] == obj) and (p is None or x["point"] == p)]
                a, b = sum(x["success"] for x in group), len(group)
                # A számláló szám marad, az Excel-formátum mutatja mellette a nevezőt.
                values.append([a, ratio(a, b), b][mode])
                formats[j] = [f'0"/{b}"', PCT, "0"][mode]
            r += 1
            write_row(ws, r, values, formats, "total" if obj is None else "data")
        r += 2
    write_row(ws, r, ["Az első tábla cellaértéke a sikerek száma. A nevezőt az alsó tábla külön is megadja."], style="note")


def time_headers(title, unit):
    return [title, "Érvényes n"] + [f"{v} [{unit}]" for v in ("Átlag", "Szórás", "Medián", "Minimum", "Maximum", "Összeg")]


def timing(wb, cycles, yolo, delay):
    ws = sheet(wb, "Időbeli teljesítmény", "A részfolyamatok és a teljes ciklus időigénye",
               [43, 14, 17, 16, 16, 16, 16, 20])
    ok = [x for x in cycles if x["outcome"] == "OK"]
    rows = [["YOLO-feldolgozás képenként", *summary(yolo)]]

    def add(label, key, data=cycles):
        rows.append([label, *summary(x.get(key) for x in data)])

    add("Keresési munkatér számítása", "workspace_ms")
    add("Megfogásbecslés teljes action-átfutása", "grasp_estimation_ms")
    add("Ebből a GPD futási ideje", "gpd_ms")
    add("Az action további időigénye", "action_other_ms")
    for phase, name in PHASES.items():
        for step, label in STEPS.items():
            add(f"{label} – {name}", f"{step}_{phase}_ms")
        add(f"Öt lépés – összesített {name} (OK)", phase+"_ms", ok)
    add("Teljes ciklus (OK)", "cycle_ms", ok)
    add("Korrigált ciklus (OK)", "corrected_ms", ok)
    add("Maradék a várakozással együtt (OK)", "raw_residual_ms", ok)
    add("Egyéb idő a várakozáson felül (OK)", "other_ms", ok)
    r = table(ws, 5, time_headers("Folyamat", "ms"), rows, {i: MS for i in range(2, 8)})
    write_row(ws, r, ["A részidők minden érvényes mérést tartalmaznak. A teljes ciklus és a ciklusonként összegzett öt lépés csak az OK ciklusokra vonatkozik."], style="note")
    write_row(ws, r+1, ["A szórás mintaszórás (n − 1). Két mérés alatt üres. A YOLO esetén n a naplózott képek száma."], style="note")
    r = band(ws, r+3, "Az OK ciklusok időbeli összetétele azonos mintán")
    parts = [("Munkatér", "workspace_ms"), ("GPD", "gpd_ms"), ("Az action további ideje", "action_other_ms"),
             ("Mozgástervezés", "planning_ms"), ("Mozgásvégrehajtás", "execution_ms"),
             ("Beállított várakozás", "wait_ms"), ("Egyéb idő", "other_ms")]
    full = [x for x in ok if all(x.get(key) is not None for _, key in parts)]
    total = sum(x["cycle_ms"] for x in full)
    corrected = sum(x["corrected_ms"] for x in full)
    rows = []
    for title, key in parts + [(TOTAL, "cycle_ms")]:
        n, mean, sd, *_, amount = summary(x[key] for x in full)
        rows.append([title, n, mean, sd, ratio(amount, total),
                     None if key == "wait_ms" else ratio(corrected if key == "cycle_ms" else amount, corrected)])
    r = table(ws, r, ["Összetevő", "Érvényes n", "Átlag [ms]", "Szórás [ms]", "Arány a teljes időből",
                      "Arány a korrigált időből"], rows, {2: MS, 3: MS, 4: PCT, 5: PCT})
    for i in range(r-9, r-1):
        ws[f"F{i}"].number_format = ws[f"G{i}"].number_format = "0.000%"
    write_row(ws, r, [f"Az OK ciklusokból levont várakozás 5 × {delay:g} s. A YOLO külön fut. A GPD az action idejének része."], style="note")
    r = band(ws, r+2, "Az összes mért lépést tartalmazó ciklusok a végső kimeneteltől függetlenül")
    rows = []
    for phase, title in PHASES.items():
        rows.append([f"Öt lépés – {title}", *summary(x[phase+"_ms"] for x in cycles)])
    table(ws, r, time_headers("Teljes ötös adatsor", "ms"), rows, {i: MS for i in range(2, 8)})


    # Formázott kiegészítés, a cella továbbra is az eredeti ms számot tartalmazza.
    for header in (5, 33, 47):
        for j in range(4, ws.max_column+1):
            if "[ms]" not in str(ws.cell(header, j).value):
                continue
            for i in range(header+1, ws.max_row+1):
                if ws.cell(i, 2).value is None:
                    break
                cell = ws.cell(i, j)
                if isinstance(cell.value, (float, int)) and cell.value >= 1000:
                    seconds = f"{cell.value/1000:.3f}".replace(".", ",")
                    cell.number_format = MS + f'" ({seconds} s)"'
                    ws.column_dimensions[col(j)].width = 31 if j == 9 else 27


MOVEIT_CODES = {
    "-1": ("PLANNING_FAILED", "A mozgástervezés sikertelen volt. A kód nem ad pontosabb okot."),
    "-6": ("TIMED_OUT", "A tervező túllépte a megengedett időt."),
    "-27": ("GOAL_STATE_INVALID", "A tervező érvénytelennek minősítette a célállapotot."),
    "ABORTED": ("ABORTED", "A végrehajtás megszakadt. Az állapotból a kiváltó ok nem derül ki."),
    "TIMED_OUT": ("TIMED_OUT", "A mozgás végrehajtása túllépte az időkorlátot."),
}


def errors(wb, exps, cycles):
    ws = sheet(wb, "Hibaelemzés", "Szoftveres kimenetelek és fizikai megfigyelések",
               [40, 15, 15, 16, 16, 17, 16, 20])
    def key(c):
        return c["outcome"] or "Hiányzó outcome"

    def category(c):
        for phase in PHASES:
            if key(c).endswith("_" + phase.upper() + "_FAILED"):
                return phase.upper() + "_FAILED"
        return key(c)

    def outcomes(r, classifier, names):
        rows = []
        for label in list(dict.fromkeys(names + sorted(set(map(classifier, cycles))))) + [TOTAL]:
            data = [x for x in cycles if label == TOTAL or classifier(x) == label]
            n, mean, sd, *_, duration = summary(x["cycle_ms"]/1000 for x in data if x["cycle_ms"] is not None)
            rows.append([label, len(data), len(cycles), ratio(len(data), len(cycles)), n, mean, sd,
                         duration if data else 0])
        return table(ws, r, ["Kimenetel", "Darab", "Összes ciklus", "Arány", "Érvényes időadat",
                             "Átlag [s]", "Szórás [s]", "Összeg [s]"], rows, {3: PCT, 5: SEC, 6: SEC, 7: SEC})

    r = outcomes(5, category, ["OK", "SERVER_UNAVAILABLE", "GOAL_REJECTED", "NO_GRASP",
                               "PLANNING_FAILED", "EXECUTION_FAILED", "ERROR"])
    r = outcomes(band(ws, r, "A naplóban szereplő outcome értékek lépésenként"), key, ["OK"])
    r = band(ws, r, "Fizikailag sikertelen kísérletek a jegyzőkönyv hibacímkéje szerint")
    failed = [x for x in exps if not x["success"]]
    labels = ["missed", "displaced", "slip", "knock over", "safety switch", "other"]
    labels += sorted({x["cause"] for x in failed if x["cause"]} - set(labels))
    rows = []
    for label in labels + ["", TOTAL]:
        data = [x for x in failed if label == TOTAL or x["cause"] == label]
        rows.append([label or "Nincs címke", len(data), len(failed), ratio(len(data), len(failed)),
                     sum(x["sw"] == 1 for x in data), sum(x["sw"] == 0 for x in data)])
    r = table(ws, r, ["failure_cause", "Darab", "Sikertelen", "Arány", "Végső OK", "Nem OK"], rows, {3: PCT})
    r = band(ws, r, "Biztonsági kapcsoló aktiválódása sikeres elemelés után")
    events = [x for x in exps if x["success"] and x["event"] == 1]
    count = sum(x["success"] for x in exps)
    r = table(ws, r, ["Esemény", "Darab", "Sikeres", "Arány"],
              [["Utólagos aktiválódás", len(events), count, ratio(len(events), count)]], {3: PCT})
    write_row(ws, r, ["Az esemény nem módosítja a fizikai sikert. Az eredeti szöveg a Kísérletadatok lapon olvasható."], style="note")
    r = table(ws, r+2, ["experiment_id", "cycle_id", "Tárgy", "Pont", "Forrás"],
              [[x["id"], x["target"], x["obj"], x["point"], x["method"]] for x in events])
    r = band(ws, r, "A műveletsor egyes lépésein sikeresen továbbhaladó ciklusok")
    rows = []
    for step, title in STEPS.items():
        started = [x for x in cycles if x[step+"_planning_ms"] is not None]
        planned = [x for x in started if x[step+"_execution_ms"] is not None]
        next_step = list(STEPS).index(step) + 1
        passed = [x for x in planned if (x[list(STEPS)[next_step]+"_planning_ms"] is not None
                                          if next_step < len(STEPS) else x["outcome"] == "OK")]
        rows.append([title, len(started), len(planned), len(passed), len(cycles), ratio(len(passed), len(cycles))])
    r = table(ws, r, ["Mozgáslépés", "Tervezés indult", "Végrehajtás indult", "Továbbjutott",
                      "Összes ciklus", "Továbbjutott / összes"], rows, {5: PCT})
    write_row(ws, r, ["A továbbjutást a következő lépés tervezési ideje, az elemelésnél az OK eredmény igazolja."], style="note")
    r = band(ws, r+2, "MoveIt hibakódok a sikertelen ciklusokban")
    counts = Counter((key(x), x["moveit_error_code"] or "Nincs kód") for x in cycles if key(x) != "OK")
    table(ws, r, ["outcome", "Hibakód", "Darab"], [[a, b, v] for (a, b), v in sorted(counts.items())])


    r = band(ws, ws.max_row+2, "A naplózott MoveIt hibakódok és végrehajtási állapotok jelentése")
    totals = Counter()
    for (outcome, code), count in counts.items():
        if code != "Nincs kód":
            phase = "Tervezés" if "_PLANNING_" in outcome else "Végrehajtás" if "_EXECUTION_" in outcome else "Egyéb"
            totals[phase, code] += count
    for phase in ("Tervezés", "Végrehajtás", "Egyéb"):
        codes = sorted(k for p, k in totals if p == phase)
        if not codes:
            continue
        write_row(ws, r, [phase, "Naplóérték", "Ciklusok", "Jelentés"], style="head")
        for code in codes:
            r += 1
            name, desc = MOVEIT_CODES.get(code, (code, "A kódhoz nincs külön magyarázat."))
            write_row(ws, r, [name, code, totals[phase, code]])
            ws.merge_cells(start_row=r, start_column=5, end_row=r, end_column=9)
            cell = ws.cell(r, 5, desc)
            cell.font = Font(name="Helvetica Neue", size=10, color=DARK)
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            ws.row_dimensions[r].height = 30
        r += 2


def workspace(wb, cycles):
    ws = sheet(wb, "Keresési munkatér", "A munkatér térfogata és a pontfelhő kivágása",
               [27, 14, 19, 19, 19, 18, 19])
    rows = []
    for obj in [*dict.fromkeys(x["obj"] for x in cycles), None]:
        group = [x for x in cycles if obj is None or x["obj"] == obj]
        data = [x for x in group if x.get("reduction") is not None and x.get("gpd_ms") is not None
                and x["workspace_volume_m3"] is not None]
        def avg(k):
            return stats.fmean(x[k] for x in data) if data else None
        rows.append([NAMES.get(obj, obj) if obj else TOTAL, len(data), avg("workspace_volume_m3"),
                     avg("cloud_point_count"), avg("cropped_point_count"), avg("reduction"),
                     avg("gpd_ms")/1000 if data else None])
    r = table(ws, 5, ["Tárgy", "Ciklusok (n)", "Átlagos térfogat [m³]", "Kivágás előtt [pont]",
                      "Kivágás után [pont]", "Átlagos csökkenés", "Átlagos GPD-idő [s]"], rows,
              {2: "0.000000", 3: "#,##0.0", 4: "#,##0.0", 5: PCT, 6: SEC})
    write_row(ws, r, ["A viszonyítási alap az adott ciklus kivágás előtti pontszáma. A táblázat a ciklusonkénti csökkenések átlagát mutatja."], style="note")
    write_row(ws, r+1, ["Minden teljes adatú ciklus azonos súlyú. Kivágás nélküli kontrollmérés hiányában GPD-gyorsulás nem számítható."], style="note")


def details(wb, name, title, data, fields, freeze):
    headers = [label or k for k, label, _ in fields]
    ws = sheet(wb, name, title, [w for _, _, w in fields])
    formats = {}
    for i, (k, _, _) in enumerate(fields):
        if k.endswith("_ms"):
            headers[i] = (headers[i].removesuffix("_ms")) + " [ms]"
            formats[i] = MS
        if k == "reduction":
            formats[i] = PCT
        if k == "workspace_volume_m3":
            formats[i] = "0.000000"
        if k in ("timestamp", "server_time"):
            formats[i] = "yyyy-mm-dd hh:mm:ss.000"
    def values(x):
        for k, _, _ in fields:
            v = x.get(k)
            if k in ("timestamp", "server_time") and v:
                try:
                    v = datetime.fromisoformat(v)
                except ValueError:
                    pass
            yield v
    table(ws, 5, headers, [list(values(x)) for x in data], formats)
    ws.auto_filter.ref = f"B5:{col(len(fields)+1)}{len(data)+5}"
    ws.freeze_panes = freeze
    ws.print_title_rows = "1:5"
    return ws


def records_export(wb, exps, cycles, issues):
    common = [("obj", "object_name", 18), ("point", "placement_id", 18)]
    result = [("grasp", "grasp_success", 19), ("lift", "lift_success", 18),
              ("success", "Fizikai siker", 16), ("cause", "failure_cause", 21),
              ("event", "Kapcsoló elemelés után", 21)]
    fields = [("id", "experiment_id", 23), *common, ("n", "Ciklusok", 15),
              ("last", "max_cycle_id", 18), ("outcome", "last_outcome", 36), ("sw", "Szoftveres siker", 18),
              *result, ("retry", "Újrapróbálkozott", 21), ("extra", "További ciklusok", 20),
              ("total_ms", "Összes ciklus", 20), ("ok_ms", "OK ciklus", 18),
              ("fail_ms", "Nem OK ciklusok", 22), ("overhead_ms", "Többletidő", 19),
              ("frames", "YOLO-mérések", 19), ("yolo_mean_ms", "YOLO-átlag", 18),
              ("raw_id", "Eredeti azonosító", 22), ("row", "Jegyzőkönyvi sor", 21),
              ("explicit", "Beírt cycle_id", 20), ("target", "Hozzárendelt cycle_id", 22),
              ("method", "Esemény forrása", 19), ("notes", "Jegyzetek", 76),
              ("grasp_client", "Kliensnapló", 54), ("grasp_server", "Szervernapló", 54),
              ("object_detector", "Detektornapló", 69)]
    details(wb, "Kísérletadatok", "A megfogási kísérletek eredményei", exps, fields, "C6")
    fields = [("id", "experiment_id", 23), ("cid", "cycle_id", 14), *common,
              ("outcome", None, 36), ("final", "Utolsó ciklus", 18), ("cycle_ms", "Ciklusidő", 18),
              ("moveit_error_code", None, 25), ("paired", "Kézi adat kapcsolva", 21), *result,
              ("workspace_volume_m3", "Munkatér [m³]", 20), ("cloud_point_count", None, 25),
              ("cropped_point_count", None, 27), ("reduction", "Pontszámcsökkenés", 24),
              ("candidate_count", None, 21), ("workspace_ms", None, 20),
              ("grasp_estimation_ms", None, 26), ("gpd_ms", None, 17), ("action_other_ms", None, 23),
              *[(k, None, 26) for k in MOVES], ("planning_ms", "Öt tervezés", 19),
              ("execution_ms", "Öt végrehajtás", 21), ("wait_ms", "Várakozás (OK)", 20),
              ("corrected_ms", "Korrigált ciklus", 23), ("raw_residual_ms", "Nyers maradék", 22),
              ("other_ms", "Egyéb idő (OK)", 21), ("timestamp", "Kliens időbélyege", 31),
              ("server_time", "Szerver időbélyege", 31), ("row", "Jegyzőkönyvi sor", 21),
              ("line", "Kliens CSV-sor", 20), ("server_line", "Szerver CSV-sor", 20)]
    details(wb, "Ciklusadatok", "A kliens és a szerver naplói ciklusonként", cycles, fields, "D6")
    fields = [("scope", "Érintett kör", 23), ("id", "experiment_id", 23), ("cid", "cycle_id", 15),
              ("type", "Jelzés", 39), ("text", "Részletek", 69)]
    data = [dict(zip([k for k, _, _ in fields], line)) for line in issues]
    ws = details(wb, "Adatellenőrzés", "Párosítási eltérések és ellenőrizendő bejegyzések", data, fields, "D6")
    for i, line in enumerate(issues, 6):
        if line[0] == "Jegyzőkönyv":
            ws[f"E{i}"].fill = PatternFill("solid", fgColor="FCE6BE")


def methodology(wb, path, tab, delay):
    ws = sheet(wb, "Módszertan", "A számítások és a források értelmezése", [34, 111])
    rows = [
        ["Jegyzőkönyv", f"{path} / {tab}"],
        ["Mérési sorozat", "Egy azonosított jegyzőkönyvi sor egy kísérlet. A sablon üres helyei és a csak naplóval rendelkező indítások kimaradnak."],
        ["Összekapcsolás", "A fájlnév vége az experiment_id. A hatjegyű időhöz a fájlnév dátuma vagy a --date tartozik. Dátum nélkül egyértelmű egyezés szükséges. A kliens és a szerver közös kulcsa az experiment_id és a cycle_id."],
        ["Ciklusok", "A ciklusszám az egyedi klienssorok száma. Az utolsó kimenetelt a legnagyobb cycle_id adja. Az újrapróbálkozás feltétele a max_cycle_id > 1."],
        ["Kézi megfigyelés", "A beírt cycle_id elsőbbséget élvez. Üres mezőnél az utolsó kliensciklus kapja a kézi adatot. A korábbi ciklusok fizikai mezői üresek."],
        ["Fizikai siker", "Az utolsó ciklus OK, a hozzá tartozó grasp_success és lift_success egyaránt 1. A kézi mezőben 0 a sikertelenség, az üres érték elmaradt műveletet jelöl. Mindkettő a nevezőben marad."],
        ["Biztonsági kapcsoló", "A sikertelen kísérletek címkéit a failure_cause adja. A siker utáni aktiválódást a post_lift_switch oszlop vagy a befejezésre utaló jegyzet jelzi. A szöveges felismerés a „safety swicht” elírást is kezeli."],
        ["Időstatisztika", "A részfolyamatokhoz a meglévő, véges, nemnegatív értékek tartoznak. A hiányzó érték nem nulla. A szórás mintaszórás. A teljes ciklusidő statisztikája csak OK ciklusokat tartalmaz."],
        ["Korrigált ciklus", f"A kliens az öt mozgáslépés előtt egyenként {delay:g} s ideig vár. A korrekció ezt a névleges időt vonja le. Az egyéb idő a korrigált ciklusból a munkatér, az action, a tervezés és a végrehajtás levonásával marad."],
        ["YOLO és GPD", "A YOLO-átlag az összes érvényes képidőből készül, a detektálás eredményétől függetlenül. A GPD-idő a szerveren az előfeldolgozást és a megfogáskeresést méri. Az action többi ideje a két mérés különbsége."],
        ["Munkatér", "A pontszámcsökkenés ciklusonként 1 − cropped_point_count / cloud_point_count. A térfogatot, a pontszámokat és a GPD-időt ugyanazon teljes adatsorokon átlagoljuk."],
        ["Eltérések", "A duplikált kulcsú adatokat a szkript kihagyja az adott forrásból. A párosítatlan szerveradat nem hoz létre kliensciklust. Az eredményeltérés valódi megfigyelés is lehet. Az OK önmagában nem igazolja az elemelést."],
        ["Frissítés", "A számok a futtatáskori bemenetekből készültek. Javítás után futtasd újra a szkriptet az eredeti fájlokkal. A --delay-s értéke az egy lépés előtti várakozás másodpercben."]]
    r = table(ws, 5, ["Téma", "Számítás vagy adatforrás"], rows)
    r = band(ws, r, "Források a számítások ellenőrzéséhez")
    for title, url in [("Mérési terv", PLAN), ("Kliens", PIPE+"dgl_ros_pipeline/grasp_client.py"),
                       ("Konfiguráció", PIPE+"config/pipeline_params.yaml"),
                       ("Központi indítás", PIPE+"launch/big_launch.py"),
                       ("Tárgydetektálás", PIPE+"dgl_ros_pipeline/object_detector.py"),
                       ("Szerver", REPO+"dgl_ros_models/src/gpd.cpp"),
                       ("MoveIt tervezési kódok", "https://github.com/moveit/moveit_msgs/blob/ros2/msg/MoveItErrorCodes.msg"),
                       ("Végrehajtási állapotok", "https://moveit.picknik.ai/main/api/html/structmoveit__controller__manager_1_1ExecutionStatus.html"),
                       ("GPD", "https://github.com/tecsizsv/gpd/blob/bme-5g-dev/src/gpd/grasp_detector.cpp")]:
        write_row(ws, r, [title, url])
        ws[f"C{r}"].hyperlink = url
        ws[f"C{r}"].font = Font(name="Helvetica Neue", size=10, color=BLUE, underline="single")
        r += 1


def create_report(path, exps, cycles, yolo, delay, issues, name):
    """Négyoldalas, vektoros PDF a mérési terv három eredményalfejezetéhez."""
    import matplotlib as mpl
    from matplotlib.figure import Figure
    from matplotlib.patches import Rectangle
    from matplotlib.backends.backend_pdf import PdfPages

    width, height = 595, 842
    ink, gray, rule, paper = "#233B50", "#415561", "#CAD8DF", "#F3F8FA"
    navy, accent = "#233B50", "#AC415D"
    execution_color = "#F7A88D"
    k, n = len(exps), len(cycles)
    ok = [c for c in cycles if c["outcome"] == "OK"]
    sw = [e for e in exps if e["sw"] == 1]
    physical_ok = [e for e in exps if e["success"]]
    failed = [e for e in exps if not e["success"]]
    retried = [e for e in exps if e["retry"]]
    objects = list(dict.fromkeys(e["obj"] for e in exps))
    points = sorted({e["point"] for e in exps})
    dates = sorted({e["id"][:8] for e in exps if re.fullmatch(r"\d{8}_\d{6}", e["id"])})
    date = " / ".join(f"{d[:4]}. {d[4:6]}. {d[6:]}." for d in dates[:2]) or name[:28]
    gaps = sum(x[0] == "Jegyzőkönyv" and x[3] != "Nincs hibacímke" for x in issues)

    def fmt(x, digits=1):
        if x is None:
            return "–"
        return f"{x:,.{digits}f}".replace(",", " ").replace(".", ",")

    def percent(a, b):
        if not b or a is None:
            return "–"
        return "<0,1%" if 0 < 100*a/b < 0.05 else fmt(100*a/b) + "%"

    def label(x, y, s, size=10, color=ink, bold=False, align="left"):
        fig.text(x/width, 1-y/height, str(s), color=color, fontsize=max(size, 10.5),
                 weight="bold" if bold else "normal", va="top", ha=align, linespacing=1.38)

    def rect(x, y, w, h, color):
        fig.add_artist(Rectangle((x/width, 1-(y+h)/height), w/width, h/height,
                                 transform=fig.transFigure, fc=color, ec="none"))

    def page(i, title, sub, source):
        nonlocal fig
        fig = Figure(figsize=(width/72, height/72))
        rect(38, 29, 9, 9, navy)
        label(52, 28, "MEGFOGÁSI KÍSÉRLETEK", 9, ink, True)
        label(557, 28, date, 9, gray, align="right")
        rect(38, 49, 519, .8, rule)
        label(38, 64, title, 23, navy, True)
        label(38, 101, sub, 11, gray)
        if gaps:
            label(38, 120, f"Ellenőrzendő adatok ({gaps}). Lásd az Adatellenőrzés lapot.", 9, accent, True)
        rect(38, 791, 519, .8, rule)
        label(38, 802, "Excel   /   " + source, 8.5, gray)
        label(557, 801, f"0{i}   /   05", 9, ink, True, "right")

    def heading(y, text):
        label(38, y, text, 14, navy, True)

    def note(y, text):
        lines = textwrap.fill(text, 86, break_long_words=False)
        rect(38, y, 3, 16*(1+lines.count("\n"))+5, navy)
        label(49, y+1, lines, 10.7, gray)

    def metrics(entries):
        for i, (value, title, detail) in enumerate(entries):
            x = 38 + i * 177
            label(x, 145, value, 23, navy if i == 0 else ink, True)
            label(x, 178, title, 11, ink, True)
            label(x, 195, detail, 8.7, gray)
        rect(38, 220, 519, .8, rule)

    def grid(y, heads, rows, offsets, step=24):
        for j, row in enumerate([heads, *rows]):
            top = y + step*j
            if j == 0 or j % 2 == 0 or row[0] == TOTAL:
                rect(38, top, 519, step, "#E5ECEE" if j == 0 else paper)
            if row[0] == TOTAL:
                rect(38, top, 519, .85, rule)
            for i, (item, x) in enumerate(zip(row, offsets)):
                label(x, top+(step-11)/2, item, 10.5 if j == 0 else 11,
                      navy if j == 0 else ink, j == 0 or row[0] == TOTAL,
                      "right" if i else "left")

    def mean(rows, field):
        return summary(row.get(field) for row in rows)[1]

    def by_object(rows):
        for o in objects[:4]:
            yield NAMES.get(o, o)[:16], [x for x in rows if x["obj"] == o]
        yield TOTAL, rows

    fig = None
    with mpl.rc_context({"font.family": "DejaVu Sans", "pdf.fonttype": 42}), PdfPages(
            path, metadata={"Title": "Megfogási kísérletek – mérési eredmények"}) as pdf:
        page(1, "A megfogási kísérletek eredményei",
             f"A robot {k} kísérletből {len(physical_ok)} alkalommal fogta meg és emelte el a tárgyat.",
             "Sikerarányok, Fizikai sikerarány, Újrapróbálkozás")
        metrics([(percent(len(physical_ok), k), "Fizikai siker", f"{len(physical_ok)} / {k} kísérlet"),
                 (percent(len(sw), k), "Szoftveres siker", f"{len(sw)} / {k} kísérlet végén OK"),
                 (percent(len(ok), n), "Sikeres ciklus", f"{len(ok)} / {n} ciklus eredménye OK")])
        heading(240, "Sikeres elemelések mérési pontonként")
        label(38, 264, "A cellákban a sikeres és az összes kísérlet száma szerepel.", 9.5, gray)
        rows = []
        visible = points[:5]
        for obj, group in by_object(exps):
            row = [obj]
            for p in visible + [None]:
                sub = [e for e in group if p is None or e["point"] == p]
                row.append(f'{sum(e["success"] for e in sub)}/{len(sub)}')
            rows.append(row + [percent(sum(e["success"] for e in group), len(group))])
        grid(287, ["Tárgy", *visible, TOTAL, "Arány"], rows,
             [46] + [145+310*i/(len(visible)+1) for i in range(1,len(visible)+2)] + [547], 25)
        if len(points)>5 or len(objects)>4:
            label(38, 443, "A teljes bontás az Excelben olvasható. Az összesítés az összes csoportot tartalmazza.", 9, gray)
        else:
            note(310 + 25*len(rows) + 17,
                 f"A szoftver {len(sw)} kísérletben jelzett sikert. A robot ezek közül {len(physical_ok)} esetben ténylegesen "
                 f"elemelte a tárgyat. A feltételes sikerarány {percent(len(physical_ok), len(sw))}.")
        heading(488, "Az újrapróbálkozások eredménye")
        groups = [("Egy ciklus", [e for e in exps if e["last"] == 1]), ("Több ciklus", retried), (TOTAL, exps)]
        grid(520, ["Kísérlet", "Darab", "Ciklusok", "Utolsó ciklus OK", "Fizikai siker"],
             [[title, len(g), sum(e["n"] for e in g), sum(e["sw"]==1 for e in g),
               sum(e["success"] for e in g)] for title, g in groups], [46, 218, 303, 436, 547])
        label(38, 637, f"{len(retried)} kísérletben indult újabb ciklus ({percent(len(retried), k)}). "
              f"Összesen {sum(e['extra'] for e in exps)} újrapróbálkozás történt.", 10)
        label(38, 663, f"Egy kísérletre átlagosan {fmt(ratio(n,k),2)} naplózott ciklus jutott.", 10)
        note(716, "Egy kísérlet egy rendszerindításnak felel meg. Az automatikus újrapróbálkozás új ciklust indít ugyanazon kísérleten belül.")
        pdf.savefig(fig)

        page(2, "Hol szakadt meg a műveletsor?",
             f"A naplóban {n-len(ok)} sikertelen ciklus szerepel. A tárgyat {len(failed)} kísérletben nem sikerült elemelni.",
             "Hibaelemzés, Ciklusadatok, Kísérletadatok")
        heading(148, "A lépést sikeresen befejező ciklusok")
        counts = [sum(c.get(s+"_planning_ms") is not None for c in cycles) for s in list(STEPS)[1:]] + [len(ok)]
        for i, (step, count) in enumerate(zip(STEPS.values(), counts)):
            y = 181+i*29
            label(38, y, step, 11)
            rect(139, y+1, 314, 12, "#E5ECEE")
            rect(139, y+1, 314*count/max(n, 1), 12, "#DD7956" if step == STEPS["lift"] else execution_color)
            label(483, y, count, 10, ink, True, "right")
            label(557, y, percent(count,n), 10, gray, align="right")
        planning = [c for c in cycles if (c["outcome"] or "").endswith("_PLANNING_FAILED")]
        execution = [c for c in cycles if (c["outcome"] or "").endswith("_EXECUTION_FAILED")]
        note(332, f"{len(planning)} ciklus tervezési, {len(execution)} ciklus végrehajtási hibával zárult. "
             f"Az előmegfogási mozgás tervezése {sum(c['outcome']=='PREGRASP_PLANNING_FAILED' for c in cycles)} ciklusban volt sikertelen.")
        heading(391, "A sikertelen kísérletek fizikai hibacímkéi")
        labels = {"safety switch":"Biztonsági kapcsoló", "missed":"Sikertelen megfogás", "slip":"Kicsúszás",
                  "knock over":"Fellökés", "displaced":"Elmozdítás", "other":"Egyéb", "":"Nincs címke"}
        pairs = Counter(e["cause"] for e in failed)
        rows = []
        if len(pairs) > 7:
            keep = dict(pairs.most_common(6))
            for cause in list(pairs):
                if cause not in keep:
                    pairs["További címkék"] += pairs.pop(cause)
        for cause, num in pairs.most_common(7):
            g = [e for e in failed if e["cause"] == cause or (cause == "További címkék" and e["cause"] not in pairs)]
            rows.append([labels.get(cause, cause[:23]), num, sum(e["sw"]==1 for e in g), sum(e["sw"]==0 for e in g)])
        rows.append([TOTAL, len(failed), sum(e["sw"]==1 for e in failed), sum(e["sw"]==0 for e in failed)])
        grid(422, ["Megfigyelés", "Kísérlet", "Utolsó ciklus OK", "Utolsó ciklus nem OK"], rows, [46, 259, 390, 547], 22)
        label(38, 638, f"{sum(e['sw']==1 for e in failed)} esetben a szoftver sikert jelzett, de a tárgyat nem sikerült elemelni.", 10)
        heading(678, "A biztonsági kapcsoló aktiválódása")
        events = sum(e["event"] == 1 for e in physical_ok)
        note(712, f"A jegyzőkönyv szerint {pairs['safety switch']} kísérletben a kapcsoló aktiválódása akadályozta meg a megfogást. "
             f"További {events} esetben a kapcsoló csak az elemelés után aktiválódott. Ezek a kísérletek sikeresek voltak.")
        pdf.savefig(fig)

        extra = [e.get("overhead_ms") for e in sw if e["retry"] and e.get("overhead_ms") is not None]
        parts = [
            ("Névleges várakozás", "wait_ms", "#C6CED4"),
            ("Mozgásvégrehajtás", "execution_ms", execution_color),
            ("GPD futásideje", "gpd_ms", "#FFC95E"),
            ("Az action további ideje", "action_other_ms", "#48B49B"),
            ("Mozgástervezés", "planning_ms", "#284578"),
            ("Munkatér számítása", "workspace_ms", "#AC415D"),
            ("Egyéb idő", "other_ms", "#908A80"),
        ]
        full = [c for c in ok if all(c.get(key) is not None for _, key, _ in parts)]
        page(3, "A ciklusidő összetétele",
             f"{len(full)} szoftveresen sikeres ciklus átlaga. A korrekció során levont várakozás 5 × {fmt(delay, 2)} s.",
             "Időbeli teljesítmény, Újrapróbálkozás")

        def sec(ms):
            return fmt(ms/1000, 3) if ms is not None else "–"

        for idx, title in enumerate(("Teljes ciklusidő", "Korrigált ciklusidő")):
            top = 134 + idx * 188
            subset = parts[idx:]  # A második diagramról csak a várakozás marad ki.
            values = [mean(full, key) for _, key, _ in subset]
            base = mean(full, "corrected_ms" if idx else "cycle_ms")
            rect(38, top, 519, 21, "#E5ECEE")
            label(44, top+3, title, 12, ink, True)
            if not base or base < 0 or min(values) < 0 or not math.isclose(sum(values), base, abs_tol=.01):
                label(44, top+49, "Nincs ábrázolható, teljes időfelosztás.", 11, gray)
                continue
            ax = fig.add_axes([38/width, (height-top-178)/height, 152/width, 152/height])
            ax.pie(values, startangle=90, counterclock=False, colors=[p[2] for p in subset],
                   wedgeprops={"width": .34, "linewidth": 0})
            ax.text(0, .105, fmt(base/1000, 2) + " s", ha="center", va="center",
                    fontsize=16, fontweight="bold", color=ink)
            ax.text(0, -.17, "Átlagos ciklusidő", ha="center", va="center",
                    fontsize=9, color=gray)
            ax.set(xlim=(-1.04, 1.04), ylim=(-1.04, 1.04))
            label(204, top+29, "Részfolyamat", 10.5, ink, True)
            label(477, top+29, "Átlag [ms]", 10.5, ink, True, "right")
            label(550, top+29, "Arány", 10.5, ink, True, "right")
            for i, ((name, _, color), value) in enumerate(zip(subset, values)):
                share = 100 * value / base
                y = top + 49 + i * 19
                if i % 2 == 0:
                    rect(199, y-3, 358, 19, paper)
                rect(205, y+2, 9, 9, color)
                label(221, y, name)
                label(477, y, fmt(value, 2), 10.5, ink, True, "right")
                share_text = fmt(share, 3 if 0 < share < 1 else 2) + "%"
                label(550, y, "<0,001%" if 0 < share < .0005 else share_text, align="right")

        heading(519, "Az öt mozgáslépés átlagos időigénye")
        label(38, 544, f"A diagramokkal azonos {len(full)} sikeres ciklus, a beállított várakozások nélkül.", 10.5, gray)
        rows = [[title, fmt(mean(full, f"{step}_planning_ms"), 2),
                 fmt(mean(full, f"{step}_execution_ms"), 2)] for step, title in STEPS.items()]
        rows.append([TOTAL, fmt(mean(full, "planning_ms"), 2), fmt(mean(full, "execution_ms"), 2)])
        grid(567, ["Mozgáslépés", "Tervezés [ms]", "Végrehajtás [ms]"], rows, [46, 328, 547], 24)
        label(38, 749, "Az összesített átlagokat a kerekítés előtti értékekből számítottam.", 10.5, gray)
        pdf.savefig(fig)

        page(4, "A részfolyamatok időigénye",
             f"A vizsgált ciklusok száma a sikertelen próbálkozásokkal együtt {n}.",
             "Időbeli teljesítmény, Újrapróbálkozás")

        def time_table(y, groups):
            rows = []
            for title, vals in groups:
                count, avg, sd, med, *_ = summary(vals)
                rows.append([title, fmt(count, 0), fmt(avg, 2), fmt(sd, 2), fmt(med, 2)])
            grid(y, ["Részfolyamat", "n", "Átlag [ms]", "Szórás [ms]", "Medián [ms]"],
                 rows, [46, 249, 344, 447, 547], 24)

        heading(149, "Érzékelés és megfogásbecslés")
        time_table(178, [
            ("YOLO képenként", yolo),
            ("Munkatér számítása", [c["workspace_ms"] for c in cycles]),
            ("Action teljes átfutása", [c["grasp_estimation_ms"] for c in cycles]),
            ("GPD", [c.get("gpd_ms") for c in cycles]),
        ])
        note(312, "Az n oszlop a YOLO esetében a képkockák számát, a többi sorban az érvényes "
             "időmérések számát mutatja. A GPD futásideje az action átfutási idejének része.")

        heading(381, "Az előmegfogás tervezési ideje")
        key = "pregrasp_planning_ms"
        time_table(410, [
            ("Összes ciklus", [c[key] for c in cycles]),
            ("Szoftveres siker", [c[key] for c in ok]),
            ("Szoftveres sikertelenség", [c[key] for c in cycles if c["outcome"] != "OK"]),
        ])
        note(523, "A csoportosítás alapja a teljes ciklus szoftveres kimenetele. A sikertelen "
             "ciklusok közé azok is beletartoznak, amelyekben az előmegfogás megtervezése "
             "után egy későbbi lépés hiúsult meg.")

        heading(621, "Az újrapróbálkozások többletideje")
        _, avg, _, med, *_ = summary(extra)
        if extra:
            note(654, f"Az újrapróbálkozással elért {len(extra)} szoftveres sikernél a korábbi ciklusok átlagosan "
                 f"{sec(avg)} s többletidőt jelentettek (medián {sec(med)} s). A ciklusok közötti "
                 "szünetek és a helyreállítási mozgások ideje ezen felül értendő.")
        else:
            note(654, "Nincs kiértékelhető többletidő.")
        pdf.savefig(fig)

        data = [c for c in cycles if c.get("reduction") is not None and c.get("gpd_ms") is not None
                and c["workspace_volume_m3"] is not None]
        page(5, "A keresési munkatér hatása",
             f"A kivágás előtti és utáni pontszám {len(data)} ciklusban hasonlítható össze.",
             "Keresési munkatér, Ciklusadatok")
        metrics([(percent(mean(data,"reduction"),1), "Átlagos csökkenés", "Ciklusonként számítva"),
                 (fmt(mean(data,"cloud_point_count"),0), "Kivágás előtti pontszám", "Ciklusonkénti átlag"),
                 (fmt(mean(data,"cropped_point_count"),0), "Kivágás utáni pontszám", "Ciklusonkénti átlag")])
        heading(247, "A pontfelhő mérete tárgyanként")
        rows = []
        for obj, g in by_object(data):
            rows.append([obj, len(g), fmt(mean(g,"cloud_point_count"),0),
                         fmt(mean(g,"cropped_point_count"),0), percent(mean(g,"reduction"),1)])
        grid(279, ["Tárgy","Ciklus","Kivágás előtt", "Kivágás után", "Csökkenés"], rows,
             [46, 187, 309, 431, 547], 25)
        note(288 + 25*(len(rows)+1), "A pontszámok ciklusonkénti átlagok. A csökkenést minden ciklusban a saját kiinduló pontfelhőhöz viszonyítottam, majd ezeket az arányokat átlagoltam.")
        heading(485, "A munkatér térfogata és a GPD futásideje")
        rows = []
        for obj, g in by_object(data):
            volume = mean(g, "workspace_volume_m3")
            _, avg, sd, med, *_ = summary(c["gpd_ms"] for c in g)
            rows.append([obj, fmt(volume*1000 if volume is not None else None,2),
                         sec(avg), sec(med), sec(sd)])
        grid(516, ["Tárgy", "Átl. térfogat [dm³]", "Átlag [s]", "Medián [s]", "Szórás [s]"], rows,
             [46, 249, 346, 445, 547], 25)
        label(38, 529 + 25*(len(rows)+1), "Az időoszlopok a kivágott pontfelhőn mért GPD-futásidőt mutatják.", 10.5, gray)
        heading(700, "A mérés értelmezése")
        note(729, "A pontszám csökkenéséből önmagában nem derül ki, mennyivel gyorsult a GPD. Ehhez ugyanazokon a pontfelhőkön kivágás nélkül is meg kellene mérni a futásidőt.")
        pdf.savefig(fig)


def inputs(args):
    source, book = args.input, args.protocol
    if source and source.suffix.lower() == ".xlsx":
        if book:
            raise ValueError("A jegyzőkönyvet csak egyszer add meg.")
        book, source = source, None
    if source and args.logs:
        raise ValueError("A naplók helyét csak egyszer add meg.")
    source = source or args.logs or LOG_DIR
    if not source.exists():
        raise ValueError(f"A naplók helye nem található: {source}. Használd a --logs kapcsolót.")
    if not book and source.is_dir():
        folder = source / "measurement_log"
        if folder.is_dir() or source == LOG_DIR:
            if args.date:
                book = folder / f"measurement_log_{args.date}.xlsx"
            else:
                choices = sorted(folder.glob("measurement_log_????????.xlsx"))
                if not choices:
                    raise ValueError(f"Hiányzó jegyzőkönyv: {folder}/measurement_log_YYYYMMDD.xlsx")
                if len(choices) > 1:
                    raise ValueError("Több jegyzőkönyv van. Válassz napot a --date YYYYMMDD kapcsolóval.")
                book = choices[0]
    if book:
        books = [(book.name, book.read_bytes())]
    else:
        books = source_files(source, lambda p: p.suffix.lower() == ".xlsx" and
                             not p.name.startswith(("~$", "evaluation_results")))
    path, tab, records = protocol(books, args.sheet)
    stem = Path(path).stem
    date_prefix = re.match(r"^(?:measurement_log_)?(\d{8})(?!\d)", stem)
    if args.date and date_prefix and args.date != date_prefix[1]:
        raise ValueError("A --date és a jegyzőkönyv dátuma eltér.")
    date = args.date or (date_prefix[1] if date_prefix else None)
    if date:
        if not re.fullmatch(r"\d{8}", date):
            raise ValueError("A dátum formátuma YYYYMMDD, például 20261210.")
        datetime.strptime(date, "%Y%m%d")
    logs = selected_logs(source, records, date)
    if not book and source.is_dir():
        book = source / path
    if not date:
        days = {eid[:8] for eid in logs}
        if len(days) != 1:
            raise ValueError("A mérési nap nem egyértelmű. Add meg a --date YYYYMMDD kapcsolóval.")
        date = days.pop()
    folder = ROOT / "measurements" / f"measurement_series_{date}"
    output = args.output or folder / f"evaluation_results_{date}.xlsx"
    if output.suffix.lower() != ".xlsx" or any(p and output.resolve() == p.resolve() for p in (book, source)):
        raise ValueError("Külön .xlsx fájlt adj meg kimenetként.")
    return path, tab, records, logs, output, date


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", nargs="?", type=Path, help="Jegyzőkönyv, naplókönyvtár vagy archívum")
    parser.add_argument("--logs", type=Path, help="Közös naplókönyvtár vagy archívum")
    parser.add_argument("--protocol", type=Path, help="Külön jegyzőkönyv (.xlsx)")
    parser.add_argument("--date", help="Dátum a rövid azonosítókhoz (YYYYMMDD)")
    parser.add_argument("--sheet", help="A kitöltött munkalap neve")
    parser.add_argument("--delay-s", type=float, default=5.0, help="Várakozás lépésenként [s], alapérték 5")
    parser.add_argument("-o", "--output", type=Path, help="Az Excel egyedi elérési útja")
    parser.add_argument("--no-pdf", action="store_true", help="Csak Excel, matplotlib nélkül")
    args = parser.parse_args()
    if number(args.delay_s) is None:
        parser.error("Nemnegatív, véges várakozási idő szükséges.")
    try:
        path, tab, records, logs, args.output, date = inputs(args)
    except (ValueError, OSError, tarfile.TarError) as err:
        parser.error(str(err))
    issues = []
    exps, cycles, yolo = evaluate(records, logs, args.delay_s, issues)
    wb = Workbook()
    wb.remove(wb.active)
    wb.calculation.calcMode = "autoNoTable"
    wb.calculation.iterate, wb.calculation.iterateCount, wb.calculation.iterateDelta = True, 100, .001
    measures(wb, exps, cycles, issues)
    physical(wb, exps)
    timing(wb, cycles, yolo, args.delay_s)
    errors(wb, exps, cycles)
    workspace(wb, cycles)
    records_export(wb, exps, cycles, issues)
    methodology(wb, path, tab, args.delay_s)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    wb.save(args.output)
    print(f"{args.output} – {len(exps)} kísérlet, {len(cycles)} ciklus, {len(yolo)} YOLO-mérés")
    print(f"Végső OK: {sum(x['sw']==1 for x in exps)}, fizikai siker: {sum(x['success'] for x in exps)}")
    print("Adatellenőrzés:", dict(Counter(x[3] for x in issues)))
    if not args.no_pdf:
        pdf = args.output.with_name(f"report_{date}.pdf")
        create_report(pdf, exps, cycles, yolo, args.delay_s, issues, Path(path).stem)
        print(pdf)


if __name__ == "__main__":
    main()
