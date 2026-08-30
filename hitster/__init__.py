"""Hitster plugin provider for Music Assistant.

Scan a QR code (an opaque string key), look it up in a bundled mapping file to
find the track id for the selected music provider instance, and play that track
exactly once on the configured player queue.

See ARCHITECTURE.md for the full design rationale.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, cast

from aiohttp import web
from music_assistant_models.config_entries import (
    ConfigEntry,
    ConfigValueOption,
    ConfigValueType,
    ProviderConfig,
)
from music_assistant_models.enums import (
    ConfigEntryType,
    MediaType,
    PlaybackState,
    ProviderFeature,
    QueueOption,
)
from music_assistant_models.errors import InvalidDataError
from music_assistant_models.media_items import MediaItemType

from music_assistant.models.plugin import PluginProvider

if TYPE_CHECKING:
    from music_assistant_models.provider import ProviderManifest

    from music_assistant.mass import MusicAssistant
    from music_assistant.models import ProviderInstanceType

# Configuration keys
CONF_PLAYER = "player"
CONF_PLAYER_AUTO = "__auto__"
CONF_PROVIDER_INSTANCE = "provider_instance"

# Name of the bundled QR-code -> {provider-domain: track-id} mapping file.
MAPPING_FILE = "mapping.json"

SUPPORTED_FEATURES: set[ProviderFeature] = set()

_SCAN_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Hitster scan</title>
<style>
  body { font-family: system-ui, sans-serif; max-width: 480px; margin: 0 auto; padding: 16px; }
  video { width: 100%; border-radius: 12px; background: #000; }
  #status { margin-top: 12px; white-space: pre-wrap; }
  .err { color: #b00020; }
</style>
</head>
<body>
<h1>Hitster</h1>
<p>Point the camera at a QR code. The matching song plays once. When the code changes, the new song plays.</p>
<video id="video" playsinline muted autoplay></video>
<div id="status">Starting camera…</div>
<script>
const status = document.getElementById('status');
const video = document.getElementById('video');
let lastSeen = null;

function setStatus(msg, isErr) {
  status.textContent = msg;
  status.className = isErr ? 'err' : '';
}

async function play(payload) {
  try {
    const res = await fetch('/hitster/scan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ payload: payload }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
    if (data.ignored) { setStatus('Ignored: ' + payload); return; }
    setStatus('Playing: ' + (data.name || payload));
  } catch (e) {
    // Unknown/invalid code: keep the current song playing, keep scanning.
    setStatus(e && (e.message || e), true);
  }
}

async function start() {
  if (!('BarcodeDetector' in window)) {
    setStatus('This browser has no QR decoder. Open this page in Chrome/Edge.', true);
    return;
  }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    setStatus('Camera unavailable. Requires HTTPS or localhost.', true);
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: 'environment' },
      audio: false,
    });
    video.srcObject = stream;
    await video.play();
    setStatus('Scanning…');
    const detector = new BarcodeDetector({ formats: ['qr_code'] });
    const scan = async () => {
      if (video.readyState >= 2) {
        try {
          const codes = await detector.detect(video);
          if (codes.length) {
            const payload = codes[0].rawValue;
            // Only act when the code changes; an unchanged or unknown code
            // leaves the current song untouched.
            if (payload && payload !== lastSeen) {
              lastSeen = payload;
              setStatus('Detected: ' + payload);
              play(payload);
            }
          }
        } catch (e) { /* ignore transient detection errors */ }
      }
      requestAnimationFrame(scan);
    };
    requestAnimationFrame(scan);
  } catch (e) {
    setStatus('Camera unavailable: ' + (e && e.message || e), true);
  }
}

start();
</script>
</body>
</html>
"""


async def setup(
    mass: MusicAssistant, manifest: ProviderManifest, config: ProviderConfig
) -> ProviderInstanceType:
    """Initialize provider(instance) with given configuration."""
    return HitsterPlugin(mass, manifest, config, SUPPORTED_FEATURES)


async def get_config_entries(
    mass: MusicAssistant,
    instance_id: str | None = None,
    action: str | None = None,
    values: dict[str, ConfigValueType] | None = None,
) -> tuple[ConfigEntry, ...]:
    """Return Config entries to setup this provider."""
    players = sorted(mass.players.all_players(False, False), key=lambda p: p.display_name.lower())
    music_providers = sorted(mass.music.providers, key=lambda p: p.name.lower())
    return (
        ConfigEntry(
            key=CONF_PROVIDER_INSTANCE,
            type=ConfigEntryType.STRING,
            required=True,
            label="Music provider instance",
            description=(
                "The provider instance whose track ids are used. Its domain "
                "(e.g. tidal) selects which id from the mapping file is used."
            ),
            options=[
                ConfigValueOption(provider.name, provider.instance_id)
                for provider in music_providers
            ],
        ),
        ConfigEntry(
            key=CONF_PLAYER,
            type=ConfigEntryType.STRING,
            required=False,
            default_value=CONF_PLAYER_AUTO,
            label="Player",
            description=(
                "Player/queue that plays the scanned songs. When set to auto, "
                "the first active player is used."
            ),
            options=[
                ConfigValueOption("Auto (first active player)", CONF_PLAYER_AUTO),
                *[
                    ConfigValueOption(player.display_name, player.player_id)
                    for player in players
                ],
            ],
        ),
    )


class HitsterPlugin(PluginProvider):
    """Hitster plugin provider."""

    def __init__(
        self,
        mass: MusicAssistant,
        manifest: ProviderManifest,
        config: ProviderConfig,
        supported_features: set[ProviderFeature],
    ) -> None:
        """Initialize."""
        super().__init__(mass, manifest, config, supported_features)
        self._unregister_handles: list[Callable[[], None]] = []
        self._mapping: dict[str, dict[str, str]] = {}

    async def loaded_in_mass(self) -> None:
        """Call after the provider has been loaded."""
        self._unregister_handles.append(
            self.mass.webserver.register_dynamic_route(
                "/hitster/", self._serve_scan_page, method="GET"
            )
        )
        self._unregister_handles.append(
            self.mass.webserver.register_dynamic_route(
                "/hitster/scan", self._handle_scan, method="POST"
            )
        )

    async def unload(self, is_removed: bool = False) -> None:
        """Handle unload/close of the provider."""
        for unregister in self._unregister_handles:
            unregister()
        self._unregister_handles.clear()
        await super().unload(is_removed)

    # ------------------------------------------------------------------ #
    # HTTP handlers                                                      #
    # ------------------------------------------------------------------ #

    async def _serve_scan_page(self, request: web.Request) -> web.Response:
        """Serve the self-contained scan page."""
        return web.Response(text=_SCAN_PAGE_HTML, content_type="text/html")

    async def _handle_scan(self, request: web.Request) -> web.Response:
        """Handle a POST from the scan page with the scanned QR code."""
        try:
            body = await request.json()
            payload = str(body.get("payload", "")).strip()
        except ValueError:
            return web.json_response({"error": "Invalid JSON"}, status=400)
        if not payload:
            return web.json_response({"error": "Empty payload"}, status=400)

        try:
            item = await self._resolve_item(payload)
        except Exception as err:  # noqa: BLE001
            self.logger.warning("Scan failed for %r: %s", payload, err)
            return web.json_response({"error": str(err)}, status=422)

        if item is None:
            # Unmapped code: leave the current song playing, keep scanning.
            return web.json_response({"ignored": True, "reason": f"No mapping for {payload!r}"})

        try:
            queue_id = self._resolve_target_queue()
            await self.mass.player_queues.play_media(
                queue_id, item, option=QueueOption.REPLACE
            )
        except Exception as err:  # noqa: BLE001
            self.logger.warning("Play failed for %r: %s", payload, err)
            return web.json_response({"error": str(err)}, status=422)

        self.logger.info("Played %r on queue %s", payload, queue_id)
        return web.json_response({"success": True, "name": item.name})

    # ------------------------------------------------------------------ #
    # Mapping / playback helpers                                         #
    # ------------------------------------------------------------------ #

    def _load_mapping(self) -> dict[str, dict[str, str]]:
        """Load (and cache) the bundled QR-code -> provider-id mapping file."""
        if self._mapping:
            return self._mapping
        path = Path(__file__).parent / MAPPING_FILE
        try:
            self._mapping = json.loads(path.read_text(encoding="utf-8"))
        except Exception as err:  # noqa: BLE001
            self.logger.error("Failed to load mapping file %s: %s", path, err)
            self._mapping = {}
        return self._mapping

    def _selected_instance(self) -> tuple[str, str] | None:
        """Return (instance_id, domain) of the configured provider instance."""
        instance_id = cast("str", self.config.get_value(CONF_PROVIDER_INSTANCE) or "")
        if not instance_id:
            return None
        # instance ids are either "<domain>" or "<domain>--<shortuuid>"
        domain = instance_id.split("--", 1)[0]
        return instance_id, domain

    async def _resolve_item(self, payload: str) -> MediaItemType | None:
        """Resolve a scanned QR payload to a playable track, or None if unmapped."""
        entry = self._load_mapping().get(payload)
        if not entry:
            return None

        selected = self._selected_instance()
        if not selected:
            raise InvalidDataError("No music provider instance selected")
        instance_id, domain = selected

        track_id = entry.get(domain)
        if not track_id:
            # Provider not present in this QR code's entry -> treat as unmapped.
            return None

        uri = f"{instance_id}://track/{track_id}"
        item = await self.mass.music.get_item_by_uri(uri)
        if not item or item.media_type != MediaType.TRACK:
            raise InvalidDataError(f"Cannot resolve '{payload}' to a playable track")
        return cast("MediaItemType", item)

    def _resolve_target_queue(self) -> str:
        """Return the target queue id (== player id) per config."""
        player_id = cast("str", self.config.get_value(CONF_PLAYER) or CONF_PLAYER_AUTO)
        if player_id and str(player_id) != CONF_PLAYER_AUTO:
            return str(player_id)

        # Auto-select: prefer playing queue, then paused, then any active queue
        best_queue: str | None = None
        best_priority = -1
        for queue in self.mass.player_queues:
            if not queue.active:
                continue
            if queue.state == PlaybackState.PLAYING:
                return queue.queue_id
            if queue.state == PlaybackState.PAUSED and best_priority < 1:
                best_queue = queue.queue_id
                best_priority = 1
            elif best_priority < 0:
                best_queue = queue.queue_id
                best_priority = 0
        if not best_queue:
            raise InvalidDataError("No active player queue available")
        return best_queue
