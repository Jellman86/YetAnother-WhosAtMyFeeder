- **Events say which model named the bird.** Signed-in owners now see the model behind each
  classifier-named bird in `GET /api/events`, visit responses, live updates, and under **Record ID**
  in the record dialog (`model_id`, `model_name`, `model_artifact_id`, and `model_output_index`).
  Older captures that already recorded a species catalogue artifact resolve their model name
  automatically, and new captures also store the model id directly so custom or unregistered models
  stay traceable. Non-model names (manual uploads, Frigate or audio fallbacks, rejected species, and
  captures you rename to another species) leave the model blank, while confirming the model's choice
  keeps it and undoing a rename puts it back. Guests never see these fields. Thanks to @darkslen1
  for the report (#1216).
