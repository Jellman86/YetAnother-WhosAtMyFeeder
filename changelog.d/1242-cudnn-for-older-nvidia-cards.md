- The CUDA image works on older NVIDIA cards again. A GTX 10-series card (or
  any Maxwell, Pascal or Volta card) quietly identified birds on the CPU,
  because the cuDNN in the image no longer supports it. YA-WAMF now checks the
  card at startup and, on one of these cards only, downloads once the last cuDNN
  that supports it (about 700 MB, checked against a fixed checksum), then
  switches to the GPU without a restart. Settings shows the download's progress
  and, if it fails, why. The CUDA check now runs a real convolution, so a GPU
  that cannot run the model is reported instead of passing (#1242, reported by
  @twig123, who also found the working cuDNN version).
