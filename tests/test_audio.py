"""Withdraw the advertised speaker when its A2DP output disappears."""
import asyncio
import sys
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "jbl_partybox" / "app"))
import audio  # noqa: E402

ADDRESS = "12:34:56:78:9A:BC"


async def test_receiver_removal():
    selected = SimpleNamespace(name="bluetooth", index=1, description="Living Room", port_active=None,
                               proplist={"bluetooth.protocol": "a2dp_sink", "device.string": ADDRESS})
    other = SimpleNamespace(name="default", port_active=None, proplist={})
    sinks = [other, selected]
    changed = asyncio.Event()
    events = asyncio.Queue()

    async def changes(*masks):
        while True:
            await changed.wait()
            changed.clear()
            yield "sink"

    @asynccontextmanager
    async def receiver(ip, output, playback):
        assert (output.sink, output.address) == (selected.name, ADDRESS)
        try:
            yield output.name, SimpleNamespace(update=AsyncMock())
        finally:
            events.put_nowait("stopped")

    async def goodbye():
        await asyncio.sleep(0)
        events.put_nowait("withdrawn")

    mgr = SimpleNamespace(address=ADDRESS, known={ADDRESS: {}}, state={}, playback=audio.Playback(),
                          service_status=AsyncMock())
    pulse = SimpleNamespace(sink_list=AsyncMock(return_value=sinks), subscribe_events=changes)
    with patch.object(audio, "lan_address", return_value="192.0.2.1"), patch.object(audio, "AsyncZeroconf") as zc:
        discovery = zc.return_value.__aenter__.return_value

        async def register(info):
            events.put_nowait("advertised")
            return asyncio.create_task(asyncio.sleep(0))

        discovery.async_register_service = register
        discovery.async_unregister_service = AsyncMock(side_effect=lambda info: goodbye())
        task = asyncio.create_task(audio._monitor(mgr, "AirPlay", SimpleNamespace(receiver=receiver), pulse))
        try:
            async with asyncio.timeout(3):
                assert await events.get() == "advertised"
                sinks.remove(selected)
                changed.set()
                assert await events.get() == "withdrawn"
                assert await events.get() == "stopped"
                discovery.async_unregister_service.assert_awaited_once_with("Living Room")
                sinks.append(selected)
                changed.set()
                assert await events.get() == "advertised"
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


asyncio.run(test_receiver_removal())
print("ok")
