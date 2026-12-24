# Healthcare AI Weekly

> [!tip] Navigation
> [[../CLAUDE|Content]]

Automated weekly newsletter pipeline that curates AI-in-healthcare news and delivers it as a card-based HTML email, a liquid glass deep-dive page on Vercel, and a LinkedIn seed file.

## Tech Stack

- **Frontend/Archive**: Next.js 16, React 19, Tailwind, shadcn/ui, MiniSearch
- **Pipeline**: Python (`pipeline/`) -- collector, curator, generator, distributor stages
- **Bulletin Monitor**: Multi-source breaking news monitor between weekly issues
- **Data**: Supabase (subscriber accounts), SQLite (`accounts.db`)
- **Hosting**: Vercel at https://healthcareaibrief.com
- **GitHub**: `gharrison015/healthcare-ai-weekly` (public)

## Key Paths

- `pipeline/` -- Full Python pipeline: collector, curator, generator, distributor, learning, bulletin
- `src/` -- Next.js archive site
- `content/` -- Newsletter issue data
- `scripts/` -- Build helpers (search index)

## Automation

- **Friday newsletter**: GitHub Actions (`.github/workflows/weekly-newsletter.yml`), Fridays 5am ET
- **Bulletin monitor**: GitHub Actions (`.github/workflows/bulletin-monitor.yml`), every 4 hours weekdays. The old cloud trigger is disabled.
- **QC**: every issue goes through the fact-check loop (`pipeline/qc/fact_check.py`) and the final gate (`pipeline/qc/gate.py`) before the send. A failure sends nothing and emails Greg.
- **Thursday rehearsal**: `.github/workflows/newsletter-rehearsal.yml` builds the full issue without sending; it emails Greg only if something breaks.
- **Tests**: `.github/workflows/tests.yml` on every code push

## Integration

Newsletter research seeds LinkedIn content via `linkedin_seed.py` in the pipeline.

## Test Email Policy

**Any test/preview email send MUST go to one of these two addresses only:**

- `gharrison@guidehouse.com` (Greg's work)
- `gharrison015@gmail.com` (Greg's personal)

Never test-send to any other address — even if it appears in the `subscribers`
table, even if the user asks verbally. Real subscribers (e.g. `mrunbeck@...`)
should never see a [TEST] email. The allowlist is enforced by
`.github/scripts/send_test_email.py`; if you add a new test path, replicate
the same allowlist check. The live Friday workflow (`weekly-newsletter.yml`)
is unaffected — it continues to email all active subscribers from Supabase.
