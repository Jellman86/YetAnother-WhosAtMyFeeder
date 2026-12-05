- **A capture saved while the species lookup is slow or offline no longer gets a made-up scientific
  name.** When the lookup took too long (three seconds by default) or failed, a new capture or a video
  identification stored the model's own name, such as `European Robin` or
  `Lesser Goldfinch (Female/juvenile)`, as its scientific name. That kept it apart from the same
  species' visits and stopped the identity repair from filling the real name in later. Such a
  capture now keeps that name as its label and leaves the scientific name empty until a lookup
  succeeds. A model whose labels are scientific names, such as the iNaturalist-trained EVA-02,
  ConvNeXt, DINOv2, BioCLIP and RoPE ViT models, still saves the scientific name from its own label,
  now also when the lookup finds nothing. Captures saved earlier are not changed. Thank you to
  darkslen1 for reporting it (#1166).
