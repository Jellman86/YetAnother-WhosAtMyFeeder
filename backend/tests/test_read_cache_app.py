"""The read cache is installed where a miss still sees the request calendar."""

from fastapi.middleware.cors import CORSMiddleware

from app.main import app
from app.middleware.language import LanguageMiddleware
from app.middleware.public_calendar import PublicCalendarMiddleware
from app.middleware.read_cache import ReadCacheMiddleware


def test_the_read_cache_sits_inside_cors_and_outside_the_calendar_middleware():
    classes = [middleware.cls for middleware in app.user_middleware]

    assert classes.index(CORSMiddleware) < classes.index(ReadCacheMiddleware)
    assert classes.index(ReadCacheMiddleware) < classes.index(PublicCalendarMiddleware)
    assert classes.index(PublicCalendarMiddleware) < classes.index(LanguageMiddleware)
