# লাইনঘাট (Lineghat)

**Bangladesh Engineering Fresher & Government Job Circular Hub** — styled in black woodcut ink on woven jute fabric.

**Live Site:** https://rogue-tinkerer.github.io/lineghat/

## Features
- **Live Circulars Feed:** Auto-syncs from `circulars.json` via GitHub Raw CDN with Asia/Dhaka (`+06:00`) countdowns, eligibility/bond badges, and a DOB Age Eligibility Checker.
- **Admit & Exam Radar:** Dedicated tracker for BUET/MIST/Teletalk written exam dates, admit cards, and seat plans.
- **Fresher Toolkit:**
  - Client-side **Teletalk Photo (300×300, ≤100 KB) & Signature (300×80, ≤60 KB) Resizer** with binary-search compression.
  - **72-Hour Teletalk `16222` SMS Payment Helper** with `.ics` reminder export.
- **My Tracker:** Personal application pipeline (`Saved → Applied → Fee Paid → Admit Card → Exam/Viva`) saved locally in the browser with `.ics` calendar export.
- **Exam Dossiers & Portals:** Written exam blueprints for major BD engineering recruiters + 20 official portals.
- **Automated 6-Hour Scraper:** GitHub Actions + `google-genai` (`gemini-2.5-flash`) extracts Bangla/English PDF & portal notices into `circulars.json` and pushes alerts to Telegram.

## Automation Setup (GitHub)
1. Go to **Settings → Actions → General → Workflow permissions**, enable **Read and write permissions**, and save.
2. Go to **Settings → Secrets and variables → Actions** and add:
   - `GEMINI_API_KEY` (free key from Google AI Studio)
   - `TELEGRAM_BOT_TOKEN` *(optional)*
   - `TELEGRAM_CHAT_ID` *(optional, e.g. `@lineghat_bd`)*
3. Open the **Actions** tab → **Lineghat Auto-Scraper** → **Run workflow** to trigger your first live scrape.
