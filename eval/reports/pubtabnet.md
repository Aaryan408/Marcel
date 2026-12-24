# PubTabNet table reading

Run 2026-12-23 23:04. Images 1 to 50 of the validation split, read as scanned pages. Made by `eval/table_test.py`.

| Measure | Result |
|---|---|
| Tables found | 48 of 50 |
| Same number of rows and columns | 38 of 50 |
| Numbers with the right value in the right row and column | 701 of 744 (94.2%) |
| Numbers with a wrong value in that place | 4 |
| Numbers with no single value in that place | 39 |
| Cells with exactly the right text | 2133 of 2676 (79.7%) |
| Tables with every number right | 36 of 50 |
| Tables with a wrong number that carried a warning about it | 11 of 14 |
| Tables with every number right that carried such a warning | 18 of 36 |

## Tables with a wrong or missing number

| Image | Right | Printed → read |
|---|---|---|
| 592865 | 14 of 15 | 11 → II |
| 566468 | 0 of 1 | 0 → (empty) |
| 693183 | 0 of 6 | P < 0.05 → (empty); P > 0.05 → (empty); P > 0.05 → (empty); P > 0.05 → (empty) |
| 602980 | 2 of 4 | 1 → 一; 4 → (empty) |
| 642815 | 23 of 24 | 1 → 一 |
| 677385 | 26 of 35 | 19 → (empty); 14 → (empty); 19 → 14 19; 18 → 18 20 21 |
| 678100 | 4 of 6 | 86 → (empty); 4 → (empty) |
| 731135 | 39 of 45 | 1 → (empty); 2 → (empty); 3 → (empty); 4 → (empty) |
| 658456 | 70 of 72 | 2.5 → 25; 2.5 → 25 |
| 595591 | 12 of 13 | ,01 → ,01 -.31*** |
| 729453 | 40 of 46 | 1986 → 1996; 7 → (empty); 1 → (empty); 1 → (empty) |
| 705976 | 11 of 12 | 15 → (empty) |
| 686848 | 57 of 60 | 1 → (empty); 4 → (empty); 5 → (empty) |
| 642953 | 10 of 12 | 55 → (empty); 6 → (empty) |
