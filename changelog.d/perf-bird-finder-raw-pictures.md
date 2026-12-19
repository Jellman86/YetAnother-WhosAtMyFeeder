- Analysing a visit's video takes less time. The bird finder runs in its own process, and every picture
  sent to it was first turned into text and back, which on an Intel NPU took about half as long as
  looking for the bird. Pictures are now handed over as they are. What the finder sees is unchanged.
