- Pages that list heard birds no longer hold a database connection while they look up each species by
  itself (#1399). The names of a whole page are now read together. On a feeder with 79 heard species
  that took 165 reads and now takes 3, with the same names shown.
- The hourly check of which species were heard in the last year reads about 3 MB instead of 126 MB on a
  feeder with 60,000 bird calls. It could hold up other pages for several seconds. The update adds a
  database index for it, which is built once at the first start.
