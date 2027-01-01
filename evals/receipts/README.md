# Receipt eval fixtures

Synthetic Finnish grocery receipts (K-Market, S-Market, Lidl, Prisma). No real
personal data.

```
python3 scripts/eval_receipts.py
python3 scripts/eval_receipts.py --json evals/receipts/last_run.json
```

Scores merchant / date / total / item precision·recall·F1 / item price
accuracy against the heuristic parser. When Apple Vision is available (macOS),
also scores OCR similarity on the PNG fixtures.
