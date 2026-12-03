"""Agent Worker：独立进程，从数据库领取任务并执行。python -m app.worker"""

import asyncio
import contextlib
import logging
import signal
import time
from pathlib import Path

from app.core.config import get_settings
from app.core.context import trace_id_var
from app.core.crypto import get_cipher
from app.core.logging import setup_logging
from app.db.redis import get_redis
from app.db.session import get_engine
from app.modules.execution import stream
from app.modules.execution.executor import ExecutionRunner, claim, new_worker_id, reap

log = logging.getLogger("app.worker")
HEARTBEAT = Path("/tmp/aap-worker-heartbeat")  # noqa: S108  容器健康检查用


class Worker:
    def __init__(self) -> None:
        self.id = new_worker_id()
        self._stop = asyncio.Event()
        self._jobs: set[asyncio.Task[None]] = set()

    def stop(self) -> None:
        self._stop.set()

    async def _run_one(self, runner: ExecutionRunner) -> None:
        trace_id_var.set(runner.execution.trace_id or "-")
        log.info("execution start", extra={"fields": {"execution_id": str(runner.execution.id)}})
        await runner.run()
        log.info("execution end", extra={"fields": {"execution_id": str(runner.execution.id)}})

    async def run(self) -> None:
        last_reap = 0.0
        while not self._stop.is_set():
            try:
                HEARTBEAT.write_text(str(time.time()))  # noqa: ASYNC240  极小文件
                if time.monotonic() - last_reap > 2:
                    last_reap = time.monotonic()
                    await reap()
                while len(self._jobs) < get_settings().worker_concurrency and (e := await claim(self.id)):
                    t = asyncio.create_task(self._run_one(ExecutionRunner(e, self.id)))
                    self._jobs.add(t)
                    t.add_done_callback(self._jobs.discard)
                wait = asyncio.create_task(stream.wait_for_wake(1))
                stop = asyncio.create_task(self._stop.wait())
                await asyncio.wait([wait, stop], return_when=asyncio.FIRST_COMPLETED)
                for x in (wait, stop):
                    x.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await x
            except Exception:
                log.exception("worker loop error")
                await asyncio.sleep(1)
        for t in self._jobs:
            t.cancel()
        if self._jobs:
            await asyncio.wait(self._jobs, timeout=get_settings().cancel_grace_seconds + 5)


async def main() -> None:
    setup_logging(get_settings().log_level)
    get_cipher()
    worker = Worker()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, worker.stop)
    log.info("worker started", extra={"fields": {"worker_id": worker.id}})
    await worker.run()
    await get_engine().dispose()
    await get_redis().aclose()


if __name__ == "__main__":
    asyncio.run(main())
