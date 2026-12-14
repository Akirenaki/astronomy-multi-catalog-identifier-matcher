# Taraka Sutra — Independent Scientific and Technical Verification

**Verification date:** 2026-12-14 (NASA retrievals at 08:48–08:51 UTC)

**Scope:** Initial audit was read-only. Follow-up fixes now cover all identified findings and were checked with focused/full tests, Alembic migration checks, and the running app/browser.
**Overall verdict:** **PASS (follow-up fixes verified)** — the HD 10180 omission, duplicate suffix, incomplete batch handling, malformed response handling, duplicate rows, stale fixture data, and missing host provenance have been addressed.

## Executive summary

The initial audit found a false-empty HD 10180 result and incomplete planet-inventory handling. After the fixes, the running app was exercised through its `/search` route in a browser against live SIMBAD and NASA services. The six current results matched the NASA benchmark counts: 51 Peg (1), TRAPPIST-1 (7), Kepler-90/KOI-351 (8), HD 10180 (6), primary 55 Cnc (5), and Betelgeuse (0).

The original main reliability concern was planetary-list completeness. The corrected lookup aggregates all matching aliases and batches, preserves partial positives while marking them incomplete, validates response shapes, and deduplicates results. Cache/UI/API handling now carries `planet_list_complete`; incomplete results receive a short TTL, are disclosed, and cannot replace a known-complete result. The result template renders `pl_name` once.

The follow-up also normalized hostname whitespace, corrected the 51 Peg source fixture, persisted NASA `hostname`, added database/client deduplication, and added an Alembic migration. All findings in the initial report now have corresponding fixes and regression coverage.

No evidence of companion contamination was found in the live 55 Cnc benchmark. The local SQLite database had no orphan or duplicate planet rows in its one-object snapshot; this small, expired local database is not evidence about production databases.

**Terminology clarification:** The initial six catalog comparisons called the Python `resolve_query()` function directly. They exercised live SIMBAD/NASA requests, but did **not** exercise the running FastAPI route, database/cache, or browser UI. After the user clarified that “live check” meant running the app, all six searches were also run through the shared local app in a browser; that end-to-end result is recorded below. Calling the initial direct calls “live app benchmarks” would have been imprecise.

## Architecture and data path

1. `/search` and `/api/resolve` call `get_or_resolve()` ([app/main.py](app/main.py), [app/cache.py](app/cache.py)).
2. `resolve_query()` normalizes the query, calls SIMBAD, orders the canonical ID before aliases, and strips only SIMBAD type prefixes ([app/resolver.py]).
3. `find_planets()` submits aliases to the NASA TAP `/TAP/sync` endpoint in chunks of 40 and selects `pl_name`, `pl_letter`, `pl_orbper`, `pl_rade`, `disc_year`, `discoverymethod`, and `hostname` from `pscomppars` ([app/catalogs/exoplanet_archive.py]).
4. The resolver returns `RESOLVED` when any planets are found; otherwise it returns `PARTIAL` and carries `planets_lookup_failed` ([app/resolver.py]).
5. `store_result()` persists the state, lookup-failure flag, identifiers, and planet fields; `ObjectRecord.to_dict()` serializes planets for the API ([app/cache.py], [app/models.py]).
6. `result.html` renders the state and planet table ([app/templates/result.html]).

This is identifier-based matching; no positional cross-match was observed in the reviewed path.

## Method and source of truth

The NASA Exoplanet Archive was queried directly at `https://exoplanetarchive.ipac.caltech.edu/TAP/sync` using the `pscomppars` table. The endpoint returned a bare JSON array. The live table response does not provide a stable catalogue-release identifier in the selected columns, so the retrieval timestamp is recorded instead of claiming a release version.

**Query 1 (21 rows):**

```sql
SELECT pl_name, pl_letter, pl_orbper, pl_rade, disc_year, discoverymethod, hostname
FROM pscomppars
WHERE hostname IN ('51 Peg', 'TRAPPIST-1', 'Kepler-90', 'HD 10180',
                   '55 Cnc', '55 Cnc B', 'Betelgeuse')
ORDER BY hostname, pl_name
```

**Query 2 (8 rows, to include the SIMBAD alias returned for Kepler-90):**

```sql
SELECT pl_name, pl_letter, pl_orbper, pl_rade, disc_year, discoverymethod, hostname
FROM pscomppars
WHERE hostname IN ('Kepler-90', 'KOI-351')
ORDER BY hostname, pl_name
```

**Retrieval time:** 2026-12-14 08:48:59 UTC for the direct resolver benchmarks and first query; Kepler-90 alias query at 08:49:56 UTC. Rejected-alias cross-check at 08:51:06 UTC returned zero rows.

The initial code-path benchmarks called `resolve_query()` directly for each input. Direct NASA rows below are the independent comparison. SIMBAD returned identities for all six inputs; its first two endpoints failed for each query, after which the configured fallback endpoint succeeded.

## Existing test-suite results

Command run before any repository edits:

```text
python -m pytest -q
247 passed, 1 skipped in 99.88s
```

The suite passes, but it does not establish cross-alias completeness. In particular, `tests/test_exoplanet_archive.py` contains a test that asserts a match in a later batch makes `lookup_failed` false even when an earlier batch failed. That test codifies the problematic interpretation described in TS-002. The existing suite also lacks cases that require all matching aliases and batches to contribute rows.

After all follow-up fixes:

```text
pytest -q
260 passed, 1 skipped in 96.93s
```

Focused regression tests passed separately: 120 passed. `alembic upgrade head` and `alembic check` succeeded against a fresh isolated SQLite database. A migration rehearsal with duplicate legacy planet rows left exactly one row after upgrade. The existing local `astronomy.db` already had the new columns and uniqueness constraint but its revision lagged; after confirming there were no duplicate planet groups, it was stamped to the matching head revision, and `alembic check` then reported no pending operations.

## Follow-up: running application in the shared browser

After the original report was written, the local app was exercised through the shared browser at `http://127.0.0.1:8000/search?q=...`, not by calling its Python resolver directly. These requests traversed the running `/search` route, `get_or_resolve()`, cache/database path, and `result.html`. The browser snapshots showed fresh “Resolved” timestamps around **2026-12-14 08:58–08:59 UTC**.

| Browser search | Rendered state and count | Directly observed UI result |
|---|---|---|
| `51 Peg` | `RESOLVED`, 1 planet | Row showed “51 Peg b b”, radius 14.1, period 4.2307966, year 1995, Radial Velocity |
| `TRAPPIST-1` | `RESOLVED`, 7 planets | All seven source rows displayed; every name had its letter repeated (for example “TRAPPIST-1 b b”) |
| `Kepler-90` | `RESOLVED`, 8 planets | Seven `KOI-351` rows plus `Kepler-90 i`; every displayed suffix was repeated |
| `HD 10180` | `PARTIAL`, 0 planets | Banner said no matching NASA entry was found; no planet table rendered, despite the six direct NASA source rows |
| `55 Cnc` | `RESOLVED`, 5 planets | Five primary-host rows displayed; no `55 Cnc B` rows appeared |
| `Betelgeuse` | `PARTIAL`, 0 planets | SIMBAD object shown as `* alf Ori`; zero planets shown |

This confirms the HD 10180 omission and duplicated suffix in the actual user-facing app, not just in direct function output or template inspection. The live browser page was also captured; its readable page snapshot is the basis for the rendered counts and labels above.

### Post-fix browser verification

The stale HD 10180 cache row was expired (only its `expires_at` was changed) to force the running app to resolve it again after the code update. The route returned `RESOLVED`, showed **6 planets**, and displayed `HD 10180 c`, `d`, `e`, `f`, `g`, and `h` once each. Their periods, radii, years, and methods matched the NASA rows above; null radii remained shown as em dashes. This post-fix browser request completed at approximately 2026-12-14 09:05 UTC.

The browser navigation initially exceeded its 10-second navigation wait, but the subsequent page read showed the completed result. The direct resolver call after the patch independently returned the same six rows.

### Full follow-up verification in the running app

After all inventory fixes, the updated app was started on `http://127.0.0.1:8001` with an isolated SQLite database upgraded to the latest Alembic revision. Each request traversed `/search`, the database/cache path, SIMBAD, NASA TAP, and `result.html`; browser snapshots showed:

| Browser search | Live result |
|---|---|
| `51 Peg` | RESOLVED, one row `51 Peg b` (not “51 Peg b b”); period 4.2307966 days and radius 14.1 Earth radii |
| `TRAPPIST-1` | RESOLVED, all seven planets b–h, each displayed once |
| `Kepler-90` | RESOLVED, all eight live NASA names (KOI-351 b–h and Kepler-90 i) |
| `HD 10180` | RESOLVED, all six planets c–h; unavailable radii remain em dashes |
| `55 Cnc` | RESOLVED, five primary-host planets; no `55 Cnc B` companion rows |
| `Betelgeuse` | PARTIAL, zero planets, successful no-match rather than a SIMBAD/NASA failure |

Server logs confirmed real SIMBAD and NASA HTTP requests. In particular, 51 Peg (48 aliases), 55 Cnc (56 expanded candidates), and Betelgeuse (50 candidates) issued multiple NASA requests, proving later batches were queried. The HD 10180 API response serialized `planet_list_complete: true` and `archive_hostname: "HD 10180"` for every returned planet.

To verify the incomplete-positive UI separately, the isolated test database was temporarily changed to mark HD 10180 incomplete while retaining its six rows. A fresh `/search` render showed the “Planet list may be incomplete” warning. This controlled UI-state check did not alter the actual catalog result; the repository database's migration revision was aligned separately after its schema was verified.

## Six initial live benchmark results (pre-fix)

| Input | SIMBAD result | Live NASA `pscomppars` inventory | Application result | Verdict |
|---|---|---|---|---|
| `51 Peg` | `*  51 Peg` | 1 row: `51 Peg b` | `RESOLVED`, 1 row; values match NASA | **PASS** |
| `TRAPPIST-1` | `TRAPPIST-1` | 7 rows, b–h | `RESOLVED`, 7 rows; values match NASA | **PASS** |
| `Kepler-90` | `Kepler-90`, alias `KOI-351` | 8 rows under `KOI-351`: `KOI-351 b`–`h` and `Kepler-90 i` | `RESOLVED`, 8 rows; values match those records | **PASS**, with naming discrepancy from the initial expected names |
| `HD 10180` | `HD  10180` | 6 rows under `HD 10180`: c–h | `PARTIAL`, zero rows, `planets_lookup_failed=false` | **FAIL** |
| `55 Cnc` | `* rho01 Cnc` | 5 primary-host rows; 2 separate `55 Cnc B` rows | `RESOLVED`, 5 primary-host rows; no B rows | **PASS**, no contamination observed |
| `Betelgeuse` | `* alf Ori` | 0 rows in the queried hostnames | `PARTIAL`, zero rows, `planets_lookup_failed=false` | **PASS** for this retrieval; distinct from SIMBAD failure |

### Field-by-field NASA records

The following tables list every NASA row in the benchmark systems. Columns reproduce the selected source fields; `—` is a null `pl_rade`, not an imputed value. For all rows returned by the app, the live app properties matched the corresponding NASA row. HD 10180 rows were not returned by the app.

**51 Peg** (`hostname=51 Peg`; app returned the one row):

| `pl_name` | `pl_letter` | `pl_orbper` (days) | `pl_rade` (Earth radii) | `disc_year` | `discoverymethod` |
|---|---:|---:|---:|---:|---|
| 51 Peg b | b | 4.2307966 | 14.1 | 1995 | Radial Velocity |

These live values agree with the video-essay values supplied in the task.

**TRAPPIST-1** (`hostname=TRAPPIST-1`; app returned all seven):

| `pl_name` | `pl_letter` | `pl_orbper` (days) | `pl_rade` (Earth radii) | `disc_year` | `discoverymethod` |
|---|---:|---:|---:|---:|---|
| TRAPPIST-1 b | b | 1.510826 | 1.116 | 2016 | Transit |
| TRAPPIST-1 c | c | 2.421937 | 1.097 | 2016 | Transit |
| TRAPPIST-1 d | d | 4.049219 | 0.788 | 2016 | Transit |
| TRAPPIST-1 e | e | 6.101013 | 0.92 | 2017 | Transit |
| TRAPPIST-1 f | f | 9.20754 | 1.045 | 2017 | Transit |
| TRAPPIST-1 g | g | 12.352446 | 1.129 | 2017 | Transit |
| TRAPPIST-1 h | h | 18.772866 | 0.755 | 2017 | Transit |

**Kepler-90 / KOI-351** (`hostname=KOI-351`; app selected alias `KOI-351` and returned all eight):

| `pl_name` | `pl_letter` | `pl_orbper` (days) | `pl_rade` (Earth radii) | `disc_year` | `discoverymethod` |
|---|---:|---:|---:|---:|---|
| KOI-351 b | b | 7.008151 | 1.31 | 2013 | Transit |
| KOI-351 c | c | 8.719375 | 1.19 | 2013 | Transit |
| KOI-351 d | d | 59.73667 | 2.87 | 2013 | Transit |
| KOI-351 e | e | 91.93913 | 2.66 | 2013 | Transit |
| KOI-351 f | f | 124.9144 | 2.88 | 2013 | Transit |
| KOI-351 g | g | 210.73514 | 7.718 | 2013 | Transit |
| KOI-351 h | h | 331.60296 | 11.252 | 2013 | Transit |
| Kepler-90 i | i | 14.44912 | 1.32 | 2017 | Transit |

The initial expected labels “Kepler-90 b” through “Kepler-90 h” differ from the live table’s `pl_name` values for b–h. The application uses the live NASA names, not the initial expected labels; this is a benchmark-label discrepancy, not evidence of an application data error.

**HD 10180** (`hostname=HD 10180`; NASA returned six rows; app returned none):

| `pl_name` | `pl_letter` | `pl_orbper` (days) | `pl_rade` (Earth radii) | `disc_year` | `discoverymethod` |
|---|---:|---:|---:|---:|---|
| HD 10180 c | c | 5.75969 | — | 2010 | Radial Velocity |
| HD 10180 d | d | 16.357 | — | 2010 | Radial Velocity |
| HD 10180 e | e | 49.748 | 5.39 | 2010 | Radial Velocity |
| HD 10180 f | f | 122.744 | 5.24 | 2010 | Radial Velocity |
| HD 10180 g | g | 604.67 | — | 2010 | Radial Velocity |
| HD 10180 h | h | 2205.0 | 9.4 | 2010 | Radial Velocity |

**55 Cnc primary** (`hostname=55 Cnc`; app returned all five):

| `pl_name` | `pl_letter` | `pl_orbper` (days) | `pl_rade` (Earth radii) | `disc_year` | `discoverymethod` |
|---|---:|---:|---:|---:|---|
| 55 Cnc b | b | 14.651552 | 13.9 | 1996 | Radial Velocity |
| 55 Cnc c | c | 44.3936 | 8.51 | 2004 | Radial Velocity |
| 55 Cnc d | d | 4799.0 | 13.0 | 2002 | Radial Velocity |
| 55 Cnc e | e | 0.7365474 | 1.875 | 2004 | Radial Velocity |
| 55 Cnc f | f | 260.58 | 7.59 | 2007 | Radial Velocity |

The independently queried companion rows were `55 Cnc B b` (period 6.7994 days, radius 1.69 Earth radii, 2025, Radial Velocity) and `55 Cnc B c` (33.747 days, 2.16 Earth radii, 2025, Radial Velocity). The app returned neither.

**Betelgeuse:** no rows were returned by the direct hostname query or by the app’s successful alias lookup. This is a confirmed empty result for the selected table and retrieval, not a failed SIMBAD lookup.

## Initial alias and batching completeness analysis

This section records the pre-fix behavior. Some identifiers containing `#`, commas, or brackets were skipped by the original allow-list.

Controlled offline tests against `find_planets()` reproduced the following:

| Scenario | Observed behavior | Assessment |
|---|---|---|
| NASA returns a valid empty array | `([], None, False)` | Correctly distinguishes an empty array from request failure |
| NASA request times out | `([], None, True)` | Correctly flags failure when no rows are found |
| NASA returns invalid JSON | `([], None, True)` | Correctly flags the parse failure |
| NASA returns a JSON object such as `{"error":"service unavailable"}` | `([], None, False)` | Incorrectly reports a successful empty lookup |
| NASA returns a list containing a non-row value | `AttributeError` escapes during hostname grouping | Unexpected response can fail the request rather than produce an explicit incomplete result |
| First 40-alias batch fails; later batch matches | Later planets returned with `lookup_failed=False` | Earlier failure is hidden; inventory may be incomplete |
| First batch matches; second batch contains additional planets | First result returned; second batch is not queried | Later planets are omitted |
| Two aliases in one response each have planet rows | Only the first alias’s rows are returned | Other matching alias rows are omitted |
| Same planet row is returned twice | Both copies are returned | Duplicate is not removed |

The table records findings from the initial implementation. Post-fix tests now cover valid empty arrays, objects, mixed arrays, malformed rows, transport failures, skipped hostile aliases, successful later batches, and positive-but-incomplete results. Unexpected shapes now produce an incomplete result instead of a confirmed zero, and incomplete positives carry explicit completeness metadata.

## Database and UI integrity

The initial repository `astronomy.db` snapshot was inspected read-only:

- 1 object, 46 identifier rows, 1 planet row, and 2 query aliases.
- 0 orphan planet rows and 0 duplicate `(object_id, pl_name)` groups in this snapshot.
- The stored 51 Peg row agrees with the live NASA properties.
- Its 14-day cache expiry was 2026-11-20, before the verification date; this is an expired local snapshot, not evidence that a fresh request was made by the web route during this audit.

The initial `PlanetRecord` schema did not store NASA `hostname` and had no uniqueness constraint on `(object_id, pl_name)`. Those omissions are fixed in the current model and migration; storage also deduplicates defensively, and serialization now preserves the archive host.

The initial result page appended `planet.pl_letter` to a complete `planet.pl_name`; it now renders the NASA name only.

For incomplete positives, the current resolver still returns `RESOLVED` when planets are found, but separately marks the inventory incomplete. That state is serialized and persisted, triggers a warning in the RESOLVED page, gets a short TTL, blocks AI summaries, and cannot overwrite a previously complete cached inventory.

## Issue register

The observed-behavior and reproduction bullets below document the initial audit. Each status and resolution records the current follow-up implementation and verification.

### TS-001 First matching alias truncates the inventory

- **Category:** Missing data
- **Severity:** High
- **Status:** Fixed and verified
- **Affected file(s):** `app/catalogs/exoplanet_archive.py:19-39`; `app/resolver.py:149-177`; `app/cache.py:405-418`; `app/templates/result.html:66-69`
- **Affected functionality:** NASA alias lookup, resolution state, persistence, and result-page disclosure.
- **Expected behaviour:** Query every relevant alias and every batch, aggregate all rows for the resolved object, deduplicate them, and disclose any incomplete inventory.
- **Actual behaviour:** `find_planets()` returns immediately on the first alias with rows. The later alias loop and later batches do not contribute. The resolver treats any non-empty return as `RESOLVED`, without a completeness indicator.
- **Evidence:** Controlled response with matching rows for two aliases returned only the first alias’s rows. A 41-alias case with a match in the first batch made no second-batch request even when that batch would contain another planet. The app’s 51 Peg and 55 Cnc live alias counts exceed 40, so the early-return path can leave batches unqueried. All controlled outputs are in “Alias and batching completeness analysis.”
- **Reproduction steps:** Mock two aliases in one batch with distinct host rows, or use 40 aliases plus a second-batch alias; assert all expected rows and that every batch is queried. Current code returns only first alias/batch data.
- **Scientific or technical impact:** A known planet can be omitted while the UI presents the remaining rows as the complete system. A `RESOLVED` cache result can then preserve that incomplete list for 14 days.
- **Recommended fix:** Accumulate rows across all aliases and successful batches; define the host-association policy explicitly; deduplicate by a stable NASA row identity (at minimum `pl_name` plus host); add and persist a `planet_list_complete`/incomplete status and display it.
- **Verification after fix:** Offline tests prove multiple aliases and later batches are aggregated, no duplicate planets remain, and any unqueried/failed batch marks the list incomplete through persistence, API serialization, cache, and UI.
- **Resolution:** `find_planets()` now requests every normalized alias batch and aggregates exact hostname matches. The resolver, persistence layer, API, cache, and UI carry the separate completeness value; incomplete positive results are warned about and retried on a short TTL.

### TS-002 A later match conceals an earlier batch failure

- **Category:** API handling
- **Severity:** High
- **Status:** Fixed and verified
- **Affected file(s):** `app/catalogs/exoplanet_archive.py:24-39`; `tests/test_exoplanet_archive.py:165-191`; `app/resolver.py:149-177`; `app/cache.py:71-91`
- **Affected functionality:** Partial retrieval reporting, cache lifetime, and the distinction between complete and incomplete positive results.
- **Expected behaviour:** Any failed batch must make the overall list incomplete, even if another batch returns planets.
- **Actual behaviour:** The failure is remembered in `any_chunk_failed`, but a later matching batch returns `(planets, alias, False)`. The existing test explicitly expects this `False` result.
- **Evidence:** Controlled mock with a failed first batch and one later successful row returned a planet and `lookup_failed=False`. The test suite’s `test_find_planets_lookup_failed_is_false_when_a_later_chunk_finds_a_match` asserts the same behavior. The result is then classified `RESOLVED`, so the PARTIAL failure banner and short retry TTL do not apply.
- **Reproduction steps:** Make the first 40-alias request raise and the following batch return one row; inspect the tuple, resolution state, and cache expiry.
- **Scientific or technical impact:** The returned positive inventory can be incomplete but is represented as a clean match and cached for 14 days.
- **Recommended fix:** Replace the single failure boolean’s current empty-result meaning with completeness metadata that is independent of whether any rows were found. Change the test to require incomplete status when any required batch fails.
- **Verification after fix:** A failed batch plus successful later batch returns its known rows while marking the inventory incomplete, and the incomplete state survives database persistence, API output, cache, and page rendering.
- **Resolution:** Updated the old expectation: a later successful match no longer clears the earlier batch failure. Positive results remain available, but are marked incomplete, given a short TTL, protected from replacing a complete cache entry, and shown with a warning.

### TS-003 Unexpected NASA JSON shapes are misclassified or crash

- **Category:** Parsing
- **Severity:** Medium
- **Status:** Fixed and verified
- **Affected file(s):** `app/catalogs/exoplanet_archive.py:86-106`
- **Affected functionality:** NASA response validation and distinction between zero matches and service/protocol failure.
- **Expected behaviour:** Accept the documented bare array of row objects; classify malformed or unexpected structures as retrieval failures, not confirmed empty results.
- **Actual behaviour:** A top-level JSON object is converted to `[]` and returned as a successful no-match. A JSON list containing a non-dictionary row reaches `row.get()` outside the guarded block and raises `AttributeError`.
- **Evidence:** Controlled `{"error":"service unavailable"}` response produced `([], None, False)`; `["bad row"]` raised `AttributeError`. By contrast, invalid JSON correctly produced `lookup_failed=True`.
- **Reproduction steps:** Mock `response.json()` with each of those two unexpected structures and call `find_planets(["A"])`.
- **Scientific or technical impact:** An API error can be presented as a confirmed zero-planet result; a malformed row can turn an otherwise recoverable lookup into an unhandled request failure.
- **Recommended fix:** Validate top-level and per-row types explicitly. Raise or return a typed retrieval error for unexpected shapes, and propagate it as incomplete status.
- **Verification after fix:** Tests cover bare arrays, empty arrays, objects, nulls, mixed arrays, malformed JSON, and HTTP failures; only a valid empty array reports a confirmed empty list.
- **Resolution:** The TAP response is validated as a list of row dictionaries with non-empty planet and hostname fields. Malformed structures and HTTP errors produce an incomplete result instead of an empty success or uncaught parsing error.

### TS-004 HD 10180 aliases fail exact hostname matching

- **Category:** Missing data
- **Severity:** High
- **Status:** Fixed and verified
- **Affected file(s):** `app/catalogs/simbad.py:159-160`; `app/resolver.py:122-141`; `app/catalogs/exoplanet_archive.py:33-37, 100-105`
- **Affected functionality:** Matching SIMBAD aliases to NASA hostnames.
- **Expected behaviour:** Equivalent whitespace formatting in catalog identifiers should not prevent a match, while still keeping distinct objects separate.
- **Actual behaviour:** SIMBAD returns main ID and alias `HD  10180` (two spaces); NASA’s rows use hostname `HD 10180` (one space). Alias matching is exact and the resolver strips only object-type prefixes. The app returns no planets and `planets_lookup_failed=False`.
- **Evidence:** Live SIMBAD result was `main_id="HD  10180"` and included alias `"HD  10180"`. The live NASA query returned six `HD 10180` rows (c–h). Calling `find_planets()` with the live SIMBAD alias set returned no rows, no matched alias, and no failure. The app result was `PARTIAL` with zero planets.
- **Reproduction steps:** Search `HD 10180`; compare the exact SIMBAD aliases to the NASA `hostname` field and inspect the app’s result.
- **Scientific or technical impact:** The complete six-planet system is omitted despite successful calls to both catalogues.
- **Recommended fix:** Normalize repeated/leading/trailing whitespace consistently for identifier equality and query values, while preserving the original values for display and traceability. Add a regression test with these exact source strings.
- **Verification after fix:** `HD 10180` resolves to the six current NASA rows with their exact properties and state indicates successful planet retrieval.
- **Resolution:** Fixed by normalizing repeated hostname whitespace in both submitted aliases and returned hostnames. The new regression test passed, and the live app now renders all six HD 10180 planets as `RESOLVED`.

### TS-005 Duplicate NASA rows are retained and persisted

- **Category:** Duplicate data
- **Severity:** Medium
- **Status:** Fixed and verified
- **Affected file(s):** `app/catalogs/exoplanet_archive.py:100-123`; `app/models.py:123-136`; `app/cache.py:405-418`
- **Affected functionality:** Planet row conversion, database persistence, and UI counts.
- **Expected behaviour:** Each NASA planet appears once per resolved host, even if duplicate rows are received through a response or multiple aliases.
- **Actual behaviour:** `_rows_to_planets()` appends every input row without deduplication. `PlanetRecord` has no uniqueness constraint on object and planet name, and `store_result()` inserts every returned item.
- **Evidence:** A controlled response containing the same `A b` row twice returned two identical planet dictionaries. The local database currently has no duplicate names, but its schema does not prevent this condition.
- **Reproduction steps:** Return two identical row objects for one hostname from the mocked TAP response and call `find_planets()`.
- **Scientific or technical impact:** Duplicates inflate system counts and can be stored and displayed as separate planets.
- **Recommended fix:** Deduplicate after aggregating rows using a stable key that includes the canonical host association and `pl_name`; consider a database uniqueness constraint if consistent with the data model.
- **Verification after fix:** Duplicate rows from one response and across aliases yield exactly one persisted/displayed planet and the count matches the distinct source records.
- **Resolution:** Duplicate planet names are removed after aggregation and again before persistence; the database now has `UNIQUE (object_id, pl_name)`. The migration removes existing exact duplicates before installing the constraint.

### TS-006 Planet suffix is duplicated in the result table

- **Category:** UI
- **Severity:** Low
- **Status:** Fixed and verified
- **Affected file(s):** `app/templates/result.html:213-215`
- **Affected functionality:** Displayed planet name.
- **Expected behaviour:** Render the complete NASA `pl_name` once.
- **Actual behaviour:** The template renders `planet.pl_name` and then appends `planet.pl_letter`. NASA names such as `51 Peg b` already contain that letter, so the result is “51 Peg b b.”
- **Evidence:** The live 51 Peg row has `pl_name="51 Peg b"` and `pl_letter="b"`; the template concatenates both fields. The same applies to the other returned benchmark planets.
- **Reproduction steps:** Render a planet row with name `51 Peg b` and letter `b`.
- **Scientific or technical impact:** Misleading, visibly incorrect display of the official planet name.
- **Recommended fix:** Render `pl_name` alone, or append `pl_letter` only when it is not already the final component of the name.
- **Verification after fix:** Render the six benchmark systems and confirm every displayed name appears once with no duplicate suffix.
- **Resolution:** Fixed by rendering `pl_name` alone. The post-fix HD 10180 browser result showed all six complete names once each.

### TS-007 51 Peg unit-test fixture has stale scientific values

- **Category:** Documentation
- **Severity:** Low
- **Status:** Fixed and verified
- **Affected file(s):** `tests/test_exoplanet_archive.py:50-62`
- **Affected functionality:** Scientific fidelity of the test fixture.
- **Expected behaviour:** Example source rows used as “realistic” fixtures should match the recorded NASA data, and the test should validate the relevant returned fields.
- **Actual behaviour:** The fixture gives `pl_orbper=4.230785` and `pl_rade=1.9`; live `pscomppars` returned 4.2307966 days and 14.1 Earth radii for 51 Peg b. The test does not assert the radius.
- **Evidence:** Direct NASA row for 51 Peg b, retrieved 2026-12-14, is shown in the benchmark table above.
- **Reproduction steps:** Compare the fixture at the cited lines with the direct `pscomppars` row.
- **Scientific or technical impact:** A test described as realistic can normalize or conceal incorrect scientific values and does not check all selected properties.
- **Recommended fix:** Update the fixture to the retrieved source values and assert each mapped field, including nullable fields.
- **Verification after fix:** The focused archive test suite passes with values matching the cited NASA record.
- **Resolution:** The fixture now uses the verified 4.2307966-day period and 14.1-Earth-radius value and asserts the mapped radius, discovery method, year, and source host.

### TS-008 NASA host provenance is discarded before persistence

- **Category:** Other
- **Severity:** Informational
- **Status:** Fixed and verified
- **Affected file(s):** `app/catalogs/exoplanet_archive.py:109-123`; `app/models.py:123-145`; `app/cache.py:405-418`
- **Affected functionality:** Auditing host association after a lookup has been cached.
- **Expected behaviour:** Preserve enough source provenance to independently inspect which NASA hostname supported each planet-to-star association.
- **Actual behaviour:** The NASA `hostname` is used to group rows, then omitted from the planet dictionary and `PlanetRecord`. The object keeps identifiers and a resolved-via trail, but no per-planet NASA hostname or table-retrieval version.
- **Evidence:** The direct NASA query selects `hostname`; `_rows_to_planets()` returns only the six requested planet properties; `PlanetRecord` stores those properties but no hostname.
- **Reproduction steps:** Inspect a persisted planet row and its serialized API representation; neither includes its NASA hostname.
- **Scientific or technical impact:** A cached row cannot later be independently audited for the exact catalogue host association or catalogue snapshot. No wrong association was demonstrated in the live benchmarks.
- **Recommended fix:** Consider storing the matched NASA hostname and retrieval timestamp/table identifier as provenance, without treating that as a substitute for robust host validation.
- **Verification after fix:** Cached/API results retain the source hostname so a reviewer can trace each planet row to the host association in the NASA response.
- **Resolution:** NASA `hostname` now flows from TAP rows through `PlanetRecord` and its serializer. The live `/api/resolve` response included the `archive_hostname` for each HD 10180 planet.

## Follow-up fixes applied

1. Aggregate all matching aliases and batches; mark incomplete positives separately, disclose them, retry quickly, and protect a complete cache from downgrade.
2. Normalize hostname whitespace and allow common identifier punctuation; skipped hostile identifiers mark the inventory incomplete.
3. Validate NASA response and row shapes; malformed data and HTTP failures cannot masquerade as confirmed empty results.
4. Deduplicate after lookup and before persistence; enforce uniqueness in the database with a safe migration.
5. Render complete NASA planet names once and correct the 51 Peg source fixture.
6. Preserve NASA hostname provenance through the database and API serializer.

## Verification checklist after fixes

- [x] `find_planets()` sends every required alias batch even after finding planets.
- [x] Rows from distinct matching aliases are combined only for exact hostname matches; companion hosts remain excluded.
- [x] Duplicate `pl_name` rows are removed before persistence and constrained in the database.
- [x] Any failed required batch marks the inventory incomplete, even if another batch returned planets.
- [x] A valid empty JSON array is distinct from HTTP failure, timeout, malformed JSON, object envelopes, and malformed row arrays.
- [x] `HD 10180` returns c, d, e, f, g, h with exact live source properties; null radii remain null.
- [x] 51 Peg, TRAPPIST-1, Kepler-90/KOI-351, and primary 55 Cnc match all current `pscomppars` records; 55 Cnc B planets are not attributed to the primary.
- [x] Betelgeuse’s successful empty result remains distinct from failed SIMBAD or NASA calls.
- [x] Incomplete lists are not displayed as complete; cache TTL/retry behavior reflects completeness and a later successful retrieval can refresh them.
- [x] The result page renders the full planet name once; the post-fix HD 10180 page preserved null radii as missing.
- [x] `PlanetRecord` and API serialization retain per-row source host provenance.
- [x] Re-run the focused failure/batching tests and full suite; run and inspect all six live app searches in the browser.

## Final verdict

The initial implementation failed the central question, but the follow-up now resolves the six-row HD 10180 system correctly and discloses incomplete positive results. The remaining identified findings are fixed, covered by regression tests, and verified through the running app/browser; the final verdict is **PASS** for the audited behavior.
