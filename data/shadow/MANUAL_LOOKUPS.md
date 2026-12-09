# Manual lookups (for Skylar)

These sources block automation (CAPTCHA or terms of use) or are paywalled, so the
pipeline does not touch them. Each lookup can upgrade one `unverified` claim in
`claims.json`. Record the source URL, date and the exact wording; store company
names only, no names of individual people.

| Claim | What to look up | Where | Cost |
|---|---|---|---|
| hyp-name | Is the Louisiana Venture registered as "Laidley LLC"? Formation date, registered agent | Delaware Division of Corporations entity search (icis.corp.delaware.gov); Louisiana Secretary of State business search | free |
| hyp-blueowl | Which company holds the other 80% of the Louisiana Venture | Blue Owl 10-Q/8-K or press release (search "Hyperion" / "Richland Parish"); also Meta 8-K exhibits around Oct 2025 | free |
| hyp-bond, hyp-bond-funds | Beignet Investor LLC bond: size, coupon, maturity, use of proceeds | Rating-agency press releases (S&P, Moody's, KBRA) are often free to read after sign-up; full reports are paid. Ask before buying anything | free tier / paid |
| hyp-bond | Liens securing the bond | Louisiana UCC search (Secretary of State) | small per-search fee |
| tx-name | Is the Texas Venture the El Paso "Sopaipilla" vehicle? | Texas Comptroller / Secretary of State entity search; El Paso Central Appraisal District property records | free |

When you confirm something, add a source row with `"level": "reported"` (the
company's own filing or release) or `"secondary"` (named press or rating report).
