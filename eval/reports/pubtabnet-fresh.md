# PubTabNet table reading

Run 2026-12-23 22:54. Images 101 to 150 of the validation split, read as scanned pages. Made by `eval/table_test.py`.

| Measure | Result |
|---|---|
| Tables found | 49 of 50 |
| Same number of rows and columns | 41 of 50 |
| Numbers with the right value in the right row and column | 1297 of 1354 (95.8%) |
| Numbers with a wrong value in that place | 16 |
| Numbers with no single value in that place | 41 |
| Cells with exactly the right text | 2785 of 3280 (84.9%) |
| Tables with every number right | 36 of 50 |
| Tables with a wrong number that carried a warning about it | 10 of 14 |
| Tables with every number right that carried such a warning | 17 of 36 |

## Tables with a wrong or missing number

| Image | Right | Printed → read |
|---|---|---|
| 648452 | 12 of 24 | 1 → (empty); 2 → (empty); 3 → (empty); 4 → (empty) |
| 631375 | 90 of 94 | –6 → -8; –4 → (empty); –6 → (empty); –4 → (empty) |
| 706361 | 7 of 9 | 1 → (empty); 1 → (empty) |
| 638932 | 9 of 10 | 248329 → 248 |
| 700360 | 8 of 9 | S  1 → S, |
| 594291 | 143 of 146 | -4.8 → 4.8; -4.0 → 4.0; -2.1 → -21 |
| 549838 | 9 of 12 | <0.0001 → <0.000; <0.0001 → <0.000 1; <0.0001 → <0.000 1 |
| 675385 | 66 of 67 | 2.5 → 25 |
| 551879 | 158 of 160 | C1 → CI; C11 → CII |
| 564047 | 44 of 51 | 1 → 一; 61 → (empty); 4 → (empty); 5 → (empty) |
| 709220 | 138 of 140 | 1 → (empty); 1 → I |
| 713550 | 14 of 16 | 63 → 372; 82 → 824 54 42 |
| 630033 | 19 of 32 | 2 → (empty); 5 → 2; 50 → 55; 70 → 72 20 20 70 |
| 594032 | 38 of 42 | 1.69 → (empty); 1.79 → 1.69; 1.59 → 1.79 1.59; 2.61 → 261 |
