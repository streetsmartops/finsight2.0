# How to use the FinSight app

## Give the demo in 10 minutes

All demo data is simulated, and the page says so. Say it out loud too.

1. Select **Reset** at the top, so every demo starts the same way.
2. **Overview.** Start with the four numbers: current cost, what could be saved, what needs more capacity, and the net change.
3. Compare two services. `catalog-api` is larger than it needs to be. `checkout-web` is growing and reaches its limit in 9 days. A cost tool shows only the first. A capacity tool shows only the second.
4. **Ask.** Select "Will we run out of capacity next quarter?", then "Why did our bill go up?". Follow a numbered link to see where a number came from. Then ask something off topic, such as who won the cricket world cup. FinSight declines instead of inventing an answer.
5. **Spending.** The same spike is in the table. The servers, sizes and CPU did not change, so FinSight points to the price. A cost tool alone could not rule out demand.
6. **Backtest.** Select **Run backtest**. Read across the table:
   - Cost only is cheapest, and is short on capacity for 2,602 server-days.
   - Capacity only avoids shortages, and costs 16% more than today.
   - FinSight has the same few shortages as capacity only, and costs 25% less than today.
7. Point out **Best possible saving**. It is what perfect knowledge of the future would have saved, 27.9%.
8. **Paper mode.** Select **Approve all**, then **Next week** a few times. Approve new suggestions as they arrive.
9. Scroll to the **Scorecard**. It shows what each change was expected to save next to what it did save.
10. Be open about **Shortages caused**. Approve everything for the 60 days and it reaches 18. The `reporting` servers were shrunk, and then demand jumped without warning. FinSight grows them again at its next review. No forecast catches a surprise.

## Read the overview

| Status | Meaning |
|---|---|
| Short on capacity | Peaks are already past the limit |
| Running out | Expected to pass the limit within the forecast period |
| Larger than needed | A cheaper size still fits the expected peaks |
| Right size | No change is worth making |
| Not enough data | Fewer than 21 days of usage, or a size that is not in the catalog |

"Time to limit" assumes demand keeps growing as it has in recent weeks.

## Ask a question

Open **Ask**, type a question or choose an example. Good topics are total cost, savings, capacity, cost spikes, what changed, the spend forecast, backtest and paper results, or any service or team by name.

- Each numbered link leads to the source of that claim. Select its name to open the page the number came from.
- FinSight only answers from its own data. If nothing matches, it says so.
- It matches words, not meaning. If an answer misses the point, name the service or use a word from the list above.
- Run a backtest first if you want to ask what FinSight would have saved.

## Read the spending page

A **spike** is a day when a service cost at least 10% more than its normal level, and far outside its usual day-to-day variation. Days in a row are shown as one spike. The likely reason comes from comparing it with the week before:

| What changed | What it suggests |
|---|---|
| More servers | Something was scaled up or left running |
| Different sizes | A resize |
| Neither | The price or the running hours. Check your Savings Plans and Reserved Instances |

The **forecast** continues recent growth and the weekly pattern for 45 days. It does not know about planned changes.

## Run a backtest

1. Open **Backtest** and choose the dates. The suggested start leaves enough earlier history to learn from.
2. Select **Run backtest**.
3. Choose a rule under **Changes made** to see each change and why it was made.

A server-day is **short** when one server's peak passes its limit on one day. **Caused** counts days that were fine in reality but would have been short under that rule. Judge a rule on both cost and shortages, never on cost alone.

## Use paper mode

1. Open **Paper mode** and select **Start paper mode**. It copies the servers you run today.
2. Approve or decline each suggestion, or turn on **Approve automatically**.
3. Check back as new days arrive. Live mode scores a day after two days, when its cost has settled.

Approved changes start after the lead time in Settings. A suggestion you leave alone is withdrawn if it stops making sense.

**Start again** deletes the paper results. It keeps your cost and usage data.

## Change the rules

Open **Settings**. Suggestions change straight away. A saved backtest does not, so run it again to see the effect.

Lower the CPU target to save less and keep more room. Raise it to save more and accept more risk.

## Act on a suggestion

FinSight does not resize anything. Before your team makes a change in AWS, check:

- licences tied to the number of CPUs
- network and disk limits of the smaller size
- that software runs on the new processor family
- a time when a restart is acceptable
