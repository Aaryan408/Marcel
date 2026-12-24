# PubTabNet table reading

Run 2026-12-23 22:59. Images 51 to 100 of the validation split, read as scanned pages. Made by `eval/table_test.py`.

| Measure | Result |
|---|---|
| Tables found | 48 of 50 |
| Same number of rows and columns | 38 of 50 |
| Numbers with the right value in the right row and column | 1158 of 1252 (92.5%) |
| Numbers with a wrong value in that place | 27 |
| Numbers with no single value in that place | 67 |
| Cells with exactly the right text | 2490 of 2970 (83.8%) |
| Tables with every number right | 33 of 50 |
| Tables with a wrong number that carried a warning about it | 13 of 17 |
| Tables with every number right that carried such a warning | 19 of 33 |

## Tables with a wrong or missing number

| Image | Right | Printed → read |
|---|---|---|
| 573003 | 23 of 36 | 35 → (empty); 83 → 5; 28 → 21222; 51 → (empty) |
| 723463 | 138 of 160 | 205 → 206; A1 → (empty); A2 → (empty); B2 → (empty) |
| 566196 | 36 of 38 | 30 → 010; 16 → (empty) |
| 683662 | 0 of 11 | 0.001 → (empty); 0.004 → (empty); 0.001 → (empty); 0.001 → (empty) |
| 730065 | 27 of 28 | p  2) → p2} |
| 664752 | 19 of 20 | 6 → 60 |
| 707628 | 27 of 28 | 2.2 → 22 |
| 724618 | 9 of 10 | 7 → 77 |
| 684582 | 28 of 32 | 1 → (empty); 1 → (empty); 1 → (empty); 9 → (empty) |
| 698176 | 13 of 16 | 23,562 → 23.562; 16,268 → 16.268; $26,382 → $26.382 |
| 722429 | 0 of 3 | S259 → (empty); S81 → (empty); S259 → (empty) |
| 562384 | 20 of 26 | 1 → (empty); 1011 → 10; 538 → 53; 1 → (empty) |
| 634445 | 96 of 102 | 25.7 → (empty); 27.8 → (empty); 21.5 → (empty); 26.3 → 25.7 26.3 |
| 564154 | 10 of 14 | 4 → 4m; 3 → (empty); 42 → 4 48; 43 → (empty) |
| 597425 | 66 of 72 | 3067 → 3067 264; 1.1 → 0.1; 0.9 → 0.4; 264 → (empty) |
| 581116 | 38 of 39 | 1 → (empty) |
| 722546 | 53 of 62 | 1 → (empty); 0 → (empty); 4 → (empty); 1 → (empty) |
