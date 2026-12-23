"""Media worker processes: started in one place, kept awake, stopped and reported in one place."""
import asyncio
import logging
import re
from contextlib import asynccontextmanager

from . import platform_support

log = logging.getLogger("studio.workers")
_EXCEPTION = re.compile(r"^((?:\w+\.)*\w*(?:Error|Exception|Interrupt|Exit))\b")


def error_name(path):
    """Class name of the exception a worker died of. Its message can quote the person's text: leave it out."""
    try:
        with path.open("rb") as file:
            file.seek(max(0, path.stat().st_size-8192))
            lines = file.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return "no output"
    return next((found[1] for line in reversed(lines) if (found := _EXCEPTION.match(line))), "no exception text")


@asynccontextmanager
async def running(studio, name, argv, folder, heat=True, **options):
    """Run a worker as long as the block. It never outlives the block and holds off the idle sleep.

    `heat`: a long run that warms the chip, so that "Render later" waits for its cool-down.
    """
    errors = folder/"worker-errors.txt"
    with errors.open("wb") as stderr:
        proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.PIPE,
                                                    stdout=asyncio.subprocess.PIPE, stderr=stderr, **options)
    platform_support.kill_with_parent(proc)
    awake = studio.keep_awake.for_pid(proc.pid, "bild")
    try:
        try:
            yield proc
        except Exception:
            # A worker that crashed closes its pipes just before it is gone: wait for its exit code
            try:
                await asyncio.wait_for(asyncio.shield(proc.wait()), .5)
            except TimeoutError:
                pass
            raise
    finally:
        code = proc.returncode
        if code is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.communicate()
        studio.keep_awake.release(awake)
        if heat:
            studio.betrieb.engine_finished()
        if code:
            log.warning("%s ended with code %s (%s)", name, code, error_name(errors))
