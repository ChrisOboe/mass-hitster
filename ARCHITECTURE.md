# ARCHITECTURE — mass-hitster

Design decisions and investigation findings for the `hitster` Music Assistant
plugin. All statements below were verified against the MASS server source
(commit: dev branch, cloned 2026-08-30) and the nixpkgs package.

## System overview

```
┌──────────────┐  scan QR   ┌─────────────────────────────────────────┐
│ Mobile device│ ─────────► │ MA server webserver (port 8095)          │
│ (MA frontend │  camera +  │   └── hitster plugin                     │
│  or direct   │  decoder   │         ├── dynamic routes:              │
│  scan page)  │            │         │   /hitster/scan (HTML+JS page) │
└──────────────┘            │         │   /hitster/api/*  (JSON)       │
                            │         ├── resolver: string → Track     │
                            │         └── play: player_queues.play_media
                            │               (option=REPLACE)           │
                            └─────────────────────────────────────────┘
```

## Key findings

### 1. Plugin type: `plugin` (not `music`)

`hitster` does not provide music itself — it orchestrates playback through
existing providers. The manifest `"type": "plugin"`, base class
`music_assistant.models.plugin.PluginProvider` (verified in
`music_assistant/models/plugin.py` and `providers/_demo_plugin_provider`).

### 2. Provider loading

Providers are discovered by scanning the filesystem folder
`music_assistant/providers/<domain>` for `manifest.json`
(`mass.py:1448-1483`, `PROVIDERS_PATH`). → For the nix dev environment we
inject our folder into the nixpkgs package's providers dir (see §7).

### 3. Serving the scanner page: `register_dynamic_route`

Plugins can register HTTP routes **on the main MA webserver** (same origin/port
as the MA frontend) via:

```python
self.mass.webserver.register_dynamic_route(path, handler, method="GET")
```

(`controllers/webserver/controller.py:183-185`,
`helpers/webserver.py:189-209`). Precedent: `providers/apple_music/setup_flow.py`
serves `index.html`/`index.css`/`index.js` for the Apple Music auth page.
Unregister handles are stored and released in `unload()`.

This is the mechanism for the hitster scan page — a self-contained HTML page
with a camera JS decoder (no separate webserver/port needed; precedent for a
separate `helpers.webserver.Webserver` instance exists — ariacast, msx_bridge,
plex_connect — but is unnecessary here).

### 4. Plugin-registered API commands

`self.mass.register_api_command("hitster/scan", handler, required_scope=...)`
(used by party/music_quiz/smart_playlist). Returns an unregister callable.
Scopes verified in `controllers/webserver/helpers/auth_middleware.py:32-64`:
guests hold `QUEUES_CONTROL` among others, so a guest user (party-style) could
also trigger scans.

### 5. Mapping: scanned QR string → track id (bundled table + instance picker)

**Decision (confirmed with user):** no implicit provider search. A QR code is an
*opaque string key* (e.g. `qrcode1`), and the QR → track relationship lives in a
single bundled JSON file `hitster/mapping.json`:

```json
{
  "qrcode1": { "tidal": "12345", "spotify": "32424", "qobuz": "qobuzsongid" },
  "qrcode2": { "tidal": "67890", "spotify": "anotherspotifyid" }
}
```

Each entry maps QR-code → per-provider-native track id. The user selects a
single **music provider instance** in the plugin settings; that instance's
*domain* (e.g. `tidal`) selects which id from the entry is used, and its
*instance_id* resolves the concrete provider. So one picker is enough — the
domain is implied by the chosen instance.

Resolution algorithm (`_resolve_item`):

1. Look up `mapping[qr]`. Missing → unmapped (playback untouched).
2. Derive `domain` from the configured instance_id
   (`"tidal--Ab1Cd2Ef".split("--")[0] == "tidal"`).
3. `track_id = mapping[qr][domain]`. Missing → unmapped (skip).
4. Build the uniform MA URI `<instance_id>://track/<track_id>` and call
   `mass.music.get_item_by_uri(uri)` → `play_media(... REPLACE)`.

The MA URI scheme is uniform across providers (`provider://mediatype/item_id`,
see `helpers/uri.py` `parse_uri`): the plugin always uses `track/<native-id>`,
so the user never needs to know provider-specific URL formats — only the
provider's native track id. Because the code uses the *full instance_id* in the
URI (not a bare domain), `get_provider` resolves the exact instance, sidestepping
the non-deterministic "first provider by domain" fallback (`mass.py:567-594`)
that would bite with multiple Tidal instances.

### 6. "Play exactly once": `QueueOption.REPLACE`

```python
await self.mass.player_queues.play_media(queue_id, media_item, option=QueueOption.REPLACE)
```

`QueueOption.REPLACE` replaces the entire queue with the new item(s) and starts
playing from index 0 (`music_assistant_models/enums.py:385-405`;
`controllers/player_queues/controller.py:494+`). One item in the queue ⇒
playback stops after the song; the next scan replaces it again.

**Watch out**: per-queue autoplay/radio features could auto-continue.
`radio_mode` is only activated on explicit request (deprecated param or
`radio_playlist://` URI), so passing a plain track never enables it. The
queue's *autoplay* setting (if enabled by the user) could still add tracks —
must be verified at implementation time (check queue config; possibly set
autoplay off for the target queue or document the requirement).

### 7. Nix dev environment

nixpkgs `pkgs/by-name/mu/music-assistant/package.nix` (2.9.13):

- `buildPythonApplication` with `pyproject = true`; sources end up in
  `$out/lib/python3.x/site-packages/music_assistant/providers/`.
- Exposes a `providers ? []` argument + `providers.nix` for extra provider
  Python deps — but custom provider *folders* are not supported by it
  directly.

Chosen approach: in `flake.nix`, override the package with `postInstall` that
copies our `./hitster/` directory into the providers dir:

```nix
pkgs.music-assistant.overrideAttrs (old: {
  postInstall = (old.postInstall or "") + ''
    mkdir -p $out/${python.sitePackages}/music_assistant/providers/hitster
    cp -r ${./hitster}/. $out/${python.sitePackages}/music_assistant/providers/hitster/
  '';
})
```

(`requirements` in our manifest must stay empty unless we also extend the
Python env accordingly.)

### 8. Frontend scanning

- MA frontend bundles `vue-qrcode-reader` and uses it in `Login.vue` for join
  codes — but that is tied to the login flow, not reusable for hitster without
  forking the frontend.
- Our plugin page instead vendors a decoder itself: `BarcodeDetector` (native,
  Chromium/Firefox ≥ 2y); optionally vendor `jsQR` for Safari. No build tooling
  needed — plain JS served by the dynamic route.
- The page auto-starts the camera and scans continuously (no buttons). It only
  fires `POST /hitster/scan` when the detected code *changes* (`lastSeen` guard),
  so an unchanged or unknown/unmapped code leaves the current song playing.

### 9. Auth model (confirmed: unauthenticated REST)

Dynamic routes bypass MA's per-command scope system unless the handler calls
auth helpers. **Decision:** the scan endpoint (`POST /hitster/scan`) is
unauthenticated — acceptable on a trusted home network. Documented as a security
TODO (optionally add a shared-secret config later).

The scan page is a self-contained HTML page served at `GET /hitster/`.

## Config entries

Note (verified against nixpkgs 2.9.13 / models 1.1.129): a plugin's config
entries are declared in a **module-level** `async def get_config_entries(mass,
instance_id=None, action=None, values=None) -> tuple[ConfigEntry, ...]`
function — *not* a class method on the provider. This is the same loader hook as
`setup(...)`, and mirrors the `party` plugin.

| Key | Type | Purpose |
|---|---|---|
| `provider_instance` | STRING (required; options from `mass.music.providers`) | the music provider instance; its domain selects the mapping entry |
| `player` | STRING (options from `mass.players`, `__auto__`) | target queue |

`ConfigValueOption` is `(title, value)` — positional label first, then the
stored value. The `party` plugin lists *all* players (no
`PLAYBACK_TARGET_TYPES` filter; that helper does not exist in 2.9.13), so we do
the same for the player picker; the provider-instance picker enumerates
`mass.music.providers` (each `MusicProvider` exposes `.name` and
`.instance_id`). The mapping itself lives bundled at `hitster/mapping.json`,
located at runtime via `Path(__file__).parent`, and read once (cached) per
instance.
