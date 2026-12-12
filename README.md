# The AI Five · Builder

A page that builds the daily "The AI Five" newsletter issue for Indie Founder: today's top 5 AI stories plus a Good News in AI section, ready to copy into Substack.

- `scripts/build_digest.py` fetches the AI news feeds, picks the top 5 (mixed across categories) and the good news, and writes `data/digest.json`.
- `.github/workflows/update.yml` runs it every 3 hours (or on demand from the Actions tab).
- `index.html` is the page: swap stories, write a one-line angle for each, copy the whole issue.

## Daily use

1. Open the page (https://israelsanchezdev.github.io/ai-five/).
2. Swap out any story you don't want. Add angles if you like.
3. Click **Copy for Substack**, open a new Substack post, paste. Copy the title and subtitle from the boxes at the top.

## Keeping a story out for good

Add a line to `data/exclude.txt` (edit it on github.com). Any story whose title matches is never picked.

## Optional: AI-written angles

In the repo: Settings > Secrets and variables > Actions > New repository secret, name `ANTHROPIC_API_KEY`. The update job will then write a one-line angle for each story and a subject hook. You can still edit them on the page.

## Notes

- Good-news feed URLs are not confirmed from a live run. If one is wrong, the page shows a yellow note naming it, and the rest keep working. Fix or remove it in `GOOD_FEEDS` in `scripts/build_digest.py`.
- Test the picking logic offline: `python scripts/build_digest.py --fixture tests/raw_fixture.json --out /tmp/test.json`. The good-news items in that fixture are fictional.
