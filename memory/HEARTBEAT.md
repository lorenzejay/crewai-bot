# Heartbeat checklist

Run on every heartbeat. Report only what needs the user; otherwise reply HEARTBEAT_OK.
Keep queries narrow: scope GitHub searches to the repos in USER.md, use `per_page` of 10-20,
and only fetch full details for items you will actually report.

1. GitHub: pull requests where the user's review is requested, or that are approved but not merged for more than a day.
2. GitHub: new issues or mentions of the user since the last heartbeat (check memory_search for what you already reported).
3. GitHub: failing checks on the default branch of the user's main repos.
4. Open loops in memory (notes tagged `todo`) that are now due or unblocked.
5. Once a day, morning only: use Exa for news on the topics in USER.md and send a 3-bullet brief.

Never report the same thing twice: note what you reported with memory_note (tag `reported`).
