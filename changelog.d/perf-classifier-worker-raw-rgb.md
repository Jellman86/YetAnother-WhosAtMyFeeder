- Sending a picture to a classifier worker no longer turns it into a compressed PNG. The picture
  crosses as packed RGB bytes, the same way the bird finder already receives its pictures, and the
  worker sees the same pixels.
