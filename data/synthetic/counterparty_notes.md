# Counterparty notes (synthetic)

All names, accounts and incidents below are synthetic. No real counterparty data.

## FCM (futures commission merchant)
- The FCM withdrawal cutoff is 18:00 ET on business days. A withdrawal requested after 18:00 ET starts the next business day at 09:00 ET.
- The FCM sends one daily CSV statement in the evening (around 21:00 ET). Between statements, positions are nowcast from the live price; the maintenance requirement is held fixed until the next statement.
- The FCM is closed on weekends and US bank holidays. Gains made over a weekend cannot leave the FCM before Monday.
- Withdrawals above the auto-approve limit need a human approval from the risk desk before the cutoff.
- Synthetic FCM contact: Dana Whitfield, client service desk (synthetic).

## Bank (operating account) and wire desk
- The bank wire desk closes at 17:00 ET on business days. Wires requested after 17:00 ET go out the next business day.
- The bank to on-ramp wire was late twice last month (synthetic incidents: once 3 hours late, once confirmed only the next morning). Treat an unconfirmed wire past its ETA as stuck and chase it.
- Synthetic bank contact: Marcus Ortega, wire operations (synthetic).

## On-ramp (USD to USDC)
- The on-ramp only mints USDC during business hours, 09:00 to 17:00 ET, Monday to Friday. Nothing mints on weekends.
- Minted USDC lands in our Ethereum wallet (wallet_eth), then is bridged to Arbitrum.
- Synthetic on-ramp contact: Priya Raman, institutional desk (synthetic).

## Wallet (Arbitrum)
- Our USDC wallet on Arbitrum (wallet_arb) operates 24/7. Deposits to Venue A take about 25 minutes.
- The bridge from Ethereum to Arbitrum operates 24/7 and takes about 35 minutes.

## Venue A (crypto perpetuals venue)
- Venue A operates 24/7 and is read over a JSON API.
- Venue A uses 30x maintenance on ETH: maintenance margin is notional divided by 30.
- Venue A liquidates positions whose equity falls below maintenance margin; keep the policy buffer on top.

## Risk desk (escalation)
- Risk desk on-call lead: Jordan Avery (synthetic), backup: Sam Kowalski (synthetic).
- Escalate to the risk desk if an FCM withdrawal is not approved 60 minutes before the FCM cutoff.
