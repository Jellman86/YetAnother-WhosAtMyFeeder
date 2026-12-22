"""The database pool defaults to fifteen connections and still honours DB_POOL_SIZE."""

from app.database import DB_POOL_SIZE_DEFAULT, configured_db_pool_size


def test_the_default_pool_size_is_fifteen_and_the_environment_overrides_it():
    assert DB_POOL_SIZE_DEFAULT == 15
    assert configured_db_pool_size({}) == 15
    assert configured_db_pool_size({"DB_POOL_SIZE": "4"}) == 4
    assert configured_db_pool_size({"DB_POOL_SIZE": "15"}) == 15
