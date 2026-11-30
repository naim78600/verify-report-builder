"""v20: the NEW daily submission tracker format (PDF + Excel) - also used by the File History option.

Approved by Naim on 01-12-2026.  The Classic tracker (prime_excel / prime_pdf) stays as it is; the user picks the format.

One row per tracker row, 25 columns in 5 coloured groups:
    FILE              SL, File No (+ Package / Extra / Re-CPV), File Type, Applicant Name, Concerns Name
    STATUS & WORK     Report Status, Pending Reason, Verification items (asked by bank), Report Summary: DONE, Report Summary: DUE
    DATES             Received on, Submitted on, Last update
    SLA & APPOINTMENT SLA (On time / Late), SLA clock started, Working days used (TAT), Days late (Extra TAT), Next appointment,
                      Appointment history
    BILL & HISTORY    Re-CPV / Extra Trip, Bill Slab, Area, Last Update Details, Before / After 12 PM
DONE and DUE are written as words with bullet points (no tick marks).  A negative item (a problem in brackets) is ONLY in DUE.
"Verification items (asked by bank)" = what the bank asked for, from the Concerns column, written like DONE / DUE
("Document" = Sign + LOI; "Office x2" = the item twice).

The Excel is a line-by-line copy of the PDF with the same colours: every line of a cell is its own Excel row (any viewer shows
it the same - some viewers ignore line breaks inside a cell).  The one-line values of a file (File No, Status, SLA, Area ...)
are repeated on its other rows in the colour of the cell, so they are invisible but the filter keeps a file's rows together.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A3, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .billing import before_after
from .report_text import (appointment_lines, bill_slab_lines, english_only, last_update_date, last_update_lines, plain,
                          sla_restart_lines, summary_lines)
from .summary import xml_safe

INK, MUT, GRN, RED, AMB, BLU, PUR = "0F172A", "64748B", "15803D", "B91C1C", "B45309", "1D4ED8", "6D28D9"
FG = {"green": "DCFCE7", "red": "FEE2E2", "amber": "FEF3C7", "blue": "DBEAFE", "purple": "EDE9FE", "done": "F0FDF4",
      "due": "FEF2F2", "next": "ECFDF5", "vi": "F1F5F9"}
GROUPS = [
    ("FILE", "1E3A5F", "E8EEF6", [("sl", "SL", 4), ("file", "File No", 22), ("type", "File Type", 6), ("app", "Applicant Name", 14),
                                   ("con", "Concerns Name", 22)]),
    ("STATUS & WORK", "9A3412", "FDF1EA", [("st", "Report Status", 11), ("pr", "Pending Reason", 26),
                                            ("vi", "Verification items (asked by bank)", 22), ("done", "Report Summary: DONE", 20),
                                            ("due", "Report Summary: DUE", 24)]),
    ("DATES", "1E40AF", "EAF0FD", [("rec", "Received on", 11), ("sub", "Submitted on", 11), ("lu", "Last update", 10)]),
    ("SLA & APPOINTMENT", "166534", "E9F6EE", [("sla", "SLA", 8), ("slas", "SLA clock started", 11), ("tat", "Working days used (TAT)", 9),
                                                ("xtat", "Days late (Extra TAT)", 9), ("next", "Next appointment", 14),
                                                ("ah", "Appointment history", 30)]),
    ("BILL & HISTORY", "5B21B6", "F1ECFD", [("rc", "Re-CPV / Extra Trip", 22), ("slab", "Bill Slab", 20), ("area", "Area", 6),
                                             ("lud", "Last Update Details", 30), ("ba", "Before / After 12 PM", 9)]),
]
COLS = [c for g in GROUPS for c in g[3]]
LEGEND = ("DONE = finished and fine   ·   DUE = still to do, or finished with a problem (written in brackets)   ·   "
          "SLA: On time / Late   ·   SLA clock restarts from the latest appointment date")
MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


# ============================================================================================ plain words
def d_(x, time=True) -> str:
    """04 Oct 2026, 10:01 PM  (a date: 04 Oct 2026).  Strings "dd/mm/yyyy [hh:mm[:ss]] [AM|PM]" are read too."""
    if isinstance(x, datetime):
        s = f"{x.day:02d} {MON[x.month - 1]} {x.year}"
        return s + (f", {x.strftime('%I:%M %p').lstrip('0')}" if time and (x.hour or x.minute) else "")
    if isinstance(x, date):
        return f"{x.day:02d} {MON[x.month - 1]} {x.year}"
    if isinstance(x, str):
        m = re.match(r"(\d\d)[/-](\d\d)[/-](\d{4})(?:[ T](\d\d):(\d\d)(?::\d\d)?(?:\s*([AP]M))?)?", x.strip())
        if m:
            h = int(m[4] or 0)
            if m[6] == "PM" and h < 12:
                h += 12
            if m[6] == "AM" and h == 12:
                h = 0
            return d_(datetime(int(m[3]), int(m[2]), int(m[1]), h, int(m[5] or 0)), time)
    return "" if x is None else str(x)


def items(s: str) -> list[str]:
    """'App House, Office (a, b), LOI' -> ['App House', 'Office (a, b)', 'LOI'] (commas inside brackets kept)."""
    out, dep, cur = [], 0, ""
    for ch in s:
        if ch == "(":
            dep += 1
        if ch == ")":
            dep -= 1
        if ch == "," and dep == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return [x for x in out if x and x != "0"]


def _key(x: str) -> str:
    return re.sub(r"^app\s+", "", re.sub(r"\(.*?\)", "", x).strip().lower())


def done_due(s) -> tuple[list[str], list[str]]:
    """'Done-...\\nDue-...' -> (done items, due items).  A negative item (in brackets) that is in Due is never in Done."""
    m = re.search(r"Done-(.*?)\n?Due-(.*)", str(s or ""), re.S)
    done = items(m.group(1).replace("\n", " ")) if m else []
    due = items(m.group(2).replace("\n", " ")) if m else []
    dn = [_key(x) for x in due]
    done = [x for x in done if not ("(" in x and _key(x) in dn)]
    return done, due


def status(d) -> tuple[str, str]:
    pr, st = str(d["Pending Reason"] or ""), str(d["Report Status"] or "")
    if d["_sec"] == "Complete":
        return "Submitted", "green"
    if "Finished" in pr:
        return "Finished · to submit", "blue"
    if "Partially" in st:
        return "Partially submitted", "amber"
    if "going" in st.lower() and "hold" not in (pr + st).lower():
        return "In progress", "amber"
    return "On hold", "amber"


_APPT = r"(\d\d/\d\d/\d{4}(?: \d\d:\d\d(?::\d\d)?(?: [AP]M)?)?)"


def pending(d) -> list[tuple[str, str]]:
    pr = str(d["Pending Reason"] or "").strip()
    out = []
    for part in [p.strip() for p in pr.split("|") if p.strip()]:
        m = re.match(rf"Appointment {_APPT}\s*\((.*)\)?$", part, re.S)
        if part.startswith("Appointment") and m:
            out.append(("Appointment", d_(m[1]) + " — " + m[2].rstrip(")")))
        elif part.startswith("Hold"):
            out.append(("On hold", part[5:].strip(" :") or "—"))
        elif part.startswith("Partially Submitted"):
            out.append(("Waiting for", part.split(":", 1)[1].strip() if ":" in part else part))
        elif part.startswith("Finished"):
            m2 = re.search(rf"Appointment {_APPT}\s*\((.*)", part)
            out.append(("Finished", "report not yet submitted"))
            if m2:
                out.append(("Appointment", d_(m2[1]) + " — " + m2[2].rstrip(")")))
        else:
            m2 = re.search(rf"(.*?)Appointment {_APPT}\s*\((.*)", part, re.S)
            if m2:
                if m2[1].strip():
                    out.append(("Note", m2[1].strip()))
                out.append(("Appointment", d_(m2[2]) + " — " + m2[3].rstrip(")")))
            else:
                out.append(("Note", part))
    return out or [("—", "")]


def appts(d):
    s = str(d["Appointment History"] or "")
    nxt, due = None, ""
    m = re.search(r"SLA restarted from (\d\d/\d\d/\d{4})\s*\(appointment on [\d/]+: (.*?)\)", s, re.S)
    if m:
        nxt, due = d_(m[1], False), m[2]
    lst = []
    for b in re.finditer(r"Trip (\d+) · (\w+)\s*\nAppointment: (\d\d/\d\d/\d{4} \d\d:\d\d(?::\d\d)?) \((.*?)\)\nCreated: .*?\n"
                         r"Reason: (.*?)(?=\n\nTrip |\Z)", s, re.S):
        reason = b[5].strip()
        old = "(not active)" in reason
        reason = reason.replace("(not active)", "").strip().replace("\n", " ")
        lst.append(dict(trip=b[1], kind=b[2], when=d_(b[3]), how=b[4], why=reason, old=old))
    return nxt, due, lst


def last_upd(d) -> list[tuple[str, str]]:
    s = str(d["Last Update Details"] or "")
    out = []
    for b in [x.strip() for x in s.split("\n\n") if x.strip()]:
        L = b.split("\n")
        if L[0].startswith("FILE"):
            out.append(("File", d_(L[0][5:].strip()) + " · " + " ".join(L[1:])))
        else:
            m = re.match(r"Trip (\d+) · (\w+)", L[0])
            body = " ".join(L[1:])
            m2 = re.match(r"(\d\d/\d\d/\d{4} \d\d:\d\d(?::\d\d)?) (.*)", body)
            out.append((f"{m[2]} {m[1]}" if m else L[0], (d_(m2[1]) + " · " + m2[2]) if m2 else body))
    return out


def recpv(d) -> list[str]:
    s = str(d["Re-CPV / Extra Trip"] or "").strip()
    if not s or s == "N/A":
        return []
    out = []
    for b in [x for x in s.split("\n\n") if x.strip()]:
        m = re.match(r"(Re-CPV|Extra)\s*\|\s*(\d\d-\d\d-\d{4}) (\d\d:\d\d)\s*\|\s*Trip ID (\d+)(.*?)\nReason: (.*)", b.strip(), re.S)
        out.append(f"{m[1]} · {d_(m[2].replace('-', '/'), False)} · trip {m[4]}{m[5].strip() and ' ' + m[5].strip()} — "
                   f"{m[6].strip()}".rstrip(" —") if m else b.strip())
    return out


def slab(d):
    top, _, hist = str(d["Bill Slab"] or "").partition("FILE HISTORY")
    top = " · ".join(x.strip() for x in top.strip().split("\n") if x.strip())
    return top, [x.strip() for x in hist.strip().split("\n") if x.strip()]


def concerns(d) -> list[str]:
    return [re.sub(r"^\d+\.\s*", "", x).strip() for x in str(d["Concerns Name"] or "").split("\n") if x.strip()]


def asked_items(d) -> list[str]:
    """What the bank asked to verify, named like DONE / DUE: App House, App Office, BS, Sign, LOI, PG1 House ..."""
    out = []
    cs = concerns(d)
    npg = sum(1 for x in cs if x.lower().startswith("guarantor"))
    for x in cs:
        who, _, what = x.partition(" - ")
        w = who.partition(":")[0].strip()
        wl = w.lower()
        if wl.startswith("co"):
            p = "Co-App"
        elif wl.startswith("guarantor"):
            n = re.findall(r"\d+", w)
            p = "PG" + (n[0] if n and npg > 1 else "")
        else:
            p = "App"
        for it in [y.strip() for y in what.split(",") if y.strip()]:
            m = re.match(r"(.*?)\s*x(\d+)$", it)
            nm, c = (m.group(1), int(m.group(2))) if m else (it, 1)
            for z in (["Sign", "LOI"] if nm == "Document" else [nm]):
                lab = f"{p} {z}" if z in ("House", "Office") or p != "App" else z
                if z == "BS" and c > 1:                     # several bank statements: BS1, BS2 ... as DONE / DUE name them
                    out += [f"{lab}{n}" for n in range(1, c + 1)]
                else:
                    out += [lab] * c
    return out


# ============================================================================================ BillRow -> values
def row_values(row, section: str) -> dict:
    """The Classic tracker's 21 values of one BillRow (plain text, English only) + "_sec" = Complete / Incomplete."""
    sub = row.submitted
    app_l = appointment_lines(row)
    restart = sla_restart_lines(row)
    if restart:
        app_l = restart + [[("", "n")]] + ([] if app_l == [[("NO", "m")]] else app_l)
    lu = last_update_date(row)
    v = {
        "File No": row.file_no, "File Type": row.file_type, "Applicant Name": row.applicant,
        "Concerns Name": "\n".join(row.file_concern_lines or row.concern_lines),
        "Receive Date-Time": row.receive_dt, "Submission Date-Time": row.reported_at if sub else "Pending",
        "Report Status": row.status + (f"\n({row.status_note})" if row.status_note and not sub else ""),
        "Pending Reason": row.reason if section == "Incomplete" else "",
        "Report Summary (Done / Due)": plain(summary_lines(row)),
        "Last Update Date": lu.date() if lu else None,
        "Re-CPV / Extra Trip": "\n\n".join(row.history_lines), "Bill Slab": plain(bill_slab_lines(row)), "Area": row.area,
        "SLA Start / Restart Date": row.sla_start or (row.receive_dt.date() if row.receive_dt else None),
        "SLA": "SLA Breach" if row.sla_breach else "Within SLA", "TAT": row.tat, "Extra TAT": row.extra_tat or 0,
        "Appointment History": plain(app_l), "Last Update Details": plain(last_update_lines(row)),
        "Before / After 12 PM": before_after(row) if sub else "-",
        "_sec": section, "_restarted": bool(row.sla_restarted),
    }
    return {k: (xml_safe(english_only(x)) if isinstance(x, str) else x) for k, x in v.items()}


# ============================================================================================ cells
def cell(k, d, i):
    """-> (text, colour, bold, fill)"""
    v = d.get
    if k == "sl":
        return str(i), MUT, False, None
    if k == "file":
        rc = str(v("Re-CPV / Extra Trip") or "")
        kind = "Re-CPV" if rc.startswith("Re-CPV") else "Extra" if rc.startswith("Extra") else "Package"
        return f"{v('File No')}\n{kind}", INK, True, None
    if k == "type":
        return str(v("File Type") or ""), INK, False, None
    if k == "app":
        return str(v("Applicant Name") or "").title(), INK, False, None
    if k == "con":
        L = []
        for x in concerns(d):
            who, _, what = x.partition(" - ")
            w, _, nm = who.partition(":")
            L.append(f"{w.strip()}: {nm.strip().title()}" + (f" ({what})" if what else ""))
        return "\n".join(L) or "—", INK, False, None
    if k == "vi":
        L = asked_items(d)
        return ("\n".join("• " + x for x in L) if L else "—"), INK, False, "vi"
    if k == "st":
        t, c = status(d)
        return t, {"green": GRN, "blue": BLU, "amber": AMB}[c], True, c
    if k == "pr":
        if d["_sec"] == "Complete":
            return "—", MUT, False, None
        return "\n".join(f"{a}: {b}" if b else a for a, b in pending(d)), INK, False, None
    if k in ("done", "due"):
        dn, du = done_due(v("Report Summary (Done / Due)"))
        L = dn if k == "done" else du
        return ("\n".join("• " + x for x in L) if L else "—"), (GRN if k == "done" else RED), False, (k if L else None)
    if k == "rec":
        return d_(v("Receive Date-Time")) or "—", INK, False, None
    if k == "sub":
        x = v("Submission Date-Time")
        return (d_(x) if isinstance(x, datetime) else "Not yet"), (INK if isinstance(x, datetime) else MUT), False, None
    if k == "lu":
        return d_(v("Last Update Date"), False) or "—", INK, False, None
    if k == "sla":
        ok = v("SLA") == "Within SLA"
        return ("On time" if ok else "Late"), (GRN if ok else RED), True, ("green" if ok else "red")
    if k == "slas":
        nxt, _, _ = appts(d)
        why = "\n(restarted after an appointment)" if nxt else ("\n(restarted by a new trip)" if v("_restarted") else "\n(from the receive date)")
        return d_(v("SLA Start / Restart Date"), False) + why, INK, False, None
    if k == "tat":
        t = v("TAT")
        return (f"{t} working day{'s' if t != 1 else ''}" if t is not None else "—"), INK, False, None
    if k == "xtat":
        x = v("Extra TAT") or 0
        return (f"{x} day{'s' if x != 1 else ''} late", RED, True, "red") if x else ("0 (on time)", GRN, False, None)
    if k == "next":
        nxt, _, _ = appts(d)
        return (f"{nxt}\nReport due the next working day by 5:59 PM", GRN, True, "next") if nxt else ("No appointment", MUT, False, None)
    if k == "ah" or k == "lud":
        return "".join(a for a, _ in rich(k, d)), INK, False, None
    if k == "rc":
        r = recpv(d)
        return ("\n".join("• " + x for x in r) if r else "—"), INK, False, None
    if k == "slab":
        top, h = slab(d)
        return top + ("\n" + "\n".join(("NOW: " + x.replace("►", "").strip()) if "►" in x else x for x in h) if h else ""), INK, False, None
    if k == "area":
        a = str(v("Area") or "")
        return a, (BLU if a == "In" else PUR), True, ("blue" if a == "In" else "purple")
    if k == "ba":
        s = str(v("Before / After 12 PM") or "").strip()
        return (s if s and s != "-" else "—"), (INK if s and s != "-" else MUT), False, None
    return "", INK, False, None


def rich(k, d) -> list[tuple[str, str]]:
    """Appointment history / Last Update Details as (text, style) pieces: b = bold line, n = normal, m = grey."""
    seg = []
    if k == "ah":
        _, _, lst = appts(d)
        act = [a for a in lst if not a["old"]]
        old = [a for a in lst if a["old"]]
        for n, a in enumerate(act[::-1]):
            if n:
                seg.append(("\n\n", "n"))
            why = a["why"] if len(a["why"]) <= 150 else a["why"][:148].rsplit(" ", 1)[0] + "…"
            seg += [(a["when"], "b"), (f"  ·  {a['kind']}  ·  {a['how'].lower()}", "n"), ("\nReason: " + why, "m")]
        if old:
            seg.append((("\n\n" if seg else "") + f"+ {len(old)} earlier appointment{'s' if len(old) > 1 else ''} (no longer active)", "m"))
    else:
        for a, b in last_upd(d):
            if seg:
                seg.append(("\n\n", "n"))
            when, _, what = b.partition(" · ")
            if a == "N/A" or (not when and not what):
                continue
            seg += [("FILE" if a == "File" else a, "b"), ("  ·  " + when, "n")] + ([("\n" + what, "m")] if what.strip() else [])
    return seg or [("—", "m")]


# ============================================================================================ writers
def _esc(t: str) -> str:
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_pdf(sections, path, title: str, sub: str) -> Path:
    """sections = [(heading, [values ...]), ...]; one table per section, A3 landscape."""
    from .prime_pdf import FONT, FONT_B, _fonts
    _fonts()
    path = Path(path)
    PW, PH = landscape(A3)
    W = PW - 14 * mm
    k = W / mm / sum(w for _, _, w in COLS)
    sty = {"b": (INK, FONT_B, 6.6), "n": (INK, FONT, 6.6), "m": (MUT, FONT, 6.0)}

    def para(seg):
        out = "".join(f"<font name='{f}' size='{sz}' color='#{c}'>{_esc(t).replace(chr(10), '<br/>')}</font>"
                      for t, s in seg for c, f, sz in [sty[s]])
        return Paragraph(out, ParagraphStyle("c", leading=8.1))

    story = []
    for si, (heading, rows) in enumerate(sections):
        if si:
            story.append(PageBreak())
        story.append(Paragraph(f"<font name='{FONT_B}' size='11' color='#{INK}'>{_esc(heading)}  ·  {len(rows)} rows</font>",
                               ParagraphStyle("s", leading=14)))
        story.append(Spacer(1, 2 * mm))
        hdr0, hdr1, c0 = [], [], 0
        st = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 2.6), ("RIGHTPADDING", (0, 0), (-1, -1), 2.6),
              ("LINEBELOW", (0, 1), (-1, -1), .4, colors.HexColor("#E2E8F0"))]
        for name, dark, light, cols in GROUPS:
            hdr0 += [Paragraph(f"<font name='{FONT_B}' size='7.5' color='#FFFFFF'>{name}</font>", ParagraphStyle("g"))] + [""] * (len(cols) - 1)
            hdr1 += [Paragraph(f"<font name='{FONT_B}' size='6.8' color='#{INK}'>{h}</font>", ParagraphStyle("h", leading=8)) for _, h, _ in cols]
            st += [("SPAN", (c0, 0), (c0 + len(cols) - 1, 0)), ("BACKGROUND", (c0, 0), (c0 + len(cols) - 1, 0), colors.HexColor("#" + dark)),
                   ("BACKGROUND", (c0, 1), (c0 + len(cols) - 1, 1), colors.HexColor("#" + light)),
                   ("LINEAFTER", (c0 + len(cols) - 1, 0), (c0 + len(cols) - 1, -1), 1.1, colors.HexColor("#" + dark))]
            c0 += len(cols)
        data = [hdr0, hdr1]
        if not rows:
            data.append([Paragraph(f"<font name='{FONT}' size='7' color='#{MUT}'>No rows</font>", ParagraphStyle("c"))] + [""] * (len(COLS) - 1))
            st.append(("SPAN", (0, 2), (-1, 2)))
        for i, d in enumerate(rows, 1):
            row = []
            for j, (key, _, _) in enumerate(COLS):
                t, col, b, fill = cell(key, d, i)
                if key in ("ah", "lud"):
                    row.append(para(rich(key, d)))
                    continue
                lines = t.split("\n")
                if len(lines) > 14:
                    lines = lines[:14] + ["… more in Excel"]
                esc = "<br/>".join(_esc(x) for x in lines)
                row.append(Paragraph(f"<font name='{FONT_B if b else FONT}' size='6.6' color='#{col}'>{esc}</font>",
                                     ParagraphStyle("c", leading=8.1)))
                if fill:
                    st.append(("BACKGROUND", (j, i + 1), (j, i + 1), colors.HexColor("#" + FG[fill])))
            data.append(row)
        t = Table(data, colWidths=[w * k * mm for _, _, w in COLS], repeatRows=2)
        t.setStyle(TableStyle(st))
        story.append(t)

    def deco(c, doc):
        c.saveState()
        c.setFont(FONT_B, 15)
        c.setFillColor(colors.HexColor("#" + INK))
        c.drawString(7 * mm, PH - 11 * mm, title)
        c.setFont(FONT, 9)
        c.setFillColor(colors.HexColor("#" + MUT))
        c.drawString(7 * mm, PH - 16 * mm, sub)
        c.drawRightString(PW - 7 * mm, PH - 11 * mm, "Barikoi Technologies Limited")
        c.setFont(FONT, 7.5)
        c.drawString(7 * mm, 6 * mm, LEGEND)
        c.drawRightString(PW - 7 * mm, 6 * mm, f"Page {doc.page}")
        c.restoreState()

    path.parent.mkdir(parents=True, exist_ok=True)
    SimpleDocTemplate(str(path), pagesize=landscape(A3), leftMargin=7 * mm, rightMargin=7 * mm, topMargin=20 * mm, bottomMargin=11 * mm,
                      title=title).build(story, onFirstPage=deco, onLaterPages=deco)
    return path


def _sheet(wb: Workbook, name: str, rows: list, title: str, sub: str):
    ws = wb.create_sheet(name[:31])
    ws.sheet_view.showGridLines = False
    ws["A1"] = title
    ws["A1"].font = Font(name="Calibri", size=16, bold=True, color=INK)
    ws["A2"] = f"{sub}   ·   {name}   ·   {len(rows)} rows"
    ws["A2"].font = Font(name="Calibri", size=10, color=MUT)
    ws["A3"] = LEGEND
    ws["A3"].font = Font(name="Calibri", size=9, italic=True, color=MUT)
    c0 = 1
    gend = []
    for gname, dark, light, cols in GROUPS:
        ws.merge_cells(start_row=5, start_column=c0, end_row=5, end_column=c0 + len(cols) - 1)
        x = ws.cell(5, c0, gname)
        x.font = Font(name="Calibri", bold=True, color="FFFFFF")
        x.alignment = Alignment(vertical="center", indent=1)
        for j, (_, h, w) in enumerate(cols, c0):
            ws.cell(5, j).fill = PatternFill("solid", fgColor=dark)
            y = ws.cell(6, j, h)
            y.fill = PatternFill("solid", fgColor=light)
            y.font = Font(name="Calibri", bold=True, color=INK)
            y.alignment = Alignment(wrap_text=True, vertical="center")
            y.border = Border(bottom=Side(style="medium", color=dark))
            ws.column_dimensions[get_column_letter(j)].width = w * 1.3
        c0 += len(cols)
        gend.append((c0 - 1, dark))
    ws.row_dimensions[5].height = 18
    ws.row_dimensions[6].height = 32
    R = 7
    for i, d in enumerate(rows, 1):
        cells = []
        for key, _, w in COLS:
            t, col, b, fill = cell(key, d, i)
            cells.append((key, str(t).split("\n"), col, b, fill, w))
        N = max(len(c[1]) for c in cells)
        hts = [15.0] * N
        for j, (key, ls, col, b, fill, w) in enumerate(cells, 1):
            multi = len(ls) > 1
            bg = FG[fill] if fill else "FFFFFF"
            right = next((Side(style="medium", color=dk) for e, dk in gend if e == j), None)
            for k in range(N):
                hide = False
                if k < len(ls):
                    txt = ls[k]
                elif not multi:
                    txt, hide = ls[0], True                 # repeated, invisible: the filter keeps the file's rows together
                else:
                    txt = ""
                val = int(txt) if key == "sl" and txt.isdigit() else (txt if txt != "" else None)
                x = ws.cell(R + k, j, val)
                if hide:
                    fc, bb = bg, False
                elif key in ("ah", "lud"):
                    head = k == 0 or (0 < k < len(ls) and ls[k - 1] == "")
                    fc, bb = (INK, True) if head and not txt.startswith("+ ") and txt != "—" else (MUT, False)
                else:
                    fc, bb = col, b
                x.font = Font(name="Calibri", size=10, bold=bb, color=fc)
                x.alignment = Alignment(wrap_text=True, vertical="top")
                x.fill = PatternFill("solid", fgColor=bg)
                x.border = Border(bottom=Side(style="medium", color="94A3B8") if k == N - 1 else None, right=right)
                if k < len(ls) and not hide:
                    est = -(-max(1, len(txt)) // max(6, int(w * 1.3 * 1.05)))
                    hts[k] = max(hts[k], 13.5 * est + 2)
        for k in range(N):
            ws.row_dimensions[R + k].height = min(409, hts[k])
        R += N
    last = get_column_letter(len(COLS))
    ws.freeze_panes = "C7"
    ws.auto_filter.ref = f"A6:{last}{max(R - 1, 6)}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = 8                              # A3
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = "5:6"
    return ws


DATA_COLS = ["File No", "File Type", "Applicant Name", "Concerns Name", "Receive Date-Time", "Submission Date-Time", "Report Status",
             "Pending Reason", "Report Summary (Done / Due)", "Last Update Date", "Re-CPV / Extra Trip", "Bill Slab", "Area",
             "SLA Start / Restart Date", "SLA", "TAT", "Extra TAT", "Appointment History", "Last Update Details", "Before / After 12 PM"]


def _data_sheet(wb: Workbook, sections) -> None:
    """A hidden sheet "Data": the plain values of every row (one Excel row each) - the Compare option reads it."""
    ws = wb.create_sheet("Data")
    ws.append(["Report", "SL"] + DATA_COLS)
    for _heading, rows in sections:
        for i, v in enumerate(rows, 1):
            ws.append([v["_sec"], i] + [v.get(c) for c in DATA_COLS])
    ws.sheet_state = "hidden"


def build_excel(sections, path, title: str, sub: str) -> Path:
    path = Path(path)
    wb = Workbook()
    wb.remove(wb.active)
    for heading, rows in sections:
        _sheet(wb, heading, rows, title, sub)
    _data_sheet(wb, sections)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


# ============================================================================================ entry points
def prime_sections(d) -> list:
    return [("Complete Report", [row_values(r, "Complete") for r in d.complete]),
            ("Incomplete Report", [row_values(r, "Incomplete") for r in d.incomplete])]


def write_new_tracker(d, out_dir, stem: str, excel: bool = True, pdf: bool = True, suffix: str = "_NEW") -> list[Path]:
    """The Prime Bank daily tracker in the NEW format: <stem><suffix>.xlsx / .pdf."""
    from .collect_prime import title_for
    secs = prime_sections(d)
    late = sum(1 for _h, rows in secs for v in rows if v["SLA"] != "Within SLA")
    sub = (f"{title_for(d)}   ·   Complete {len(secs[0][1])}   ·   Incomplete {len(secs[1][1])}   ·   {late} late (SLA crossed)")
    title = f"{d.org_name or 'Prime Bank PLC'} · Daily Submission Tracker"
    out = []
    if excel:
        out.append(build_excel(secs, Path(out_dir) / f"{stem}{suffix}.xlsx", title, sub))
    if pdf:
        try:
            out.append(build_pdf(secs, Path(out_dir) / f"{stem}{suffix}.pdf", title, sub))
        except PermissionError:
            raise
        except Exception as exc:                  # the PDF is optional: never lose the Excel (or the run) because of it
            d.notes.insert(0, f"নতুন ফরম্যাটের PDF তৈরি হয়নি ({type(exc).__name__}: {str(exc)[:80]}); Excel ঠিকঠাক তৈরি হয়েছে।")
    return out


def history_sections(h) -> list:
    """File History: every row of every found file, in the order of the list; submitted rows = Complete, others = Incomplete."""
    rows = []
    for fd in h.results:
        for r in fd.rows:
            rows.append(row_values(r, "Complete" if r.submitted else "Incomplete"))
    return [("File History", rows)]


def write_history_new(h, out_dir, stem: str) -> list[Path]:
    secs = history_sections(h)
    when = h.generated_at or datetime.now()
    nf = len(h.not_found)
    sub = (f"File History   ·   made {d_(when)}   ·   {len(h.results)} files found" + (f"   ·   {nf} not found" if nf else ""))
    title = f"{h.org_name or 'Prime Bank PLC'} · File History"
    xlsx = build_excel(secs, Path(out_dir) / f"{stem}.xlsx", title, sub)
    if h.not_found:                                           # the numbers that were not found: their own sheet
        from openpyxl import load_workbook
        wb = load_workbook(xlsx)
        ws = wb.create_sheet("Not found")
        ws.append(["Number given", "Name given", "Why"])
        for c in ws[1]:
            c.font = Font(name="Calibri", bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="1E3A5F")
        why = {id(m.entry): m.note for m in h.matches if not m.found}
        for e in h.not_found:
            ws.append([getattr(e, "raw", str(e)), getattr(e, "name", ""), why.get(id(e), "File not found")])
        for col, w in (("A", 26), ("B", 30), ("C", 70)):
            ws.column_dimensions[col].width = w
        wb.save(xlsx)
    return [xlsx, build_pdf(secs, Path(out_dir) / f"{stem}.pdf", title, sub)]
