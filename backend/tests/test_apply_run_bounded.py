import asyncio
import time

from job_finder.commands.apply import run_bounded


def test_run_bounded_returns_even_if_a_task_ignores_cancel():
    async def stubborn():
        while True:
            try:
                await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                pass  # swallows cancel, like a reconnect loop

    async def main():
        asyncio.ensure_future(stubborn())
        await asyncio.sleep(0.01)

    t0 = time.monotonic()
    run_bounded(main(), grace=0.5)
    assert time.monotonic() - t0 < 3


def test_run_bounded_runs_the_coroutine():
    box = []

    async def main():
        box.append(1)

    run_bounded(main())
    assert box == [1]
