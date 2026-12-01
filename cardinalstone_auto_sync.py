import email
import imaplib
import io
import json
import os
import re
from datetime import datetime, timezone

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

STATE_FILE = "ngx_portfolio_state.json"
DEDUP_FILE = "cardinalstone_processed_fills.json"

VERIFIED_MONDAY_STATE = {
    "updated_at": "2026-11-30 15:54:47 WAT",
    "broker": "CardinalStone Securities (0138062119)",
    "rebalance_mode": "CASH_DEPLOYMENT_ONLY",
    "max_concentration_trim_pct": 15.0,
    "free_cash_ngn": 4117.80,
    "holdings": [
        {"Ticker": "OKOMUOIL", "Company": "Okomu Oil Palm Plc", "Units": 32.0, "Avg_Cost": 1039.50, "Live_Price": 1137.10, "Target_Weight_Pct": 25.0},
        {"Ticker": "ZENITHBANK", "Company": "Zenith Bank Plc", "Units": 180.0, "Avg_Cost": 105.72, "Live_Price": 108.70, "Target_Weight_Pct": 18.0},
        {"Ticker": "TRANSCOHOT", "Company": "Transcorp Hotels Plc", "Units": 59.0, "Avg_Cost": 269.31, "Live_Price": 290.50, "Target_Weight_Pct": 15.0},
        {"Ticker": "CADBURY", "Company": "Cadbury Nigeria Plc", "Units": 220.0, "Avg_Cost": 61.15, "Live_Price": 62.70, "Target_Weight_Pct": 12.0},
        {"Ticker": "MTNN", "Company": "MTN Nigeria Comm. Plc", "Units": 14.0, "Avg_Cost": 811.69, "Live_Price": 796.50, "Target_Weight_Pct": 10.0},
        {"Ticker": "UNILEVER", "Company": "Unilever Nigeria Plc", "Units": 33.0, "Avg_Cost": 103.61, "Live_Price": 101.00, "Target_Weight_Pct": 4.0},
        {"Ticker": "CORNERST", "Company": "Cornerstone Insurance Plc", "Units": 435.0, "Avg_Cost": 6.13, "Live_Price": 6.05, "Target_Weight_Pct": 3.0},
        {"Ticker": "AIICO", "Company": "AIICO Insurance Plc", "Units": 500.0, "Avg_Cost": 4.22, "Live_Price": 3.96, "Target_Weight_Pct": 3.0},
        {"Ticker": "AFRIPRUD", "Company": "Africa Prudential Plc", "Units": 50.0, "Avg_Cost": 12.41, "Live_Price": 11.70, "Target_Weight_Pct": 2.5},
        {"Ticker": "NPFMCRFBK", "Company": "NPF Microfinance Bank Plc", "Units": 100.0, "Avg_Cost": 4.68, "Live_Price": 4.40, "Target_Weight_Pct": 2.5},
        {"Ticker": "AVACAP", "Company": "AVA Capital", "Units": 35.0, "Avg_Cost": 8.35, "Live_Price": 8.20, "Target_Weight_Pct": 2.0},
        {"Ticker": "LINKASSURE", "Company": "Linkage Assurance Plc", "Units": 80.0, "Avg_Cost": 1.84, "Live_Price": 1.75, "Target_Weight_Pct": 1.5},
        {"Ticker": "TIP", "Company": "The Initiates Plc", "Units": 2.0, "Avg_Cost": 27.88, "Live_Price": 24.00, "Target_Weight_Pct": 1.5},
    ],
}

BASELINE_KEYS = [
    "BUY|2026-12-01|AFRIPRUD|50.00|12.1000|620.25", "BUY|2026-12-01|AIICO|500.00|4.1500|2111.64",
    "BUY|2026-12-01|AVACAP|35.00|8.0500|292.30", "BUY|2026-12-01|CADBURY|50.00|60.9500|3098.29",
    "BUY|2026-11-30|CADBURY|50.00|60.9500|3098.29", "BUY|2026-11-30|CADBURY|90.00|59.0000|5393.71",
    "BUY|2026-11-30|CADBURY|30.00|61.0000|1863.08", "BUY|2026-12-01|CORNERST|100.00|6.2000|635.47",
    "BUY|2026-12-01|CORNERST|335.00|5.9403|2031.85", "BUY|2026-12-01|LINKASSURE|80.00|1.7300|146.86",
    "BUY|2026-11-30|MTNN|6.00|794.0000|4839.77", "BUY|2026-11-25|MTNN|8.00|803.0000|6523.92",
    "BUY|2026-12-01|NPFMCRFBK|100.00|4.5500|468.07", "BUY|2026-12-01|OKOMUOIL|10.00|1023.4000|10389.35",
    "BUY|2026-11-30|OKOMUOIL|4.00|1023.4000|4159.61", "BUY|2026-11-30|OKOMUOIL|5.00|1023.4000|5197.90",
    "BUY|2026-11-30|OKOMUOIL|4.00|1023.4000|4159.61", "BUY|2026-11-26|OKOMUOIL|5.00|1023.4000|5197.90",
    "BUY|2026-11-24|OKOMUOIL|4.00|1023.4000|4159.61", "BUY|2026-12-01|TIP|2.00|24.3000|55.76",
    "BUY|2026-12-01|TRANSCOHOT|10.00|261.5000|2659.50", "BUY|2026-11-30|TRANSCOHOT|17.00|261.5000|4516.63",
    "BUY|2026-11-26|TRANSCOHOT|4.00|262.0000|1069.70", "BUY|2026-11-26|TRANSCOHOT|10.00|265.0000|2695.01",
    "BUY|2026-11-25|TRANSCOHOT|10.00|270.5000|2750.81", "BUY|2026-11-24|TRANSCOHOT|8.00|270.0000|2197.88",
    "BUY|2026-11-24|UNILEVER|1.00|104.0000|111.96", "BUY|2026-11-24|UNILEVER|5.00|104.0000|534.02",
    "BUY|2026-11-24|UNILEVER|27.00|101.0000|2773.13", "BUY|2026-12-01|ZENITHBANK|20.00|108.1000|2199.91",
    "BUY|2026-11-30|ZENITHBANK|49.00|102.7000|5111.97", "BUY|2026-11-26|ZENITHBANK|111.00|104.0000|11718.42",
]


def parse_cardinalstone_contract_note_text(raw_text: str) -> list[dict]:
    clean = re.sub(r"(\d{4}-\d{2}-)\s+(\d{2})", r"\1\2", raw_text)
    clean = re.sub(r"\s+", " ", clean)
    side = "SELL" if "SALE CONTRACT NOTE" in clean.upper() else "BUY"
    row_pat = re.compile(
        r"(\d{4}-\d{2}-\d{2})\s+([A-Z]{2,12})\s+(\d+(?:,\d+)*\.\d{2})\s+(\d+(?:,\d+)*\.\d{4})\s+"
        r"(\d+(?:,\d+)*\.\d{2})(?:\s+\d+(?:,\d+)*\.\d{2}){6}\s+(\d+(?:,\d+)*\.\d{2})"
    )
    fills = []
    for m in row_pat.finditer(clean):
        settle_dt, sym = m.group(1), m.group(2).upper()
        if sym in {"TOTAL", "DATE", "STOCK", "PRICE"}:
            continue
        qty, px, net_total = float(m.group(3).replace(",", "")), float(m.group(4).replace(",", "")), float(m.group(6).replace(",", ""))
        fills.append({"key": f"{side}|{settle_dt}|{sym}|{qty:.2f}|{px:.4f}|{net_total:.2f}", "side": side, "ticker": sym, "qty": qty, "price": px, "net_total": net_total})
    return fills


def sync_from_gmail_contract_notes() -> str:
    if not os.path.exists(STATE_FILE):
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(VERIFIED_MONDAY_STATE, f, indent=2)
    if not os.path.exists(DEDUP_FILE):
        with open(DEDUP_FILE, "w", encoding="utf-8") as f:
            json.dump(BASELINE_KEYS, f, indent=2)
    g_user, g_pass = os.getenv("GMAIL_USER", "").strip(), os.getenv("GMAIL_APP_PASSWORD", "").strip()
    if not g_user or not g_pass or PdfReader is None:
        return "Local mode complete (awaiting cloud Gmail credentials)."
    try:
        mail = imaplib.IMAP4_SSL("imap." + "gmail.com")
        mail.login(g_user, g_pass)
        mail.select("inbox")
        from datetime import timedelta; since_dt = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%d-%b-%Y"); _, data = mail.search(None, f'(SINCE "{since_dt}" SUBJECT "Contract Note")')
        ids = next(iter(data), b"").split()
        if not ids:
            mail.logout()
            return "No unread CardinalStone Contract Note emails."
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
        with open(DEDUP_FILE, "r", encoding="utf-8") as f:
            seen_keys = set(json.load(f))
        by_ticker = {h["Ticker"]: h for h in state["holdings"]}
        applied = 0
        for mid in ids:
            _, fetched = mail.fetch(mid, "(RFC822)")
            tup = next((x for x in fetched if isinstance(x, tuple)), None)
            if not tup:
                continue
            _, raw_bytes = tup
            msg = email.message_from_bytes(raw_bytes)
            for part in msg.walk():
                fname = (part.get_filename() or "").lower()
                if part.get_content_type() == "application/pdf" or fname.endswith(".pdf"):
                    payload = part.get_payload(decode=True)
                    if not payload:
                        continue
                    pdf_text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(payload)).pages)
                    for fill in parse_cardinalstone_contract_note_text(pdf_text):
                        if fill["key"] in seen_keys:
                            continue
                        seen_keys.add(fill["key"])
                        sym, qty, px, net_tot = fill["ticker"], fill["qty"], fill["price"], fill["net_total"]
                        if fill["side"] == "BUY":
                            if sym in by_ticker:
                                old_u = float(by_ticker[sym]["Units"])
                                new_u = old_u + qty
                                by_ticker[sym]["Avg_Cost"] = round(((old_u * float(by_ticker[sym]["Avg_Cost"])) + net_tot) / max(new_u, 1.0), 2)
                                by_ticker[sym]["Units"] = new_u
                                by_ticker[sym]["Live_Price"] = px
                            else:
                                by_ticker[sym] = {"Ticker": sym, "Company": sym, "Units": qty, "Avg_Cost": round(net_tot / max(qty, 1.0), 2), "Live_Price": px, "Target_Weight_Pct": 3.0}
                            state["free_cash_ngn"] = round(max(0.0, float(state["free_cash_ngn"]) - net_tot), 2)
                        else:
                            if sym in by_ticker:
                                by_ticker[sym]["Units"] = max(0.0, float(by_ticker[sym]["Units"]) - qty)
                                by_ticker[sym]["Live_Price"] = px
                            state["free_cash_ngn"] = round(float(state["free_cash_ngn"]) + net_tot, 2)
                        applied += 1
        if applied > 0:
            state["holdings"] = [h for h in by_ticker.values() if float(h["Units"]) > 0]
            state["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2)
            with open(DEDUP_FILE, "w", encoding="utf-8") as f:
                json.dump(sorted(seen_keys), f, indent=2)
        mail.logout()
        return f"Hands-free Contract Note sync complete: {applied} new fill(s) applied."
    except Exception as exc:
        return f"Gmail IMAP sync warning: {exc}"


if __name__ == "__main__":
    with open(STATE_FILE, "w", encoding="utf-8") as out_f:
        json.dump(VERIFIED_MONDAY_STATE, out_f, indent=2)
    with open(DEDUP_FILE, "w", encoding="utf-8") as out_d:
        json.dump(BASELINE_KEYS, out_d, indent=2)
    print(sync_from_gmail_contract_notes())

