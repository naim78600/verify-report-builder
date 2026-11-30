"""v20: Compare - the System's tracker vs VRB's tracker, file by file (PDF + Excel).

Approved by Naim (25/11 - 01/12/2026):
  * two uploads, System and VRB; each an Excel (best: every column is compared) or a PDF (file numbers and sections only);
  * the System file's data time is kept and shown - a file that changed on the dashboard AFTER that time (VRB's own Last Update
    Details say when) is "Changed after the System report", not a mismatch;
  * the layout is the one sent to Rakib: per file a VRB row, a System row, a Check row under every column, a short "VRB rule" row
    for the columns that differ, and the RESULT.  Report Summary is split into DONE (green) and DUE (red).  No summary page.
Read-only: nothing is sent anywhere; the two files are only read.
"""
from __future__ import annotations

import collections
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

BN = re.compile("[\u0980-\u09FF\u0964\u0965]")
SECTIONS = ("Complete", "Incomplete")


# ============================================================================================ small helpers
def nz(s) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "")).strip()


def clip(s, n: int) -> str:
    s = nz(s)
    return s if len(s) <= n else s[: n - 1] + "…"


def fdt(x) -> str:
    return x.strftime("%d/%m/%Y %I:%M %p") if isinstance(x, datetime) else ("—" if x in (None, "") else str(x))


def fd(x) -> str:
    return x.strftime("%d/%m/%Y") if isinstance(x, (datetime, date)) else ("—" if x in (None, "") else str(x))


def _dt(v):
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    m = re.match(r"(\d\d)[/-](\d\d)[/-](\d{4})(?:[ T](\d\d):(\d\d)(?::(\d\d))?(?:\s*([AP]M))?)?", str(v or "").strip())
    if not m:
        return None
    h = int(m[4] or 0)
    if m[7] == "PM" and h < 12:
        h += 12
    if m[7] == "AM" and h == 12:
        h = 0
    return datetime(int(m[3]), int(m[2]), int(m[1]), h, int(m[5] or 0), int(m[6] or 0))


def kind_of(rc) -> str:
    s = str(rc or "").strip()
    return "Re-CPV" if s.startswith("Re-CPV") else "Extra" if s.startswith("Extra") else "Package"


def networkdays(a: date, b: date, hol=frozenset()) -> int:
    """NETWORKDAYS.INTL(a+1, b, "0000110", holidays): working days after a up to b (Fri / Sat off)."""
    n, d = 0, a + timedelta(days=1)
    while d <= b:
        if d.weekday() not in (4, 5) and d not in hol:
            n += 1
        d += timedelta(days=1)
    return n


# ============================================================================================ readers
def _holidays(wb) -> set:
    out = set()
    if "Holidays" in wb.sheetnames:
        for r in wb["Holidays"].iter_rows(min_row=1, values_only=True):
            if r and isinstance(r[0], (datetime, date)):
                out.add(r[0].date() if isinstance(r[0], datetime) else r[0])
    try:
        from . import holidays as hol
        out |= set(hol.load())
    except Exception:                                         # noqa: BLE001
        pass
    return out


def _extra(formula, tat, area, sub) -> int:
    """Extra TAT the way the tracker's formula says - read, never executed:
       '=IF(Mx="Out",MAX(0,Px-4),MAX(0,Px-2))'  or  '=MAX(0,Px-1+IF(MOD(Gx,1)>=0.75,1,0))' (appointment)."""
    if isinstance(formula, (int, float)):
        return int(formula)
    f = str(formula or "")
    if tat is None:
        return 0
    if 'IF(' in f and '"Out"' in f:
        nums = [int(x) for x in re.findall(r"-(\d+)\)", f)]
        out_d, in_d = (nums + [4, 2])[:2]
        return max(0, tat - (out_d if area == "Out" else in_d))
    m = re.search(r"MAX\(0,[A-Z]+\d+-(\d+)", f)
    if m:
        late = 1 if ("MOD(" in f and isinstance(sub, datetime) and (sub.hour * 60 + sub.minute) >= 18 * 60) else 0
        return max(0, tat - int(m.group(1)) + late)
    try:
        return int(float(f))
    except ValueError:
        return 0


def read_excel(path, report_day: date) -> list[dict]:
    """A Classic / System tracker workbook (Complete Report + Incomplete Report sheets) or a NEW-format one (hidden Data sheet)."""
    wb = load_workbook(path)
    hol = _holidays(wb)
    out = []
    if "Data" in wb.sheetnames:                               # a NEW-format tracker: its hidden sheet has the plain values
        ws = wb["Data"]
        hdr = [c.value for c in ws[1]]
        for r in ws.iter_rows(min_row=2, values_only=True):
            x = dict(zip(hdr, r))
            if x.get("File No"):
                out.append(_rec(x, x.get("Report") or "Incomplete", x.get("SL"), x.get("TAT"), x.get("Extra TAT") or 0))
        return out
    for sec in SECTIONS:
        name = next((n for n in wb.sheetnames if n.lower().startswith(sec.lower())), None)
        if not name:
            continue
        ws = wb[name]
        hrow = next((i for i in range(1, 12) if any(str(c.value or "").strip() == "File No" for c in ws[i])), None)
        if not hrow:
            continue
        hdr = [str(c.value).strip() if c.value is not None else None for c in ws[hrow]]
        ba = next((h for h in hdr if h and h.startswith("Before / After")), None)
        for r in ws.iter_rows(min_row=hrow + 1, values_only=True):
            x = dict(zip(hdr, r))
            fno = str(x.get("File No") or "").strip()
            if not fno or fno.startswith("No ") or not re.search(r"\d{4}", fno):
                continue
            if ba:
                x["Before / After 12 PM"] = x.get(ba)
            sla0, sub = _dt(x.get("SLA Start / Restart Date")), _dt(x.get("Submission Date-Time"))
            t = x.get("TAT")
            if isinstance(t, (int, float)):
                tat = int(t)
            else:
                end = sub.date() if sub else report_day
                tat = networkdays(sla0.date(), end, hol) if sla0 else None
            out.append(_rec(x, sec, x.get("SL"), tat, _extra(x.get("Extra TAT"), tat, x.get("Area"), sub)))
    return out


def _rec(x: dict, sec: str, sl, tat, xtat) -> dict:
    return dict(sec="Complete" if str(sec).startswith("Complete") else "Incomplete", sl=sl, file=str(x.get("File No")).strip(),
                type=x.get("File Type"), recv=_dt(x.get("Receive Date-Time")), sub=_dt(x.get("Submission Date-Time")),
                status=x.get("Report Status"), reason=x.get("Pending Reason"), summ=x.get("Report Summary (Done / Due)"),
                last=x.get("Last Update Details"), rc=x.get("Re-CPV / Extra Trip"), slab=x.get("Bill Slab"), area=x.get("Area"),
                sla=_dt(x.get("SLA Start / Restart Date")), tat=tat, xtat=int(xtat or 0), appt=x.get("Appointment History"),
                ba=x.get("Before / After 12 PM"), kind=kind_of(x.get("Re-CPV / Extra Trip")), pdf=False)


_FNO = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2,3}-{1,2}\d{14,17})(?!\d)")


def read_pdf(path) -> list[dict]:
    """A tracker PDF: the file numbers of each section (the text of a PDF table is not exact enough for the other columns)."""
    from pypdf import PdfReader
    out, sec = [], "Complete"
    for pg in PdfReader(str(path)).pages:
        text = pg.extract_text() or ""
        for line in text.splitlines():
            low = line.lower()
            if "incomplete report" in low:
                sec = "Incomplete"
            elif "complete report" in low:
                sec = "Complete"
            for m in _FNO.finditer(line):
                out.append(dict(sec=sec, sl=None, file=m.group(1), type="", kind="Package", pdf=True))
    seen, uniq = collections.Counter(), []
    for r in out:                                             # a number repeated by a page header / wrapped cell counts once per section
        k = (r["sec"], r["file"])
        if seen[k]:
            continue
        seen[k] += 1
        uniq.append(r)
    return uniq


def read_any(path, report_day: date) -> list[dict]:
    p = Path(path)
    head = p.read_bytes()[:5]
    if head.startswith(b"%PDF"):
        return read_pdf(p)
    return read_excel(p, report_day)


# ============================================================================================ compare
def items(txt) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in str(txt or ""):
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return [x for x in out if x and x != "0"]


def dd(t) -> tuple[list, list]:
    t = str(t or "").replace("Finished - not yet submitted", "Report not yet submitted")
    m = re.match(r"Done-(.*?)\s*\nDue-(.*)$", t, re.S) or re.match(r"Done-(.*?)\s*Due-(.*)$", nz(t))
    if not m:
        return [], []
    return items(nz(m.group(1))), items(nz(m.group(2)))


def _name(i: str) -> str:
    return re.sub(r"\s*\(.*$", "", i).strip()


def _bn_free(s: str) -> str:
    s = re.sub(r"[\u0980-\u09FF\u0964\u0965][\u0980-\u09FF\u0964\u0965\s,]*", " ", s)
    return nz(re.sub(r"\(([^()]*)\)", r"\1", s)).rstrip(",").lower().replace(" ", "")


def reason_parts(t):
    t = re.sub(r"\s*\|?\s*(?=Appointment \d\d/\d\d/)", " | ", str(t or "").replace("\n", " | "))   # the System writes no "|" before it
    segs = [nz(x) for x in t.split(" | ") if nz(x)]
    head = [x for x in segs if not x.startswith(("Appointment", "Partially Submitted"))]
    part = [x.split(":", 1)[1].strip() for x in segs if x.startswith("Partially Submitted") and ":" in x]
    appt = [m.group(1) for x in segs for m in [re.match(r"Appointment (\d\d/\d\d/\d{4} \d\d:\d\d(?: [AP]M)?)", x)] if m]
    return " / ".join(head), (part[0] if part else ""), (appt[0] if appt else "")


def slab_parts(t):
    top, _, hist = str(t or "").partition("FILE HISTORY")
    top = nz(top.replace("In bill", "").replace("Out bill", ""))
    h = [re.sub(r"^[\s►»]*\d+\.\s*", "", x).strip() for x in hist.split("\n") if x.strip()]
    return top, [re.sub(r"Extra Document\([^)]*\)", "Extra", x) for x in h]


def appt_parts(t):
    t = str(t or "")
    pairs = re.findall(r"Trip (\d+) · [^\n]*\nAppointment: (\d\d/\d\d/\d{4} \d\d:\d\d)", t)
    return nz(t.split("\n\n")[0]), sorted(set(pairs)), "_x0019_" in t


def last_file_time(t):
    m = re.match(r"FILE (\d\d/\d\d/\d{4} \d\d:\d\d(?::\d\d)?)", str(t or ""))
    return _dt(m.group(1)) if m else None


COLS = [("File No", 30), ("Receive", 18), ("Submission", 20), ("Status", 15), ("Pending Reason", 30), ("Report Summary: DONE", 21),
        ("Report Summary: DUE", 23), ("Bill Slab", 30), ("Area", 11), ("SLA Start", 15), ("TAT", 11), ("Extra TAT / SLA", 15),
        ("Appointment", 27), ("Last Update", 23)]
RULE = {
    "Receive": "Dashboard file start time, to the second.",
    "Submission": "Time the file became Submitted (activity log).",
    "Status": "Hold / Finished-not-submitted / Partially Submitted files are Incomplete; running files are never listed.",
    "Pending Reason": "Hold remark + latest appointment; for Partially Submitted the items still due are named; English only.",
    "Report Summary: DONE": "Trip finished and fine = Done. A trip on hold, open or negative is never Done.",
    "Report Summary: DUE": "Trip open, on hold or negative = Due (with the reason in brackets).",
    "Bill Slab": "Same bill. VRB writes the file history in date order and names the extra document (e.g. \"Extra Document\").",
    "Area": "In = inside Dhaka or Chattogram City Corporation; a package is Out if any visit is Out.",
    "SLA Start": "Receive date, restarted from the latest appointment date or a new trip.",
    "TAT": "Working days from SLA start to the report day (Fri / Sat and holidays off).",
    "Extra TAT / SLA": "TAT minus the allowed days; above 0 = SLA Breach.",
    "Appointment": "Every appointment of the file's trips, copied exactly as written (no broken characters such as \"_x0019_\").",
    "Last Update": "Same events; written in different words.",
}


def compare(v: dict, s: dict) -> dict:
    """{column: (VRB text, System text, same?, note)} - meaning is compared, not layout."""
    out = {}

    def put(c, a, b, same, note=""):
        out[c] = (a, b, same, note)

    put("Receive", fdt(v["recv"]), fdt(s["recv"]), v["recv"] == s["recv"])
    if v["sec"] == "Complete" or s["sec"] == "Complete":
        ba = lambda r: f" ({r['ba']})" if r.get("ba") not in (None, "", "-") else ""   # noqa: E731
        put("Submission", fdt(v["sub"]) + ba(v), fdt(s["sub"]) + ba(s), v["sub"] == s["sub"])
    put("Status", nz(v["status"]), nz(s["status"]), nz(v["status"]) == nz(s["status"]))
    if v["sec"] == "Incomplete" or s["sec"] == "Incomplete":
        hv, pv, av = reason_parts(v["reason"])
        hs, ps, as_ = reason_parts(s["reason"])
        notes = []
        if BN.search(str(s["reason"] or "")) and not BN.search(str(v["reason"] or "")):
            same_head = _bn_free(hv) == _bn_free(hs)
            notes.append("System has Bangla text; VRB English only")
            if same_head:
                notes = []
        else:
            same_head = nz(hv).lower() == nz(hs).lower()
        if not same_head:
            notes.append(f'VRB "{clip(hv, 45)}" · System "{clip(hs, 45)}"')
        if pv != ps:
            notes.append(f'Partially Submitted: VRB "{pv or "—"}" · System "{ps or "—"}"')
        if av != as_:
            notes.append(f"Appointment: VRB {av or '—'} · System {as_ or '—'}")
        put("Pending Reason", nz(v["reason"]), nz(s["reason"]), not notes, "; ".join(notes))
    (vd, vu), (sd, su) = dd(v["summ"]), dd(s["summ"])
    bl = lambda L: "\n".join("• " + i for i in L) if L else "—"                      # noqa: E731
    x = [i for i in map(_name, vd) if i not in map(_name, sd)]
    y = [i for i in map(_name, sd) if i not in map(_name, vd)]
    put("Report Summary: DONE", bl(vd), bl(sd), not (x or y),
        " · ".join(filter(None, [("VRB has " + ", ".join(x)) if x else "", ("System has " + ", ".join(y)) if y else ""])))
    x = [i for i in vu if i not in su]
    y = [i for i in su if i not in vu]
    put("Report Summary: DUE", bl(vu), bl(su), not (x or y),
        " · ".join(filter(None, [('VRB "' + "; ".join(clip(i, 60) for i in x) + '"') if x else "",
                                 ('System "' + "; ".join(clip(i, 60) for i in y) + '"') if y else ""])))
    tv, hv_ = slab_parts(v["slab"])
    ts, hs_ = slab_parts(s["slab"])
    notes = []
    if tv.lower() != ts.lower():
        notes.append(f'Slab: VRB "{clip(tv, 50)}" · System "{clip(ts, 50)}"')
    if sorted(hv_) != sorted(hs_):
        notes.append("File history entries differ")
    elif hv_ != hs_:
        notes.append("File history: the same entries in another order")
    put("Bill Slab", str(v["slab"] or ""), str(s["slab"] or ""), not notes, "; ".join(notes))
    put("Area", v["area"], s["area"], v["area"] == s["area"])
    put("SLA Start", fd(v["sla"]), fd(s["sla"]), (v["sla"] and v["sla"].date()) == (s["sla"] and s["sla"].date()))
    put("TAT", str(v["tat"]), str(s["tat"]), v["tat"] == s["tat"])
    sla = lambda r: f"{r['xtat']} · {'SLA Breach' if r['xtat'] > 0 else 'Within SLA'}"   # noqa: E731
    put("Extra TAT / SLA", sla(v), sla(s), v["xtat"] == s["xtat"])
    (h1, p1, x1), (h2, p2, x2) = appt_parts(v["appt"]), appt_parts(s["appt"])
    notes = []
    if h1 != h2:
        notes.append(f'SLA line: VRB "{clip(h1, 70)}" · System "{clip(h2, 70)}"')
    if p1 != p2:
        a = [f"Trip {t} {d}" for t, d in p1 if (t, d) not in p2]
        b = [f"Trip {t} {d}" for t, d in p2 if (t, d) not in p1]
        notes.append("Appointments: " + " · ".join(filter(None, [("only VRB: " + ", ".join(a)) if a else "", ("only System: " + ", ".join(b)) if b else ""])))
    if x2 and not x1:
        notes.append("System prints the apostrophe ' as \"_x0019_\"")
    put("Appointment", str(v["appt"] or ""), str(s["appt"] or ""), not notes, "; ".join(notes))
    e1 = set(re.findall(r"\d\d/\d\d/\d{4} \d\d:\d\d(?::\d\d)?", str(v["last"] or "")))
    e2 = set(re.findall(r"\d\d/\d\d/\d{4} \d\d:\d\d(?::\d\d)?", str(s["last"] or "")))
    note = ""
    if e1 != e2:
        a, b = sorted(e1 - e2), sorted(e2 - e1)
        note = " · ".join(filter(None, [("only VRB: " + ", ".join(a[:3])) if a else "", ("only System: " + ", ".join(b[:3])) if b else ""]))
    put("Last Update", str(v["last"] or ""), str(s["last"] or ""), e1 == e2, note)
    return out


def build_cards(V: list, S: list, sys_at: datetime) -> list[dict]:
    """Pair the rows (file no + Package / Extra / Re-CPV, in order) and judge each pair."""
    pdf = any(r.get("pdf") for r in V + S)
    key = (lambda x: (x["file"], x["sec"])) if pdf else (lambda x: (x["file"], x["kind"]))
    if pdf:                                                   # a PDF gives file numbers only: one row per file and section
        V = list({key(x): dict(x, pdf=True) for x in V}.values())
        S = list({key(x): dict(x, pdf=True) for x in S}.values())
    vi, si = collections.defaultdict(list), collections.defaultdict(list)
    for x in V:
        vi[key(x)].append(x)
    for x in S:
        si[key(x)].append(x)
    pairs, seen = [], set()
    for x in V + [s for s in S if key(s) not in vi]:
        k = key(x)
        if k in seen:
            continue
        seen.add(k)
        a, b = vi.get(k, []), si.get(k, [])
        for i in range(max(len(a), len(b))):
            pairs.append((a[i] if i < len(a) else None, b[i] if i < len(b) else None))
    cards = []
    for v, s in pairs:
        x = v or s
        full = v and s and not v.get("pdf") and not s.get("pdf")
        cmpd = compare(v, s) if full else {}
        bad = {c: t for c, t in cmpd.items() if not t[2]}
        only = "" if (v and s) else ("VRB" if v else "System")
        cosmetic = {"Last Update"}
        if "Bill Slab" in bad and not bad["Bill Slab"][3].startswith("Slab:"):   # same bill; the history is only written differently
            cosmetic.add("Bill Slab")
        if "Appointment" in bad and all(n.startswith("System prints") for n in bad["Appointment"][3].split("; ")):
            cosmetic.add("Appointment")
        if "Pending Reason" in bad and all(n == "System has Bangla text; VRB English only" or "System \"—\"" in n or n.endswith("System —")
                                           for n in bad["Pending Reason"][3].split("; ")):
            cosmetic.add("Pending Reason")                    # VRB only ADDS what is still due (Partially Submitted) / drops Bangla
        real = {c: t for c, t in bad.items() if c not in cosmetic}
        later = last_file_time(v["last"]) if v and not v.get("pdf") else None
        note = None
        if (real or only) and later and later > sys_at:
            note = ("Timing (not an error)", f"The file changed on the dashboard at {later:%d/%m %I:%M %p} - after the System data "
                                             f"({sys_at:%d/%m %I:%M %p}). Both are right for their time.")
        elif only == "System" and v is None and not pdf:
            note = ("Check", "Not in VRB's report: a running (On Going) file is never listed, or it changed after the System data.")
        if s and BN.search(" ".join(str(s.get(k) or "") for k in ("reason", "summ", "appt"))) and not note and real:
            note = ("Check", "The System row has Bangla text; banks take English only (VRB writes English only).")
        state = "OK" if not real and not only else ("TIMING" if note and note[0].startswith("Timing") else "DIFF")
        cards.append(dict(v=v, s=s, f=x["file"], kind=x.get("kind", ""), sec=x["sec"], cmp=cmpd, bad=bad, real=real, only=only,
                          note=note, state=state, partial=not full and bool(v and s)))
    return cards


def rules_for(c) -> list[tuple[str, str]]:
    if c["only"]:
        return []
    return [(col, RULE.get(col, "")) for col, _ in COLS if (t := c["cmp"].get(col)) and not t[2]]


def res_label(c) -> str:
    if c["state"] == "OK":
        return "MATCH" + (" (file numbers only - PDF)" if c.get("partial") else "")
    if c["state"] == "TIMING":
        return "CHANGED AFTER THE SYSTEM REPORT"
    return "MISMATCH" + (f" - {c['note'][0]}" if c["note"] else "")


# ============================================================================================ outputs
def _txt(c, col, who) -> str:
    rec = c["v"] if who == "VRB" else c["s"]
    if col == "File No":
        return f"{rec['file']}\n{rec.get('type') or ''} · {rec.get('kind') or ''}".strip(" ·\n")
    t = c["cmp"].get(col)
    if t is None:
        return "—"
    raw = t[0] if who == "VRB" else t[1]
    if col.startswith("Report Summary:"):
        return str(raw)
    lim = {"Pending Reason": 160, "Appointment": 140, "Bill Slab": 130, "Last Update": 110}.get(col, 80)
    return clip(BN.sub("", str(raw)) if BN.search(str(raw)) else raw, lim) + (" [Bangla text]" if BN.search(str(raw)) else "")


def _check(c, col) -> str:
    t = c["cmp"].get(col)
    if t is None:
        return "—"
    if t[2]:
        return "Match"
    if col not in c["real"]:
        return "Wording only"
    return "Mismatch: " + clip(t[3] or "different", 150)


def build_pdf(cards, path, title_line: str) -> Path:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from .prime_pdf import FONT, FONT_B, _fonts
    _fonts()

    def st(n, fs=6.4, ld=7.9, c="#1f2937", **k):
        return ParagraphStyle(n, fontName=FONT, fontSize=fs, leading=ld, textColor=colors.HexColor(c), **k)

    T, MK, RES = st("t"), st("mk", alignment=1), st("r", fs=7.2, ld=9.2)
    H1, H2, SUB = st("h1", 16, 20), st("h2", 11, 14, spaceBefore=6, spaceAfter=4), st("sub", 8.2, 10.6, "#6b7280")
    RED, GRN, AMB, LINE = colors.HexColor("#fdecec"), colors.HexColor("#eaf7ee"), colors.HexColor("#fff6e0"), colors.HexColor("#e5e7eb")

    def esc(s):
        return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br/>")

    def b(s):
        return f"<font name='{FONT_B}'>{s}</font>"

    def block(c):
        k = (landscape(A4)[0] - 16 * mm) / ((12 + sum(w for _, w in COLS)) * mm)      # fit the page width
        W = [12 * mm * k] + [w * mm * k for _, w in COLS]
        HW = st("hw", 6, 7.4, "#ffffff")
        data = [[Paragraph(b("Report"), HW)] + [Paragraph(b(h), HW) for h, _ in COLS]]
        sty = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#374151")), ("GRID", (0, 0), (-1, -1), 0.4, LINE),
               ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 2.2), ("RIGHTPADDING", (0, 0), (-1, -1), 2.2)]
        for ri, who in enumerate(("VRB", "System"), 1):
            rec = c["v"] if who == "VRB" else c["s"]
            colr = "#1d4ed8" if who == "VRB" else "#7c3aed"
            first = Paragraph(b(f"<font color='{colr}'>{who}</font>") + (f"<br/><font color='#6b7280'>SL {rec['sec'][0]}-{rec['sl']}</font>"
                                                                         if rec and rec.get("sl") else ""), T)
            if rec is None:
                data.append([first, Paragraph(b("<font color='#b91c1c'>This row is not in the report</font>"), T)] + [""] * (len(COLS) - 1))
                sty += [("SPAN", (1, ri), (-1, ri)), ("BACKGROUND", (0, ri), (-1, ri), RED)]
                continue
            row = [first]
            for h, _ in COLS:
                t = _txt(c, h, who)
                if h.startswith("Report Summary:") and t != "—":
                    t = f"<font color='{'#15803d' if h.endswith('DONE') else '#b91c1c'}'>{esc(t)}</font>"
                else:
                    t = esc(t)
                row.append(Paragraph(t, T))
            data.append(row)
            for j, (h, _) in enumerate(COLS, 1):
                t = c["cmp"].get(h)
                if t and not t[2]:
                    sty.append(("BACKGROUND", (j, ri), (j, ri), RED if h in c["real"] else AMB))
        if c["only"]:
            other = "VRB" if c["only"] == "System" else "System"
            data.append([Paragraph(b("Check"), T), Paragraph(b(f"<font color='#b91c1c'>Mismatch - whole row:</font>") +
                                                              f" only in {c['only']}; {other} has no row for this file / bill row.", T)]
                        + [""] * (len(COLS) - 1))
            sty += [("SPAN", (1, 3), (-1, 3)), ("BACKGROUND", (1, 3), (-1, 3), RED)]
        else:
            chk = [Paragraph(b("Check"), T)]
            for j, (h, _) in enumerate(COLS, 1):
                v = "Match" if h == "File No" else _check(c, h)
                colr = "#15803d" if v == "Match" else "#92400e" if v.startswith("Wording") else "#b91c1c" if v.startswith("Mismatch") else "#9ca3af"
                head, _, rest = v.partition(": ")
                chk.append(Paragraph(b(f"<font color='{colr}'>{esc(head)}</font>") + (f"<br/><font color='#7f1d1d'>{esc(rest)}</font>" if rest else ""), MK))
                if v != "—":
                    sty.append(("BACKGROUND", (j, 3), (j, 3), GRN if v == "Match" else AMB if v.startswith("Wording") else RED))
            data.append(chk)
        sty.append(("LINEABOVE", (0, 3), (-1, 3), 0.8, colors.HexColor("#9ca3af")))
        rr = rules_for(c)
        ri = 4
        if rr:
            data.append([Paragraph(b("VRB rule"), T), Paragraph("<br/>".join(f"{b(esc(col) + ':')} {esc(r)}" for col, r in rr), st("rl", 6.9, 8.9))]
                        + [""] * (len(COLS) - 1))
            sty += [("SPAN", (1, 4), (-1, 4)), ("BACKGROUND", (0, 4), (-1, 4), colors.HexColor("#f8fafc"))]
            ri = 5
        colr = "#15803d" if c["state"] == "OK" else "#b45309" if c["state"] == "TIMING" else "#b91c1c"
        txt = b(f"<font color='{colr}'>RESULT: {esc(res_label(c))}</font>")
        if c["real"]:
            txt += " in: " + b(esc(", ".join(c["real"])))
        if c["note"]:
            txt += f"  →  {esc(c['note'][1])}"
        data.append([Paragraph(txt, RES)] + [""] * len(COLS))
        sty += [("SPAN", (0, ri), (-1, ri)), ("BACKGROUND", (0, ri), (-1, ri), GRN if c["state"] == "OK" else colors.HexColor("#fff8eb")
                 if c["state"] == "TIMING" else colors.HexColor("#fff4f4"))]
        t = Table(data, colWidths=W)
        t.setStyle(TableStyle(sty))
        return KeepTogether([t, Spacer(1, 3 * mm)])

    story = [Paragraph("VRB vs System — file by file", H1), Paragraph(esc(title_line), SUB),
             Paragraph("Each file: VRB row, System row, a Check under every column (Match · Wording only · Mismatch), then "
                       "VRB rule - why VRB writes the columns that are different - and the result.", SUB), Spacer(1, 3 * mm)]
    for sec in SECTIONS:
        cs = [c for c in cards if c["sec"] == sec]
        story.append(Paragraph(f"{sec} Report ({len(cs)} row{'s' if len(cs) != 1 else ''})", H2))
        if not cs:
            story.append(Paragraph("No rows in either report.", SUB))
        story += [block(c) for c in cs]
    PW = landscape(A4)[0]

    def deco(cv, doc):
        cv.saveState()
        cv.setFont(FONT, 6.5)
        cv.setFillColor(colors.HexColor("#6b7280"))
        cv.drawString(10 * mm, 6 * mm, clip(title_line, 150) + " · red = different, yellow = wording only")
        cv.drawRightString(PW - 10 * mm, 6 * mm, f"Page {doc.page}")
        cv.restoreState()

    path = Path(path)
    SimpleDocTemplate(str(path), pagesize=landscape(A4), leftMargin=8 * mm, rightMargin=8 * mm, topMargin=9 * mm, bottomMargin=11 * mm,
                      title="VRB vs System - file by file").build(story, onFirstPage=deco, onLaterPages=deco)
    return path


def build_excel(cards, path, title_line: str) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "File by File"
    ws.sheet_view.showGridLines = False
    ws["A1"] = "VRB vs System — file by file"
    ws["A1"].font = Font(size=15, bold=True)
    ws["A2"] = title_line
    ws["A2"].font = Font(size=10, color="6B7280")
    ws["A3"] = ("Filter on File No, Result or Row. Check row: Match · Wording only · Mismatch. Report Summary is split into DONE (green) "
                "and DUE (red). VRB rule = why VRB writes the columns that are different.")
    ws["A3"].font = Font(size=9, italic=True, color="6B7280")
    HD = ["File No", "Result", "Report", "Row"] + [h for h, _ in COLS]
    WD = [24, 26, 11, 9] + [max(10, w * 0.75) for _, w in COLS]
    for j, h in enumerate(HD, 1):
        x = ws.cell(5, j, h)
        x.font = Font(bold=True, color="FFFFFF")
        x.fill = PatternFill("solid", fgColor="374151")
        x.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(j)].width = WD[j - 1]
    thin = Side(style="thin", color="E5E7EB")
    FILL = dict(red="FDECEC", green="EAF7EE", amber="FFF6E0", vrb="F5F8FF", sys="FAF7FF", rule="F8FAFC")
    r = 6
    for c in sorted(cards, key=lambda c: SECTIONS.index(c["sec"])):
        rec = c["v"] or c["s"]
        lab = res_label(c)
        rows = []
        for who in ("VRB", "System"):
            rr = c["v"] if who == "VRB" else c["s"]
            if rr is None:
                rows.append((who, ["This row is not in the report"] + [""] * (len(COLS) - 1), "red"))
                continue
            rows.append((f"{who}\nSL {rr['sec'][0]}-{rr.get('sl') or ''}", [_txt(c, h, who) for h, _ in COLS], "vrb" if who == "VRB" else "sys"))
        if c["only"]:
            rows.append(("Check", [f"Mismatch - whole row only in {c['only']}"] + [""] * (len(COLS) - 1), None))
        else:
            rows.append(("Check", ["Match"] + [_check(c, h) for h, _ in COLS[1:]], None))
        rr_ = rules_for(c)
        if rr_:
            rows.append(("VRB rule", ["\n".join(f"{col}: {why}" for col, why in rr_)] + [""] * (len(COLS) - 1), "rule"))
        note = f" → {c['note'][1]}" if c["note"] else ""
        rows.append(("RESULT", [lab + (" in: " + ", ".join(c["real"]) if c["real"] else "") + note] + [""] * (len(COLS) - 1),
                     "green" if c["state"] == "OK" else "amber" if c["state"] == "TIMING" else "red"))
        for who, vals, fill in rows:
            for j, v in enumerate([rec["file"], lab, rec["sec"], who] + vals, 1):
                x = ws.cell(r, j, v)
                x.alignment = Alignment(wrap_text=True, vertical="top")
                x.border = Border(bottom=thin)
                if j <= 3:
                    x.font = Font(color="9CA3AF", size=9)
            if who in ("VRB rule", "RESULT") or (who == "Check" and c["only"]) or vals[0] == "This row is not in the report":
                ws.merge_cells(start_row=r, start_column=5, end_row=r, end_column=len(HD))
            ws.cell(r, 4).font = Font(bold=True, color="1D4ED8" if who.startswith("VRB\n") else "7C3AED" if who.startswith("System") else "111827")
            if fill:
                for j in range(4, len(HD) + 1):
                    ws.cell(r, j).fill = PatternFill("solid", fgColor=FILL[fill])
            if who == "Check":
                for j, v in enumerate(vals, 5):
                    f = "EAF7EE" if v.startswith("Match") else "FFF6E0" if v.startswith("Wording") else "FDECEC" if v.startswith("Mismatch") else None
                    if f:
                        ws.cell(r, j).fill = PatternFill("solid", fgColor=f)
                        ws.cell(r, j).font = Font(bold=True, size=9, color="15803D" if f == "EAF7EE" else "92400E" if f == "FFF6E0" else "B91C1C")
            if who == "RESULT":
                ws.cell(r, 5).font = Font(bold=True, color="15803D" if c["state"] == "OK" else "B45309" if c["state"] == "TIMING" else "B91C1C")
            if who.startswith(("VRB\n", "System")) and not c["only"]:
                for j, (h, _) in enumerate(COLS[1:], 6):
                    t = c["cmp"].get(h)
                    if t and not t[2]:
                        ws.cell(r, j).fill = PatternFill("solid", fgColor="FDECEC" if h in c["real"] else "FFF6E0")
                    if h == "Report Summary: DONE":
                        ws.cell(r, j).font = Font(color="15803D")
                    if h == "Report Summary: DUE":
                        ws.cell(r, j).font = Font(color="B91C1C")
            mx = max(len(str(v)) for v in vals)
            ws.row_dimensions[r].height = 30 if who in ("Check", "RESULT") else (14 * (len(rr_) + 1) if who == "VRB rule" else min(300, 13 * (2 + mx // 45)))
            r += 1
        r += 1
    ws.freeze_panes = "E6"
    ws.auto_filter.ref = f"A5:{get_column_letter(len(HD))}{max(r - 1, 5)}"
    path = Path(path)
    wb.save(path)
    return path


def run_compare(system_path, vrb_path, sys_at: datetime, out_dir, vrb_at: datetime | None = None,
                org: str = "Prime Bank PLC") -> tuple[list[Path], list[dict]]:
    """Read both trackers, compare file by file, write <stem>.pdf + .xlsx.  sys_at = the System data time (kept and shown)."""
    S = read_any(system_path, sys_at.date())
    V = read_any(vrb_path, (vrb_at or sys_at).date())
    if not S:
        raise ValueError("System-এর ফাইলে কোনো সারি পাওয়া যায়নি (Complete / Incomplete Report শিট বা ফাইল নম্বর নেই)।")
    if not V:
        raise ValueError("VRB-এর ফাইলে কোনো সারি পাওয়া যায়নি (Complete / Incomplete Report শিট বা ফাইল নম্বর নেই)।")
    cards = build_cards(V, S, sys_at)
    pdfs = [n for n, rows in (("System", S), ("VRB", V)) if any(r.get("pdf") for r in rows)]
    line = (f"{org} · Submission Tracker {sys_at:%d/%m/%Y}   |   System report data time {sys_at:%d/%m/%Y %I:%M %p}"
            + (f"   |   VRB report data time {vrb_at:%d/%m/%Y %I:%M %p}" if vrb_at else "")
            + (f"   |   {' and '.join(pdfs)} given as PDF: only the file numbers and sections are compared - give the Excel for every column"
               if pdfs else ""))
    stem = f"VRB_vs_System_Comparison_{sys_at:%Y-%m-%d_%H%M}"
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    return [build_pdf(cards, out / f"{stem}.pdf", line), build_excel(cards, out / f"{stem}.xlsx", line)], cards
