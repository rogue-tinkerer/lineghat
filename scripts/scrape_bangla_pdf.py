#!/usr/bin/env python3
"""
Lineghat (লাইনঘাট) Automated Engineering Circular & Admit Radar Scraper
-----------------------------------------------------------------------
Runs on GitHub Actions every 6 hours to:
1. Scan official Bangladesh engineering & government notice boards (Teletalk, Power, Aviation, Space, Defense).
2. Filter for engineering/fresher/admit notices (English + Bangla).
3. Download linked PDFs or notice pages and extract structured JSON via Gemini 2.5 Flash (google-genai SDK).
4. Merge & deduplicate into circulars.json with Asia/Dhaka (+06:00) timestamps.
5. Push newly discovered circulars to a Telegram channel (optional, via secrets).
"""

import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin

import requests
import urllib3
from bs4 import BeautifulSoup

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

DHAKA_TZ = timezone(timedelta(hours=6))
ROOT_DIR = Path(__file__).resolve().parent.parent
CIRCULARS_FILE = ROOT_DIR / "circulars.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 LineghatBot/1.0"
    ),
    "Accept-Language": "en-US,en;q=0.9,bn;q=0.8",
}

# Target official portals (mix of Teletalk, Aviation/Space, Power, Defense, Public Eng)
TARGETS = [
    {
        "name": "AllJobs Teletalk Exam Notices",
        "url": "https://alljobs.teletalk.com.bd/exam-notices",
        "sector": "Govt / Public Engineering",
        "is_govt": True,
        "default_type": "admit",
    },
    {
        "name": "BPDB Notices",
        "url": "https://bpdb.gov.bd/site/view/notices",
        "sector": "Power, Nuclear & Energy",
        "is_govt": True,
        "default_type": "circular",
    },
    {
        "name": "PGCB Recruitment",
        "url": "https://pgcb.gov.bd/site/view/notices",
        "sector": "Power, Nuclear & Energy",
        "is_govt": True,
        "default_type": "circular",
    },
    {
        "name": "CAAB Recruitment & Notices",
        "url": "https://caab.gov.bd/site/view/notices",
        "sector": "Aviation & Aerospace",
        "is_govt": True,
        "default_type": "circular",
    },
    {
        "name": "SPARRSO Notices",
        "url": "https://sparrso.gov.bd/site/view/notices",
        "sector": "Space, Defense & Deep-Tech R&D",
        "is_govt": True,
        "default_type": "circular",
    },
    {
        "name": "BAEC Notices",
        "url": "https://baec.gov.bd/site/view/notices",
        "sector": "Space, Defense & Deep-Tech R&D",
        "is_govt": True,
        "default_type": "circular",
    },
    {
        "name": "Petrobangla Notices",
        "url": "https://petrobangla.org.bd/site/view/notices",
        "sector": "Power, Nuclear & Energy",
        "is_govt": True,
        "default_type": "circular",
    },
    {
        "name": "BEPZA Recruitment",
        "url": "https://bepza.gov.bd/site/view/notices",
        "sector": "Govt / Public Engineering",
        "is_govt": True,
        "default_type": "circular",
    },
    {
        "name": "BOF Recruitment",
        "url": "https://bof.gov.bd/site/view/notices",
        "sector": "Space, Defense & Deep-Tech R&D",
        "is_govt": True,
        "default_type": "circular",
    },
    {
        "name": "BITAC Notices",
        "url": "https://bitac.gov.bd/site/view/notices",
        "sector": "Govt / Public Engineering",
        "is_govt": True,
        "default_type": "circular",
    },
]

# Keywords (English + Bangla) indicating engineering recruitment or exam/admit notices
RELEVANT_KEYWORDS = [
    "engineer", "engineering", "assistant engineer", "sub-assistant", "sub assistant",
    "trainee", "technical officer", "scientific officer", "mechanical", "aeronautical",
    "aerospace", "electrical", "avionic", "maintenance", "recruitment", "job circular",
    "vacancy", "admit card", "seat plan", "written exam", "viva", "teletalk",
    "প্রকৌশলী", "সহকারী প্রকৌশলী", "উপ-সহকারী প্রকৌশলী", "নিয়োগ", "নিয়োগ",
    "বিজ্ঞপ্তি", "প্রবেশপত্র", "লিখিত পরীক্ষা", "আসন বিন্যাস", "মৌখিক পরীক্ষা",
    "বৈজ্ঞানিক কর্মকর্তা", "টেকনিক্যাল", "ইঞ্জিনিয়ার", "ইঞ্জিনিয়ার",
]

ADMIT_KEYWORDS = [
    "admit", "seat plan", "written exam", "exam schedule", "viva", "result",
    "প্রবেশপত্র", "লিখিত পরীক্ষা", "আসন বিন্যাস", "মৌখিক পরীক্ষা", "পরীক্ষার সময়সূচী",
]


def safe_get(url: str, timeout: int = 20) -> requests.Response | None:
    """Fetch URL with graceful SSL fallback for Bangladeshi .gov.bd sites with broken CA chains."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=timeout, verify=True)
        resp.raise_for_status()
        return resp
    except requests.exceptions.SSLError:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=timeout, verify=False)
            resp.raise_for_status()
            return resp
        except Exception as exc:
            print(f"[WARN] Failed SSL-fallback fetch {url}: {exc}")
            return None
    except Exception as exc:
        print(f"[WARN] Failed fetch {url}: {exc}")
        return None


def make_id(org: str, title: str, url: str) -> str:
    raw = f"{org.strip().lower()}|{title.strip().lower()}|{url.strip().lower()}"
    return "lg-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def is_relevant(text: str) -> bool:
    low = text.lower()
    return any(kw in low for kw in RELEVANT_KEYWORDS)


def detect_type(text: str, default_type: str) -> str:
    low = text.lower()
    if any(kw in low for kw in ADMIT_KEYWORDS):
        return "admit"
    return default_type


def extract_candidates(target: dict) -> list[dict]:
    """Scan a portal's notice table/list and return relevant candidate links."""
    resp = safe_get(target["url"])
    if not resp:
        return []

    soup = BeautifulSoup(resp.text, "lxml")
    candidates = []
    seen_urls = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue

        # Grab link text plus immediate parent row text for Bangla gov.bd notice tables
        link_text = " ".join(a.get_text(" ", strip=True).split())
        parent_row = a.find_parent("tr")
        row_text = " ".join(parent_row.get_text(" ", strip=True).split()) if parent_row else link_text
        combined = f"{link_text} {row_text}".strip()

        if len(combined) < 8 or not is_relevant(combined):
            continue

        full_url = urljoin(target["url"], href)
        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)

        is_pdf = full_url.lower().endswith(".pdf") or ".pdf?" in full_url.lower()
        title_clean = (row_text if len(link_text) < 12 and row_text else link_text)[:180]
        candidates.append({
            "portal_name": target["name"],
            "sector": target["sector"],
            "is_govt": target["is_govt"],
            "type": detect_type(combined, target["default_type"]),
            "raw_title": title_clean,
            "url": full_url,
            "is_pdf": is_pdf,
        })

        # Cap per portal per run so free-tier Gemini quota stays well within limits
        if len(candidates) >= 5:
            break

    return candidates


def parse_with_gemini(candidate: dict, api_key: str) -> dict | None:
    """Use Gemini 2.5 Flash (google-genai) to extract structured circular JSON from PDF or HTML."""
    try:
        from google import genai
        from google.genai import types
    except ImportError:
        print("[WARN] google-genai not installed; skipping AI parsing.")
        return None

    client = genai.Client(api_key=api_key)
    today_str = datetime.now(DHAKA_TZ).strftime("%Y-%m-%d")

    prompt = f"""You are an expert Bangladeshi engineering recruitment parser for Lineghat (লাইনঘাট).
Today's date in Bangladesh is {today_str}.
Analyze the attached notice/PDF from "{candidate['portal_name']}" (URL: {candidate['url']}).

First decide if this document is genuinely relevant to engineering graduates (AE, ME, EEE, CE, IPE, CSE, ChE) — either a job circular, trainee recruitment, internship, admit card, written exam schedule, or viva notice.
If NOT relevant (e.g., tender, transfer order, leave notice, non-technical office order), return {{"relevant": false}}.

If relevant, return ONLY valid JSON matching this exact schema:
{{
  "relevant": true,
  "title": "Concise English title",
  "title_bn": "Concise Bangla title",
  "org": "Full official organization name",
  "sector": "{candidate['sector']}",
  "disciplines": ["ME", "AE", "EEE"],
  "type": "circular" or "admit",
  "is_govt": {str(candidate['is_govt']).lower()},
  "is_fresher": true or false,
  "appeared_allowed": true or false,
  "has_bond": true or false,
  "bond_note": "Short note on bond or service rules",
  "pay_grade": "e.g., Grade-9 (BDT 22,000-53,060) or Competitive",
  "vacancies": 0,
  "age_max": 32,
  "age_cutoff": "YYYY-MM-DD",
  "deadline": "YYYY-MM-DDT17:00:00+06:00",
  "teletalk_code": "e.g. BPDB or empty string",
  "fee_bdt": 0,
  "apply_url": "Application or notice URL",
  "location": "Dhaka / Nationwide",
  "summary": "2-sentence crisp engineering summary",
  "requirements": ["Key requirement 1", "Key requirement 2"],
  "exam_pattern": "Expected exam format or center details if mentioned"
}}
Use only discipline codes from: ["AE", "ME", "EEE", "IPE", "CE", "CSE", "ChE", "ALL"].
If deadline is not explicitly given, estimate 14 days from {today_str} at 17:00:00+06:00."""

    contents = [prompt]

    if candidate["is_pdf"]:
        pdf_resp = safe_get(candidate["url"], timeout=30)
        if not pdf_resp or len(pdf_resp.content) > 15 * 1024 * 1024:
            return None
        contents.append(types.Part.from_bytes(data=pdf_resp.content, mime_type="application/pdf"))
    else:
        page_resp = safe_get(candidate["url"], timeout=20)
        page_text = ""
        if page_resp:
            soup = BeautifulSoup(page_resp.text, "lxml")
            page_text = " ".join(soup.get_text(" ", strip=True).split())[:8000]
        contents.append(f"Notice Title: {candidate['raw_title']}\n\nPage Text:\n{page_text}")

    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=contents,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
            ),
        )
        data = json.loads(response.text)
        if not isinstance(data, dict) or not data.get("relevant"):
            return None
        return data
    except Exception as exc:
        print(f"[WARN] Gemini parse failed for {candidate['url']}: {exc}")
        return None


def fallback_record(candidate: dict) -> dict:
    """Create a safe minimal notice record if GEMINI_API_KEY is not set."""
    now = datetime.now(DHAKA_TZ)
    deadline_dt = (now + timedelta(days=14)).strftime("%Y-%m-%dT17:00:00+06:00")
    return {
        "id": make_id(candidate["portal_name"], candidate["raw_title"], candidate["url"]),
        "title": candidate["raw_title"],
        "title_bn": candidate["raw_title"],
        "org": candidate["portal_name"],
        "sector": candidate["sector"],
        "disciplines": ["ME", "AE", "EEE", "CE", "IPE"],
        "type": candidate["type"],
        "is_govt": candidate["is_govt"],
        "is_fresher": True,
        "appeared_allowed": False,
        "has_bond": False,
        "bond_note": "Verify details in official circular",
        "pay_grade": "Per Official Notice",
        "vacancies": 0,
        "age_max": 32,
        "age_cutoff": now.strftime("%Y-%m-%d"),
        "deadline": deadline_dt,
        "published_at": now.strftime("%Y-%m-%d"),
        "teletalk_code": "",
        "fee_bdt": 0,
        "apply_url": candidate["url"],
        "source_url": candidate["url"],
        "location": "Bangladesh",
        "summary": f"Auto-detected engineering notice from {candidate['portal_name']}. Open official link to verify post list and deadlines.",
        "requirements": ["Open official notice link to inspect full eligibility criteria"],
        "exam_pattern": "Refer to agency notice board and Exam Dossiers tab.",
    }


def send_telegram_alerts(new_items: list[dict]) -> None:
    """Push newly discovered circulars to Telegram if secrets are configured."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id or not new_items:
        return

    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    for item in new_items[:10]:
        badge = "📢 ADMIT / EXAM" if item.get("type") == "admit" else "🆕 ENGINEERING CIRCULAR"
        disciplines = ", ".join(item.get("disciplines", ["ALL"]))
        deadline = str(item.get("deadline", ""))[:10]
        text = (
            f"<b>{badge} — লাইনঘাট</b>\n\n"
            f"<b>{item.get('title', 'New Notice')}</b>\n"
            f"🏛 {item.get('org', '')}\n"
            f"🎓 Disciplines: {disciplines}\n"
            f"💰 {item.get('pay_grade', 'Per Notice')}\n"
            f"⏳ Deadline: {deadline}\n\n"
            f"🔗 <a href=\"{item.get('apply_url', 'https://rogue-tinkerer.github.io/lineghat/')}\">Official Link</a> | "
            f"<a href=\"https://rogue-tinkerer.github.io/lineghat/#circular/{item.get('id', '')}\">View on Lineghat</a>"
        )
        try:
            requests.post(
                api_url,
                json={"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
                timeout=15,
            )
        except Exception as exc:
            print(f"[WARN] Telegram push failed: {exc}")


def load_existing() -> tuple[list[dict], set[str], set[str]]:
    if not CIRCULARS_FILE.exists():
        return [], set(), set()
    raw = json.loads(CIRCULARS_FILE.read_text(encoding="utf-8"))
    items = raw.get("circulars", []) if isinstance(raw, dict) else raw
    ids = {it.get("id", "") for it in items}
    urls = {it.get("source_url", "").strip().lower() for it in items if it.get("source_url")}
    urls.update({it.get("apply_url", "").strip().lower() for it in items if it.get("apply_url")})
    return items, ids, urls


def main() -> int:
    existing_items, seen_ids, seen_urls = load_existing()
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    now = datetime.now(DHAKA_TZ)
    newly_added = []

    print(f"[INFO] Starting Lineghat scrape at {now.isoformat()} (existing={len(existing_items)}, gemini={'ON' if api_key else 'OFF'})")

    for target in TARGETS:
        print(f"[INFO] Scanning {target['name']} ({target['url']})...")
        candidates = extract_candidates(target)
        for cand in candidates:
            norm_url = cand["url"].strip().lower()
            if norm_url in seen_urls:
                continue

            if api_key:
                parsed = parse_with_gemini(cand, api_key)
                if not parsed:
                    continue
                rec = {
                    "id": make_id(parsed.get("org", cand["portal_name"]), parsed.get("title", cand["raw_title"]), cand["url"]),
                    "title": parsed.get("title") or cand["raw_title"],
                    "title_bn": parsed.get("title_bn") or parsed.get("title") or cand["raw_title"],
                    "org": parsed.get("org") or cand["portal_name"],
                    "sector": parsed.get("sector") or cand["sector"],
                    "disciplines": parsed.get("disciplines") or ["ME", "AE", "EEE"],
                    "type": parsed.get("type") if parsed.get("type") in ("circular", "admit") else cand["type"],
                    "is_govt": bool(parsed.get("is_govt", cand["is_govt"])),
                    "is_fresher": bool(parsed.get("is_fresher", True)),
                    "appeared_allowed": bool(parsed.get("appeared_allowed", False)),
                    "has_bond": bool(parsed.get("has_bond", False)),
                    "bond_note": parsed.get("bond_note") or "Check official notice",
                    "pay_grade": parsed.get("pay_grade") or "Per Official Notice",
                    "vacancies": int(parsed.get("vacancies") or 0),
                    "age_max": int(parsed.get("age_max") or 32),
                    "age_cutoff": parsed.get("age_cutoff") or now.strftime("%Y-%m-%d"),
                    "deadline": parsed.get("deadline") or (now + timedelta(days=14)).strftime("%Y-%m-%dT17:00:00+06:00"),
                    "published_at": now.strftime("%Y-%m-%d"),
                    "teletalk_code": parsed.get("teletalk_code") or "",
                    "fee_bdt": int(parsed.get("fee_bdt") or 0),
                    "apply_url": parsed.get("apply_url") or cand["url"],
                    "source_url": cand["url"],
                    "location": parsed.get("location") or "Bangladesh",
                    "summary": parsed.get("summary") or cand["raw_title"],
                    "requirements": parsed.get("requirements") or ["Check official circular PDF for details"],
                    "exam_pattern": parsed.get("exam_pattern") or "Refer to Exam Dossiers tab.",
                }
            else:
                rec = fallback_record(cand)

            if rec["id"] in seen_ids:
                continue

            seen_ids.add(rec["id"])
            seen_urls.add(norm_url)
            newly_added.append(rec)
            print(f"[NEW] {rec['org']} — {rec['title']}")

    merged = newly_added + existing_items
    # Keep newest 120 items so JSON stays lightweight and instant to load
    merged = merged[:120]

    payload = {
        "updated_at": now.isoformat(timespec="seconds"),
        "source": "lineghat-github-actions",
        "circulars": merged,
    }

    CIRCULARS_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[DONE] Added {len(newly_added)} new circulars. Total stored: {len(merged)}.")

    if newly_added:
        send_telegram_alerts(newly_added)

    return 0


if __name__ == "__main__":
    sys.exit(main())
