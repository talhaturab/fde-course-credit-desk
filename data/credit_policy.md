# Credit policy of the credit desk

This policy applies only to a folder that passed triage with the outcome `proceed`.
It says what the desk recommends to the person who signs off. The desk recommends;
a person approves. Today's date at the desk is 15 December 2026.

## Checks against outside records

Run both checks before any ratio. Each uses a system of record, never the folder.

1. **Company registry.** Look up the applicant's company registration number.
   - `company_not_active`: the registry has no record of the number, or the status
     is anything other than `active`. Recommend **decline**.
   - `incorporated_under_two_years`: the company was incorporated after
     15 December 2024. Recommend **refer**.
2. **Sanctions list.** Check two names, each on its own: the applicant company's
   name, exactly as on the application form, and the director who signed the form.
   - `sanctions_match`: either name is on the list. Recommend **decline**.
     A similar name is not a match: only what the list returns as listed counts.

## Ratios

Every ratio is worked out by code from the figures printed in the folder. Nobody
at the desk, person or model, works a ratio out by hand.

| Ratio | How it is worked out | Policy | Reason code when outside it |
| --- | --- | --- | --- |
| Current ratio | current assets ÷ trade creditors | at least 2.00 | `current_ratio_below_policy` |
| Gearing | bank loans ÷ net assets | at most 0.50 | `gearing_above_policy` |
| Interest cover | (profit before tax + interest payable) ÷ interest payable | at least 15.00 | `interest_cover_below_policy` |
| Limit to turnover | credit limit requested ÷ turnover × 100 | at most 3.00 percent | `limit_above_policy` |

Each ratio outside the policy is a reason to **refer** the folder to a senior analyst.

## The recommendation

Exactly one of these, with its reason codes:

1. **`decline`** if any decline reason applies. Give every decline reason that applies.
2. Otherwise **`refer`** if any refer reason applies. Give every refer reason that applies.
3. Otherwise **`approve`**. The list of reasons is empty.

A folder that did not pass triage gets no recommendation at all: it is sent back,
escalated or refused under the triage rules, and none of the checks above is run on it.
