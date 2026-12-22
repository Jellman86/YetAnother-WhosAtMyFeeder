- The database keeps 15 connections unless `DB_POOL_SIZE` is set. Each connection still carries
  its own page cache, so a larger pool uses more memory.
