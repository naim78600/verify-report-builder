"""v20 (Naim, 01-12-2026): NEW tracker format, File History in that format, Compare (VRB vs System), any photo type for the
file list, negative items only in Due, the Bangla danda dropped."""
import shutil
import sys
import threading
from collections import Counter
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import pytest  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

import mock_server  # noqa: E402
from report_builder import tracker_new as TN  # noqa: E402
from report_builder.collect_prime import PrimeConfig, collect_prime  # noqa: E402
from report_builder.compare_trackers import run_compare  # noqa: E402
from report_builder.report_text import english_only  # noqa: E402
from report_builder.reports import _stem, write_prime_outputs  # noqa: E402


@pytest.fixture(scope="module")
def data():
    srv = mock_server.start_scenario(0)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    cfg = PrimeConfig(web=base, api=base, server_label="mock", email="test@example.com", password="secret", days=30,
                      mode="tracker", report_date=date(2026, 11, 2), slot="7pm", incomplete_scope="all_pending")
    d = collect_prime(cfg, lambda *a: None, threading.Event())
    yield d
    srv.shutdown()


def test_bangla_danda_is_dropped():
    assert english_only("Hold: Loi sign will be head office. Address: Bank Asia Tower, । | Appointment 01/11/2026") == \
        "Hold: Loi sign will be head office. Address: Bank Asia Tower | Appointment 01/11/2026"
    assert english_only("ঢাকা। Mirpur") == "Mirpur"


def test_negative_item_is_only_due():
    done, due = TN.done_due("Done-App House, Office (Not available), LOI\nDue-App Office (Not available), Sign (Appointment)")
    assert done == ["App House", "LOI"] and due == ["App Office (Not available)", "Sign (Appointment)"]


def test_asked_items_are_named_like_done_and_due():
    d = {"Concerns Name": "1. Applicant: A B - House, Office, BS x2, Document\n2. Guarantor 1: C - House, Office\n"
                          "3. Guarantor 2: D - House"}
    assert TN.asked_items(d) == ["App House", "App Office", "BS1", "BS2", "Sign", "LOI", "PG1 House", "PG1 Office", "PG2 House"]
    one = {"Concerns Name": "Applicant: A - House\nGuarantor 1: C - House"}
    assert TN.asked_items(one) == ["App House", "PG House"]


def test_new_tracker_excel_is_line_by_line_with_filter_and_data(data, tmp_path):
    xlsx, pdf = TN.write_new_tracker(data, tmp_path, _stem(data))
    assert pdf.read_bytes()[:5] == b"%PDF-" and xlsx.name.endswith("_NEW.xlsx")
    wb = load_workbook(xlsx)
    assert wb.sheetnames == ["Complete Report", "Incomplete Report", "Data"] and wb["Data"].sheet_state == "hidden"
    ws = wb["Complete Report"]
    heads = [c.value for c in ws[6]]
    assert heads[7:10] == ["Verification items (asked by bank)", "Report Summary: DONE", "Report Summary: DUE"]
    assert ws.auto_filter.ref.startswith("A6:") and ws.freeze_panes == "C7"
    texts = [c.value for row in ws.iter_rows(min_row=7) for c in row if isinstance(c.value, str)]
    assert not any("\n" in t for t in texts)                            # every line is its own Excel row
    col = heads.index("Report Summary: DONE") + 1
    bullets = [ws.cell(r, col).value for r in range(7, ws.max_row + 1) if str(ws.cell(r, col).value or "").startswith("• ")]
    shown = [ws.cell(r, col) for r in range(7, ws.max_row + 1) if str(ws.cell(r, col).value or "").startswith("• ")
             and not ws.cell(r, col).font.color.rgb.endswith(ws.cell(r, col).fill.fgColor.rgb[-6:])]   # (repeats are invisible)
    assert bullets and shown and all(c.font.color.rgb.endswith("15803D") for c in shown)


def test_compare_same_data_in_two_formats_matches(data, tmp_path):
    classic = write_prime_outputs(data, tmp_path, excel=True, pdf=True)
    new = TN.write_new_tracker(data, tmp_path, _stem(data))
    at = datetime(2026, 11, 2, 18, 15)
    paths, cards = run_compare(classic[0], new[0], at, tmp_path / "c1")
    assert [p.suffix for p in paths] == [".pdf", ".xlsx"] and Counter(c["state"] for c in cards) == Counter({"OK": len(cards)})
    _p, cards = run_compare(classic[1], new[0], at, tmp_path / "c2")     # a PDF: file numbers + sections
    assert cards and all(c["state"] == "OK" for c in cards)


def test_compare_finds_a_changed_row(data, tmp_path):
    classic = write_prime_outputs(data, tmp_path, excel=True, pdf=False)[0]
    wb = load_workbook(classic)
    ws = wb["Complete Report"]
    col = [c.value for c in ws[4]].index("Area") + 1
    ws.cell(5, col).value = "In" if ws.cell(5, col).value == "Out" else "Out"
    wb.save(tmp_path / "sys.xlsx")
    _p, cards = run_compare(tmp_path / "sys.xlsx", classic, datetime(2026, 11, 2, 18, 15), tmp_path / "c3")
    bad = [c for c in cards if c["state"] == "DIFF"]
    assert len(bad) == 1 and "Area" in bad[0]["real"]                   # (the Extra TAT follows the Area)


@pytest.mark.skipif(not shutil.which("tesseract"), reason="no OCR on this machine")
@pytest.mark.parametrize("name,fmt", [("list.JPG", "JPEG"), ("list.gif", "GIF"), ("list.webp", "WEBP"), ("noext", "JPEG"),
                                      ("scan.pdf", "PDF"), ("list.tiff", "TIFF")])
def test_file_list_from_any_picture(tmp_path, name, fmt):
    from PIL import Image, ImageDraw, ImageFont
    from report_builder.list_reader import read_rows
    font = ImageFont.truetype(str(ROOT / "src/report_builder/assets/fonts/Carlito-Regular.ttf"), 48)
    im = Image.new("RGB", (1500, 420), "white")
    dr = ImageDraw.Draw(im)
    dr.text((30, 40), "TAT 7+   523659   Bijoy Talukder, NICU   11-Oct-2026", fill="black", font=font)
    dr.text((30, 250), "TAT 7+   610885   Rahim Uddin, Sonali   12-Oct-2026", fill="black", font=font)
    p = tmp_path / name
    im.save(p, fmt)
    rows, problems = read_rows([p])
    assert not problems and [r.number for r in rows] == ["523659", "610885"]
