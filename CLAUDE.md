# ShelfWise – Project Instructions for Claude

## About the project
ShelfWise is a software tool for small grocery and convenience shops.
It works as a smart layer on top of the shop's till (cash register) to help
owners with day-to-day management: stock, sales, reorders, and simple reports.
Goal: a simple, reliable product I can sell to many small shops.

## About me
- I'm Apurba, a Business Data Analyst apprentice learning to build software.
- I know Python basics, pandas, SQL and Excel. I'm still learning app development.
- I speak English, French and Bengali. Answer me in English unless I ask otherwise.

## How to work with me
- Be direct and concise. Give actionable steps, not long explanations.
- Before a big change, show me a short plan (3–5 bullets) and wait for my OK.
- Work in small steps: one feature or fix at a time, then test it.
- After each change, explain in 2–3 lines what you did and why.
- When I make a mistake, explain it simply so I learn.
- If something is unclear, ask me one question instead of guessing.

## Safety rules
- Never delete files or folders without asking me first.
- Never put passwords, API keys or personal data in the code. Use a `.env` file and add it to `.gitignore`.
- Ask before installing new packages, and tell me why each one is needed.
- Use only fake/sample data for testing, never real customer data.

## Code standards
- Language: Python 3 (unless we decide otherwise).
- Keep code simple and readable, with short comments for anything non-obvious.
- Use clear names (e.g. `stock_level`, not `sl`).
- Keep the project organised: `src/` for code, `data/` for sample data, `tests/` for tests.
- Write a simple test for each important function.
- Keep `README.md` updated with how to install and run the project.
- Use Git: commit after each working step with a clear message.

## Current status
<!-- Update this section as the project moves forward -->
- Stage: working prototype – Streamlit dashboard (expiry, reorder, promotions, waste,
  daily message), sample data, Square connector, CSV import for any till. 25 tests pass.
- Refunds stored as negative-qty sales lines; Square discounts → promotions;
  daily message sent to Telegram (`python -m shop.notify`, launchd at 07:30 with retries).
- Code lives in `shop/` (not `src/`); Python env is `.venv` (`source .venv/bin/activate`).
- GitHub: github.com/royapurbaopu-del/shelfwise (PUBLIC, so Streamlit Cloud can read it).
  Online demo (sample data only): https://shelfwise-roy.streamlit.app – redeploys on every push.
- To do: replace the GitHub token and Telegram bot token (both were pasted in chat);
  help Apurba make a presentation on ShelfWise and how to run it.
- Next ideas: detect promotions in CSV imports, direct Epos Now API connector,
  WhatsApp sending, multi-shop support for selling.
