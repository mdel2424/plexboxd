# Plex to Letterboxd

Export your Plex account-level cloud watch history to a Letterboxd import CSV.

## Quick Start

1. Install the dependency:

```bash
pip install requests
```

2. Get your Plex token and UUID:

- Open `https://app.plex.tv/`
- Press `F12`
- Open the `Network` tab
- Go to your profile -> `Watch History`
- Scroll a little so requests load
- Filter for `community.plex.tv`
- Open any `POST` request to `community.plex.tv/api`
- Copy `x-plex-token` from the request headers -> use this as `--token`
- Copy `"uuid"` from the request payload/body -> use this as `--uuid`

3. Export your history:

```bash
python plex_to_letterboxd.py --token YOUR_REAL_TOKEN --uuid YOUR_REAL_UUID
```

Optional:

```bash
python plex_to_letterboxd.py --token YOUR_REAL_TOKEN --uuid YOUR_REAL_UUID --resolve-ids
python plex_to_letterboxd.py --token YOUR_REAL_TOKEN --uuid YOUR_REAL_UUID --output my_plex_history.csv
python plex_to_letterboxd.py --token YOUR_REAL_TOKEN --uuid YOUR_REAL_UUID --debug
```

4. Import the CSV into Letterboxd:

`letterboxd_import.csv` is created by default. Import it here:

https://letterboxd.com/import/

## Notes

- The export uses Plex cloud watch history, not just the history stored on one local Plex server.
- Non-movie entries like TV episodes are skipped.
- If you get `401` or `Invalid token`, your Plex browser token likely expired. Grab a fresh one from DevTools.
- If Plex changes its private GraphQL schema, run with `--debug` to inspect the request and response.
