# mass-hitster

A **Music Assistant (MASS)** plugin named **`hitster`**: scan a QR code with a
mobile device, map the QR payload to a song, and play that song **exactly once**
— a scan replaces whatever is playing, and nothing auto-continues afterwards.

Named after the *Hitster* party game, where QR codes on cards reveal songs.

## How it works

1. Open the plugin's scan page on a phone: `http://<your-mass>:8095/hitster/`
2. Point the camera at a QR code on a card. The page scans **continuously** —
   there are no buttons. When the QR code *changes*, the plugin acts.
3. The scanned string is an **opaque key** (e.g. `qrcode1`) looked up in the
   bundled mapping file `hitster/mapping.json`:

   ```json
   {
     "qrcode1": { "tidal": "12345", "spotify": "32424", "qobuz": "qobuzsongid" },
     "qrcode2": { "tidal": "67890", "spotify": "anotherspotifyid" }
   }
   ```

   Each key maps to per-provider-native **track ids**. You pick one **music
   provider instance** in the settings; its domain (e.g. `tidal`) selects which
   id is used, and its instance id resolves the concrete provider. You only ever
   need the provider's native track id — MA's URI format is uniform
   (`<instance>://track/<id>`), so no provider-specific URL knowledge is needed.
4. The track is played on the configured player queue with `QueueOption.REPLACE`
   — the previous queue is discarded, the song plays once, then playback stops.
   The next (different) code replaces it.
5. If the code is unchanged, unknown, or has no id for the selected provider,
   the current song **keeps playing** — scanning continues silently.

## Configuration (in the MASS UI → providers → Hitster)

- **Music provider instance** *(required)*: the provider instance whose ids are
  used (e.g. your `tidal` / `spotify` / `qobuz` instance).
- **Player**: which queue gets the playback (`__auto__` = currently-playing →
  paused → first active queue).
- **Mapping file**: edit `hitster/mapping.json` in this repo, then rebuild
  (`nix build` / `nix run .`) — it is bundled into the plugin.

## Status

✅ End-to-end verified in a headless dev environment: builds, injects into
nixpkgs MASS, the plugin loads, routes register, and the mapping/iteration
(scan → key → domain → id → `get_item_by_uri` → `play_media`) works. Live
playback (real provider + player) and the autoplay-stop behavior still need
confirmation on real hardware — see `TODO.md`.

## Development

Requires Nix with flakes enabled.

```sh
nix develop              # enter a shell with the injected package on PATH
nix run .                # start MASS (nixpkgs) with the hitster plugin injected
```

The flake starts from the nixpkgs `music-assistant` package and injects
`./hitster/` (code + `mapping.json`) into its providers directory via
`postInstall`.

Layout:

```
hitster/            the plugin (manifest.json, __init__.py, mapping.json)
scripts/            convert_mapping.py (source files -> merged mapping.json)
hitster-de*.json    raw source mappings (inputs to the converter)
flake.nix           dev shell + music-assistant package override
ARCHITECTURE.md     design + investigation findings
TODO.md             plan and open questions
AGENTS.md           rules for AI agents in this repo
```

## Notes

- Camera access needs a secure context: open the scan page over **HTTPS** (or
  `localhost`). The native `BarcodeDetector` API is currently Chrome/Edge only;
  Safari/Firefox would need a vendored `jsQR`.
- The scan endpoint is intentionally unauthenticated (a trusted home network is
  assumed); optionally add a shared secret later.

## Mapping file

`hitster/mapping.json` maps each QR-code string to per-provider native track
ids. It's generated from the raw Hitster data files (and merged) by the helper
script:

```sh
python scripts/convert_mapping.py            # all default source files -> hitster/mapping.json
python scripts/convert_mapping.py --input other.json --input more.json
python scripts/convert_mapping.py -h         # see options (--input/--output/--host)
```

Each source file's `matcher` field drives its QR key: the path prefix and digit
width are read from the regex, so `hitster-de.json` produces
`www.hitstergame.com/de/<5-digit>` and `hitster-de-guilty-pleasures.json`
produces `www.hitstergame.com/de/aaaa0015/<5-digit>`. The converter emits
`tidal`, `spotify`, `deezer`, `apple_music` and `ytmusic` ids (skipping
`amazonMusic`/`soundcloud`/`youtube`, which have no clean MASS mapping) and
merges all inputs into one file. Re-run it whenever a source file changes, then
`nix run .` to rebuild with the updated mapping.
