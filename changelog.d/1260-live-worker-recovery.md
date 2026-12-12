- Live bird visits can survive a classifier worker restart. If a worker stalls
  or is reloading its model, waiting visits get a limited chance to continue
  when the worker is ready. The inference timeout starts when the worker takes
  the request.
