- **The backend test gate allows fifteen minutes instead of ten for application tests.** Nothing
  changes for someone at their feeder. As the application test lane grew past 7,100 tests, recent
  green runs took 439 to 554 seconds on GitHub-hosted runners and a slower runner timed out at 600
  seconds with 88% finished and nothing hung. Raising the lane deadline to fifteen minutes and the
  backend workflow job limits to twenty-five minutes keeps headroom for slower runners while still
  catching a real teardown hang.
