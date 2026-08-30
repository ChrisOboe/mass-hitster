# AGENTS.md — Rules for AI agents working on mass-hitster

This file documents rules given by the project owner. Follow them strictly.

## Rules

1. **Don't make assumptions.** If anything is unclear, use the question tool to ask
   before proceeding. Ambiguous design decisions (mapping strategy, auth model,
   UI choice, player selection) must be confirmed with the user.

*(Further rules will be appended by the project owner as the project evolves.)*

## Project context (for orientation)

- Goal: Music Assistant (MASS) plugin `hitster` that maps scanned QR-code strings
  to songs and plays them exactly once.
- Dev environment: Nix flakes; `music-assistant` from nixpkgs, extended with our
  own plugin injected into `music_assistant/providers/hitster`.
- Key docs in this repo: `TODO.md` (plan/status), `ARCHITECTURE.md` (design +
  investigation findings), `README.md` (usage).

- Plugin source lives in `hitster/` (domain `hitster`, type `plugin`).
- The flake overrides the nixpkgs `music-assistant` package to inject the plugin
  into its providers directory (see `ARCHITECTURE.md` for the mechanism).

## Workflow

- Before implementing, consult `TODO.md` for open questions/TODOs and update it
  when tasks are finished or new ones appear.
- `ARCHITECTURE.md` records binding design findings with source references;
  update it when the understanding changes.
