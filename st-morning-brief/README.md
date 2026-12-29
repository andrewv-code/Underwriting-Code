# S&T morning brief

A weekday email for sales & trading internship prep: overnight markets, a morning note, global macro, the
calendar, dated and attributed Street views, a lesson and a desk question.

| File | Purpose |
|---|---|
| `fetch_data.py` | Pulls levels (Yahoo Finance, FRED, US Treasury) and recent podcast episodes; prints JSON |
| `PLAYBOOK.md` | Sections, sourcing rules and checks. Edit this to change the email |
| `LESSONS.md` | The 60-lesson rotation |
| `test_fetch_data.py` | Offline parser tests |

A Claude scheduled task clones this branch each weekday, follows the playbook and sends the result, so pushed
edits apply to the next run. It needs network access to `query1.finance.yahoo.com`, `fred.stlouisfed.org`, `home.treasury.gov`,
`itunes.apple.com` and `feeds.megaphone.fm`, plus `www.morganstanley.com` and `www.goldmansachs.com` for episode pages.

Educational only; not investment advice.
