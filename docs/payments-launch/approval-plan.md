# Basic paid launch approval checklist

Current base: `launch/paid-plans` (PR #18), never the retired payment branch.
Only Basic is offered: 9.99 USDC plus the unique quote suffix for 30 days.
Both Pro flags remain false. Agent Swift is not part of this deployment.

Use [the current release runbook](basic-launch-readiness.md). Before requesting
production approval, present the exact committed SHA, green complete tests,
a fresh 900-second private-database soak, packer receipt/preparation checks,
passed staging signup/payment/link/expiry/renewal evidence, verified Contabo
identity, DNS record, env manifest, database backup and ordered migration plan.
Any missing item is a blocker; do not treat a diagnostic or mocked payment as a
passed real payment. Do not deploy, edit DNS or run production migrations while
these gates are incomplete. Announcement approval is separate.
