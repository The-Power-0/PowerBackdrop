# PowerBackdrop 0.6.3 Beta

- Prefer one HEVC rendition per known compatible TV, or provision HEVC first for an unreported device. No speculative duplicate AVC encoding.
- Persist authenticated decoder capability, model and detection source in Home Assistant config entries; show these and the actual delivery choice/reason on every TV card.
- Keep HEVC at 1080p on 1080p-only HEVC clients rather than selecting 4K AVC. Cap 4K AVC at 30 FPS, including missing/failed HEVC encoder fallback. Invalidate old playback-fallback assignments once.
- Pair with PowerBackdrop Plugin 0.6.1 Beta and PowerLauncher 0.9.7 Beta or later. Refresh each TV once after upgrading so its new capability is recorded.
- Existing cached renditions, lossless HEVC remuxing, assignments and preview/apply behavior are retained. Unreported or legacy devices may need another rendition on retrieval. Actual Fire TV playback still needs verification.
