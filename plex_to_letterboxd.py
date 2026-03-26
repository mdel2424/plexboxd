#!/usr/bin/env python3
"""
plex_to_letterboxd.py
---------------------
Export your FULL Plex account watch history to a Letterboxd CSV.

Usage:
    python plex_to_letterboxd.py --token TOKEN --uuid UUID
    python plex_to_letterboxd.py --token TOKEN --uuid UUID --introspect
    python plex_to_letterboxd.py --token TOKEN --uuid UUID --debug

Requirements:
    pip install requests
"""

import argparse
import base64
import csv
import json
import sys
import time
from datetime import datetime, timezone

try:
    import requests
except ImportError:
    print("Error: requests is not installed. Run: pip install requests")
    sys.exit(1)


COMMUNITY_API = "https://community.plex.tv/api"
METADATA_API = "https://metadata.provider.plex.tv"
DEFAULT_CLIENT_ID = "plex-to-letterboxd"
PAGE_SIZE = 50


# ── GraphQL queries ───────────────────────────────────────────────────────────

# Primary query — use edges so each history item carries its own cursor.
# The cursor currently base64-decodes to "<unix_ms>:<activity_uuid>".
WATCH_HISTORY_QUERY = """
query GetWatchHistory($uuid: ID!, $first: PaginationInt!, $after: String) {
  user(id: $uuid) {
    watchHistory(first: $first, after: $after) {
      edges {
        cursor
        node {
          id
          metadataItem {
            __typename
            title
            year
            type
            guid
          }
        }
      }
      pageInfo {
        hasNextPage
        endCursor
      }
    }
  }
}
"""

# Fallback query — if edges are unavailable, still export title/year data.
# In that mode watched dates will likely be blank because the timestamp is
# encoded in the per-edge cursor rather than on the node itself.
WATCH_HISTORY_QUERY_SIMPLE = """
query GetWatchHistorySimple($uuid: ID!, $first: PaginationInt!, $after: String) {
  user(id: $uuid) {
    watchHistory(first: $first, after: $after) {
      nodes {
        id
        metadataItem {
          __typename
          title
          year
          type
          guid
        }
      }
      pageInfo {
        hasNextPage
        endCursor
      }
    }
  }
}
"""

# Introspection: discover what fields exist on the User type
INTROSPECT_USER_QUERY = """
query IntrospectUser {
  __type(name: "User") {
    fields {
      name
      type {
        name
        kind
        ofType { name kind }
      }
    }
  }
}
"""

# Introspection: discover what fields exist on the Activity / history nodes
INTROSPECT_ACTIVITY_QUERY = """
query IntrospectActivity {
  __type(name: "Activity") {
    fields {
      name
      type { name kind ofType { name kind } }
    }
  }
}
"""

INTROSPECT_SCHEMA_QUERY = """
query IntrospectSchema {
  __schema {
    queryType { name }
    types {
      name
      kind
    }
  }
}
"""


# ── Helpers ───────────────────────────────────────────────────────────────────

def make_headers(token: str, client_id: str) -> dict:
    return {
        "Accept": "*/*",
        "Content-Type": "application/json",
        "x-plex-token": token,
        "x-plex-client-identifier": client_id,
        "x-plex-platform": "Chrome",
        "x-plex-product": "Plex Web",
        "x-plex-version": "4.145.1",
    }


def gql_response(session, headers, query, variables=None, debug=False):
    """POST a GraphQL request and return (status_code, parsed_body)."""
    payload = {"query": query}
    if variables:
        payload["variables"] = variables

    if debug:
        print("\n── REQUEST ──────────────────────────────────")
        print(f"POST {COMMUNITY_API}")
        print(json.dumps(payload, indent=2)[:2000])

    try:
        resp = session.post(COMMUNITY_API, json=payload, headers=headers, timeout=30)
    except requests.RequestException as exc:
        return None, f"Network error contacting {COMMUNITY_API}: {exc}"

    try:
        body = resp.json()
    except Exception:
        body = resp.text

    if debug:
        print(f"\n── RESPONSE  status={resp.status_code} ──────────────────")
        print(json.dumps(body, indent=2)[:3000] if isinstance(body, dict) else str(body)[:3000])

    return resp.status_code, body


def print_response_error(status_code, body):
    if status_code is None:
        print("\nRequest to community.plex.tv failed before the server returned a response.")
        print(body)
        return

    print(f"\nHTTP {status_code} from community.plex.tv")
    print("Response body:")
    print(json.dumps(body, indent=2) if isinstance(body, dict) else body)
    if status_code == 401:
        print("\nAuthentication failed.")
        print("If you used placeholder values like YOUR_TOKEN or YOUR_UUID, replace them with real values.")
        print("If you used a real browser token, it may have expired; grab a fresh x-plex-token from DevTools.")


def gql(session, headers, query, variables=None, debug=False):
    """POST a GraphQL request. Returns parsed JSON. Prints debug info if requested."""
    status_code, body = gql_response(session, headers, query, variables, debug=debug)
    if status_code is None or not 200 <= status_code < 300:
        print_response_error(status_code, body)
        return None
    return body


def looks_like_placeholder(value: str, kind: str) -> bool:
    normalized = (value or "").strip()
    upper = normalized.upper()
    generic = {
        kind.upper(),
        f"YOUR_{kind.upper()}",
        f"<{kind.upper()}>",
        f"REPLACE_WITH_{kind.upper()}",
    }
    return (
        not normalized
        or upper in generic
        or upper.startswith("YOUR_")
        or upper.startswith("REPLACE_WITH_")
        or normalized.startswith("<")
        or normalized.endswith(">")
    )


def validate_runtime_args(token: str, uuid: str):
    if looks_like_placeholder(token, "token"):
        print("The --token value still looks like a placeholder.")
        print("Replace YOUR_TOKEN with the real x-plex-token copied from an authenticated Plex Web request.")
        sys.exit(2)
    if looks_like_placeholder(uuid, "uuid"):
        print("The --uuid value still looks like a placeholder.")
        print("Replace YOUR_UUID with the real user UUID from the watch-history GraphQL request payload.")
        sys.exit(2)


def parse_viewed_at(raw) -> str:
    if not raw:
        return ""
    try:
        if isinstance(raw, (int, float)):
            return (
                datetime.fromtimestamp(raw, tz=timezone.utc)
                .astimezone()
                .strftime("%Y-%m-%d")
            )
        return str(raw)[:10]
    except Exception:
        return ""


def parse_cursor_date(cursor: str) -> str:
    if not cursor:
        return ""
    try:
        decoded = base64.b64decode(cursor).decode("utf-8")
        timestamp_ms, _, _ = decoded.partition(":")
        return (
            datetime.fromtimestamp(int(timestamp_ms) / 1000, tz=timezone.utc)
            .astimezone()
            .strftime("%Y-%m-%d")
        )
    except Exception:
        return ""


def rating_key_from_guid(guid: str) -> str:
    if guid and "plex://" in guid:
        return guid.rstrip("/").split("/")[-1]
    return ""


def resolve_external_ids(session, headers, rating_key: str) -> tuple[str, str]:
    if not rating_key:
        return "", ""
    try:
        resp = session.get(
            f"{METADATA_API}/library/metadata/{rating_key}",
            headers={**headers, "Accept": "application/json"},
            timeout=20,
        )
        if not resp.ok:
            return "", ""
        guids = (
            resp.json()
                .get("MediaContainer", {})
                .get("Metadata", [{}])[0]
                .get("Guid", [])
        )
        imdb_id, tmdb_id = "", ""
        for g in guids:
            gid = g.get("id", "")
            if gid.startswith("imdb://"):
                imdb_id = gid[7:]
            elif gid.startswith("tmdb://"):
                tmdb_id = gid[7:]
        return imdb_id, tmdb_id
    except (requests.RequestException, ValueError):
        return "", ""


def graphql_errors(result) -> list[dict]:
    if isinstance(result, dict):
        return result.get("errors") or []
    return []


def select_history_query(session, headers, variables, debug):
    attempts = [
        ("edges", WATCH_HISTORY_QUERY),
        ("nodes", WATCH_HISTORY_QUERY_SIMPLE),
    ]
    last_status = None
    last_body = None

    for label, query in attempts:
        status_code, body = gql_response(session, headers, query, variables, debug=debug)
        if 200 <= (status_code or 0) < 300 and not graphql_errors(body):
            return label, query, body
        last_status = status_code
        last_body = body
        if debug:
            print(f"\nQuery variant '{label}' failed; trying next fallback.")

    print_response_error(last_status, last_body)
    if graphql_errors(last_body):
        print(f"\nGraphQL errors: {json.dumps(graphql_errors(last_body), indent=2)}")
    print("\nTip: Run with --introspect to discover the correct schema field names.")
    print("     Run with --debug to see the full request/response.")
    sys.exit(1)


def build_history_batch(history: dict) -> list[dict]:
    edges = history.get("edges") or []
    nodes = history.get("nodes") or []

    if edges:
        return [
            {
                "cursor": edge.get("cursor", ""),
                "node": edge.get("node") or {},
            }
            for edge in edges
            if edge
        ]

    return [{"cursor": "", "node": node or {}} for node in nodes]


# ── Introspection mode ────────────────────────────────────────────────────────

def run_introspection(token: str, client_id: str):
    """
    Query the GraphQL schema to discover available types and fields.
    Use this when the main query returns 400 to find the correct field names.
    """
    session = requests.Session()
    headers = make_headers(token, client_id)

    print("=" * 60)
    print("INTROSPECTION MODE — discovering schema")
    print("=" * 60)

    # 1. All top-level types
    print("\n[1] Querying all types in the schema...")
    result = gql(session, headers, INTROSPECT_SCHEMA_QUERY, debug=False)
    if result:
        types = result.get("data", {}).get("__schema", {}).get("types", [])
        object_types = [t["name"] for t in types if t["kind"] in ("OBJECT", "INTERFACE") and not t["name"].startswith("__")]
        print(f"    Found {len(object_types)} object/interface types:")
        print("    " + ", ".join(object_types))

    # 2. Fields on User
    print("\n[2] Fields on the 'User' type...")
    result = gql(session, headers, INTROSPECT_USER_QUERY, debug=False)
    if result:
        fields = result.get("data", {}).get("__type", {})
        if fields:
            print(json.dumps(fields, indent=2))
        else:
            print("    'User' type not found or no fields returned.")

    # 3. Fields on Activity
    print("\n[3] Fields on the 'Activity' type...")
    result = gql(session, headers, INTROSPECT_ACTIVITY_QUERY, debug=False)
    if result:
        fields = result.get("data", {}).get("__type", {})
        if fields:
            print(json.dumps(fields, indent=2))
        else:
            print("    'Activity' type not found — the node type may have a different name.")

    print("\n" + "=" * 60)
    print("Copy the field names above and report back so the query can be fixed.")
    print("=" * 60)


# ── Main fetch ────────────────────────────────────────────────────────────────

def fetch_all_history(token: str, uuid: str, client_id: str, debug: bool) -> list[dict]:
    session = requests.Session()
    headers = make_headers(token, client_id)

    print(f"Connecting to community.plex.tv  uuid={uuid}")

    all_entries = []
    cursor = None
    page = 0
    selected_query = None
    selected_label = None

    while True:
        page += 1
        variables = {"uuid": uuid, "first": PAGE_SIZE, "after": cursor}

        if selected_query is None:
            selected_label, selected_query, result = select_history_query(
                session, headers, variables, debug
            )
            if selected_label == "nodes":
                print("Edges are not available in this schema; watched dates may be blank.")
        else:
            result = gql(session, headers, selected_query, variables, debug=debug)
            if result is None:
                print("\nTip: Run with --introspect to discover the correct schema field names.")
                print("     Run with --debug to see the full request/response.")
                sys.exit(1)

            errors = graphql_errors(result)
            if errors:
                print(f"\nGraphQL errors: {json.dumps(errors, indent=2)}")
                print("\nTip: Run with --introspect to discover correct field names.")
                sys.exit(1)

        history = (
            result.get("data", {})
                  .get("user") or {}
        ).get("watchHistory") or {}

        if not history and page == 1:
            print("\nEmpty response — 'watchHistory' field not found in data.")
            print("Full response:")
            print(json.dumps(result, indent=2)[:2000])
            print("\nRun with --introspect to discover the correct field names.")
            sys.exit(1)

        page_info = history.get("pageInfo", {})
        batch = build_history_batch(history)

        print(f"  Page {page}: {len(batch)} items (total: {len(all_entries) + len(batch)})")
        all_entries.extend(batch)

        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")
        time.sleep(0.25)

    print(f"\nTotal items in cloud history: {len(all_entries)}")
    return all_entries


def classify_metadata_item(meta: dict) -> str:
    typename = str(meta.get("__typename", "") or "").lower()
    media_type = str(meta.get("type", "") or "").lower()
    combined = " ".join(part for part in (typename, media_type) if part)

    if "movie" in combined:
        return "movie"
    if any(marker in combined for marker in ("episode", "show", "season", "artist", "album", "track", "photo", "clip")):
        return "non_movie"
    return "unknown"


def process_to_rows(entries, token, client_id, resolve_ids, verbose):
    session = requests.Session()
    headers = make_headers(token, client_id)
    rows = []
    skipped_non_movies = 0
    skipped_other = 0
    rows_without_dates = 0

    for entry in entries:
        node = entry.get("node") or {}
        meta = node.get("metadataItem") or node.get("metaData") or {}
        media_kind = classify_metadata_item(meta)

        if media_kind == "non_movie":
            skipped_non_movies += 1
            continue
        if media_kind == "unknown":
            skipped_other += 1
            continue

        title = meta.get("title", "")
        if not title:
            skipped_other += 1
            continue

        year         = str(meta.get("year", "") or "")
        guid         = meta.get("guid", "") or ""
        rating_key   = meta.get("ratingKey", "") or rating_key_from_guid(guid)
        watched_date = parse_cursor_date(entry.get("cursor", "")) or parse_viewed_at(node.get("viewedAt"))
        if not watched_date:
            rows_without_dates += 1

        imdb_id, tmdb_id = "", ""
        if resolve_ids and rating_key:
            imdb_id, tmdb_id = resolve_external_ids(session, headers, rating_key)
            time.sleep(0.15)

        if verbose:
            print(f"  {title} ({year})  watched={watched_date}")

        rows.append({
            "Title":       title,
            "Year":        year,
            "imdbID":      imdb_id,
            "tmdbID":      tmdb_id,
            "WatchedDate": watched_date,
        })

    print(f"\nMovies exported : {len(rows)}")
    print(f"Non-movies      : {skipped_non_movies} (skipped)")
    if skipped_other:
        print(f"Other/unknown   : {skipped_other} (skipped)")
    if rows and rows_without_dates == len(rows):
        print("Watched dates   : unavailable in this schema fallback")

    return rows


def write_csv(rows, output_path):
    fieldnames = ["Title", "Year", "imdbID", "tmdbID", "WatchedDate"]
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)
    print(f"\nWritten: {output_path}  ({len(rows)} movies)")


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Export full Plex cloud watch history to a Letterboxd CSV.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--token", "-t", required=True, metavar="PLEX_TOKEN")
    parser.add_argument("--uuid", "-u", required=True, metavar="USER_UUID")
    parser.add_argument("--client-id", "-c", default=DEFAULT_CLIENT_ID)
    parser.add_argument("--output", "-o", default="letterboxd_import.csv")
    parser.add_argument("--resolve-ids", action="store_true", default=False,
        help="Look up IMDb/TMDB IDs per film (slower)")
    parser.add_argument("--verbose", "-v", action="store_true")
    parser.add_argument("--debug", action="store_true",
        help="Print full GraphQL request and response bodies")
    parser.add_argument("--introspect", action="store_true",
        help="Query the GraphQL schema to discover correct field names (run this if you get 400 errors)")
    args = parser.parse_args()

    validate_runtime_args(args.token, args.uuid)

    if args.introspect:
        run_introspection(args.token, args.client_id)
        return

    entries = fetch_all_history(args.token, args.uuid, args.client_id, args.debug)
    if not entries:
        print("No items returned.")
        sys.exit(0)

    rows = process_to_rows(entries, args.token, args.client_id, args.resolve_ids, args.verbose)
    if not rows:
        print("No movies found.")
        sys.exit(0)

    write_csv(rows, args.output)
    print("\nDone! Import at: https://letterboxd.com/import/")


if __name__ == "__main__":
    main()
