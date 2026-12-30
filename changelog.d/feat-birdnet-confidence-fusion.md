- Added explainable BirdNET-Go audio+visual confidence fusion on observation records and through
  `GET /api/audio/fusion/event/{event_id}`, showing raw visual and audio scores beside the
  bounded fused score, timing offset, microphone link quality, agreement state, and plain-language
  explanation across all 9 locales while keeping owner confirmations (`manual_tagged`) and
  admission/naming thresholds strictly visual-only. See
  [docs/integrations/birdnet-go.md](docs/integrations/birdnet-go.md) and
  [docs/api.md](docs/api.md).
