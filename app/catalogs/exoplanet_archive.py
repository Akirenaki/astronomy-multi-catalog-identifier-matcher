"""Helpers for querying the NASA Exoplanet Archive."""

import logging
import re
import time

import httpx

logger = logging.getLogger(__name__)

_BATCH_SIZE = 40

_EXOPLANET_ARCHIVE_URL = "https://exoplanetarchive.ipac.caltech.edu/TAP/sync"

# Same allow-list as app.catalogs.simbad, including punctuation in real
# catalogue names such as GEN#, WDS ..., and [B10].
_ALLOWED_IDENTIFIER_CHARS = re.compile(r"^[A-Za-z0-9 +\-.'\"*#,\[\]]*$")


def _normalize_hostname(hostname: str) -> str:
    """Collapse whitespace differences between SIMBAD IDs and archive hostnames."""
    # SIMBAD can return "HD  10180" while NASA stores "HD 10180"; normalize
    # both sides so formatting alone cannot turn a known system into no match.
    return re.sub(r"\s+", " ", hostname).strip()


async def find_planets(alias_list: list[str]) -> tuple[list[dict], str | None, bool]:
    """Search the Exoplanet Archive for planets for a set of aliases."""
    if not alias_list:
        return [], None, False

    original_by_normalized: dict[str, str] = {}
    normalized_aliases: list[str] = []
    # Normalize for NASA matching, but keep SIMBAD's original spelling for the
    # matched-alias trail shown to users.
    for alias in alias_list:
        normalized_alias = _normalize_hostname(alias)
        if normalized_alias and normalized_alias not in original_by_normalized:
            original_by_normalized[normalized_alias] = alias
            normalized_aliases.append(normalized_alias)

    any_chunk_failed = any(
        not _ALLOWED_IDENTIFIER_CHARS.fullmatch(alias) for alias in normalized_aliases
    )
    # Keep successful rows even after an error, but never let a positive match
    # hide that another alias batch could not be checked.
    all_rows: list[dict] = []
    matched_alias: str | None = None
    for chunk_start in range(0, len(normalized_aliases), _BATCH_SIZE):
        chunk = normalized_aliases[chunk_start : chunk_start + _BATCH_SIZE]
        rows_by_hostname = await _query_hostnames(chunk)
        if rows_by_hostname is None:
            # Keep querying later batches, but do not claim the inventory is complete.
            any_chunk_failed = True
            continue

        # A SIMBAD object can use several NASA hostnames, and later batches
        # may contain additional planets, so collect every exact alias match.
        for alias in chunk:
            rows = rows_by_hostname.get(alias)
            if rows:
                if matched_alias is None:
                    matched_alias = original_by_normalized[alias]
                all_rows.extend(rows)

    deduplicated_rows: list[dict] = []
    seen_planets: set[str] = set()
    # Multiple aliases can return the same NASA planet; expose it only once.
    for row in all_rows:
        planet_name = row.get("pl_name") or row.get("PL_NAME")
        key = planet_name.strip().casefold()
        if key not in seen_planets:
            deduplicated_rows.append(row)
            seen_planets.add(key)

    return _rows_to_planets(deduplicated_rows), matched_alias, any_chunk_failed


async def _query_hostnames(aliases: list[str]) -> dict[str, list[dict]] | None:
    """Run one batched query for a chunk of aliases."""
    # Reject structurally hostile aliases before they're ever interpolated,
    # rather than failing the whole batch. Second layer of defense alongside
    # the quote-escaping below (TAP's doQuery sync endpoint doesn't offer
    # real bind parameters).
    safe_aliases = []
    seen_aliases: set[str] = set()
    for alias in aliases:
        normalized_alias = _normalize_hostname(alias)
        if _ALLOWED_IDENTIFIER_CHARS.fullmatch(normalized_alias):
            if normalized_alias not in seen_aliases:
                safe_aliases.append(normalized_alias)
                seen_aliases.add(normalized_alias)
        else:
            logger.warning(
                "Exoplanet Archive lookup skipped alias %r: contains disallowed characters",
                alias,
            )
    if not safe_aliases:
        return {}

    # Escape embedded single quotes.
    escaped = [alias.replace("'", "''") for alias in safe_aliases]
    in_clause = ", ".join(f"'{value}'" for value in escaped)
    # No TOP limit here because a chunk can include multiple planets.
    query = (
        "SELECT pl_name, pl_letter, pl_orbper, pl_rade, disc_year, discoverymethod, hostname "
        f"FROM pscomppars WHERE hostname IN ({in_clause})"
    )

    payload = {
        "request": "doQuery",
        "lang": "adql",
        "format": "json",
        "query": query,
    }

    started_at = time.perf_counter()
    try:
        # Use a short connect timeout so unreachable hosts fail quickly.
        timeout = httpx.Timeout(connect=5.0, read=20.0, write=10.0, pool=5.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                _EXOPLANET_ARCHIVE_URL,
                data=payload,
                headers={"Accept": "application/json"},
            )
            response.raise_for_status()
            # The Exoplanet Archive returns a bare JSON array of row objects.
            body = response.json()
            if not isinstance(body, list) or any(not isinstance(row, dict) for row in body):
                raise ValueError("Unexpected Exoplanet Archive response shape")
            rows = body
            for row in rows:
                hostname = row.get("hostname") or row.get("HOSTNAME")
                planet_name = row.get("pl_name") or row.get("PL_NAME")
                if not isinstance(hostname, str) or not hostname.strip():
                    raise ValueError("Exoplanet Archive row is missing hostname")
                if not isinstance(planet_name, str) or not planet_name.strip():
                    raise ValueError("Exoplanet Archive row is missing pl_name")
    except (httpx.HTTPError, ValueError):
        # Log chunk failures so they are distinguishable from genuine zero rows.
        logger.warning("Exoplanet Archive batched lookup failed for %d aliases", len(aliases), exc_info=True)
        return None
    finally:
        logger.info(
            "Exoplanet Archive stage: queried %d aliases in %.3fs",
            len(aliases),
            time.perf_counter() - started_at,
        )

    grouped: dict[str, list[dict]] = {}
    for row in rows:
        hostname = row.get("hostname") or row.get("HOSTNAME")
        grouped.setdefault(_normalize_hostname(hostname), []).append(row)
    return grouped


def _rows_to_planets(rows: list[dict]) -> list[dict]:
    """Convert raw Exoplanet Archive rows into the app's planet shape."""
    planets: list[dict] = []
    for row in rows:
        planets.append(
            {
                "pl_name": row.get("pl_name") or row.get("PL_NAME"),
                "pl_letter": row.get("pl_letter") or row.get("PL_LETTER"),
                "orbital_period_days": row.get("pl_orbper") or row.get("PL_ORBPER"),
                "planet_radius_earth": row.get("pl_rade") or row.get("PL_RADE"),
                "discovery_year": row.get("disc_year") or row.get("DISC_YEAR"),
                "discovery_method": row.get("discoverymethod") or row.get("DISCOVERYMETHOD"),
                "archive_hostname": row.get("hostname") or row.get("HOSTNAME"),
            }
        )
    return planets
