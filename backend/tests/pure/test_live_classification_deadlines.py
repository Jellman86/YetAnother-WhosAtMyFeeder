import asyncio

import pytest

from app.services.live_classification_deadlines import capture_live_recovery_allowance, live_classification_timeout


@pytest.mark.asyncio
async def test_recovery_allowances_are_bounded_by_the_largest_grant_for_each_deadline():
    async with live_classification_timeout(10) as handler, live_classification_timeout(5) as stage:
        original_handler = handler.when()
        original_stage = stage.when()
        allow_recovery = capture_live_recovery_allowance()
        allow_recovery(2)
        allow_recovery(3)
        allow_recovery(3)
        allow_recovery(float("inf"))

        assert handler.when() == pytest.approx(original_handler + 3)
        assert stage.when() == pytest.approx(original_stage + 3)

    allow_recovery(4)
    assert handler.when() == pytest.approx(original_handler + 3)
    assert stage.when() == pytest.approx(original_stage + 3)


@pytest.mark.asyncio
async def test_a_background_task_cannot_extend_another_events_deadline():
    async def try_extend():
        capture_live_recovery_allowance()(10)

    async with live_classification_timeout(1) as handler:
        original = handler.when()
        await asyncio.create_task(try_extend())
        assert handler.when() == original


@pytest.mark.asyncio
async def test_late_recovery_cannot_extend_a_handler_after_classification_has_ended():
    async with live_classification_timeout(10) as handler:
        original = handler.when()
        async with live_classification_timeout(5):
            allow_recovery = capture_live_recovery_allowance()
        allow_recovery(2)
        assert handler.when() == original


@pytest.mark.asyncio
async def test_a_shorter_handler_deadline_allows_the_recovering_stage_to_finish():
    async with live_classification_timeout(5) as handler, live_classification_timeout(10) as stage:
        original = stage.when()
        capture_live_recovery_allowance()(1)
        assert stage.when() == pytest.approx(original + 1)
        assert handler.when() == stage.when()
