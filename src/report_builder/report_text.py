"""Shared wording of the rich cells (Bill Slab, Report Summary, Last Update, Appointment).

Every builder returns `lines`: a list of lines, each line a list of (text, style) pairs.
Styles:  n normal | b bold | m muted | h small heading | g green | gb green bold | a amber | ab amber bold
         dn problem note inside Done (amber) | hl problem repeated in Due (amber on a soft marker)
The Excel, PDF and e-mail writers turn the same lines into their own formatting, so all three always say the same thing.
"""
from __future__ import annotations

import re
from datetime import datetime

from .billing import BillRow


def _dt(x, secs=True):
    if not x:
        return "-"
    return f"{x:%d/%m/%Y %H:%M:%S}" if secs else f"{x:%d/%m/%Y %H:%M}"


def bill_slab_lines(r: BillRow) -> list:
    lines = [[(r.slab, "b")], [(r.category, "k")]]
    if r.bill_note:
        lines.append([(r.bill_note, "m")])
    if len(r.file_history) > 1:
        lines.append([("", "n")])
        lines.append([("FILE HISTORY", "h")])
        for i, h in enumerate(r.file_history):
            if i == r.history_pos:
                lines.append([("► " + h, "b")])
            else:
                lines.append([("   " + h, "m")])
    return lines


# ==============================================================================================================
# ★ DONE/DUE LOGIC: printed Report Summary cell
#   'Done-...' and 'Due-...' lines with the coloured problem notes.
# ==============================================================================================================
def summary_lines(r: BillRow) -> list:
    """Done / Due as two lines.  Done: finished items (problems in amber brackets).
    Due: the same problems repeated with a soft marker; "0" (green) when nothing is open."""
    sm = r.summary
    done_parts = sm.done_parts or [(sm.done, "ok")]
    due_parts = sm.due_parts or [(sm.due, "ok" if sm.due.strip() == "0" else "note")]
    clear = sm.due.strip() == "0"
    done = [("Done-", "gb")] + [(t, "g" if st == "ok" else "dn") for t, st in done_parts]
    due = [("Due-", "gb" if clear else "ab")] + [(t, "g" if clear else ("a" if st == "ok" else "hl")) for t, st in due_parts]
    return [done, due]


def has_due(r: BillRow) -> bool:
    return r.summary.due.strip() not in ("", "0")


def last_update_date(r: BillRow):
    """The file's newest activity (a real datetime, so Excel can filter by date), or None."""
    return r.last_file[0] if r.last_file else None


def last_update_lines(r: BillRow) -> list:
    """Details part: what the file did last and the newest line of every trip (trip id + type)."""
    if r.last_file is None:
        return [[("N/A", "m")]]
    when, what, user = r.last_file
    lines = [[("FILE ", "h"), (_dt(when), "b")],
             [(what + (f" · {user}" if user else ""), "n")]]
    for tid, ttype, tw, text, user_t in r.last_trips:
        lines.append([("", "n")])
        lines.append([(f"Trip {tid} · {ttype}", "b")])
        if tw is None:
            lines.append([("no activity found", "m")])
        else:
            lines.append([(f"{_dt(tw)} {text}" + (f" · {user_t}" if user_t else ""), "n")])
    return lines


def sla_start_label(r: BillRow) -> str:
    """The SLA Start / Restart Date as a short text (dd/mm/yyyy), '' when unknown."""
    return f"{r.sla_start:%d/%m/%Y}" if getattr(r, "sla_start", None) else ""


# ==============================================================================================================
# ◆ DASHBOARD-MATCH LOGIC: SLA restart line of the Appointment cell
# ==============================================================================================================
def sla_restart_lines(r: BillRow) -> list:
    """Plain words for a banker: the SLA was restarted (by an appointment or by a new trip), and from which day.  [] = no restart."""
    if not getattr(r, "sla_start", None):
        return []
    appt, trip = getattr(r, "sla_appt", None), getattr(r, "sla_trip", None)
    if appt:
        note = f"(appointment on {appt:%d/%m/%Y}: report due the next working day by 5:59 PM)"
    elif trip:
        note = f"({r.sla_days} working days again, from the new trip created on {trip:%d/%m/%Y})"
    else:
        return []
    return [[("SLA restarted from ", "rs"), (f"{r.sla_start:%d/%m/%Y}", "rs")], [(note, "m")]]


def shown_appointments(r) -> list:
    """What the Appointment History cell shows: a Package row - every trip of the file (v10.0.6); a Re-CPV / Extra row -
    only its own trips (v18.0.2: a Re-CPV made on 22/11 no longer shows the package trip's 11/11 appointment)."""
    if getattr(r, "kind", "Package") in ("ReCpv", "Extra", "Re-CPV"):
        # v18.0.4: its own trips + the rows folded into it + the file's other Re-CPV / Extra rows (a document trip added
        # later - live CC-20261104095224032, trip 510318) - only the package's own trips are left out
        # v18.0.5: only the file's Re-CPV / Extra rows made on or after this row (an older Re-CPV / Extra LOI trip's
        # appointment belongs to that older row - live PL-20261104113123122, CC-20260910075957434)
        mine = getattr(r, "receive_dt", None)
        later = lambda x: mine is None or getattr(x, "receive_dt", None) is None or x.receive_dt >= mine
        rows = [r] + [x for x in (getattr(r, "folded_rows", None) or []) if later(x)] + \
               [x for x in (getattr(r, "file_rows", None) or []) if getattr(x, "kind", "Package") in ("ReCpv", "Extra", "Re-CPV") and later(x)]
        out, seen = [], set()
        for x in rows:
            for a in getattr(x, "appointments", None) or []:
                k = (a.get("trip_id"), a.get("time"), a.get("type"))
                if k not in seen:
                    seen.add(k); out.append(a)
        return sorted(out, key=lambda a: (a.get("created_at") or a.get("time") or datetime.min, a.get("trip_id") or 0))
    return getattr(r, "file_appointments", None) or getattr(r, "appointments", None) or []


def appointment_lines(r: BillRow) -> list:
    appts = shown_appointments(r)
    if not appts:
        return [[("NO", "m")]]
    lines = []
    for i, a in enumerate(appts):
        if i:
            lines.append([("", "n")])
        lines.append([(f"Trip {a['trip_id']} · {a['trip_type']}", "b")])
        lines.append([("Appointment: ", "m"), (f"{_dt(a['time'])}" + (f" ({a['type']})" if a["type"] else ""), "ab" if a["active"] else "m")])
        lines.append([("Created: ", "m"), (_dt(a["created_at"]), "n")])
        if a["reason"]:
            lines.append([("Reason: ", "m"), (a["reason"], "n")])
        if not a["active"]:
            lines.append([("(not active)", "m")])
    return lines


def plain(lines: list) -> str:
    return "\n".join("".join(t for t, _s in ln) for ln in lines)


# ==============================================================================================================
# v18.0.3: English only in the bank's tracker (PDF + Excel) - banks do not take Bangla text in the report.
# ==============================================================================================================
_BN = "\u0980-\u09FF\u0964\u0965\u200C\u200D"       # v20: the danda "।" / "॥" (Devanagari block) is Bangla text too
_BN_RUN = re.compile(rf"[{_BN}]+(?:[ ,.\-/:;।]+[{_BN}]+)*")
_BN_THEN_EN = re.compile(rf"[{_BN}]+(?:[ ,.\-/:;।]+[{_BN}]+)*\s*\(([^(){_BN}]*[A-Za-z][^(){_BN}]*)\)")
BANGLA_NOTE = "(written in Bangla on the dashboard)"


def english_only(text):
    """Drop Bangla words from a text for the bank's tracker.  A Bangla run followed by its English in brackets keeps the
    English ("ব্যাংক এশিয়া টাওয়ার (Bank Asia Tower)" -> "Bank Asia Tower"); other Bangla runs are removed and the left-over
    commas / brackets tidied.  A line left with nothing after a label ("Address:") says it was written in Bangla."""
    if text is None or not isinstance(text, str) or not re.search(f"[{_BN}]", text):
        return text
    out = []
    for line in text.split("\n"):
        if not re.search(f"[{_BN}]", line):
            out.append(line)
            continue
        t = _BN_THEN_EN.sub(lambda m: m.group(1).strip(), line)
        t = _BN_RUN.sub(" ", t)
        t = re.sub(r"\(\s*[,.;:\-]*\s*\)", " ", t)                 # empty brackets
        t = re.sub(r"\s+([,.;:)])", r"\1", t)
        t = re.sub(r"([(])\s+", r"\1", t)
        t = re.sub(r"(?:,\s*){2,}", ", ", t)
        t = re.sub(r"([:(])\s*,\s*", r"\1 ", t)
        t = re.sub(r"[ \t]{2,}", " ", t).strip()
        t = re.sub(r"^[,;.\s]+|[,;\s]+$", "", t)
        t = re.sub(r"[,;]\s*(?=\|)", " ", t)                        # v18.0.4: "Bank Asia Tower, | Appointment" -> no comma
        t = re.sub(r"[ \t]{2,}", " ", t)
        t = re.sub(r"(:)\s*(?=$|[.;]\s|[.;]$)", r"\1 " + BANGLA_NOTE, t)  # "Address:" left empty
        out.append(t if t else BANGLA_NOTE)
    return "\n".join(out)
