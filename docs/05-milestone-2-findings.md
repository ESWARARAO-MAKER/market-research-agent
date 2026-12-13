# 05 — Milestone 2 findings

What the first real runs against the model showed, and what was changed because of them.
Model `claude-opus-5-5`, effort `medium`. Costs are from the saved run records.

## First real run

"What did Glenmark announce this week?" worked on the first call: the model resolved the
company, called the announcements and news tools together, and gave a cited answer.
Prompt caching worked from the second call (3,794 of 6,297 input tokens came from the cache).

## Problems found, and the fix for each

| Problem seen in a real run | Cause | Fix |
|---|---|---|
| A question took 56 s, close to the 60 s limit | The news source (GDELT) was slow and failing; the tool waited through two 20 s timeouts | News uses one attempt and a 10 s timeout. After any failure the news source is not asked again for 5 minutes (a second `get_news` call in the same run took 3 ms). |
| The answer said Glenmark "made one filing this week" | Announcement history starts the day the sync job first ran, so older filings were invisible, and nothing told the model | The tool now says when its records start after the requested window, and tells the model not to claim completeness. |
| To cite "records start on 13 December", the model cited the one real filing | The citation rule demands a source for every dated sentence, and a limit on coverage had no source | Coverage limits and empty searches are now numbered, citable records ("this system"), and the prompt says to cite them and never to cite a real filing for something it does not say. |
| The model asked "which Reliance?" although `RELIANCE` is an exact symbol | `resolve_company` listed five similar names with no sign that one was exact | An exact symbol match is now labelled as such, with the others shown as lower-confidence. |
| A repaired answer said "I've left out details from my earlier answer" | The repair request showed the model its failed draft, and it referred to it | The repair request now says the user has not seen the earlier draft and forbids mentioning corrections. |

## Still open

- **News is effectively down.** GDELT answered HTTP 429 ("limit requests to one every 5
  seconds") even to a single isolated request, so this connection appears to be throttled.
  Every news question currently reports that the source failed. Options: wait and retest,
  or choose another news source. This is a design decision, not a code bug.
- **Citation repair is frequent.** About half of the answers needed the repair call, which
  adds 4 to 7 seconds and about one cent. The rule "a sentence with a digit needs a
  citation" is blunt. The evaluation (milestone 4) should measure how often repair is
  needed, and whether a smarter rule or a prompt change reduces it.
- **Citation support is unmeasured.** The check proves a cited id exists, not that the source
  says what the sentence claims. One example: the model explained what a "trispecific T-cell
  engager" is and cited the filing, which only names the drug. This is what the evaluation's
  citation-precision score is for.
- **Price history is short.** Only 8 trading days are stored, so "last month" questions get a
  partial answer (the model says so). Loading more days is one command (`mra sync prices --days 400`).
- **Scheduled syncs do not exist yet.** Announcements and prices are only as fresh as the last
  manual sync. Scheduling is part of milestone 6.

## Numbers so far

Eight real questions on one model setting. Not a benchmark: it shows the shape of the cost
and time, not the quality. Quality is measured in milestone 4.
