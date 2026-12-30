- Confident deep video analysis can now teach future initial identifications when **Learn from my
  corrections** is enabled (#481). Only clear multi-frame video consensus (at least three
  independent frames, 75% agreement, and a score clearing both 0.70 and your naming threshold)
  overturning a distinct initial species reading is recorded, weighted below owner corrections
  within the existing caps and decay rules. Owner decisions always take precedence, editing or
  confirming a capture withdraws any video-taught feedback for it, Settings shows owner and video
  counts separately, and **Settings -> Storage & upkeep -> Delete data** lets you clear video
  learning, your own corrections, or both independently via
  `DELETE /api/maintenance/feedback/clear?source=all|manual_tag|video_consensus`
  ([docs/features/video-analysis.md](docs/features/video-analysis.md),
  [docs/api.md](docs/api.md)).
