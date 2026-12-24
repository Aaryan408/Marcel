# PubTabNet table reading

Run 2026-12-23 22:49. Images 151 to 200 of the validation split, read as scanned pages. Made by `eval/table_test.py`.

| Measure | Result |
|---|---|
| Tables found | 49 of 50 |
| Same number of rows and columns | 38 of 50 |
| Numbers with the right value in the right row and column | 862 of 999 (86.3%) |
| Numbers with a wrong value in that place | 11 |
| Numbers with no single value in that place | 126 |
| Cells with exactly the right text | 2529 of 3117 (81.1%) |
| Tables with every number right | 30 of 50 |
| Tables with a wrong number that carried a warning about it | 15 of 20 |
| Tables with every number right that carried such a warning | 18 of 30 |

## Tables with a wrong or missing number

| Image | Right | Printed → read |
|---|---|---|
| 670858 | 13 of 14 | 11 → =7 |
| 572176 | 16 of 21 | -0.12 → (empty); 0.07 → (empty); -0.06 → -0.12* -0.06; 1.0 → (empty) |
| 687323 | 10 of 23 | 1 → (empty); 6 → (empty); 7 → (empty); 8 → 8 9 |
| 728691 | 2 of 3 | 2.1 → 21 |
| 580537 | 4 of 5 | 50 → 8288 |
| 665325 | 13 of 14 | 1 → 一 |
| 706741 | 11 of 12 | 38 → (empty) |
| 610932 | 17 of 19 | 110 → 110 12; 12 → (empty) |
| 682312 | 11 of 54 | 44.2 → (empty); (13.0) → (empty); 46.6 → (empty); (13.3) → 46.6 (13.3) |
| 687975 | 232 of 259 | 8 → (empty); 6 → 8; 1.18 → 1.57; 1 → (empty) |
| 632616 | 18 of 23 | 1 → (empty); 1 → (empty); 1 → (empty); 1 → (empty) |
| 594647 | 0 of 5 | 1 → (empty); -5974.07 → (empty); ω = 0.0621 → (empty); 3 → (empty) |
| 681655 | 22 of 31 | 2628 → (empty); 2597 → 2597 3939; 3939 → (empty); 307 → (empty) |
| 700604 | 0 of 2 | 25 → (empty); 27 → (empty) |
| 586821 | 44 of 45 | 1 → (empty) |
| 591721 | 15 of 16 | 111 → I1I |
| 673298 | 31 of 32 | 4 → (empty) |
| 591389 | 11 of 12 | 5 → 6 |
| 579586 | 14 of 30 | 1 → (empty); 6 → 68; 2 → (empty); 3 → (empty) |
| 579436 | 30 of 31 | 0.6731 → (empty) |
