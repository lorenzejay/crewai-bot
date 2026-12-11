# Daily brief checklist

Runs once a day (config/bot.json → proactive.heartbeat.at). Report only what is new or
changed since yesterday's brief; if nothing is, reply HEARTBEAT_OK.
Keep queries narrow: scope GitHub searches to the repos in USER.md, use `per_page`
of 10-20, and only fetch full details for items you will actually report.

1. GitHub: pull requests where the user's review was requested since the last brief,
   or where the author answered the user's review.
2. GitHub: the user's own PRs that got approved, got changes requested, or started failing checks.
3. GitHub: failing checks on the default branch of the user's main repos.
4. Open loops in memory (notes tagged `todo`) that are now due or unblocked.
5. News: use Exa for the topics in USER.md and add a 3-bullet brief, only if there is something notable.

Before reporting an item, check memory_search for notes tagged `reported`. Skip it if it
was reported before and nothing about it changed. After sending, note each reported
item with memory_note (tag `reported`, include its number and current state).
Keep it to one short message: urgent items first, one line each, with links.
