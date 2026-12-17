# Bug-fix bake-off results

How the benchmark works: `bakeoff/sample_app` is a small invoice app with 97 tests. 24 bugs are seeded into it (`bakeoff/mutations.py`), each with a user-style bug report (`bakeoff/bugs.py`). The original tests catch 17 of them, so only those 17 can be judged. A model gets one bug report and the buggy app and must fix it. The app's original tests decide the result, so editing tests cannot pass. "Broke other tests" counts fixes that made a passing test fail.

These are copies of the generated reports in `bakeoff-results/`, which is not committed. Numbers are as produced, not edited.

## 1. Screening: six free models, 3 bugs each (28 Oct 2026)

| Model | Runs | Fixed | Partial | Broke other tests | Not fixed | No change | Fix rate | Regression rate | Test added | Median seconds | Avg app lines changed | Tool errors |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| opencode/beam-free | 3 | 3 | 0 | 0 | 0 | 0 | 100% | 0% | 100% | 68 | 9.0 | 0 |
| opencode/deepseek-v4.1-flash-free | 3 | 2 | 0 | 0 | 1 | 0 | 67% | 0% | 100% | 90 | 15.0 | 0 |
| opencode/flint-40b-free | 3 | 2 | 0 | 0 | 1 | 0 | 67% | 0% | 100% | 438 | 3.3 | 0 |
| opencode/glm-5.3-flash-free | 3 | 2 | 0 | 1 | 0 | 0 | 67% | 33% | 100% | 101 | 12.0 | 0 |
| opencode/mimo-v2.6-flash-free | 2 | 2 | 0 | 0 | 0 | 0 | 100% | 0% | 100% | 455 | 3.0 | 1 |
| opencode/nemotron-3-ultra-free | 0 | - | - | - | - | - | - | - | - | - | - | 3 |

## By bug

| Bug | opencode/beam-free | opencode/deepseek-v4.1-flash-free | opencode/flint-40b-free | opencode/glm-5.3-flash-free | opencode/mimo-v2.6-flash-free | opencode/nemotron-3-ultra-free |
|---|---|---|---|---|---|---|
| M01 | fixed | fixed | fixed | fixed | fixed | error |
| M05 | fixed | no | no | fixed | fixed | error |
| M12 | fixed | fixed | fixed | broke | error | error |

Nemotron 3 Ultra hit tool errors on every run, so it has no score here.

## 2. Full run: beam-free on all 17 bugs (29 Oct 2026)

| Model | Runs | Fixed | Partial | Broke other tests | Not fixed | No change | Fix rate | Regression rate | Test added | Median seconds | Avg app lines changed | Tool errors |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| opencode/beam-free | 17 | 17 | 0 | 0 | 0 | 0 | 100% | 0% | 94% | 102 | 10.6 | 0 |

## By bug

| Bug | opencode/beam-free |
|---|---|
| M01 | fixed |
| M02 | fixed |
| M03 | fixed |
| M04 | fixed |
| M05 | fixed |
| M06 | fixed |
| M07 | fixed |
| M08 | - |
| M09 | fixed |
| M10 | fixed |
| M11 | fixed |
| M12 | fixed |
| M13 | fixed |
| M14 | - |
| M15 | fixed |
| M16 | fixed |
| M17 | fixed |
| M18 | fixed |
| M19 | - |
| M20 | - |
| M21 | fixed |
| M22 | - |
| M23 | - |
| M24 | - |


Skipped because the original tests do not catch them: M08, M14, M19, M20, M22, M23, M24

## 3. Screening: Nemotron 3.5 models, 2 bugs (16 Dec 2026)

| Model | Runs | Fixed | Partial | Broke other tests | Not fixed | No change | Fix rate | Regression rate | Test added | Median seconds | Avg app lines changed | Tool errors |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| opencode/nemotron-3.5-lightning-free | 2 | 1 | 0 | 0 | 1 | 0 | 50% | 0% | 100% | 256 | 6.0 | 0 |
| opencode/nemotron-3.5-super-vl-free | 2 | 2 | 0 | 0 | 0 | 0 | 100% | 0% | 100% | 187 | 11.0 | 0 |

## By bug

| Bug | opencode/nemotron-3.5-lightning-free | opencode/nemotron-3.5-super-vl-free |
|---|---|---|
| M01 | fixed | fixed |
| M05 | no | fixed |

## 4. Longer run: Nemotron 3.5 Super VL (16 Dec 2026)

| Model | Runs | Fixed | Partial | Broke other tests | Not fixed | No change | Fix rate | Regression rate | Test added | Median seconds | Avg app lines changed | Tool errors |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| opencode/nemotron-3.5-super-vl-free | 13 | 13 | 0 | 0 | 0 | 0 | 100% | 0% | 85% | 168 | 11.8 | 1 |

## By bug

| Bug | opencode/nemotron-3.5-super-vl-free |
|---|---|
| M01 | fixed / fixed / fixed |
| M02 | fixed / fixed / fixed |
| M03 | fixed / fixed / fixed |
| M04 | fixed / fixed / fixed |
| M05 | fixed |
| M06 | limit |

Bugs M01 to M04 were repeated three times each. The run stopped at M06 because the free usage limit was reached, so this is not a full 17-bug result.

## What this shows

- Beam is the only free model with a full 17-bug result: 17 of 17 fixed, no regressions, median 102 seconds.
- Nemotron 3.5 Super VL fixed every bug it reached, but has a result on only 5 bugs.
- Several models fixed most bugs but some broke other tests or made no change, which is why fix rate is always shown next to regression rate.
