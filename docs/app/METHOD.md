# How the FinSight app decides

The overview, backtest and paper mode all use the same code, `src/finsight/fleet/engine.py`. What you test is what you get.

## For each server

1. **Convert peaks to real amounts.** 40% of 8 CPUs is 3.2 CPUs. This makes days comparable even if the size changed.
2. **Find the recent high** over the last 35 days.
3. **Add growth.** Growth is the middle value of the changes between weekly highs. It counts only if there are at least three changes, most of them upward. One spike or one jump is not treated as growth. Falling demand is not projected.
4. **Choose the cheapest size that fits.** Expected peaks must stay within 70% CPU and 80% memory. SQL Server fills any memory it is given, so databases use page life expectancy instead of memory use. They also stay in the same family.
5. **Hold back.** Make no reduction with under 21 days of data, for under 10% saving, or within 28 days of another change. Adding capacity skips the last two checks. If memory is unknown, never reduce it.

## Backtest

On each review day a rule sees only data up to that day. Its changes start after the lead time. Each following day is then scored with what really happened:

- **Cost** is the real cost, scaled by the price ratio of the two sizes.
- **Short** means real demand would pass the limit on that size.

The comparison rules are deliberately simple. *Cost only* halves a server when average CPU is under 25%. *Capacity only* adds a size above 70% CPU or 80% memory and never shrinks. They show what each half of the data misses. They do not represent any product.

*Best possible* is the cheapest single size for each server that would never have been short. It needs the future, so it is a reference and not a goal.

## Paper mode

The same steps run forward on new data. Approved suggestions change a copy of your fleet. Each is credited with the difference between its size and the one it replaced, so the scorecard adds up to the total.

## Spikes and the forecast

These use the same engines as the sample site, on your linked cost data.

- **Spikes.** Each service's daily cost is compared with the middle value of the 21 days before it. It is flagged when it is far outside the usual variation (a robust score of 4 or more) and at least 10% higher. A lasting increase is flagged until it becomes the new normal, after about 11 days.
- **Likely reason.** FinSight compares the number of servers and then their sizes with the week before. If neither changed, it says the price or running hours did. This is a lead to follow, not proof.
- **Forecast.** A straight trend plus a weekly pattern, fitted to up to 111 days. The range shows how closely that fitted the past. It is not a guarantee, and it does not widen with distance.

## Answers

Each page's results are written out as short facts. A question is matched to them by shared words, plus a lift for facts on the same topic or about a service it names. If nothing matches, there is no answer. The facts are rebuilt for every question, so answers and pages always agree.

## What it cannot tell you

- **Savings are estimates.** Licences, storage and data transfer do not shrink with the server. Only the EC2 cost from the cost app is scaled.
- **Commitments limit savings.** Reducing use covered by a Savings Plan may not lower the bill. Enter your commitment in Settings.
- **A server at 100% CPU hides its true demand.** The first increase may not be enough. The next review corrects it.
- **Daily peaks are averages over short periods.** Very short spikes may not appear.
- **Page life is assumed to scale with memory.** Real databases vary, so check before reducing one.
- **CPUs of different generations are treated as equal** within a group.
- **Disk and network limits are not checked.**
- **Surprises are not predicted.** A jump in demand is handled at the next review, not before.
- **Past results do not guarantee future ones.**
